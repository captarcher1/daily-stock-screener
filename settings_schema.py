#!/usr/bin/env python3
"""
================================================================================
Script Name  : settings_schema.py
Purpose      : Defines which config.py values the dashboard may edit, their types
               and limits, and applies saved overrides on top of config.py.
Design       : config.py stays the source of truth for defaults. Edits made in the
               dashboard are saved to results/settings_override.json; config.py
               applies them at import time, so both dashboard-launched and
               scheduler-launched runs use them. Delete the file (or use "Reset to
               defaults") to go back to config.py.
Never editable: API keys, e-mail credentials, file paths, URLs, rate limits.
Author       : Pranay Srivastava
Version      : 1.0 (2026-11-27)
================================================================================
"""

import json
import os
from typing import Any, Dict, List, Optional, Tuple

# type: 'int' | 'float' | 'bool' | 'choice' | 'multichoice' (list of values from `choices`, shown with `labels`)
# pct=True  : stored as a fraction (0.10) but shown/edited as a percent (10)
# rescan    : True = takes effect on the next run; False = also applied instantly
#             to the loaded results as a display filter.
SCHEMA: List[Dict[str, Any]] = [
    # --- Spread rules
    dict(key='MIN_SPREAD_RETURN_ON_RISK', group='Spread rules', label='Min credit as % of max risk',
         type='float', min=0.01, max=1.0, pct=True, rescan=True,
         help='Net credit must be at least this % of max risk. $2,000 risk at 10% needs $200 credit.'),
    dict(key='SPREAD_CREDIT_BASIS', group='Spread rules', label='Credit basis', type='choice',
         choices=['natural', 'mid'], rescan=True,
         help="'natural' = short bid minus long ask (conservative); 'mid' = mid prices."),
    dict(key='SPREAD_WIDTH_MIN', group='Spread rules', label='Min spread width ($)', type='float',
         min=0.5, max=100, rescan=True, help='Smallest distance between short and long strike.'),
    dict(key='SPREAD_WIDTH_MAX', group='Spread rules', label='Max spread width ($)', type='float',
         min=0.5, max=200, rescan=True, help='Largest distance between short and long strike.'),
    dict(key='LONG_LEG_MIN_OI', group='Spread rules', label='Long leg min open interest', type='int',
         min=0, max=1_000_000, rescan=True, help='Liquidity floor for the protective long put.'),
    dict(key='LONG_LEG_MAX_BID_ASK_PCT', group='Spread rules', label='Long leg max bid-ask %',
         type='float', min=0.01, max=1.0, pct=True, rescan=True, help='(ask - bid) / mid on the long leg.'),
    dict(key='LONG_LEG_REQUIRE_BID', group='Spread rules', label='Long leg must have a bid', type='bool',
         rescan=True, help='Rejects long legs with no bid.'),
    # --- Option filters
    dict(key='MIN_DTE', group='Option filters', label='Min days to expiry', type='int', min=0, max=365, rescan=True, help=''),
    dict(key='MAX_DTE', group='Option filters', label='Max days to expiry', type='int', min=1, max=730, rescan=True, help=''),
    dict(key='DELTA_MIN', group='Option filters', label='Min |delta|', type='float', min=0.01, max=0.99, rescan=True, help='Short put delta range.'),
    dict(key='DELTA_MAX', group='Option filters', label='Max |delta|', type='float', min=0.01, max=0.99, rescan=True, help=''),
    dict(key='THETA_MIN', group='Option filters', label='Min |theta|', type='float', min=0.0, max=5.0, rescan=True, help='Daily time decay floor.'),
    dict(key='GAMMA_MAX', group='Option filters', label='Max gamma', type='float', min=0.0, max=1.0, rescan=True, help=''),
    dict(key='MIN_OPEN_INTEREST', group='Option filters', label='Short put min open interest', type='int', min=0, max=1_000_000, rescan=True, help=''),
    dict(key='MAX_BID_ASK_SPREAD_PCT', group='Option filters', label='Short put max bid-ask %', type='float', min=0.01, max=1.0, pct=True, rescan=True, help=''),
    dict(key='IV_RANK_MIN', group='Option filters', label='Min IV rank', type='float', min=0, max=100, rescan=True, help='HV-based proxy, 0-100.'),
    dict(key='IV_RANK_MAX', group='Option filters', label='Max IV rank', type='float', min=0, max=100, rescan=True, help=''),
    # --- Stock filters
    dict(key='MAX_STOCK_PRICE', group='Stock filters', label='Max stock price ($)', type='float', min=1, max=100_000, rescan=True, help=''),
    dict(key='MIN_AVG_DAILY_VOLUME', group='Stock filters', label='Min avg daily volume', type='int', min=0, max=1_000_000_000, rescan=True, help=''),
    dict(key='EARNINGS_BLACKOUT_DAYS', group='Stock filters', label='Earnings blackout (days)', type='int', min=0, max=120, rescan=True, help='Reject stocks reporting within N days.'),
    # --- Scope and counts
    dict(key='EXCHANGES', group='Scope and counts', label='Exchanges to scan', type='multichoice',
         choices=['XNYS', 'XNAS', 'XASE'],
         labels={'XNYS': 'New York Stock Exchange (XNYS)', 'XNAS': 'Nasdaq (XNAS)', 'XASE': 'NYSE American (XASE)'},
         rescan=True, help='Pick at least one. Fewer exchanges = faster. Same-day cached data is kept per exchange.'),
    dict(key='STAGE1_CACHE_ENABLED', group='Scope and counts', label='Use same-day stock-filter cache', type='bool',
         rescan=True, help='On: a re-run the same day skips the downloads. Off: ignore cached data (the run still refreshes it).'),
    dict(key='SECTOR_PRESCAN_TOP_N', group='Scope and counts', label='Stocks option-scanned per sector', type='int', min=0, max=500, rescan=True,
         help='Top N per sector by avg volume get an option-chain scan. 0 = scan all (slow).'),
    dict(key='MAX_SECTOR_CONCENTRATION', group='Scope and counts', label='Final tickers per sector', type='int', min=1, max=50, rescan=True,
         help='Applied after ranking.'),
    dict(key='MAX_FINAL_TICKERS', group='Scope and counts', label='Max final tickers (total)', type='int', min=0, max=500, rescan=True,
         help='Overall cap on tickers kept after ranking. 0 = no cap.'),
    dict(key='MAX_CONTRACTS_PER_TICKER', group='Scope and counts', label='Max contracts shown per ticker', type='int', min=1, max=200, rescan=False,
         help='Top N spreads and top N CSPs kept per ticker. Lowering applies instantly to the loaded results.'),
    # --- Sizing
    dict(key='ACCOUNT_SIZE', group='Position sizing', label='Account size ($)', type='float', min=1000, max=1e10, rescan=True, help=''),
    dict(key='MAX_RISK_PCT', group='Position sizing', label='Max risk per trade (% of account)', type='float', min=0.001, max=1.0, pct=True, rescan=True, help=''),
]
BY_KEY = {s['key']: s for s in SCHEMA}

# Cross-field rules: (low_key, high_key, allow_equal)
_PAIRS = [('MIN_DTE', 'MAX_DTE', True), ('DELTA_MIN', 'DELTA_MAX', False),
          ('IV_RANK_MIN', 'IV_RANK_MAX', False), ('SPREAD_WIDTH_MIN', 'SPREAD_WIDTH_MAX', True)]


def coerce(spec: Dict[str, Any], value: Any) -> Any:
    """Coerce and range-check one value; raises ValueError with a readable message."""
    t = spec['type']
    if t == 'bool':
        if isinstance(value, bool):
            return value
        if str(value).lower() in ('true', '1', 'yes'):
            return True
        if str(value).lower() in ('false', '0', 'no'):
            return False
        raise ValueError(f"{spec['label']}: expected true/false")
    if t == 'choice':
        if value not in spec['choices']:
            raise ValueError(f"{spec['label']}: must be one of {spec['choices']}")
        return value
    if t == 'multichoice':
        if isinstance(value, str):
            value = [v.strip() for v in value.split(',') if v.strip()]
        if not isinstance(value, (list, tuple)) or not value:
            raise ValueError(f"{spec['label']}: pick at least one")
        bad = [v for v in value if v not in spec['choices']]
        if bad:
            raise ValueError(f"{spec['label']}: unknown value(s) {bad}; allowed {spec['choices']}")
        return [c for c in spec['choices'] if c in value]      # de-duplicated, in the canonical order
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{spec['label']}: not a number")
    if v != v or v in (float('inf'), float('-inf')):
        raise ValueError(f"{spec['label']}: not a finite number")
    if t == 'int':
        if v != int(v):
            raise ValueError(f"{spec['label']}: must be a whole number")
        v = int(v)
    if v < spec['min'] or v > spec['max']:
        shown = (spec['min'] * 100, spec['max'] * 100) if spec.get('pct') else (spec['min'], spec['max'])
        raise ValueError(f"{spec['label']}: must be between {shown[0]:g} and {shown[1]:g}")
    return v


def validate(overrides: Dict[str, Any], base: Optional[Dict[str, Any]] = None) -> Tuple[Dict[str, Any], List[str]]:
    """
    Validate a dict of {key: value}. Unknown keys are errors (whitelist only).
    `base` supplies the effective values used for cross-field checks.
    Returns (clean_overrides, errors).
    """
    clean, errors = {}, []
    for k, v in (overrides or {}).items():
        spec = BY_KEY.get(k)
        if not spec:
            errors.append(f"{k}: not an editable setting")
            continue
        try:
            clean[k] = coerce(spec, v)
        except ValueError as exc:
            errors.append(str(exc))
    merged = dict(base or {})
    merged.update(clean)
    for lo, hi, eq in _PAIRS:
        if lo in merged and hi in merged and (lo in clean or hi in clean):
            ok = merged[lo] <= merged[hi] if eq else merged[lo] < merged[hi]
            if not ok:
                errors.append(f"{BY_KEY[lo]['label']} must be {'<=' if eq else '<'} {BY_KEY[hi]['label']}")
    return clean, errors


def load_overrides(path: str) -> Dict[str, Any]:
    """Read the override file; invalid or unknown entries are silently dropped."""
    try:
        with open(path, 'r', encoding='utf-8') as fh:
            raw = json.load(fh)
        if not isinstance(raw, dict):
            return {}
    except (OSError, ValueError):
        return {}
    clean, _ = validate(raw)          # cross-field problems are re-checked at save time
    return clean


def save_overrides(path: str, overrides: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(overrides, fh, indent=2, sort_keys=True)
    os.replace(tmp, path)


def apply_overrides(namespace: Dict[str, Any], path: str) -> Dict[str, Any]:
    """Apply saved overrides onto a module namespace (config.py's globals())."""
    ov = load_overrides(path)
    for k, v in ov.items():
        namespace[k] = v
    return ov
