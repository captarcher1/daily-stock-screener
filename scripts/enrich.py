#!/usr/bin/env python3
"""
================================================================================
Script Name  : enrich.py
Purpose      : Info-table data for the FINAL tickers (dashboard "Ticker snapshot" table).
               Reuses what the scan already collected; makes only a few extra Finnhub calls.
               - Reused (no new call): last price at the 09:45 refresh, previous close (stage-1 history),
                 volume, 52-week high/low and 3-month average volume (same Yahoo fast_info read as the
                 live-price refresh), name and exchange (Finnhub symbol list from stage 1).
               - New Finnhub calls, final tickers only, cached: company profile (market cap) and
                 analyst recommendation counts; /stock/metric only as a 52-week fallback.
               - Everything is fail-soft: a missing value is None and shows as a dash.
               - ETFs/index symbols: no market cap lookup, analyst = 'N/A'.
               No orders, no AI/LLM.
Version      : 1.0 (2026-11-29)
================================================================================
"""
import logging
from typing import Dict, Iterable, List, Optional

import config
import cache as cache_mod
import fetchers

logger = logging.getLogger('csp_screener')

EXCHANGE_LABELS = {'XNYS': 'NYSE', 'XNAS': 'Nasdaq', 'XASE': 'NYSE American', 'ARCX': 'NYSE Arca', 'BATS': 'Cboe BZX'}


def _num(x) -> Optional[float]:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v else None


def analyst_summary(rec: Optional[List[Dict]]) -> Optional[Dict]:
    """Latest month of Finnhub recommendation counts -> counts + a simple majority label."""
    if not rec or not isinstance(rec[0], dict):
        return None
    r = rec[0]
    sb, b, h, s, ss = (int(_num(r.get(k)) or 0) for k in ('strongBuy', 'buy', 'hold', 'sell', 'strongSell'))
    buy, sell = sb + b, s + ss
    total = buy + h + sell
    if total <= 0:
        return None
    label = 'Buy' if buy > h and buy > sell else 'Sell' if sell > h and sell > buy else 'Hold'
    return {'label': label, 'buy': buy, 'hold': h, 'sell': sell, 'n': total, 'period': str(r.get('period') or '')[:10]}


def _is_etf(st: Dict) -> bool:
    return bool(st.get('pinned')) or (st.get('type') or '') in set(config.ETF_TYPES)


def build_info(tickers: Iterable[str], scan_list: List[Dict]) -> Dict[str, Dict]:
    """{ticker: info dict}. Never raises for a single ticker."""
    by_sym = {st['symbol']: st for st in scan_list}
    out: Dict[str, Dict] = {}
    pcache, acache = cache_mod.profiles(), cache_mod.analyst()
    stats = {'profile_calls': 0, 'analyst_calls': 0, 'metric_calls': 0, 'failed': 0}
    try:
        for t in tickers:
            st = by_sym.get(t)
            if not st:
                continue
            try:
                out[t] = _one(t, st, pcache, acache, stats)
            except Exception as exc:                       # noqa: BLE001
                stats['failed'] += 1
                logger.warning(f"{t}: info table lookup failed ({type(exc).__name__}: {exc})")
    finally:
        pcache.flush()
        acache.flush()
    logger.info(f"Ticker info table: {len(out)} tickers | extra Finnhub calls {stats}")
    return out


def _one(t: str, st: Dict, pcache, acache, stats: Dict) -> Dict:
    q = st.get('quote') or {}
    etf = _is_etf(st)
    price, close = _num(st.get('price')), _num(st.get('price_close'))
    fresh = not st.get('price_stale') and close is not None and price is not None
    change = round(price - close, 4) if fresh else None
    pct = round(change / close * 100, 4) if fresh and close else None

    info = {'name': st.get('name') or None, 'exchange': EXCHANGE_LABELS.get(st.get('exchange'), None),
            'etf': etf, 'price': price, 'prev_close': close, 'change': change, 'change_pct': pct,
            'volume': _num(q.get('volume')), 'avg_vol_3m': _num(q.get('avg_vol_3m')),
            'hi52': _num(q.get('hi52')), 'lo52': _num(q.get('lo52')),
            'market_cap': None, 'analyst': 'N/A' if etf else None}

    if not etf:
        e = pcache.get(t)
        if e is None:
            stats['profile_calls'] += 1
            p = fetchers.fetch_company_profile(t)
            if p is not None:
                mc = _num(p.get('marketCapitalization'))          # Finnhub: USD millions
                e = {'mcap': mc * 1e6 if mc else None, 'name': p.get('name') or None}
                pcache.put(t, e)
        if e:
            info['market_cap'] = _num(e.get('mcap'))
            if not info['name']:
                info['name'] = e.get('name')
        a = acache.get(t)
        if a is None:
            stats['analyst_calls'] += 1
            rec = fetchers.fetch_recommendation(t)
            if rec is not None:
                a = {'summary': analyst_summary(rec)}
                acache.put(t, a)
        if a:
            info['analyst'] = a.get('summary')
    if info['hi52'] is None or info['lo52'] is None or info['avg_vol_3m'] is None:   # one Finnhub fallback call
        stats['metric_calls'] += 1
        m = fetchers.fetch_basic_financials(t)
        if m:
            info['hi52'] = info['hi52'] if info['hi52'] is not None else _num(m.get('52WeekHigh'))
            info['lo52'] = info['lo52'] if info['lo52'] is not None else _num(m.get('52WeekLow'))
            if info['avg_vol_3m'] is None:                     # Finnhub reports this in MILLIONS of shares (probe: AAPL 45.29)
                av = _num(m.get('3MonthAverageTradingVolume'))
                info['avg_vol_3m'] = round(av * 1e6) if av else None
    return info
