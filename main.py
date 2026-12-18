#!/usr/bin/env python3
"""
================================================================================
Script Name  : main.py
Purpose      : Entry point for the CSP / Credit Spread Screener (v2.0).
               Initializes logging, runs the full screening pipeline,
               and saves outputs to dated Excel and CSV files.

Usage:
    python main.py        (no command-line flags; behavior is set in config.py / .env)
    Company-news export always runs inside the pipeline (see screener.run_screener).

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

Data sources: Finnhub (symbols, quote, earnings, profile, news);
              CBOE delayed quotes for option chains (yfinance fallback);
              yfinance (daily candles: volume, SMA, HV for IV-rank proxy).
Safety      : an option-data preflight runs first; the run aborts (exit 1) if no
              option provider works, instead of silently returning zero results.

Output files:
    data/pcs_csp_screener Results_YYYYMMDDHHMMSS.xlsx  -- bull put spreads + CSP candidates (new file every run)
    news/company_news_YYYYMMDD.csv  -- recent news for filtered tickers (pipe-delimited, news/ subfolder)
    data/master_screener_results.csv  -- cumulative historical log (append-mode)
    logs/csp_screener_YYYYMMDD.log  -- full execution log (logs/ subfolder)

Created      : 2026-05-28
Version      : 2.0
Dependencies : See requirements.txt
================================================================================

Upgrade notes vs. v1 (csp_screener_finnhub.py):
    - Modular architecture: config / logger / fetchers / filters / spreads /
      screener / news_fetcher / notifier / historical_logger / main
    - New screening criteria: IV rank (40-60), price $1-$1,200, avg volume >= 1M,
      earnings blackout (30d), options OI >= 1,000
    - Fixed bullish trend logic (v1 had price < sma9 reversed)
    - Fixed volume calculation (v1 used 24-hour snapshot; v2 uses 30-day average)
    - Rate limiter: stays within Finnhub's 60 calls/min limit
    - Retry logic: exponential backoff on transient API failures
    - Sector cap: max 3 tickers per sector per run, applied after ranking
    - Position sizing: Max_Contracts based on ACCOUNT_SIZE x MAX_RISK_PCT (config.py)
    - Bid=0 explicit filter with diagnostic logging
    - Credit spread analysis added (bull put spread for each qualifying short put)
    - NYSE + NASDAQ coverage (v1 was NYSE-only)
    - Email notification on run complete (opt-in via .env)
    - Historical master CSV log for backtesting
    - API key moved to .env (security improvement)
================================================================================
"""

import os
import sys
import time
import json
import logging
import pandas as pd
_ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_ROOT, 'scripts'))   # modules live in scripts/
import run_state
import market_clock
import config
import settings_schema
from datetime import datetime

from config import OUTPUT_DIR, LOG_DIR, LOG_LEVEL, LOG_TO_CONSOLE, ACCOUNT_SIZE, MAX_RISK_PCT, STRATEGY_MODE
from logger_setup import setup_logger
from screener import run_screener
from notifier import send_notification
from historical_logger import append_to_history


# Initialize logger before any other module logs.
# All modules use logging.getLogger('csp_screener') and will attach to this handler.
logger = setup_logger(
    name='csp_screener',
    log_dir=LOG_DIR,
    log_level=LOG_LEVEL,
    console=LOG_TO_CONSOLE
)


# Column order for the "Bull Put Spreads" sheet (short-leg columns renamed for clarity)
_SPREAD_COLS = [
    'Rank', 'Ticker', 'Sector', 'Price', 'IV_Rank', 'Next_Earnings', 'Expiry', 'DTE',
    'Short_Strike', 'CS_Long_Strike', 'CS_Width',
    'CS_Net_Credit', 'CS_Mid_Credit', 'CS_Max_Risk_$',
    'CS_Return_On_Risk_Pct', 'CS_POP_Pct', 'CS_Prob_OTM_Pct',
    'CS_Breakeven', 'CS_Breakeven_Cushion_Pct', 'CS_Credit_Pct',
    'Short_Delta', 'Short_Bid', 'Short_Ask', 'Short_Spread_Pct', 'Short_OI',
    'CS_Long_Bid', 'CS_Long_Ask', 'CS_Long_Spread_Pct', 'CS_Long_OI',
    'IV', 'Theta', 'Gamma', 'CS_Max_Contracts', 'Avg_Vol', 'SMA9',
    'Relaxed_Note',     # pinned symbols only: rules this row misses (blank = meets every rule)
]
_SHORT_RENAMES = {'Strike': 'Short_Strike', 'Delta': 'Short_Delta', 'Bid': 'Short_Bid',
                  'Ask': 'Short_Ask', 'Spread_Pct': 'Short_Spread_Pct', 'OI': 'Short_OI'}


def build_spread_sheet(df: pd.DataFrame) -> pd.DataFrame:
    """Valid bull put spreads, ranked by return on risk (then probability of profit)."""
    if 'CS_Net_Credit' not in df.columns:
        return pd.DataFrame()
    sp = df[df['CS_Net_Credit'].notna()].copy()
    if sp.empty:
        return sp
    sp = sp.sort_values(['CS_Return_On_Risk_Pct', 'CS_POP_Pct'], ascending=False,
                        na_position='last').reset_index(drop=True)
    sp = sp.rename(columns=_SHORT_RENAMES)
    sp.insert(0, 'Rank', range(1, len(sp) + 1))
    return sp[[c for c in _SPREAD_COLS if c in sp.columns]]


def build_csp_sheet(df: pd.DataFrame) -> pd.DataFrame:
    """Short-put (cash-secured put) view: spread columns removed, sorted by premium."""
    csp = df.drop(columns=[c for c in df.columns if c.startswith('CS_')])
    return csp.sort_values('Premium', ascending=False).reset_index(drop=True)


def save_results(df: pd.DataFrame, output_dir: str = OUTPUT_DIR) -> str:
    """
    Save the screener results to a new timestamped Excel file (one per run) with auto-sized columns.

    Args:
        df        : DataFrame of qualifying CSP/spread candidates.
        output_dir: Directory to write the Excel file.

    Returns:
        Absolute path to the saved file.
    """
    os.makedirs(output_dir, exist_ok=True)
    filename = os.path.join(output_dir, f"pcs_csp_screener Results_{datetime.now().strftime('%Y%m%d%H%M%S')}.xlsx")

    mode   = (STRATEGY_MODE or 'both').lower()
    sheets = []
    if mode in ('both', 'spread'):
        sheets.append(('Bull Put Spreads', build_spread_sheet(df)))
    if mode in ('both', 'csp'):
        sheets.append(('CSP Candidates', build_csp_sheet(df)))
    sheets = [(name, sdf) for name, sdf in sheets if not sdf.empty] or [('CSP Candidates', build_csp_sheet(df))]

    with pd.ExcelWriter(filename, engine='openpyxl') as writer:
        for name, sdf in sheets:
            sdf.to_excel(writer, sheet_name=name, index=False)
            ws = writer.sheets[name]
            ws.freeze_panes = 'C2'
            for col in ws.columns:
                max_len = max(
                    (len(str(cell.value)) for cell in col if cell.value is not None),
                    default=10
                )
                ws.column_dimensions[col[0].column_letter].width = min(max_len + 2, 40)

    logger.info(f"Results saved -> {filename}")
    return filename


_ROW_DROP = ('Ticker', 'Sector', 'Price', 'SMA9', 'Avg_Vol')   # carried once in the ticker header


def build_payload(df: pd.DataFrame, news: dict, info: dict = None) -> dict:
    """
    Dashboard data: one entry per ticker with its qualifying rows. Each row is flagged
    _pcs (has a valid bull put spread) and/or _csp (valid cash-secured put). Per ticker,
    only the top MAX_CONTRACTS_PER_TICKER spreads (by return on risk) and top N CSPs
    (by premium) are kept.
    """
    n = max(1, int(config.MAX_CONTRACTS_PER_TICKER))
    tickers, n_spreads, n_csps = [], 0, 0
    has_cs = 'CS_Net_Credit' in df.columns
    for ticker, g in df.groupby('Ticker', sort=False):
        g = g.copy()
        g['_pcs'] = False
        g['_csp'] = False
        if has_cs:
            top_pcs = g[g['CS_Net_Credit'].notna()].sort_values(
                ['CS_Return_On_Risk_Pct', 'CS_POP_Pct'], ascending=False).head(n).index
            g.loc[top_pcs, '_pcs'] = True
        g.loc[g.sort_values('Premium', ascending=False).head(n).index, '_csp'] = True
        g = g[g['_pcs'] | g['_csp']]
        n_spreads += int(g['_pcs'].sum())
        n_csps += int(g['_csp'].sum())
        first = g.iloc[0]
        rows = json.loads(g.drop(columns=[c for c in _ROW_DROP if c in g.columns]).to_json(orient='records'))
        tickers.append({
            'ticker': ticker, 'sector': first.get('Sector'), 'price': float(first.get('Price')),
            'sma': None if pd.isna(first.get('SMA9')) else float(first.get('SMA9')),
            'avg_vol': None if pd.isna(first.get('Avg_Vol')) else float(first.get('Avg_Vol')),
            'rows': rows,
        })
    snap = run_state.snapshot()
    metrics = dict(snap.get('metrics', {}))
    metrics.update(final_tickers=len(tickers), final_spreads=n_spreads, final_csps=n_csps,
                   final_pcs_tickers=sum(1 for t in tickers if any(r.get('_pcs') for r in t['rows'])),
                   final_csp_tickers=sum(1 for t in tickers if any(r.get('_csp') for r in t['rows'])))
    info = info or {}
    return {'tickers': tickers, 'news': {t['ticker']: news.get(t['ticker'], []) for t in tickers},
            'info': {t['ticker']: info[t['ticker']] for t in tickers if t['ticker'] in info},
            'metrics': metrics}


def _settings_snapshot() -> dict:
    """Effective values of every editable setting (plus mode/providers) for display."""
    snap = {s['key']: getattr(config, s['key']) for s in settings_schema.SCHEMA}
    snap.update(STRATEGY_MODE=config.STRATEGY_MODE, OPTION_DATA_PROVIDER=config.OPTION_DATA_PROVIDER,
                OPTION_FALLBACK_PROVIDER=config.OPTION_FALLBACK_PROVIDER,
                overridden=sorted(config.ACTIVE_OVERRIDES))
    return snap


def _write_dashboard_results(df: pd.DataFrame, news: dict, info: dict = None) -> None:
    """Write latest.json for the dashboard (never allowed to break the run)."""
    try:
        payload = build_payload(df, news, info) if not df.empty else {'tickers': [], 'news': {}, 'info': {},
                                                                 'metrics': dict(run_state.snapshot().get('metrics', {}))}
        if df.empty:
            payload['metrics'].update(final_tickers=0, final_spreads=0, final_csps=0,
                                      final_pcs_tickers=0, final_csp_tickers=0)
        snap = run_state.snapshot()
        payload.update(started=snap.get('started'), finished=datetime.now().isoformat(timespec='seconds'),
                       timings=dict(snap.get('timings', {}), total_s=round(snap.get('elapsed_s', 0), 1)),
                       providers=snap.get('providers', {}), settings=_settings_snapshot())
        run_state.write_results(payload)
    except Exception as exc:                       # noqa: BLE001
        logger.warning(f"Dashboard results not written: {exc}")


def _print_summary(df: pd.DataFrame) -> None:
    """Print a concise run summary to console and log."""
    sep = "-" * 55
    logger.info(sep)
    logger.info(f"  Qualifying contracts    : {len(df)}")
    logger.info(f"  Unique tickers          : {df['Ticker'].nunique()}")
    logger.info(f"  Avg premium (mid)       : ${df['Premium'].mean():.2f}")
    logger.info(f"  Top premium             : ${df['Premium'].max():.2f}")
    logger.info(f"  Avg IV rank             : {df['IV_Rank'].mean():.1f}")
    logger.info(f"  Avg DTE                 : {df['DTE'].mean():.0f} days")

    if 'CS_Return_On_Risk_Pct' in df.columns and df['CS_Return_On_Risk_Pct'].notna().any():
        logger.info(f"  Avg return on risk      : {df['CS_Return_On_Risk_Pct'].mean():.1f}%")
        logger.info(f"  Avg prob. of profit     : {df['CS_POP_Pct'].mean():.1f}%")

    if 'CSP_Max_Contracts' in df.columns:
        logger.info(f"  Avg CSP max contracts   : {df['CSP_Max_Contracts'].mean():.1f}")

    if 'CS_Net_Credit' in df.columns:
        spread_count = df['CS_Net_Credit'].notna().sum()
        logger.info(f"  Credit spreads found    : {spread_count}")
        if 'CS_Max_Contracts' in df.columns:
            avg_spread_qty = df['CS_Max_Contracts'].dropna().mean()
            logger.info(f"  Avg spread max contracts: {avg_spread_qty:.1f}")

    if 'Sector' in df.columns:
        top_sectors = df.groupby('Sector')['Ticker'].nunique().sort_values(ascending=False)
        logger.info(f"  Sectors represented     : {dict(top_sectors)}")

    logger.info(sep)


def main() -> None:
    """
    Main execution flow:
        1. Log run header
        2. Run full screening pipeline
        3. Save daily Excel results
        4. Append to historical master CSV
        5. Send email notification (if configured)
        6. Print summary + log runtime
    """
    start_time = time.time()

    logger.info("=" * 60)
    logger.info("  CSP / Credit Spread Screener  |  v2.0")
    logger.info(f"  Run date      : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    logger.info(f"  Account size  : ${ACCOUNT_SIZE:,.0f}  |  Max risk/trade: {MAX_RISK_PCT:.0%}")
    logger.info("=" * 60)

    if not run_state.acquire_lock():
        logger.error("Another screener run is already active (results/run.lock) -- exiting.")
        sys.exit(2)
    run_state.begin_run(_settings_snapshot())
    final_state, final_msg = 'failed', ''

    try:
        df = run_screener()
        run_state.tick(0, label='saving results')   # same 'output' phase; do not restart its timer

        if df.empty:
            logger.info("No qualifying CSP candidates found today.")
            logger.info("Suggestions: loosen IV rank range, expand DTE window, or check API quota.")
            final_state = 'no_results'
            run_state.pause_phase_timer('output')
            _write_dashboard_results(df, {})
        else:
            # Save daily Excel output
            output_path = save_results(df, output_dir=OUTPUT_DIR)
            _print_summary(df)

            # Append to master historical log
            append_to_history(df)

            # Send email notification (no-op if not configured)
            send_notification(df)
            final_state = 'done'
            run_state.pause_phase_timer('output')
            _write_dashboard_results(df, run_state.get_extra('news', {}) or {}, run_state.get_extra('info', {}) or {})

            print(f"\n  Output file    : {output_path}")
            print(f"  Historical log : data/master_screener_results.csv")
            print(f"  Log file       : logs/csp_screener_{datetime.now().strftime('%Y%m%d')}.log\n")

    except market_clock.MarketClosed as exc:
        # Not a failure and not a result: keep the previous latest.json untouched
        logger.warning(str(exc))
        final_state, final_msg = 'no_results', str(exc)[:300]
        run_state.pause_phase_timer('output')

    except KeyboardInterrupt:
        logger.warning("Run interrupted by user (KeyboardInterrupt).")
        final_state = 'stopped'
        sys.exit(0)

    except Exception as exc:
        logger.exception(f"Unhandled error: {exc}")
        final_msg = str(exc)[:300]
        sys.exit(1)

    finally:
        run_state.end_run(final_state, final_msg)
        run_state.release_lock()
        elapsed = round(time.time() - start_time, 1)
        logger.info(f"Total runtime: {elapsed}s")
        logger.info("=" * 60)


if __name__ == "__main__":
    main()
