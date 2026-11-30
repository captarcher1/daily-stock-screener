#!/usr/bin/env python3
"""
================================================================================
Script Name  : news_fetcher.py
Purpose      : Fetch and export recent company news for all tickers that passed
               stock-level screening filters.
               Output: pipe-delimited CSV for easy import into Excel or pandas.
Invoked by   : screener.run_screener() automatically on every run (no flag or
               CLI option). Covers tickers that passed stock-level filters, not
               only those with qualifying option contracts.
Lookback     : NEWS_LOOKBACK_DAYS = 7 (config.py); summary capped at 500 chars.
Author       : Pranay Srivastava
Created      : 2026-05-28
Version      : 2.0
================================================================================
"""

import os
import logging
import pandas as pd
from datetime import datetime
from typing import Dict, List

from config import NEWS_LOOKBACK_DAYS, NEWS_DIR
from fetchers import fetch_company_news

logger = logging.getLogger('csp_screener')


def export_news(tickers: List[str], output_dir: str = NEWS_DIR) -> Dict[str, List[Dict]]:
    """
    Fetch recent news articles for each ticker and export to a dated CSV file.

    The news output supplements the options screener by providing qualitative
    context for each candidate — useful for spotting unreported events that
    might explain elevated IV or unusual option activity.

    Output format: pipe-delimited CSV (avoids comma conflicts in headlines/summaries)
        Columns: Ticker | DateTime | Headline | Summary | URL

    Args:
        tickers   : List of stock symbols that passed stock-level screening.
        output_dir: Directory to write the news CSV file.
    """
    if not tickers:
        logger.info("No tickers provided for news fetch — skipping")
        return {}

    logger.info(f"Fetching last {NEWS_LOOKBACK_DAYS} days of news for {len(tickers)} tickers...")
    news_rows = []
    news_by_ticker: Dict[str, List[Dict]] = {}   # structured copy for the dashboard

    for symbol in tickers:
        articles = fetch_company_news(symbol, days_back=NEWS_LOOKBACK_DAYS)

        if not articles:
            logger.debug(f"{symbol}: no news articles found")
            continue

        for article in articles:
            ts = article.get('datetime')
            news_by_ticker.setdefault(symbol, []).append({
                'time':     datetime.fromtimestamp(ts).isoformat(timespec='minutes') if ts else '',
                'headline': article.get('headline', '') or '',
                'summary':  (article.get('summary', '') or '')[:500],
                'url':      article.get('url', '') or '',
                'source':   article.get('source', '') or '',
            })
            news_rows.append({
                'Ticker':   symbol,
                'DateTime': datetime.fromtimestamp(ts).strftime('%Y-%m-%d %H:%M') if ts else '',
                'Headline': article.get('headline', ''),
                'Summary':  (article.get('summary', '') or '')[:500],  # Cap at 500 chars
                'URL':      article.get('url', ''),
            })

    if not news_rows:
        logger.info("No news articles found across all filtered tickers.")
        return {}

    news_df  = pd.DataFrame(news_rows)
    filename = os.path.join(output_dir, f"company_news_{datetime.now().strftime('%Y%m%d')}.csv")

    os.makedirs(output_dir, exist_ok=True)
    news_df.to_csv(filename, sep='|', index=False, encoding='utf-8')

    logger.info(
        f"News export complete: {len(news_df)} articles for "
        f"{news_df['Ticker'].nunique()} tickers → {filename}"
    )
    for items in news_by_ticker.values():
        items.sort(key=lambda a: a['time'], reverse=True)   # newest first
    return news_by_ticker
