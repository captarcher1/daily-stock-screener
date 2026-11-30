#!/usr/bin/env python3
"""
================================================================================
Script Name  : yahoo_fetch.py
Purpose      : Throttle-aware access to Yahoo Finance (yfinance) for the screener.
               - YahooGate: one shared request pacer for every Yahoo call (history, spot
                 price, option chains). Jittered pacing, a global pause when Yahoo answers
                 429, halved speed after a 429, slow recovery, and a clean abort after too
                 many pauses.
               - fetch_stage1_metrics(): ONE daily-history call per symbol gives the last
                 close, 30-day average volume, 9-day SMA and the HV range used for IV rank.
               - 429s are classified apart from "no data": a throttled symbol is never
                 treated as a reject and never counts toward the option-provider
                 "5 failures in a row" rule.
Author       : Pranay Srivastava
Version      : 1.0 (2026-11-27)
================================================================================
"""

import logging
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np
import yfinance as yf

import config

logger = logging.getLogger('csp_screener')


class YahooRateLimited(RuntimeError):
    """One Yahoo request was refused with 429 / 'Too Many Requests'."""


class YahooThrottled(RuntimeError):
    """Yahoo kept throttling after the allowed number of pauses; the run should stop cleanly."""


_RL_WORD = re.compile(r'too many requests|rate.?limit|\b429\b', re.I)


def is_rate_limited(exc: BaseException) -> bool:
    """True for yfinance's YFRateLimitError, an HTTP 429, or a 'Too Many Requests' message."""
    if 'ratelimit' in type(exc).__name__.lower():
        return True
    code = getattr(getattr(exc, 'response', None), 'status_code', None)
    if code == 429:
        return True
    return bool(_RL_WORD.search(str(exc)))


class YahooGate:
    """Shared pacer + circuit breaker for all Yahoo requests (thread-safe)."""

    def __init__(self, max_rps: float, pause_start: float, pause_max: float, max_pauses: int):
        self._lock = threading.Lock()
        self.base_rps = self.rps = max(0.1, float(max_rps))
        self.pause_start, self.pause_max, self.max_pauses = float(pause_start), float(pause_max), int(max_pauses)
        self._pause_s = self.pause_start
        self._pause_until = 0.0
        self._next_slot = 0.0
        self._ok_streak = 0
        self.pauses = 0
        self.n429 = 0
        self.aborted = False

    def acquire(self, rate_cap: Optional[float] = None) -> None:
        """Block until this caller may send one request. rate_cap = this call type's own target
        rate (e.g. option chains); it is slowed by the same factor as the gate after a 429."""
        while True:
            with self._lock:
                if self.aborted:
                    raise YahooThrottled("Yahoo throttling: stopped after too many pauses")
                now = time.time()
                if now < self._pause_until:
                    sleep_for, reserved = min(self._pause_until - now, 5.0), False
                else:
                    slot = max(self._next_slot, now)
                    rate = self.rps if rate_cap is None else max(0.1, float(rate_cap)) * (self.rps / self.base_rps)
                    self._next_slot = slot + (1.0 / rate) * random.uniform(0.8, 1.2)
                    sleep_for, reserved = slot - now, True
            if sleep_for > 0:
                time.sleep(sleep_for)
            if reserved:
                return

    def report_ok(self) -> None:
        with self._lock:
            self._ok_streak += 1
            if self._ok_streak >= 50:
                self._pause_s = self.pause_start          # healthy again: next pause starts short
            if self._ok_streak >= 100 and self.rps < self.base_rps:
                self.rps = min(self.base_rps, self.rps * 1.25)
                self._ok_streak = 0

    def report_rate_limited(self) -> None:
        """Record a 429: pause every worker, slow down; abort after too many pauses."""
        with self._lock:
            self.n429 += 1
            self._ok_streak = 0
            now = time.time()
            if now < self._pause_until:
                return                                     # a pause for this burst is already running
            self.pauses += 1
            self.rps = max(0.3, self.rps * 0.5)
            dur = self._pause_s
            self._pause_s = min(self._pause_s * 2, self.pause_max)
            self._pause_until = now + dur
            over = self.pauses > self.max_pauses
            if over:
                self.aborted = True
            pauses, rps = self.pauses, self.rps
        logger.warning(f"Yahoo 429 (#{self.n429}): pausing all Yahoo calls {dur:.0f}s "
                       f"(pause {pauses}/{self.max_pauses}); speed now {rps:.2f} req/s")
        if over:
            raise YahooThrottled(f"Yahoo kept throttling after {self.max_pauses} pauses")

    def stats(self) -> Dict:
        return {'yahoo_429': self.n429, 'yahoo_pauses': self.pauses, 'yahoo_rps_now': round(self.rps, 2)}


_gate: Optional[YahooGate] = None
_gate_lock = threading.Lock()


def get_gate() -> YahooGate:
    global _gate
    with _gate_lock:
        if _gate is None:
            _gate = YahooGate(config.YAHOO_MAX_RPS, config.YAHOO_PAUSE_START_S,
                              config.YAHOO_PAUSE_MAX_S, config.YAHOO_MAX_PAUSES)
        return _gate


def reset_gate() -> None:
    """Start a fresh gate (new run, or tests)."""
    global _gate
    with _gate_lock:
        _gate = None


def ycall(fn: Callable, rate_cap: Optional[float] = None):
    """Run one Yahoo request through the gate; a 429 becomes YahooRateLimited.
    rate_cap: own target requests/second for this call type (None = the gate's YAHOO_MAX_RPS)."""
    gate = get_gate()
    gate.acquire(rate_cap)
    try:
        result = fn()
    except YahooThrottled:
        raise
    except Exception as exc:                               # noqa: BLE001
        if is_rate_limited(exc):
            gate.report_rate_limited()
            raise YahooRateLimited(str(exc)) from exc
        raise
    gate.report_ok()
    return result


def _recorded_rate_limit(symbol: str) -> bool:
    """yfinance (some versions) swallows errors and returns an empty frame; look for a stored 429."""
    try:
        err = yf.shared._ERRORS.get(symbol)                # internal; best effort only
        return err is not None and bool(_RL_WORD.search(str(err)))
    except Exception:                                      # noqa: BLE001
        return False


# ==============================================================================
# STAGE-1 METRICS (one history call per symbol)
# ==============================================================================

def _hv_range(df, lookback_days: int, window: int) -> Optional[Tuple[float, float]]:
    """(min, max) of the rolling annualized HV over the lookback; same method as fetch_hv_series."""
    d = df[df['date'] >= datetime.now() - timedelta(days=lookback_days)]
    if len(d) < window + 5:
        return None
    log_ret = np.log(d['close'] / d['close'].shift(1))
    hv = (log_ret.rolling(window=window).std() * np.sqrt(252)).dropna()
    if len(hv) < 20:
        return None
    return float(hv.min()), float(hv.max())


def metrics_from_history(raw) -> Optional[Dict]:
    """Turn a yfinance history frame into the metrics dict; None when unusable."""
    if raw is None or raw.empty or 'Close' not in raw.columns:
        return None
    df = raw[['Close', 'Volume']].copy()
    df.index.name = 'date'
    df.columns = ['close', 'volume']
    df = df.reset_index()
    if hasattr(df['date'].dt, 'tz') and df['date'].dt.tz is not None:
        df['date'] = df['date'].dt.tz_localize(None)
    df = df.dropna(subset=['close']).sort_values('date').reset_index(drop=True)
    if df.empty:
        return None
    price = float(df['close'].iloc[-1])
    if not price or price != price:
        return None
    vol = float(df['volume'].tail(config.VOLUME_LOOKBACK_DAYS).mean()) if 'volume' in df else 0.0
    sma = round(float(df['close'].tail(config.SMA_PERIOD).mean()), 2) if len(df) >= config.SMA_PERIOD else None
    hv = _hv_range(df, config.IV_RANK_LOOKBACK_DAYS + 40, config.HV_ROLLING_WINDOW)
    return {'price': price, 'avg_vol': 0.0 if vol != vol else vol, 'sma': sma,
            'hv_min': hv[0] if hv else None, 'hv_max': hv[1] if hv else None,
            'asof': str(df['date'].iloc[-1])[:10]}


def fetch_stage1_metrics(symbol: str) -> Tuple[str, Optional[Dict]]:
    """
    One Yahoo daily-history call (about 1 year). Returns (status, metrics):
      'ok'           metrics dict
      'no_data'      Yahoo has no usable history (a real reject; cacheable)
      'rate_limited' 429 -> NOT a reject; retried later
      'transient'    network/parse error -> NOT a reject; retried later
    """
    start = (datetime.now() - timedelta(days=365)).strftime('%Y-%m-%d')
    end = datetime.now().strftime('%Y-%m-%d')
    try:
        raw = ycall(lambda: yf.Ticker(symbol).history(start=start, end=end, interval='1d', auto_adjust=True))
    except YahooRateLimited:
        return 'rate_limited', None
    except YahooThrottled:
        return 'rate_limited', None
    except Exception as exc:                               # noqa: BLE001
        logger.debug(f"{symbol}: history error {type(exc).__name__}: {exc}")
        return 'transient', None
    if raw is None or raw.empty:
        if _recorded_rate_limit(symbol):
            try:
                get_gate().report_rate_limited()
            except YahooThrottled:
                pass
            return 'rate_limited', None
        return 'no_data', None
    m = metrics_from_history(raw)
    return ('ok', m) if m else ('no_data', None)


def fetch_many(symbols: List[str], workers: int,
               progress: Optional[Callable[[int], None]] = None) -> Dict[str, Tuple[str, Optional[Dict]]]:
    """Fetch stage-1 metrics for many symbols with a small thread pool (all paced by the gate)."""
    out: Dict[str, Tuple[str, Optional[Dict]]] = {}
    if not symbols:
        return out
    with ThreadPoolExecutor(max_workers=max(1, int(workers))) as pool:
        futs = {pool.submit(fetch_stage1_metrics, s): s for s in symbols}
        for n, fut in enumerate(as_completed(futs), start=1):
            s = futs[fut]
            try:
                out[s] = fut.result()
            except Exception as exc:                       # noqa: BLE001
                logger.debug(f"{s}: worker error {type(exc).__name__}: {exc}")
                out[s] = ('transient', None)
            if progress:
                progress(n)
    return out


# ==============================================================================
# SPOT PRICE (survivors only) and PROBE
# ==============================================================================

QUOTE_EXTRAS: Dict[str, Dict] = {}     # symbol -> {'volume','hi52','lo52','avg_vol_3m'} from the same fast_info read


def _grab_quote(symbol: str):
    """One fast_info object: price plus the extras that come from the SAME cached 1-year price frame
    (yfinance 1.8.0 source: last_volume, year_high, year_low, three_month_average_volume reuse it, so no extra request).
    'previous_close' is deliberately NOT used: it triggers a separate request."""
    fi = yf.Ticker(symbol).fast_info
    price = fi['last_price']
    extras = {}
    for out_key, fi_key in (('volume', 'last_volume'), ('hi52', 'year_high'), ('lo52', 'year_low'),
                            ('avg_vol_3m', 'three_month_average_volume')):
        try:
            val = fi[fi_key]
            if val is not None and float(val) == float(val):
                extras[out_key] = float(val)
        except Exception as exc:                           # noqa: BLE001
            if is_rate_limited(exc):
                raise
    QUOTE_EXTRAS[symbol] = extras
    return price


def fetch_spot(symbol: str) -> Tuple[str, Optional[float]]:
    """Latest price via fast_info. Returns ('ok', price) | ('rate_limited'|'no_data'|'transient', None).
    Side effect: QUOTE_EXTRAS[symbol] = volume / 52-week high-low / 3-month avg volume (when available)."""
    try:
        v = ycall(lambda: _grab_quote(symbol))
    except (YahooRateLimited, YahooThrottled):
        return 'rate_limited', None
    except Exception as exc:                               # noqa: BLE001
        logger.debug(f"{symbol}: spot error {type(exc).__name__}: {exc}")
        return 'transient', None
    try:
        v = float(v)
    except (TypeError, ValueError):
        return 'no_data', None
    return ('ok', v) if v == v and v > 0 else ('no_data', None)


def probe_once(symbol: str = 'AAPL') -> bool:
    """One direct (ungated) history request; True when Yahoo answers with data."""
    try:
        raw = yf.Ticker(symbol).history(period='5d', interval='1d')
        return raw is not None and not raw.empty
    except Exception as exc:                               # noqa: BLE001
        logger.info(f"Yahoo probe: {type(exc).__name__}: {str(exc)[:120]}")
        return False


def probe_wait(max_minutes: Optional[float] = None, sleep=time.sleep) -> bool:
    """Wait (60s, 120s, 180s ... steps) until Yahoo answers, up to max_minutes. False if it never does."""
    limit = float(config.YAHOO_PROBE_WAIT_MIN if max_minutes is None else max_minutes) * 60.0
    waited, step = 0.0, 60.0
    while True:
        if probe_once():
            if waited:
                logger.info(f"Yahoo answered again after waiting {waited/60:.0f} min")
            return True
        if waited >= limit:
            return False
        logger.warning(f"Yahoo probe failed (throttled?). Waiting {step:.0f}s "
                       f"({waited/60:.0f}/{limit/60:.0f} min used)")
        sleep(step)
        waited += step
        step = min(step + 60.0, 300.0)
