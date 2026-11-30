#!/usr/bin/env python3
"""
================================================================================
Script Name  : historical_logger.py
Purpose      : Append each day's qualifying CSP/spread candidates to a master CSV
               for long-term tracking, backtesting, and pattern analysis.
               The master file grows by appending — it is never overwritten.
Author       : Pranay Srivastava
Created      : 2026-05-28
Version      : 2.0
================================================================================

Master CSV schema:
    Run_Date        : Date the screener produced this row (YYYY-MM-DD)
    Run_Timestamp   : Full datetime of the run
    [+ all columns from the daily results DataFrame]

Use cases for the master file:
    1. Backtesting
       Filter rows where Expiry < today, simulate P&L based on stock price
       at expiry vs. strike price, track strategy win rate over time.

    2. IV rank drift analysis
       Plot IV_Rank over time per ticker to understand how IV evolves before
       and after earnings events (even when the stock was screened out).

    3. Sector concentration trends
       Identify which sectors consistently appear in your screener output
       and compare to sector returns.

    4. Parameter tuning
       Vary one filter at a time (e.g., delta range) and compare historical
       counts and premium levels to find your own edge parameters.

    5. Trade journal integration
       After taking a position, append your entry/exit prices manually to the
       master CSV for a unified trade log.
================================================================================
"""

import os
import logging
import pandas as pd
from datetime import datetime

from config import HISTORY_FILE

logger = logging.getLogger('csp_screener')


def append_to_history(df: pd.DataFrame, history_file: str = HISTORY_FILE) -> None:
    """
    Append today's qualifying contracts to the master historical results CSV.

    Behavior:
        - If the master file does not exist, it is created with a full header.
        - If it already exists, rows are appended without re-writing the header.
        - A 'Run_Date' and 'Run_Timestamp' column are prepended to every row
          for temporal context when querying the master file.
        - The master file is plain CSV (no Excel formatting) for maximum
          portability across tools (Excel, pandas, SQL import, etc.).

    Args:
        df          : Today's results DataFrame from run_screener().
        history_file: Path to the master CSV file (default from config).

    Notes:
        - Skips silently if df is empty (no candidates today).
        - Creates parent directories if they don't exist.
        - Does not de-duplicate. If the screener runs twice in one day,
          both result sets are appended. Filter by Run_Date when analyzing.
    """
    if df is None or df.empty:
        logger.info("No results to append to historical log.")
        return

    # ── Stamp rows with run metadata ──────────────────────────────────────────
    df_copy = df.copy()
    now     = datetime.now()
    df_copy.insert(0, 'Run_Timestamp', now.strftime('%Y-%m-%d %H:%M:%S'))
    df_copy.insert(0, 'Run_Date',      now.strftime('%Y-%m-%d'))

    # ── Determine whether to write header ────────────────────────────────────
    # Write header only on first write (file doesn't exist yet).
    # On subsequent runs, append without header to avoid duplicate header rows.
    write_header = not os.path.exists(history_file)

    # Schema guard: if columns were added since the file was created, merge instead of
    # appending so values never land under the wrong header.
    if not write_header:
        with open(history_file, encoding='utf-8') as fh:
            existing_cols = fh.readline().strip().split(',')
        if existing_cols != list(df_copy.columns):
            old    = pd.read_csv(history_file, encoding='utf-8', low_memory=False)
            merged = pd.concat([old, df_copy], ignore_index=True, sort=False)
            merged.to_csv(history_file, index=False, encoding='utf-8')
            logger.info(
                f"Historical log schema changed -- merged {len(df_copy)} new rows with "
                f"{len(old)} existing rows -> {history_file}"
            )
            return

    # ── Append to master file ─────────────────────────────────────────────────
    os.makedirs(os.path.dirname(os.path.abspath(history_file)), exist_ok=True)
    df_copy.to_csv(
        history_file,
        mode='a',               # Append mode — never overwrites existing data
        header=write_header,    # Write header only on first write
        index=False,
        encoding='utf-8'
    )

    logger.info(
        f"Historical log updated: {len(df_copy)} rows appended → {history_file}"
    )
    if write_header:
        logger.info("(New master file created with header)")


def load_history(history_file: str = HISTORY_FILE) -> pd.DataFrame:
    """
    Load the full historical results CSV into a DataFrame for analysis.

    Convenience function for interactive use (e.g., in Jupyter notebooks).
    Parses Run_Date as a date column and Expiry as a date column.

    Args:
        history_file: Path to the master CSV file.

    Returns:
        DataFrame with all historical results, or empty DataFrame if file missing.
    """
    if not os.path.exists(history_file):
        logger.warning(f"Historical file not found: {history_file}")
        return pd.DataFrame()

    df = pd.read_csv(history_file, encoding='utf-8', low_memory=False)

    # Parse date columns if present
    for col in ['Run_Date', 'Expiry']:
        if col in df.columns:
            df[col] = pd.to_datetime(df[col], errors='coerce')

    logger.info(
        f"Loaded {len(df)} rows from {history_file} "
        f"({df['Run_Date'].nunique()} unique run dates)"
    )
    return df
