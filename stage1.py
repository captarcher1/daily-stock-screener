#!/usr/bin/env python3
"""
================================================================================
Script Name  : stage1.py
Purpose      : Faster stock-level filtering (STAGE1_BACKEND = 'yahoo_history').
               Order of work:
                 1. Type filter on the Finnhub symbol list (Common Stock, ADR, REIT, MLP, ETF, ...)
                 2. ONE Yahoo history call per symbol -> price (last close), 30-day avg volume,
                    9-day SMA, HV range. Results are cached per exchange per day, so a settings
                    change re-runs only the cheap evaluation (and the option phase).
                 3. Price / volume / trend rules evaluated on the cached metrics
                 4. Sector (Finnhub profile, persistent cache; ETFs get their own bucket)
                 5. Sector pre-cap (top N by volume) WITH the earnings check applied lazily in
                    volume order until N pass -- earnings are fetched only for symbols that could
                    actually make the cap (ETFs and pinned symbols are exempt from earnings)
                 6. Live-price refresh for the capped list only, then price + trend re-check
               Throttle safety lives in yahoo_fetch.py (shared gate, 429 pauses, clean abort).
Author       : Pranay Srivastava
Version      : 1.0 (2026-11-27)
================================================================================
"""

import logging
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from typing import Callable, Dict, List, Optional, Tuple

import cache as cache_mod
import config
import yahoo_fetch as yfm
from fetchers import fetch_company_profile, fetch_upcoming_earnings
from filters import earnings_verdict, is_bullish_trend, passes_price_filter
from yahoo_fetch import YahooThrottled

logger = logging.getLogger('csp_screener')

PRICE_MIN = 1.0     # lower price bound (same as filters.passes_price_filter)


# ==============================================================================
# 1. TYPE FILTER
# ==============================================================================

def filter_by_type(symbols: List[Dict], exchange: str) -> List[Dict]:
    """Keep only Finnhub types in ALLOWED_SYMBOL_TYPES (empty list = keep everything). Logs counts."""
    allowed = config.ALLOWED_SYMBOL_TYPES
    if not allowed:
        return symbols
    allowed_set = set(allowed)
    kept, dropped, kept_t = [], Counter(), Counter()
    for s in symbols:
        t = (s.get('type') or '').strip()
        if t in allowed_set:
            kept.append(s)
            kept_t[t or '(empty)'] += 1
        else:
            dropped[t or '(empty)'] += 1
    logger.info(f"[{exchange}] type filter: kept {len(kept)} of {len(symbols)} "
                f"| kept {dict(kept_t.most_common())} | dropped {dict(dropped.most_common())}")
    return kept


# ==============================================================================
# 2-3. METRICS + RULES
# ==============================================================================

def evaluate_metrics(m: Optional[Dict]) -> Optional[str]:
    """Stage-1 rules on cached metrics. Returns the reject reason, or None when the symbol passes."""
    if not m or m.get('nd'):
        return 'price_no_data'
    if not passes_price_filter(m.get('price')):
        return 'price_out_of_range'
    avg_vol = m.get('avg_vol') or 0.0
    if avg_vol < config.MIN_AVG_DAILY_VOLUME:
        return 'volume_no_data' if avg_vol == 0 else 'volume_low'
    if m.get('sma') is None:
        return 'trend_no_sma_data'
    if not is_bullish_trend(m['price'], m['sma']):
        return 'trend_below_sma'
    return None


_CACHEABLE_REJECTS = ('price_no_data', 'volume_no_data', 'price_out_of_range', 'volume_low')


def reject_still_valid(rej: Dict) -> bool:
    """
    Conservative reuse of a known reject: structural 'no data' always; price/volume rejects only
    while the stored value is still beyond the CURRENT limit by KNOWN_REJECT_MARGIN. Trend is never reused.
    """
    reason, val = rej.get('reason'), rej.get('value')
    m = float(config.KNOWN_REJECT_MARGIN)
    if reason in ('price_no_data', 'volume_no_data'):
        return True
    if not isinstance(val, (int, float)):
        return False
    if reason == 'price_out_of_range':
        return val > config.MAX_STOCK_PRICE * (1 + m) or val < PRICE_MIN * (1 - m)
    if reason == 'volume_low':
        return val < config.MIN_AVG_DAILY_VOLUME * m
    return False


def _canary(chunk: List[str], res: Dict) -> Dict:
    """If most of a batch came back 'no data' AND a known-good symbol also fails, Yahoo is silently refusing."""
    nd = [t for t, (st, _) in res.items() if st == 'no_data']
    if len(chunk) >= 20 and len(nd) > 0.5 * len(chunk) and not yfm.probe_once():
        logger.warning(f"{len(nd)}/{len(chunk)} symbols returned no data and the AAPL probe failed -- "
                       f"treating them as throttled, not as rejects")
        try:
            yfm.get_gate().report_rate_limited()
        except YahooThrottled:
            pass
        for t in nd:
            res[t] = ('rate_limited', None)
    return res


def run_exchange(exchange: str, symbols: List[Dict],
                 tick: Optional[Callable[[int], None]] = None) -> Tuple[List[Dict], Counter, Counter]:
    """
    Stage 1 for one exchange. Returns (survivors, outcome stats, info counters).
    Raises YahooThrottled AFTER saving all progress, so a later run resumes where this one stopped.
    """
    stats, info = Counter(), Counter()
    store = cache_mod.Stage1Cache(exchange)
    metrics = store.load()
    rej = cache_mod.rejects()
    gate = yfm.get_gate()

    cands: List[Tuple[str, Dict]] = []
    for s in symbols:
        t = (s.get('symbol') or '').strip()
        if not t or '.' in t:
            stats['skipped_non_standard_symbol'] += 1
            continue
        cands.append((t, s))

    pre_rejected: Dict[str, str] = {}
    todo: List[str] = []
    for t, _ in cands:
        if t in metrics:
            info['cache_hits'] += 1
            continue
        r = rej.get(t)
        if r and reject_still_valid(r):
            pre_rejected[t] = r['reason']
            info['known_reject_hits'] += 1
            continue
        todo.append(t)

    resolved = len(symbols) - len(todo)
    if tick:
        tick(resolved)
    logger.info(f"[{exchange}] stage 1: {len(cands)} symbols | cache {info['cache_hits']} | "
                f"known rejects {info['known_reject_hits']} | to download {len(todo)}")

    fetched_now: Dict[str, Optional[Dict]] = {}
    pending = list(todo)
    batch = max(1, int(config.YAHOO_BATCH_SIZE))
    try:
        for rnd in range(3):                       # pass 0 = everything; passes 1-2 retry throttled/transient
            if not pending:
                break
            if rnd:
                logger.info(f"[{exchange}] retrying {len(pending)} throttled/transient symbols (pass {rnd + 1}/3)")
            retry: List[str] = []
            for i in range(0, len(pending), batch):
                chunk = pending[i:i + batch]
                base = resolved
                res = yfm.fetch_many(chunk, config.YAHOO_WORKERS,
                                     progress=(lambda n, b=base: tick(b + n)) if tick else None)
                res = _canary(chunk, res)
                for t, (status, m) in res.items():
                    if status == 'ok' and m:
                        metrics[t] = m
                        fetched_now[t] = m
                    elif status == 'no_data':
                        metrics[t] = {'nd': 1}
                        fetched_now[t] = None
                    else:
                        retry.append(t)
                resolved += len(chunk) - sum(1 for t in chunk if t in retry)
                store.save(metrics)                # checkpoint after every batch
                info['batches'] += 1
                if gate.aborted:
                    raise YahooThrottled(
                        f"Yahoo throttled this PC; progress for {exchange} is saved "
                        f"({len(metrics)} symbols cached). Run again later to resume.")
            pending = retry
        info['fetched'] = len(fetched_now)
        stats['fetch_failed_transient'] += len(pending)
    finally:
        store.save(metrics)
        rej.flush()

    survivors: List[Dict] = []
    for t, s in cands:
        if t in pre_rejected:
            stats[pre_rejected[t]] += 1
            continue
        if t not in metrics:
            continue                               # transient failure: counted above, retried next run
        m = metrics[t]
        reason = evaluate_metrics(m)
        if reason:
            stats[reason] += 1
            if t in fetched_now and reason in _CACHEABLE_REJECTS:
                val = m.get('price') if reason.startswith('price') else m.get('avg_vol')
                rej.put(t, {'reason': reason, 'value': val})
            continue
        hv = (m['hv_min'], m['hv_max']) if m.get('hv_min') is not None and m.get('hv_max') is not None else None
        survivors.append({'symbol': t, 'price': m['price'], 'avg_vol': m['avg_vol'], 'sma': m['sma'],
                          'hv_range': hv, 'type': (s.get('type') or '').strip(), 'exchange': exchange,
                          'asof': m.get('asof', ''), 'name': (s.get('description') or '').strip()})
        stats['passed'] += 1
    rej.flush()
    return survivors, stats, info


def pinned_stocks() -> List[Dict]:
    """Always-scanned symbols (SPY, ^SPX, ^XSP): metrics fetched directly; they skip stock-level rules."""
    out, seen = [], set()
    for name in config.PINNED_SYMBOLS:
        ysym = config.PINNED_DATA_SYMBOLS.get(name, name)
        if ysym in seen:
            logger.info(f"Pinned {name}: shares the {ysym} option chain with an earlier pinned symbol "
                        f"-- scanned once")
            continue
        seen.add(ysym)
        m = None
        for _ in range(3):
            status, m = yfm.fetch_stage1_metrics(ysym)
            if status == 'ok' and m:
                break
            m = None
            if status in ('no_data',):
                break
        if not m:
            logger.warning(f"Pinned {name} ({ysym}): no Yahoo price history -- skipped this run")
            continue
        hv = (m['hv_min'], m['hv_max']) if m.get('hv_min') is not None and m.get('hv_max') is not None else None
        out.append({'symbol': name, 'data_symbol': ysym, 'price': m['price'], 'avg_vol': m['avg_vol'] or 0.0,
                    'sma': m['sma'], 'hv_range': hv, 'type': 'ETP', 'exchange': 'PINNED',
                    'sector': config.ETF_SECTOR_LABEL, 'earnings': [], 'pinned': True,
                    'asof': m.get('asof', '')})
    return out


# ==============================================================================
# 4. SECTORS
# ==============================================================================

def assign_sectors(stocks: List[Dict], tick: Optional[Callable[[int], None]] = None) -> Counter:
    """Sector from the persistent cache or Finnhub profile2. ETFs/pinned get ETF_SECTOR_LABEL (no call)."""
    stats = Counter()
    cache = cache_mod.sectors()
    etf_types = set(config.ETF_TYPES)
    try:
        for n, st in enumerate(stocks, start=1):
            if tick and n % 10 == 0:
                tick(n)
            if st.get('pinned') or st.get('type') in etf_types:
                st['sector'] = config.ETF_SECTOR_LABEL
                stats['sector_etf'] += 1
                continue
            sym = st['symbol']
            e = cache.get(sym)
            if e and e.get('sector') == 'Unknown' and \
                    time.time() - float(e.get('t', 0)) > config.SECTOR_UNKNOWN_TTL_DAYS * 86400:
                e = None
            if e:
                st['sector'] = e.get('sector') or 'Unknown'
                stats['sector_cache_hit'] += 1
                continue
            profile = fetch_company_profile(sym)
            if profile is None:                      # failed lookup: do not cache, retry next run
                st['sector'] = 'Unknown'
                stats['sector_lookup_failed'] += 1
                continue
            st['sector'] = profile.get('finnhubIndustry') or 'Unknown'
            cache.put(sym, {'sector': st['sector']})
            stats['sector_fetched'] += 1
    finally:
        cache.flush()
    return stats


# ==============================================================================
# 5. SECTOR PRE-CAP WITH LAZY EARNINGS CHECK
# ==============================================================================

def _earnings_for(sym: str, ecache, need: int, today: str) -> Tuple[bool, List[str]]:
    horizon = (datetime.now() + timedelta(days=need)).strftime('%Y-%m-%d')
    e = ecache.get(sym)
    if e and int(e.get('look', 0)) >= need:
        dates = [d for d in e.get('dates', []) if today <= d <= horizon]
        return earnings_verdict(sym, dates)
    dates = fetch_upcoming_earnings(sym, days_ahead=need)
    if dates is None:                                # lookup failed: blocked this run, never cached
        return False, []
    ecache.put(sym, {'dates': sorted(dates), 'look': need})
    return earnings_verdict(sym, dates)


def cap_with_earnings(stocks: List[Dict], tick: Optional[Callable[[int], None]] = None) -> Tuple[List[Dict], Counter]:
    """
    Top SECTOR_PRESCAN_TOP_N per sector by average volume, taking the next symbol in line whenever one
    is blocked by earnings, so each sector still ends with N (or fewer if it runs out). 0 = no cap.
    ETFs and pinned symbols skip the earnings check.
    """
    stats = Counter()
    n_cap = int(config.SECTOR_PRESCAN_TOP_N or 0)
    need = max(config.EARNINGS_BLACKOUT_DAYS, config.MAX_DTE)
    today = datetime.now().strftime('%Y-%m-%d')
    ecache = cache_mod.earnings()
    by_sector: Dict[str, List[Dict]] = {}
    for st in stocks:
        by_sector.setdefault(st.get('sector') or 'Unknown', []).append(st)
    kept: List[Dict] = []
    done = 0
    try:
        for sector, lst in by_sector.items():
            lst.sort(key=lambda s: s.get('avg_vol') or 0, reverse=True)
            got = 0
            for st in lst:
                if n_cap > 0 and got >= n_cap:
                    break
                done += 1
                if tick and done % 10 == 0:
                    tick(done)
                if sector == config.ETF_SECTOR_LABEL or st.get('pinned'):
                    st['earnings'] = []
                    kept.append(st)
                    got += 1
                    stats['earnings_skipped_etf'] += 1
                    continue
                ok, dates = _earnings_for(st['symbol'], ecache, need, today)
                stats['earnings_checked'] += 1
                if ok:
                    st['earnings'] = dates
                    kept.append(st)
                    got += 1
                else:
                    stats['earnings_blackout_or_unknown'] += 1
    finally:
        ecache.flush()
    logger.info(f"Sector pre-cap (top {n_cap or 'all'}/sector by avg volume, earnings checked lazily): "
                f"{len(kept)} of {len(stocks)} stage-1 survivors will be option-scanned "
                f"| earnings calls/cache lookups: {stats['earnings_checked']}")
    return kept, stats


# ==============================================================================
# 6. LIVE PRICE REFRESH (capped list only)
# ==============================================================================

def refresh_spots(stocks: List[Dict], tick: Optional[Callable[[int], None]] = None) -> Tuple[List[Dict], Counter]:
    """
    Replace the last close with Yahoo's latest price, then re-check price range and trend.
    A failed refresh keeps the last close (flagged price_stale). Pinned symbols skip the re-check.
    """
    stats = Counter()
    res: Dict[int, Tuple[str, Optional[float]]] = {}
    with ThreadPoolExecutor(max_workers=max(1, int(config.YAHOO_WORKERS))) as pool:
        futs = {pool.submit(yfm.fetch_spot, st.get('data_symbol', st['symbol'])): st for st in stocks}
        for n, fut in enumerate(as_completed(futs), start=1):
            st = futs[fut]
            try:
                res[id(st)] = fut.result()
            except Exception:                        # noqa: BLE001
                res[id(st)] = ('transient', None)
            if tick:
                tick(n)
    kept: List[Dict] = []
    for st in stocks:
        status, p = res.get(id(st), ('transient', None))
        if status == 'ok' and p:
            st['price_close'], st['price'] = st['price'], p
            st['quote'] = dict(yfm.QUOTE_EXTRAS.get(st.get('data_symbol', st['symbol'])) or {})
            stats['spot_refreshed'] += 1
            if not st.get('pinned'):
                if not passes_price_filter(p):
                    stats['spot_price_out_of_range'] += 1
                    continue
                if st.get('sma') is not None and not is_bullish_trend(p, st['sma']):
                    stats['spot_trend_fail'] += 1
                    continue
        else:
            st['price_stale'] = True
            stats['spot_refresh_failed'] += 1
        kept.append(st)
    return kept, stats


# ==============================================================================
# ORCHESTRATION (all exchanges)
# ==============================================================================

def run_stage1_all(symbol_lists: Dict[str, List[Dict]],
                   tick: Optional[Callable[..., None]] = None) -> Tuple[List[Dict], Counter, Counter]:
    """
    Stage 1 for every exchange (type-filtered lists in). Pinned symbols and symbols already seen on an
    earlier exchange are skipped. Returns (survivors, outcome stats, info counters).
    """
    cache_mod.Stage1Cache.prune()
    pinned = set(config.PINNED_SYMBOLS)
    seen: set = set()
    survivors: List[Dict] = []
    all_stats, info = Counter(), Counter()
    offset = 0
    for exchange, symbols in symbol_lists.items():
        uniq = []
        for s in symbols:
            sym = (s.get('symbol') or '').strip()
            if sym in seen or sym in pinned:
                continue
            seen.add(sym)
            uniq.append(s)
        logger.info(f"Exchange: {exchange}  |  {len(symbols)} symbols after the type filter")
        surv, stats, inf = run_exchange(
            exchange, uniq, tick=(lambda n, o=offset: tick(o + n)) if tick else None)
        offset += len(symbols)
        if tick:
            tick(offset)
        survivors.extend(surv)
        all_stats.update(stats)
        info.update(inf)
        logger.info(f"[{exchange}] stock filter outcomes ({len(symbols)} symbols): {dict(sorted(stats.items()))}")
    return survivors, all_stats, info
