#!/usr/bin/env python3
"""
================================================================================
Script Name  : logger_setup.py
Purpose      : Logging factory for the CSP / Credit Spread Screener.
               Provides structured file logging (timestamped daily files) and
               optional console output. Mirrors the logging pattern used in the
               ai_trading project.
Author       : Pranay Srivastava
Created      : 2026-05-28
Version      : 2.0
================================================================================

Log format (file)   : YYYY-MM-DD HH:MM:SS | LEVEL    | module               | funcName                  | message
Log format (console): HH:MM:SS | LEVEL    | message

Design decisions:
    - Single logger name ('csp_screener') shared project-wide to aggregate all
      module output into one log file per run.
    - Guard against duplicate handlers when logger is re-imported within a session.
    - File logs at the configured level (default INFO); console always INFO+.
================================================================================
"""

import logging
import os
from datetime import datetime


def setup_logger(
    name: str = 'csp_screener',
    log_dir: str = '.',
    log_level: str = 'INFO',
    console: bool = True
) -> logging.Logger:
    """
    Build and return a named logger with a file handler and optional console handler.

    Args:
        name      : Logger name — use the same name across all modules for shared output.
        log_dir   : Directory where log files are written. Created if it doesn't exist.
        log_level : Minimum severity for the file handler ('DEBUG', 'INFO', 'WARNING', 'ERROR').
        console   : If True, also stream INFO-level messages to stdout.

    Returns:
        Configured logging.Logger instance.

    Example:
        from logger_setup import setup_logger
        logger = setup_logger('csp_screener', log_dir='.', log_level='DEBUG')
        logger.info("Screener started")
    """
    logger = logging.getLogger(name)

    # Guard: skip reconfiguration if handlers already attached (e.g. re-import)
    if logger.handlers:
        return logger

    # Set the root level to DEBUG so handlers can filter independently
    logger.setLevel(logging.DEBUG)

    # ── Formatters ────────────────────────────────────────────────────────────
    #   File format: full context (module, function) for post-run debugging
    _file_fmt = logging.Formatter(
        fmt='%(asctime)s | %(levelname)-8s | %(module)-20s | %(funcName)-25s | %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    )
    #   Console format: compact (timestamp + level + message only)
    _console_fmt = logging.Formatter(
        fmt='%(asctime)s | %(levelname)-8s | %(message)s',
        datefmt='%H:%M:%S'
    )

    # ── File Handler ──────────────────────────────────────────────────────────
    #   One log file per calendar day. Running the script multiple times on the
    #   same day appends to the existing file (FileHandler default mode='a').
    os.makedirs(log_dir, exist_ok=True)
    log_file = os.path.join(log_dir, f"csp_screener_{datetime.now().strftime('%Y%m%d')}.log")

    file_handler = logging.FileHandler(log_file, mode='a', encoding='utf-8')
    file_handler.setLevel(getattr(logging, log_level.upper(), logging.INFO))
    file_handler.setFormatter(_file_fmt)
    logger.addHandler(file_handler)

    # ── Console Handler ───────────────────────────────────────────────────────
    if console:
        console_handler = logging.StreamHandler()
        console_handler.setLevel(logging.INFO)   # Console always INFO+, regardless of log_level
        console_handler.setFormatter(_console_fmt)
        logger.addHandler(console_handler)

    # First log entry confirms setup with the log file path for traceability
    logger.info(f"Logger '{name}' initialized  |  log: {log_file}  |  level: {log_level}")
    return logger
