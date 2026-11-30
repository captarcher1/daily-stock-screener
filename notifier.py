#!/usr/bin/env python3
"""
================================================================================
Script Name  : notifier.py
Purpose      : Email notification when the screener finds qualifying candidates.
               Sends a summary of the top N contracts to a configured recipient.
               Uses Python's built-in smtplib — no third-party dependency needed.
Author       : Pranay Srivastava
Created      : 2026-05-28
Version      : 2.0
================================================================================

Setup (Gmail):
    1. Enable 2-Step Verification on your Google account
    2. Generate an App Password: myaccount.google.com/apppasswords
    3. Set in .env:
           NOTIFY_EMAIL_ENABLED=true
           NOTIFY_EMAIL_FROM=you@gmail.com
           NOTIFY_EMAIL_TO=you@gmail.com     (can be same address)
           NOTIFY_EMAIL_PASS=your_app_password_here
           NOTIFY_SMTP_HOST=smtp.gmail.com   (default)
           NOTIFY_SMTP_PORT=587              (default)

Setup (Outlook / Office 365):
    NOTIFY_SMTP_HOST=smtp.office365.com
    NOTIFY_SMTP_PORT=587

Setup (custom SMTP):
    Set host, port, from, to, pass as needed in .env.

Security:
    App passwords are Google-account-specific and can be revoked independently
    of your main password. Never store the plain password in config.py.
================================================================================
"""

import smtplib
import logging
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import datetime
from typing import Optional

import pandas as pd

from config import (
    NOTIFY_EMAIL_ENABLED,
    NOTIFY_SMTP_HOST,
    NOTIFY_SMTP_PORT,
    NOTIFY_EMAIL_FROM,
    NOTIFY_EMAIL_TO,
    NOTIFY_EMAIL_PASS,
    NOTIFY_TOP_N
)

logger = logging.getLogger('csp_screener')


def _build_html_body(df: pd.DataFrame, run_date: str) -> str:
    """
    Build an HTML email body with a summary table of top candidates.

    Args:
        df      : Full results DataFrame, sorted by Premium descending.
        run_date: Run date string for the email subject/header.

    Returns:
        HTML string suitable for the email body.
    """
    # Spread-first email: when spreads exist, list them ranked by return on risk
    spread_mode = 'CS_Return_On_Risk_Pct' in df.columns and df['CS_Return_On_Risk_Pct'].notna().any()
    if spread_mode:
        df = df[df['CS_Return_On_Risk_Pct'].notna()].sort_values(
            ['CS_Return_On_Risk_Pct', 'CS_POP_Pct'], ascending=False)
    top = df.head(NOTIFY_TOP_N)

    # ── Summary stats ─────────────────────────────────────────────────────────
    n_contracts = len(df)
    n_tickers   = df['Ticker'].nunique()
    max_premium = df['Premium'].max()
    avg_iv_rank = df['IV_Rank'].mean()

    # ── HTML table rows ───────────────────────────────────────────────────────
    table_rows = ''
    for _, row in top.iterrows():
        spread_col = (
            f"{row.get('CS_Long_Strike', '')} / ${row.get('CS_Net_Credit', '')}"
            if 'CS_Net_Credit' in row and pd.notna(row.get('CS_Net_Credit'))
            else '—'
        )
        table_rows += f"""
        <tr>
            <td><b>{row['Ticker']}</b></td>
            <td>{row.get('Sector', '—')}</td>
            <td>${row['Price']:.2f}</td>
            <td>${row['Strike']}</td>
            <td>${row['Premium']:.2f}</td>
            <td>{row['IV_Rank']}</td>
            <td>{row['DTE']}d</td>
            <td>{row['Delta']:.2f}</td>
            <td>{row['OI']:,}</td>
            <td>{row.get('CSP_Max_Contracts', '—')}</td>
            <td>{spread_col}</td>
        </tr>"""

    if spread_mode:
        table_rows = ''
        for _, row in top.iterrows():
            table_rows += f"""
        <tr>
            <td><b>{row['Ticker']}</b></td>
            <td>{row['Expiry']} ({row['DTE']}d)</td>
            <td>${row['Strike']} / ${row.get('CS_Long_Strike', '')}</td>
            <td>${row.get('CS_Net_Credit', '')}</td>
            <td>{row.get('CS_Return_On_Risk_Pct', '')}%</td>
            <td>{row.get('CS_POP_Pct', '')}%</td>
            <td>${row.get('CS_Max_Risk_$', '')}</td>
            <td>{row['IV_Rank']}</td>
            <td>{row.get('CS_Max_Contracts', '—')}</td>
        </tr>"""
        title_html  = f"Top {min(NOTIFY_TOP_N, n_contracts)} Bull Put Spreads (by return on risk)"
        header_html = (
            "<tr><th>Ticker</th><th>Expiry</th><th>Short / Long</th><th>Credit (natural)</th>"
            "<th>Return on Risk</th><th>Prob. of Profit</th><th>Max Risk</th>"
            "<th>IV Rank</th><th>Max Contracts</th></tr>"
        )
    else:
        title_html  = f"Top {min(NOTIFY_TOP_N, n_contracts)} Candidates (by premium)"
        header_html = (
            "<tr><th>Ticker</th><th>Sector</th><th>Price</th><th>Strike</th>"
            "<th>Premium</th><th>IV Rank</th><th>DTE</th><th>Delta</th>"
            "<th>OI</th><th>Max Contracts</th><th>Best Spread (long / credit)</th></tr>"
        )

    html = f"""
    <html><body style="font-family: Arial, sans-serif; font-size: 13px;">
    <h2 style="color: #1a5276;">CSP / Credit Spread Screener — {run_date}</h2>

    <table style="border-collapse: collapse; margin-bottom: 16px;">
      <tr>
        <td style="padding: 4px 16px 4px 0;"><b>Qualifying contracts:</b></td>
        <td>{n_contracts}</td>
      </tr>
      <tr>
        <td style="padding: 4px 16px 4px 0;"><b>Unique tickers:</b></td>
        <td>{n_tickers}</td>
      </tr>
      <tr>
        <td style="padding: 4px 16px 4px 0;"><b>Top premium (mid):</b></td>
        <td>${max_premium:.2f}</td>
      </tr>
      <tr>
        <td style="padding: 4px 16px 4px 0;"><b>Avg IV rank:</b></td>
        <td>{avg_iv_rank:.1f}</td>
      </tr>
    </table>

    <h3>{title_html}</h3>
    <table border="1" cellpadding="6" cellspacing="0"
           style="border-collapse: collapse; border-color: #ccc;">
      <thead style="background-color: #1a5276; color: white;">
        {header_html}
      </thead>
      <tbody>{table_rows}</tbody>
    </table>

    <p style="color: #777; font-size: 11px; margin-top: 20px;">
      Generated by CSP Screener v2.0 &mdash; {run_date}<br>
      <i>This is an automated alert. Not financial advice. Verify all data before trading.</i>
    </p>
    </body></html>
    """
    return html


def send_notification(df: pd.DataFrame) -> None:
    """
    Send an email summary when qualifying CSP candidates are found.

    Skips silently if:
        - NOTIFY_EMAIL_ENABLED is False (default)
        - df is empty (nothing to report)
        - Required credentials are missing

    Args:
        df: Results DataFrame from run_screener(). Should be non-empty.
    """
    # ── Guard: skip if notifications not configured ───────────────────────────
    if not NOTIFY_EMAIL_ENABLED:
        logger.debug("Email notifications disabled (NOTIFY_EMAIL_ENABLED=false)")
        return

    if df is None or df.empty:
        logger.debug("No candidates — skipping notification")
        return

    if not all([NOTIFY_EMAIL_FROM, NOTIFY_EMAIL_TO, NOTIFY_EMAIL_PASS]):
        logger.warning(
            "Email notification enabled but credentials incomplete. "
            "Check NOTIFY_EMAIL_FROM / NOTIFY_EMAIL_TO / NOTIFY_EMAIL_PASS in .env"
        )
        return

    run_date = datetime.now().strftime('%Y-%m-%d %H:%M')
    subject  = (
        f"[CSP Screener] {len(df)} candidates found — "
        f"{df['Ticker'].nunique()} tickers — {datetime.now().strftime('%Y-%m-%d')}"
    )

    # ── Build email ───────────────────────────────────────────────────────────
    msg                     = MIMEMultipart('alternative')
    msg['Subject']          = subject
    msg['From']             = NOTIFY_EMAIL_FROM
    msg['To']               = NOTIFY_EMAIL_TO

    html_body = _build_html_body(df, run_date)
    msg.attach(MIMEText(html_body, 'html'))

    # ── Send via SMTP (TLS) ───────────────────────────────────────────────────
    try:
        logger.info(f"Sending notification email to {NOTIFY_EMAIL_TO}...")
        with smtplib.SMTP(NOTIFY_SMTP_HOST, NOTIFY_SMTP_PORT) as server:
            server.ehlo()
            server.starttls()          # Upgrade to TLS (required for Gmail / O365)
            server.ehlo()
            server.login(NOTIFY_EMAIL_FROM, NOTIFY_EMAIL_PASS)
            server.sendmail(NOTIFY_EMAIL_FROM, NOTIFY_EMAIL_TO, msg.as_string())
        logger.info("Notification email sent successfully")

    except smtplib.SMTPAuthenticationError:
        logger.error(
            "SMTP authentication failed. "
            "For Gmail, use an App Password (not your account password): "
            "myaccount.google.com/apppasswords"
        )
    except smtplib.SMTPException as exc:
        logger.error(f"SMTP error sending notification: {exc}")
    except Exception as exc:
        logger.error(f"Unexpected error in send_notification: {exc}")
