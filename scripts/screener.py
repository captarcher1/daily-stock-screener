#!/usr/bin/env python3
"""
================================================================================
Script Name  : screener.py
Purpose      : Core orchestration -- pulls together fetchers, filters, spread
               analysis, and news export into a single screening pipeline.
               Called by main.py; not intended to be run directly.
Created      : 2026-05-28
Version      : 2.0
================================================================================

Pipeline stages:
    Stage 1 -- Stock-level filtering (per ticker):
        Price -> Volume -> Earnings -> Trend (SMA); sector cap applied after ranking

    Stage 2 -- IV Rank filtering (per ticker):
        Fetch ATM IV from option chain -> Compute IV rank -> Apply 40-60 filter

    Stage 3 -- Option-level filtering (per contract):
        DTE -> Bid=0 -> Delta -> Theta -> Gamma -> OI -> Bid-ask spread -> Premium > 0

    Stage 4 -- Credit spread analysis (per qualifying contract):
        Find best long put leg -> Compute net credit, max risk, breakeven

    Stage 5 -- Position sizing (per qualifying contract):
        CSP collateral = strike x 100
        Spread collateral = (width - net_credit) x 100
        Max contracts = floor(ACCOUNT_SIZE x MAX_RISK_PCT / collateral)

    Stage 6 -- Output:
        run_screener() returns the DataFrame; main.py writes the Excel file,
        appends the history CSV and sends the email.
        Company news CSV is exported inside run_screener() for every ticker that
        passed Stage 1 (even if none of its contracts qualify). No flag controls it.

Data sources: Finnhub (symbols, quote, earnings, profile, news);
              CBOE delayed quotes for option chains (yfinance fallback);
              yfinance (candles for volume, SMA, HV).

Run safeguards (2026-11-27):
    - Preflight: an option chain is fetched for PREFLIGHT_TICKER before the stock filter.
    - Circuit breaker: after MAX_CONSECUTIVE_CHAIN_FAILURES empty chains in a row the
      provider is re-probed; the option scan aborts if the probe fails.
    - Per-exchange summaries are logged at INFO: stock-filter outcomes and option-scan
      outcomes (incl. reject reasons).
    - The sector cap (3 tickers per sector) is applied AFTER ranking across both
      exchanges, so the best-ranked tickers win each sector slot. To bound runtime, only
      the top SECTOR_PRESCAN_TOP_N stocks per sector by avg volume are option-scanned.

CURRENT EFFECTIVE VALUES (synced to config.py on 2026-11-26)
    Price range          : $1.00 - $1,200   (MAX_STOCK_PRICE = 1200)
    Avg volume (30d)     : >= 1,000,000 shares
    Earnings blackout    : 30 days
    Trend                : price >= SMA(9) x 0.97
    IV rank              : 40 - 60  (HV-based proxy)
    DTE window           : 14 - 45 days
    Delta / Theta / Gamma: 0.15-0.30 / >= 0.05 / <= 0.05
    Open interest        : >= 1,000    Bid-ask spread: <= 20% of mid
    Spread width         : $5 - $25    Min credit: 10% of max risk (natural fill: short bid - long ask)
    Long-leg liquidity   : OI >= 1,000, bid > 0, bid-ask <= 20%
    Strategy mode        : both (Bull Put Spreads sheet first, CSP sheet second)
    Option chains        : yfinance primary, CBOE fallback (CBOE returned 403 on 2026-11-27)
    Earnings             : none within 30 days AND none before the contract expires
    Sector cap           : 3 tickers per sector per run
    Account / risk       : $250,000 x 20% = $50,000 max risk per trade
================================================================================
"""

import logging
import os
import pandas as pd
import config
import market_clock
import fetchers
import run_state
import stage1
import yahoo_fetch
from collections import Counter
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from config import (
    EXCHANGES,
    MIN_DTE, MAX_DTE,
    DELTA_MIN, DELTA_MAX,
    NEWS_DIR,
    MAX_SECTOR_CONCENTRATION, SECTOR_PRESCAN_TOP_N, MAX_FINAL_TICKERS,
    ACCOUNT_SIZE, MAX_RISK_PCT,
    IV_RANK_MIN, IV_RANK_MAX,
    MAX_CONSECUTIVE_CHAIN_FAILURES,
    STRATEGY_MODE,
    STAGE1_BACKEND, PINNED_SYMBOLS
)
from fetchers import (
    fetch_symbols,
    fetch_current_price,
    fetch_option_chain,
    fetch_company_profile,
    preflight_option_provider,
    OptionDataUnavailable,
    chain_provider_stats,
    get_disabled_providers
)
from filters import (
    passes_price_filter,
    passes_volume_filter,
    passes_earnings_filter,
    earnings_status,
    compute_iv_rank,
    passes_iv_rank_filter,
    compute_sma,
    is_bullish_trend,
    passes_option_filters,
    rules_missed,
    compute_max_contracts
)
from spreads import find_best_spread, probability_of_profit
from news_fetcher import export_news
import enrich

logger = logging.getLogger('csp_screener')


# ==============================================================================
# STAGE 1: STOCK-LEVEL FILTERING
# ==============================================================================

def _filter_stocks(symbols: List[Dict], sector_counts: Dict[str, int],
                   stats: Optional[Counter] = None, progress_offset: int = 0) -> List[Dict]:
    """
    LEGACY stage 1 (STAGE1_BACKEND = 'legacy'); the default path is stage1.py.
    Apply stock-level filters to a list of exchange symbols.

    Filters run cheapest-first to minimize API calls on failing tickers:
        1. Price              -- one /quote call; fast rejection
        2. Volume             -- 30-day candle fetch
        3. Earnings           -- earnings calendar call
        4. SMA / Trend        -- additional candle fetch
        5. Sector Concentration -- company profile fetch (applied last)

    Tickers with '.' in the symbol (e.g., BRK.A) are skipped -- complex
    instruments have non-standard option chains.

    Args:
        symbols      : List of symbol dicts from Finnhub stock_symbols().
        sector_counts: Unused (sector cap moved to _apply_sector_cap, after ranking).

    Returns:
        List of dicts for tickers that passed all filters.
        Each dict contains: symbol, price, avg_vol, sma, sector
    """
    qualified = []
    total = len(symbols)
    stats = stats if stats is not None else Counter()   # per-filter outcome counts

    for idx, stock in enumerate(symbols, start=1):
        ticker = stock.get('symbol', '').strip()
        run_state.tick(progress_offset + idx, label=ticker)      # dashboard progress (no-op if inactive)

        if not ticker or '.' in ticker:
            stats['skipped_non_standard_symbol'] += 1
            continue

        try:
            # Filter 1: Price
            price = fetch_current_price(ticker)
            if price is None:
                stats['price_no_data'] += 1          # quote failed (e.g. 403 on mutual funds)
                continue
            if not passes_price_filter(price):
                stats['price_out_of_range'] += 1
                continue

            # Filter 2: Volume
            vol_passes, avg_vol = passes_volume_filter(ticker)
            if not vol_passes:
                stats['volume_no_data' if avg_vol == 0 else 'volume_low'] += 1
                continue

            # Filter 3: Earnings
            earn_ok, earnings = earnings_status(ticker)
            if not earn_ok:
                stats['earnings_blackout_or_unknown'] += 1
                continue

            # Filter 4: SMA / Trend
            sma = compute_sma(ticker)
            if not is_bullish_trend(price, sma):
                logger.debug(f"{ticker}: not in bullish trend (price={price}, sma={sma})")
                stats['trend_no_sma_data' if sma is None else 'trend_below_sma'] += 1
                continue

            # Filter 5: Sector Concentration
            # Applied last to avoid profile API calls on tickers that fail cheaper filters.
            profile = fetch_company_profile(ticker)
            sector  = (profile or {}).get('finnhubIndustry') or 'Unknown'
            # The sector cap is applied AFTER ranking (see _apply_sector_cap), not here.

            logger.info(
                f"[{idx}/{total}] PASS {ticker:<8} "
                f"price=${price:.2f}  vol={avg_vol:>12,.0f}  "
                f"sma={sma}  sector='{sector}'"
            )
            qualified.append({
                'symbol':  ticker,
                'price':   price,
                'avg_vol': avg_vol,
                'sma':     sma,
                'sector':  sector,
                'earnings': earnings,      # upcoming dates (none within the 30-day blackout)
            })
            stats['passed'] += 1

        except Exception as exc:
            stats['error'] += 1
            logger.warning(f"{ticker}: stock filter error -- {exc}")

    logger.info(
        f"Stock filter complete: {len(qualified)}/{total} passed "
        f"(price, volume, earnings, trend, sector)"
    )
    return qualified


# ==============================================================================
# ATM IV EXTRACTION (helper for IV rank)
# ==============================================================================

def _get_atm_iv(price: float, chain: List[Dict]) -> Optional[float]:
    """
    Extract the implied volatility of the at-the-money (ATM) put from the chain.

    Selects the put with the strike closest to the current stock price, preferring
    an expiry bucket near 30 DTE. This ATM IV is the input to compute_iv_rank().
    Using ATM IV is standard practice -- it reflects the market's current volatility
    expectation without strike-skew distortion.

    Returns:
        ATM put implied volatility as a decimal, or None if not found.
    """
    if not chain or not price:
        return None

    now = datetime.now()
    sorted_buckets = sorted(
        chain,
        key=lambda b: abs(
            (datetime.strptime(b['expirationDate'], '%Y-%m-%d') - now).days - 30
        )
    )

    for bucket in sorted_buckets:
        puts = [
            opt for opt in bucket.get('options', [])
            if (
                opt.get('type') == 'PUT'
                and opt.get('strikePrice')
                and opt.get('impliedVolatility')
            )
        ]
        if not puts:
            continue

        atm_put = min(puts, key=lambda o: abs(float(o['strikePrice']) - price))
        iv = atm_put.get('impliedVolatility')
        if iv:
            return float(iv)

    return None


# ==============================================================================
# STAGES 2-5: IV RANK + OPTION FILTERING + POSITION SIZING
# ==============================================================================

def _screen_options(stock: Dict, stats: Optional[Counter] = None) -> Tuple[List[Dict], bool]:
    """
    For a single stock that passed all stock-level filters, scan its option chain
    for qualifying PUT contracts (CSP candidates) and credit spread opportunities.

    Flow:
        1. Fetch full option chain
        2. Extract ATM IV -> compute IV rank -> reject if outside 40-60
        3. For each expiry bucket in the DTE window (21-45 days):
           a. Apply option-level filters (bid=0, delta, theta, gamma, OI, spread)
           b. Compute CSP position sizing
           c. Run credit spread analysis + compute spread position sizing
           d. Build result row

    Args:
        stock: Dict with keys: symbol, price, avg_vol, sma, sector

    Returns:
        List of result row dicts -- one per qualifying option contract.
    """
    stats   = stats if stats is not None else Counter()
    ticker  = stock['symbol']
    price   = stock['price']
    sma     = stock['sma']
    avg_vol = stock['avg_vol']
    sector  = stock.get('sector', 'Unknown')
    earnings = stock.get('earnings', [])
    data_sym = stock.get('data_symbol', ticker)      # Yahoo name (^SPX for SPX/SPXW); ticker is the display name
    results = []

    # Fetch option chain
    # Returns (rows, chain_ok). chain_ok=False means no provider had usable data
    # (provider outage OR the ticker has no listed options).
    chain = fetch_option_chain(data_sym, spot=price)
    if not chain:
        stats['chain_unavailable'] += 1
        logger.info(f"{ticker}: no usable option chain from any provider")
        return [], False
    stats['chain_ok'] += 1

    # Stage 2: IV Rank filter
    atm_iv  = _get_atm_iv(price, chain)
    if atm_iv:
        # stage 1 already computed the HV range from its history download (no third download)
        iv_rank = (compute_iv_rank(data_sym, atm_iv, hv_range=stock['hv_range'])
                   if 'hv_range' in stock else compute_iv_rank(data_sym, atm_iv))
    else:
        iv_rank = None

    # Pinned symbols (SPX/SPY...) always show strikes: they ignore the IV-rank gate
    always_show = bool(stock.get('pinned')) and getattr(config, 'PINNED_ALWAYS_SHOW', True)
    iv_ok = passes_iv_rank_filter(iv_rank)
    if not iv_ok and not always_show:
        stats['iv_rank_unavailable' if iv_rank is None else 'iv_rank_out_of_range'] += 1
        logger.info(
            f"{ticker}: IV rank {iv_rank} outside [{IV_RANK_MIN}, {IV_RANK_MAX}] -- skipping"
        )
        return [], True
    if iv_ok:
        stats['iv_rank_pass'] += 1
        logger.info(f"{ticker}: IV rank={iv_rank}  ATM IV={atm_iv:.1%}")
    else:
        stats['iv_rank_waived_pinned'] += 1
        logger.info(f"{ticker}: IV rank {iv_rank} outside [{IV_RANK_MIN}, {IV_RANK_MAX}] -- "
                    f"pinned symbol, scanning anyway (rows flagged Relaxed)")

    # Expiries inside the DTE window (this window is never relaxed)
    window = []                                   # (expiry bucket, 'YYYY-MM-DD', days out)
    for expiry_bucket in chain:
        expiry_str = expiry_bucket.get('expirationDate', '')
        if not expiry_str:
            continue

        try:
            expiry   = datetime.strptime(expiry_str, '%Y-%m-%d')
            days_out = (expiry - datetime.now()).days
        except ValueError:
            logger.warning(f"{ticker}: could not parse expiry date '{expiry_str}'")
            continue

        if not (MIN_DTE <= days_out <= MAX_DTE):
            continue

        # Earnings must not fall on or before this expiry (holding through the event)
        if any(d <= expiry_str for d in earnings):
            stats['expiry_spans_earnings'] += 1
            continue
        window.append((expiry_bucket, expiry_str, days_out))

    # Stage 3: Option-level scanning (strict rules)
    for expiry_bucket, expiry_str, days_out in window:
        for option in expiry_bucket.get('options', []):
            opt_passes, metrics = passes_option_filters(option, iv_rank, check_iv_rank=not always_show)
            if not opt_passes:
                reason = metrics.get('reject_reason')
                if reason and reason != 'not_put':
                    stats[f'opt_reject_{reason}'] += 1
                continue
            stats['contracts_qualified'] += 1

            row = _make_row(stock, iv_rank, expiry_str, days_out, metrics)
            # Stage 4: Credit spread analysis
            spread = find_best_spread(
                short_put={'strike': metrics['strike'], 'premium': metrics['premium'],
                           'bid': metrics['bid']},
                option_chain_entry=expiry_bucket,
                stats=stats
            )
            if spread:
                stats['spreads_found'] += 1
                _attach_spread(row, spread, price, days_out, metrics)
            results.append(row)

    if always_show:
        results = _pinned_fallback(stock, iv_rank, window, results, stats)
        if not iv_ok:                              # every pinned row ignored the IV-rank gate
            rule = f"IV rank {iv_rank if iv_rank is not None else 'n/a'} (rule {IV_RANK_MIN}-{IV_RANK_MAX})"
            for row in results:
                _note(row, [rule], first=True)

    return results, True


def _make_row(stock: Dict, iv_rank, expiry_str: str, days_out: int, metrics: Dict) -> Dict:
    """One result row for a short put (CSP view). Spread columns are added by _attach_spread."""
    earnings = stock.get('earnings', [])
    # Stage 5: CSP position sizing
    # Cash secured put collateral = strike price x 100 per contract
    csp_collateral = (metrics['strike'] or 0) * 100
    return {
        'Ticker':            stock['symbol'],
        'Sector':            stock.get('sector', 'Unknown'),
        'Relaxed_Note':      '',        # filled only for pinned rows that bend a rule
        'Next_Earnings':     earnings[0] if earnings else '',
        'Price':             round(stock['price'], 2),
        'SMA9':              stock['sma'],
        'Avg_Vol':           int(stock['avg_vol']),
        'IV_Rank':           iv_rank,
        'Expiry':            expiry_str,
        'DTE':               days_out,
        'Strike':            metrics['strike'],
        'Delta':             metrics['delta'],
        'Theta':             metrics['theta'],
        'Gamma':             metrics['gamma'],
        'IV':                metrics['iv'],
        'OI':                metrics['oi'],
        'Bid':               metrics['bid'],
        'Ask':               metrics['ask'],
        'Premium':           metrics['premium'],
        'Spread_Pct':        metrics['spread_pct'],
        'CSP_Collateral':    csp_collateral,
        'CSP_Max_Contracts': compute_max_contracts(csp_collateral),
    }


def _attach_spread(row: Dict, spread: Dict, price: float, days_out: int, metrics: Dict) -> None:
    """Add the bull put spread columns (and spread position sizing) to a row."""
    row['CS_Long_Strike']   = spread['long_strike']
    row['CS_Width']         = spread['width']
    row['CS_Net_Credit']    = spread['net_credit']
    row['CS_Max_Risk_$']    = spread['max_risk']
    row['CS_Breakeven']     = spread['breakeven']
    row['CS_Credit_Pct']    = spread['credit_pct']
    row['CS_Reward_Risk']   = spread['reward_risk']
    row['CS_Long_OI']       = spread['long_oi']
    row['CS_Max_Contracts'] = compute_max_contracts(spread['max_risk'])

    # Return on risk, probability of profit and cushion (see spreads.py)
    pop = probability_of_profit(price, spread['breakeven'], days_out, metrics['iv'])
    row['CS_Mid_Credit']             = spread['mid_credit']
    row['CS_Return_On_Risk_Pct']     = spread['return_on_risk_pct']
    row['CS_POP_Pct']                = round(pop * 100, 1) if pop is not None else None
    row['CS_Prob_OTM_Pct']           = round((1 - metrics['delta']) * 100, 1)
    row['CS_Breakeven_Cushion_Pct']  = round((price - spread['breakeven']) / price * 100, 1)
    row['CS_Long_Bid']               = spread['long_bid']
    row['CS_Long_Ask']               = spread['long_ask']
    row['CS_Long_Spread_Pct']        = spread['long_spread_pct']


def _note(row: Dict, notes: List[str], first: bool = False) -> None:
    """Add rule-miss notes to a row's Relaxed_Note ('; '-separated)."""
    if not notes:
        return
    old = [n for n in (row.get('Relaxed_Note') or '').split('; ') if n]
    row['Relaxed_Note'] = '; '.join(notes + old if first else old + notes)


def _delta_gap(delta: float) -> float:
    """How far a delta is outside DELTA_MIN-DELTA_MAX (0 when inside)."""
    return max(DELTA_MIN - delta, delta - DELTA_MAX, 0.0)


def _pinned_fallback(stock: Dict, iv_rank, window: List, rows: List[Dict], stats: Counter) -> List[Dict]:
    """
    Pinned symbols always show a put and a spread. Called after the strict scan:
      - no strict put   -> the closest puts (one per expiry, delta nearest the range, fewest
                           rules missed, tightest bid-ask), up to PINNED_RELAXED_MAX_ROWS,
                           each with the best relaxed spread;
      - puts but no spread -> a relaxed spread is attached to the best strict puts (up to the
                           same count).
    Relaxed rows say in Relaxed_Note which rules they miss.
    """
    n_max   = max(1, int(getattr(config, 'PINNED_RELAXED_MAX_ROWS', 3)))
    ticker  = stock['symbol']
    price   = stock['price']
    buckets = {exp: (bucket, dte) for bucket, exp, dte in window}

    def relaxed_spread(row, metrics):
        bucket, dte = buckets[row['Expiry']]
        spread = find_best_spread(
            short_put={'strike': metrics['strike'], 'premium': metrics['premium'], 'bid': metrics['bid']},
            option_chain_entry=bucket, stats=Counter(), relaxed=True)
        if spread:
            _attach_spread(row, spread, price, dte, metrics)
            _note(row, spread['rules_missed'])
        return spread

    if not rows:
        # Closest put per expiry: delta nearest the range, then fewest misses, then tightest bid-ask
        best = {}
        for bucket, exp, dte in window:
            for option in bucket.get('options', []):
                _, m = passes_option_filters(option, iv_rank, check_iv_rank=False)
                if option.get('type') != 'PUT' or not m.get('bid_valid') or m['premium'] <= 0 or m['delta'] <= 0:
                    continue
                key = (_delta_gap(m['delta']), len(rules_missed(m)), m['spread_pct'])
                if exp not in best or key < best[exp][0]:
                    best[exp] = (key, dte, m)
        picks = sorted(best.items(), key=lambda kv: kv[1][0])[:n_max]
        for exp, (_, dte, m) in picks:
            row = _make_row(stock, iv_rank, exp, dte, m)
            _note(row, rules_missed(m))
            relaxed_spread(row, m)
            rows.append(row)
        stats['pinned_relaxed_puts'] += len(picks)
        logger.info(f"{ticker}: no put met every rule -- showing {len(picks)} closest contract(s), "
                    f"flagged Relaxed")
        if not picks:
            logger.warning(f"{ticker}: no quoted put inside the {MIN_DTE}-{MAX_DTE} DTE window")
        return rows

    if any(r.get('CS_Net_Credit') is not None for r in rows):
        return rows                                       # strict spreads exist: nothing to do

    # Strict puts but no strict spread: try relaxed spreads on the best puts (delta-centered)
    added = 0
    mid_delta = (DELTA_MIN + DELTA_MAX) / 2
    for row in sorted(rows, key=lambda r: abs(r['Delta'] - mid_delta)):
        metrics = {'strike': row['Strike'], 'premium': row['Premium'], 'bid': row['Bid'],
                   'iv': row['IV'], 'delta': row['Delta']}
        if relaxed_spread(row, metrics):
            added += 1
            if added >= n_max:
                break
    stats['pinned_relaxed_spreads'] += added
    logger.info(f"{ticker}: no spread met every rule -- added {added} relaxed spread(s)")
    return rows


# ==============================================================================
# MAIN SCREENER ENTRY POINT
# ==============================================================================

def _apply_ticker_cap(df: pd.DataFrame) -> pd.DataFrame:
    """Keep only the first MAX_FINAL_TICKERS tickers (df is sorted best-first). 0 = no cap."""
    if df.empty or not MAX_FINAL_TICKERS or MAX_FINAL_TICKERS <= 0:
        return df
    pinned = set(PINNED_SYMBOLS)
    keep = [t for t in dict.fromkeys(df['Ticker']) if t not in pinned][:MAX_FINAL_TICKERS]
    out = df[df['Ticker'].isin(keep) | df['Ticker'].isin(pinned)].reset_index(drop=True)
    logger.info(f"Final-ticker cap ({MAX_FINAL_TICKERS}) kept {len(keep)} of {df['Ticker'].nunique()} tickers")
    return out


def _prescan_cap(stocks: List[Dict]) -> List[Dict]:
    """
    Keep the SECTOR_PRESCAN_TOP_N highest-volume stocks per sector before the (slow)
    option-chain scan. Volume is used because IV rank needs the option chain itself.
    SECTOR_PRESCAN_TOP_N = 0 disables the pre-cap.
    """
    if not SECTOR_PRESCAN_TOP_N or SECTOR_PRESCAN_TOP_N <= 0:
        return stocks
    by_sector: Dict[str, List[Dict]] = {}
    for st in stocks:
        by_sector.setdefault(st.get('sector') or 'Unknown', []).append(st)
    kept: List[Dict] = []
    for sector, lst in by_sector.items():
        lst.sort(key=lambda s: s.get('avg_vol') or 0, reverse=True)
        kept.extend(lst[:SECTOR_PRESCAN_TOP_N])
    logger.info(f"Sector pre-cap (top {SECTOR_PRESCAN_TOP_N}/sector by avg volume): "
                f"scanning {len(kept)} of {len(stocks)} qualified stocks")
    return kept


def _news_tickers(tickers) -> List[str]:
    """Company news only for real tickers (index symbols such as SPX/XSP/SPXW have none)."""
    idx = {n for n in config.PINNED_SYMBOLS if config.PINNED_DATA_SYMBOLS.get(n, n).startswith('^')}
    return [t for t in tickers if t not in idx]


def _log_stock_stats(exchange: str, total: int, stats: Counter) -> None:
    """Log how many symbols each stock-level filter removed (answers 'why so few passed?')."""
    logger.info(f"[{exchange}] stock filter outcomes ({total} symbols): {dict(sorted(stats.items()))}")


def _apply_sector_cap(df: pd.DataFrame) -> pd.DataFrame:
    """
    Keep at most MAX_SECTOR_CONCENTRATION distinct tickers per sector, choosing by rank:
    df must already be sorted best-first, so a ticker's best row decides its place.
    All rows of an admitted ticker are kept.
    """
    if df.empty or 'Sector' not in df.columns:
        return df
    admitted: Dict[str, List[str]] = {}
    keep = []
    pinned = set(PINNED_SYMBOLS)
    for sector, ticker in zip(df['Sector'], df['Ticker']):
        if ticker in pinned:              # pinned symbols never use up a sector slot
            keep.append(True)
            continue
        tickers = admitted.setdefault(sector, [])
        if ticker in tickers:
            keep.append(True)
        elif len(tickers) < MAX_SECTOR_CONCENTRATION:
            tickers.append(ticker)
            keep.append(True)
        else:
            keep.append(False)
    out = df[keep].reset_index(drop=True)
    dropped = df['Ticker'].nunique() - out['Ticker'].nunique()
    if dropped:
        logger.info(f"Sector cap ({MAX_SECTOR_CONCENTRATION}/sector, applied after ranking) "
                    f"removed {dropped} lower-ranked ticker(s)")
    return out


def _hold_option_phase(now_fn=None, sleep=None) -> None:
    """Hold the option phase until config.OPTION_PHASE_NOT_BEFORE (ET) so chains and live prices
    are post-open. No wait when disabled, when the time has passed, or when it is further away than
    OPTION_WAIT_MAX_HOURS (warned, so a wrong setting can never hang a run)."""
    plan = market_clock.plan_wait(now_fn)
    if plan['action'] == 'none':
        return
    label = plan['label']
    if plan['action'] == 'skip_too_long':
        msg = (f"Option phase not held: {label} is {plan['remaining_s']/3600:.1f} h away "
               f"(OPTION_WAIT_MAX_HOURS={config.OPTION_WAIT_MAX_HOURS}); scanning now.")
        logger.warning(msg)
        run_state.message(msg)
        return
    logger.info(f"Stage 1 finished. Holding the option phase until {label} "
                f"({plan['remaining_s']/60:.0f} min from now).")
    run_state.set_wait(plan['target'], label)
    kw = {}
    if now_fn:
        kw['now_fn'] = now_fn
    if sleep:
        kw['sleep'] = sleep
    waited = market_clock.wait_for_target(plan['target'],
                                          tick=lambda el, tot: run_state.tick(int(el), int(tot)), **kw)
    run_state.end_wait()
    logger.info(f"Waited {waited/60:.1f} min; starting the option phase ({label} reached).")


def run_screener() -> pd.DataFrame:
    """
    Execute the full screening pipeline and return results as a DataFrame.

    Stages:
        1. Fetch symbols from all configured exchanges (NYSE + NASDAQ)
        2. Apply stock-level filters (price, volume, earnings, trend, sector)
        3. Apply IV rank filter (40-60)
        4. Apply option-level filters (bid=0, delta, theta, gamma, OI, spread)
        5. Run credit spread analysis on each qualifying contract
        6. Compute position sizing for CSP and credit spread legs

    Side effects:
        - Exports company news CSV for all qualified tickers

    Returns:
        DataFrame of qualifying CSP/spread candidates sorted by Premium (desc).
        Empty DataFrame if no candidates found.
    """
    all_results       = []
    qualified_tickers = []
    # sector_counts is unused now (sector cap is applied after ranking); kept for the signature
    sector_counts: Dict[str, int] = {}
    provider_down = False

    # Fresh Yahoo throttle gate for this run, and a probe: a throttled PC would otherwise fail
    # every symbol, so wait (up to YAHOO_PROBE_WAIT_MIN) for Yahoo to answer before starting.
    # NYSE calendar: a closed day has no live quotes, so (by default) end before any Yahoo call.
    warm_only = False
    open_today, closed_msg = market_clock.check_today()
    if not open_today:
        behavior = str(config.MARKET_CLOSED_BEHAVIOR).lower()
        if behavior == 'run':
            logger.warning(f"{closed_msg} MARKET_CLOSED_BEHAVIOR='run': scanning anyway (quotes will be stale).")
        elif behavior == 'warm_cache' and STAGE1_BACKEND != 'legacy':
            warm_only = True
            logger.warning(f"{closed_msg} MARKET_CLOSED_BEHAVIOR='warm_cache': stage 1 runs to fill the caches, "
                           f"the option phase is skipped.")
        else:
            raise market_clock.MarketClosed(closed_msg)

    yahoo_fetch.reset_gate()
    if not yahoo_fetch.probe_wait():
        raise yahoo_fetch.YahooThrottled(
            f"Yahoo Finance is still refusing requests from this PC after {config.YAHOO_PROBE_WAIT_MIN} min. "
            f"Wait 15-30 minutes without retrying in a loop, then start again."
        )

    # Preflight: confirm option data works BEFORE the long stock filter, so an
    # outage fails in seconds instead of after hours of work.
    if not preflight_option_provider():
        raise OptionDataUnavailable(
            "No option-chain provider returned usable data for the preflight ticker. "
            "Check OPTION_DATA_PROVIDER / OPTION_FALLBACK_PROVIDER in config.py and network access."
        )

    # Stage 1 for every exchange first, so the sector pre-cap can compare across exchanges
    run_state.set_phase('universe', label='fetching symbol lists')
    raw_lists = {ex: (fetch_symbols(ex) or []) for ex in EXCHANGES}
    symbol_lists = {ex: stage1.filter_by_type(v, ex) for ex, v in raw_lists.items()}
    universe_total = sum(len(v) for v in symbol_lists.values())
    run_state.set_phase('universe', total=universe_total, label='stock filters')
    run_state.add_metrics(symbols_total=sum(len(v) for v in raw_lists.values()),
                          symbols_after_type_filter=universe_total,
                          symbols_by_exchange={ex: len(v) for ex, v in raw_lists.items()})
    all_stock_stats = Counter()

    if STAGE1_BACKEND == 'legacy':
        # Original path: Finnhub /quote + separate candle fetches, symbol by symbol
        all_qualified: List[Dict] = []
        done_so_far = 0
        for exchange in EXCHANGES:
            symbols = symbol_lists[exchange]
            logger.info(f"Exchange: {exchange}  |  {len(symbols)} symbols after the type filter")
            stock_stats = Counter()
            all_qualified.extend(_filter_stocks(symbols, sector_counts, stock_stats, progress_offset=done_so_far))
            done_so_far += len(symbols)
            all_stock_stats.update(stock_stats)
            _log_stock_stats(exchange, len(symbols), stock_stats)
        scan_list = _prescan_cap(all_qualified)
        scan_list.extend(stage1.pinned_stocks())
    else:
        try:
            all_qualified, stage_stats, s1info = stage1.run_stage1_all(symbol_lists, tick=run_state.tick)
        finally:
            run_state.add_metrics(**yahoo_fetch.get_gate().stats())
        all_stock_stats.update(stage_stats)
        run_state.sub_phase(len(all_qualified), 'sectors (cached after the first run)')
        all_stock_stats.update(stage1.assign_sectors(all_qualified, tick=run_state.tick))
        run_state.sub_phase(len(all_qualified), 'sector cap + earnings check')
        scan_list, cap_stats = stage1.cap_with_earnings(all_qualified, tick=run_state.tick)
        all_stock_stats.update(cap_stats)
        scan_list.extend(stage1.pinned_stocks())          # always scanned, outside every cap
        run_state.add_metrics(stage1_cache=dict(s1info))

    qualified_tickers.extend([s['symbol'] for s in scan_list])
    run_state.add_metrics(passed_stock_filters=len(all_qualified), prescan_scanned=len(scan_list),
                          stock_filter_outcomes=dict(sorted(all_stock_stats.items())))

    if warm_only:
        raise market_clock.MarketClosed(f"{closed_msg} Stage 1 finished and its caches are warm; "
                                        f"the option phase was skipped.")
    _hold_option_phase()

    if STAGE1_BACKEND != 'legacy':
        # Stage 1 priced everything from the last close; refresh it now for the capped list only,
        # then re-check price range and trend with the live price (also fixes the Greeks' spot).
        run_state.set_phase('options', total=len(scan_list), label='refreshing live prices')
        scan_list, spot_stats = stage1.refresh_spots(scan_list, tick=run_state.tick)
        all_stock_stats.update(spot_stats)
        logger.info(f"Live price refresh: {dict(sorted(spot_stats.items()))}")
        run_state.add_metrics(stock_filter_outcomes=dict(sorted(all_stock_stats.items())),
                              prescan_scanned=len(scan_list))
        run_state.sub_phase(len(scan_list), 'option chains')
    else:
        run_state.set_phase('options', total=len(scan_list), label='option chains')
    chains_ok_total = 0

    for exchange in ['ALL']:
        # Stages 2-5: Option scanning per qualified stock
        opt_stats   = Counter()
        consec_fail = 0
        for n, stock in enumerate(scan_list, start=1):
            run_state.tick(n - 1, label=stock['symbol'])
            try:
                rows, chain_ok = _screen_options(stock, opt_stats)
                chains_ok_total += 1 if chain_ok else 0
                if rows:
                    logger.info(f"{stock['symbol']}: {len(rows)} qualifying contract(s) found")
                all_results.extend(rows)
            except yahoo_fetch.YahooThrottled as exc:
                # Yahoo keeps refusing after the allowed pauses: stop cleanly, keep what was found
                logger.error(f"Yahoo throttling stopped the option scan at {n}/{len(scan_list)} "
                             f"({stock['symbol']}): {exc}")
                run_state.message(f"Yahoo throttled the option scan at {n}/{len(scan_list)}; "
                                  f"results cover the tickers scanned so far. Run again later.")
                provider_down = True
                break
            except Exception as exc:
                logger.error(f"{stock['symbol']}: option screening error -- {exc}")
                continue

            # Circuit breaker: many chain failures in a row = outage OR a run of
            # tickers without listed options. Re-probe a known optionable ticker.
            # A chain skipped because of a Yahoo 429 is a throttle, not a provider failure.
            consec_fail = 0 if (chain_ok or fetchers.last_chain_throttled) else consec_fail + 1
            if consec_fail >= MAX_CONSECUTIVE_CHAIN_FAILURES:
                if preflight_option_provider():
                    consec_fail = 0
                else:
                    logger.error(
                        f"{consec_fail} consecutive chain failures and the probe failed -- "
                        f"option data provider is down; aborting option scan."
                    )
                    provider_down = True
                    break

        logger.info(f"[{exchange}] option scan outcomes: {dict(sorted(opt_stats.items()))}")
        if provider_down:
            break

    run_state.set_phase('output', label='ranking, news and files')
    run_state.add_metrics(chains_ok=chains_ok_total, chains_failed=len(scan_list) - chains_ok_total,
                          chains_throttled=fetchers.chain_throttled_count, **yahoo_fetch.get_gate().stats())
    run_state.set_providers(served=dict(chain_provider_stats), disabled=get_disabled_providers())
    logger.info(f"Option chains served by provider: {dict(chain_provider_stats)}"
                f"  |  providers disabled during run: {get_disabled_providers() or 'none'}")
    if provider_down and not all_results:
        raise OptionDataUnavailable(
            "Option data provider failed during the run; no contracts could be evaluated."
        )

    if not all_results:
        logger.info("Screener returned no qualifying CSP candidates today.")
        if qualified_tickers:
            export_news(_news_tickers(qualified_tickers), output_dir=NEWS_DIR)
        return pd.DataFrame()

    df = pd.DataFrame(all_results)

    if STRATEGY_MODE == 'spread':
        # Spread-only mode: keep short puts that have a valid, liquid spread
        df = df[df['CS_Net_Credit'].notna()] if 'CS_Net_Credit' in df.columns else df.iloc[0:0]
        if df.empty:
            logger.info("Screener returned no qualifying bull put spreads today.")
            if qualified_tickers:
                export_news(_news_tickers(qualified_tickers), output_dir=NEWS_DIR)
            return pd.DataFrame()

    if STRATEGY_MODE != 'csp' and 'CS_Return_On_Risk_Pct' in df.columns:
        # Rank by return on risk, then probability of profit (spreads first, then the rest)
        df.sort_values(['CS_Return_On_Risk_Pct', 'CS_POP_Pct', 'Premium'],
                       ascending=False, inplace=True, na_position='last')
    else:
        df.sort_values('Premium', ascending=False, inplace=True)
    df.reset_index(drop=True, inplace=True)

    # Sector concentration cap, applied after ranking so the best tickers win a sector slot
    df = _apply_sector_cap(df)
    df = _apply_ticker_cap(df)
    if getattr(config, 'TICKER_INFO_ENABLED', True) and STAGE1_BACKEND != 'legacy':
        try:
            run_state.set_extra('info', enrich.build_info(list(df['Ticker'].unique()), scan_list))
        except Exception as exc:                                   # noqa: BLE001
            logger.warning(f"Ticker info table skipped: {type(exc).__name__}: {exc}")
    run_state.set_extra('news', export_news(_news_tickers(df['Ticker'].unique()), output_dir=NEWS_DIR) or {})

    # Log sector distribution
    if 'Sector' in df.columns:
        sector_summary = df.groupby('Sector')['Ticker'].nunique().to_dict()
        logger.info(f"Sector distribution: {sector_summary}")

    logger.info(
        f"Screener complete: {len(df)} qualifying contracts | "
        f"{df['Ticker'].nunique()} unique tickers"
    )
    return df
