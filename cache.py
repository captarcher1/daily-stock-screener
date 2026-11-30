#!/usr/bin/env python3
"""
================================================================================
Script Name  : cache.py
Purpose      : Small persistent JSON caches under results/cache/ (all writes atomic;
               a missing or corrupt file just means an empty cache, never a crash).
                 stage1_<date>_<exchange>.json : per-symbol Yahoo metrics for the day
                                                 (threshold-independent, so changing price /
                                                 volume / trend settings costs no downloads)
                 sectors.json        : Finnhub sector by symbol (long TTL)
                 earnings.json       : upcoming earnings dates by symbol (short TTL)
                 known_rejects.json  : symbols that failed a stock filter (about a week)
               STAGE1_CACHE_ENABLED = False makes every read return nothing (the run
               still refreshes the files).
Author       : Pranay Srivastava
Version      : 1.0 (2026-11-27)
================================================================================
"""

import hashlib
import json
import logging
import os
import re
import time
from datetime import date, datetime, timedelta
from typing import Any, Dict, Optional

import config

logger = logging.getLogger('csp_screener')

SCHEMA_VERSION = 1


def cache_dir() -> str:
    return os.path.join(config.RESULTS_DIR, 'cache')


def _read_json(path: str) -> Optional[Dict]:
    try:
        with open(path, 'r', encoding='utf-8') as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _write_json(path: str, obj: Any) -> bool:
    """Atomic write (temp file + replace). Returns False instead of raising."""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump(obj, fh, separators=(',', ':'))
        os.replace(tmp, path)
        return True
    except OSError as exc:
        logger.warning(f"cache write failed for {os.path.basename(path)}: {exc}")
        return False


def enabled() -> bool:
    return bool(getattr(config, 'STAGE1_CACHE_ENABLED', True))


class KeyedCache:
    """Persistent {key: entry} store with per-entry timestamps and TTLs."""

    def __init__(self, name: str, ttl_days: float, autosave_every: int = 50):
        self.path = os.path.join(cache_dir(), name + '.json')
        self.ttl_days = float(ttl_days)
        self.autosave_every = autosave_every
        raw = _read_json(self.path) or {}
        items = raw.get('items') if raw.get('schema') == SCHEMA_VERSION else None
        self.items: Dict[str, Dict] = items if isinstance(items, dict) else {}
        self._dirty = 0

    def get(self, key: str, ttl_days: Optional[float] = None) -> Optional[Dict]:
        if not enabled():
            return None
        e = self.items.get(key)
        if not isinstance(e, dict):
            return None
        ttl = self.ttl_days if ttl_days is None else float(ttl_days)
        if time.time() - float(e.get('t', 0)) > ttl * 86400:
            return None
        return e

    def put(self, key: str, entry: Dict) -> None:
        entry = dict(entry)
        entry['t'] = time.time()
        self.items[key] = entry
        self._dirty += 1
        if self._dirty >= self.autosave_every:
            self.flush()

    def flush(self) -> None:
        if not self._dirty:
            return
        horizon = time.time() - self.ttl_days * 86400 * 4          # prune long-dead entries
        self.items = {k: v for k, v in self.items.items() if float(v.get('t', 0)) >= horizon}
        if _write_json(self.path, {'schema': SCHEMA_VERSION, 'items': self.items}):
            self._dirty = 0

    def clear(self) -> None:
        self.items = {}
        self._dirty = 1
        self.flush()


def sectors() -> KeyedCache:
    return KeyedCache('sectors', config.SECTOR_CACHE_TTL_DAYS)


def earnings() -> KeyedCache:
    return KeyedCache('earnings', config.EARNINGS_CACHE_TTL_DAYS)


def profiles() -> KeyedCache:
    return KeyedCache('profiles', config.PROFILE_CACHE_TTL_DAYS)


def analyst() -> KeyedCache:
    return KeyedCache('analyst', config.ANALYST_CACHE_TTL_DAYS)


def rejects() -> KeyedCache:
    return KeyedCache('known_rejects', config.KNOWN_REJECT_TTL_DAYS)


class Stage1Cache:
    """Per-exchange, per-day store of Yahoo metrics: {symbol: metrics dict | {'nd': 1}}."""

    KEEP_DAYS = 3

    def __init__(self, exchange: str, day: Optional[str] = None):
        self.exchange = exchange
        self.day = day or date.today().isoformat()
        self.path = os.path.join(cache_dir(), f'stage1_{self.day}_{exchange}.json')
        self.key = hashlib.sha1(json.dumps([
            SCHEMA_VERSION, config.VOLUME_LOOKBACK_DAYS, config.SMA_PERIOD,
            config.IV_RANK_LOOKBACK_DAYS, config.HV_ROLLING_WINDOW,
        ]).encode()).hexdigest()[:12]

    def load(self) -> Dict[str, Dict]:
        if not enabled():
            return {}
        raw = _read_json(self.path)
        if not raw or raw.get('schema') != SCHEMA_VERSION or raw.get('key') != self.key \
                or raw.get('day') != self.day or not isinstance(raw.get('metrics'), dict):
            return {}
        return raw['metrics']

    def save(self, metrics: Dict[str, Dict]) -> None:
        _write_json(self.path, {'schema': SCHEMA_VERSION, 'day': self.day, 'key': self.key,
                                'exchange': self.exchange, 'metrics': metrics})

    @classmethod
    def prune(cls) -> None:
        """Delete stage-1 files older than KEEP_DAYS."""
        try:
            names = os.listdir(cache_dir())
        except OSError:
            return
        cutoff = date.today() - timedelta(days=cls.KEEP_DAYS)
        for n in names:
            m = re.match(r'stage1_(\d{4}-\d{2}-\d{2})_', n)
            if not m:
                continue
            try:
                if datetime.strptime(m.group(1), '%Y-%m-%d').date() < cutoff:
                    os.remove(os.path.join(cache_dir(), n))
            except (OSError, ValueError):
                pass
