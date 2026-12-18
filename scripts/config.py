#!/usr/bin/env python3
"""
================================================================================
Script Name  : config.py
Purpose      : Central configuration for the CSP / Credit Spread Screener.
               All tunable parameters live here — modify values without touching
               core logic files.
Data sources : Finnhub (symbols, quote, earnings, profile, news)
               + CBOE delayed quotes (option chains; yfinance fallback)
               + yfinance (daily candles for volume, SMA, HV / IV-rank proxy).
Created      : 2026-05-28
Version      : 2.0
================================================================================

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

USAGE NOTE — API Key Security
    Store your Finnhub key in a .env file (see .env.example).
    The fallback hardcoded value is kept only for local dev convenience.
    Never commit a real API key to version control.
================================================================================
"""

import os
from dotenv import load_dotenv

# Project root = parent of this scripts/ folder. Load FINNHUB_API_KEY etc. from <root>/.env (if present)
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(BASE_DIR, '.env'))


# ─── Finnhub API ──────────────────────────────────────────────────────────────
FINNHUB_API_KEY  = os.getenv('FINNHUB_API_KEY', '')
FINNHUB_BASE_URL = 'https://finnhub.io/api/v1'

# Finnhub free tier allows 60 calls/min; stay 5 below to avoid throttling
API_RATE_LIMIT  = 55    # Max API calls per rate window
API_RATE_PERIOD = 60    # Rate window in seconds


# ─── Exchange Coverage ────────────────────────────────────────────────────────
# MIC codes for the exchanges to screen (editable in the dashboard as a multi-select).
# Allowed values: 'XNYS' (New York Stock Exchange), 'XNAS' (Nasdaq), 'XASE' (NYSE American).
EXCHANGES = ['XNYS', 'XNAS']   # NYSE + NASDAQ
EXCHANGE_LABELS = {
    'XNYS': 'New York Stock Exchange (XNYS)',
    'XNAS': 'Nasdaq (XNAS)',
    'XASE': 'NYSE American (XASE)',
}

# Finnhub 'type' values to keep (checked against real data on 2026-11-27: Common Stock, ADR, REIT,
# MLP, ETP = ETFs/ETNs, and '' = unlabeled, which holds a few real foreign stocks plus
# junk that is rejected cheaply by the price/volume checks). Everything else is dropped before any
# price fetch: PUBLIC (preferreds / baby bonds), Closed-End Fund, Equity WRT, Unit, Right,
# Royalty Trst, NY Reg Shrs, Ltd Part, PRIVATE. An empty list disables the type filter.
ALLOWED_SYMBOL_TYPES = ['Common Stock', 'ADR', 'REIT', 'MLP', 'ETP', '']
ETF_TYPES            = ['ETP']      # no earnings check; sector = ETF_SECTOR_LABEL (own bucket and caps)
ETF_SECTOR_LABEL     = 'ETF'

# Always scanned: they skip the stock-level filters and are NOT counted in the sector caps,
# so they appear in addition to the ETF bucket's normal quota. SPX/XSP/SPXW are index options, not
# stock tickers: Yahoo names them ^SPX / ^XSP, and SPXW (SPX weeklies) shares the ^SPX chain.
# Option-level rules (IV rank, delta, open interest, spread...) still apply to them.
PINNED_SYMBOLS       = ['SPY', 'SPX', 'XSP', 'SPXW']
PINNED_DATA_SYMBOLS  = {'SPX': '^SPX', 'XSP': '^XSP', 'SPXW': '^SPX'}

# Pinned symbols always show strikes (added 2026-12-18):
#   - they ignore the IV-rank gate (rows are flagged when IV rank is outside the range);
#   - if the normal option rules find no put, or no spread, the closest contracts are shown
#     instead (delta nearest the range, fewest rules missed, then best return on risk).
# Every such row carries a Relaxed_Note naming the rules it misses. The DTE window and the
# spread widths are never relaxed. False = pinned symbols follow every rule (old behavior).
PINNED_ALWAYS_SHOW      = True
PINNED_RELAXED_MAX_ROWS = 3     # closest contracts shown per pinned symbol when nothing qualifies


# ─── Stock-Level Screening Criteria ───────────────────────────────────────────

# Price cap: $1,200 (collateral up to $120,000 per CSP contract; 1 contract = 100 shares)
MAX_STOCK_PRICE = 1200.0

# Minimum 30-day average daily share volume — ensures tight bid-ask and easy fills
MIN_AVG_DAILY_VOLUME   = 1_000_000
VOLUME_LOOKBACK_DAYS   = 30         # Calendar days used to compute average volume

# No earnings within this window — earnings create binary risk that can gap through strikes
EARNINGS_BLACKOUT_DAYS = 30

# SMA period for trend context filter
SMA_PERIOD = 9


# ─── IV Rank Configuration ────────────────────────────────────────────────────
# IV Rank sweet spot for premium selling: elevated but not at extreme (event-driven) levels
#   < 40  → IV too low, premium not worth the capital risk
#   40-60 → Ideal: elevated premium, manageable event risk
#   > 60  → IV likely elevated due to known catalyst (earnings, litigation, M&A)
IV_RANK_MIN           = 40
IV_RANK_MAX           = 60
IV_RANK_LOOKBACK_DAYS = 252  # ~1 trading year for 52-week HV range (used as IV proxy)
HV_ROLLING_WINDOW     = 20   # Rolling window (days) for realized HV calculation


# ─── Option Contract Filters ──────────────────────────────────────────────────

# Days to expiry: 14-45 DTE window for CSPs
MIN_DTE = 14    # Avoid last-week gamma risk (delta accelerates near expiry)
MAX_DTE = 45    # Beyond this, theta decay is too slow for premium sellers

# Delta range: 0.15–0.30 = safely OTM with ~70-85% probability of expiring worthless
DELTA_MIN = 0.15
DELTA_MAX = 0.30

# Theta: minimum daily decay — ensures you're collecting meaningful premium
THETA_MIN = 0.05

# Gamma: cap rate-of-delta-change — reduces whipsaw risk in volatile moves
GAMMA_MAX = 0.05

# Open interest: minimum contracts outstanding — indicates liquid, tradeable market
MIN_OPEN_INTEREST = 1_000

# Bid-ask spread as a % of mid price — caps execution cost (slippage control)
MAX_BID_ASK_SPREAD_PCT = 0.20   # 20% of mid; tighten to 0.10 for more conservative fills


# ─── Credit Spread Parameters ─────────────────────────────────────────────────
# For each qualifying short put, the screener optionally finds a long put leg
# to form a bull put credit spread, reducing collateral requirement.

# Accepted spread widths in dollars ($5-$25). Strike intervals vary by stock price.
SPREAD_WIDTH_MIN = 5.0    # Minimum acceptable spread width
SPREAD_WIDTH_MAX = 25.0   # Maximum acceptable spread width

# Net credit must be at least this fraction of spread width (reward/risk floor)
SECTOR_PRESCAN_TOP_N = 25          # option-scan only the top N stocks per sector by avg volume (0 = off)
MIN_SPREAD_RETURN_ON_RISK = 0.10   # net credit >= 10% of max risk: $2,000 risk -> >= $200 credit
                                   # (max risk = (width - credit) x 100 per contract)

# What the screener reports (Excel sheets):
#   'both'   -> sheet 1 "Bull Put Spreads" (ranked by return on risk), sheet 2 "CSP Candidates"
#   'spread' -> only the spreads sheet; short puts without a valid spread are dropped
#   'csp'    -> only the CSP sheet
STRATEGY_MODE = os.getenv('SCREENER_STRATEGY_MODE', 'both')   # the dashboard launches runs with 'both'

# Spread credit basis: 'natural' = short bid - long ask (conservative, realistic fill);
#                      'mid'     = mid - mid (optimistic)
SPREAD_CREDIT_BASIS = 'natural'

# Long-leg liquidity (strict = same bar as the short leg)
LONG_LEG_MIN_OI          = 1_000
LONG_LEG_MAX_BID_ASK_PCT = 0.20     # (ask - bid) / mid
LONG_LEG_REQUIRE_BID     = True


# ─── News Configuration ───────────────────────────────────────────────────────
NEWS_LOOKBACK_DAYS = 7   # Days of company news to pull for filtered tickers


# ─── Option Chain Data Source ─────────────────────────────────────────────────
# Finnhub's /stock/option-chain returned 403 Forbidden for every ticker on
# 2026-11-26 (endpoint not available on the current plan). CBOE's free JSON then
# returned a Cloudflare 403 block on 2026-11-27, so yfinance is now the primary
# source and CBOE the fallback (kept in case the block lifts). Finnhub is still
# used for symbols, quotes, earnings, profile and news.
OPTION_DATA_PROVIDER     = 'yfinance'   # 'yfinance' | 'cboe' | 'finnhub'
OPTION_FALLBACK_PROVIDER = 'cboe'       # same choices; '' disables the fallback

# A provider that fails this many times in a row is skipped for the rest of the run
# (yfinance returning "no listed options" for a ticker is not counted as a failure).
PROVIDER_MAX_CONSECUTIVE_FAILURES = 5

# CBOE delayed quotes (public, undocumented JSON; ~15 min delayed; no key needed)
CBOE_OPTIONS_URL  = 'https://cdn.cboe.com/api/global/delayed_quotes/options/{symbol}.json'
CBOE_RATE_LIMIT   = 120    # Max CBOE calls per window (self-imposed courtesy limit)
CBOE_RATE_PERIOD  = 60     # Window in seconds
CBOE_TIMEOUT      = 20     # Seconds per request

# yfinance chains carry no greeks, so delta/gamma/theta are computed with
# Black-Scholes from the quoted IV. ASSUMPTION: update the rate to current T-bills.
RISK_FREE_RATE = 0.045

# Safety checks so a data outage never again burns hours silently
PREFLIGHT_TICKER               = 'AAPL'  # Chain fetched before the stock filter starts
MAX_CONSECUTIVE_CHAIN_FAILURES = 25      # Then re-probe the provider; abort if it is down


# ─── Output & Logging ─────────────────────────────────────────────────────────
# Paths are anchored to the project root (the parent of scripts/), so results land in the
# same place no matter which directory the script is launched from. BASE_DIR is set above.
DATA_DIR       = os.path.join(BASE_DIR, 'data')    # Excel results + master history CSV
OUTPUT_DIR     = DATA_DIR
LOG_DIR        = os.path.join(BASE_DIR, 'logs')    # csp_screener_YYYYMMDD.log (+ scheduler.log)
NEWS_DIR       = os.path.join(BASE_DIR, 'news')    # company_news_YYYYMMDD.csv
LOG_LEVEL      = 'INFO'   # File log level: DEBUG | INFO | WARNING | ERROR
LOG_TO_CONSOLE = True     # Mirror INFO+ log entries to stdout


# ─── Sector Concentration Filter ──────────────────────────────────────────────
# Prevents over-concentration in a single sector across the full result set.
# Uses Finnhub's 'finnhubIndustry' field (closest available proxy to GICS sector).
# Applied after stock-level filters but before option scanning (cheap API call).
MAX_SECTOR_CONCENTRATION = 3   # Max tickers accepted per sector per daily run


# ─── Position Sizing ──────────────────────────────────────────────────────────
# Max Contracts = floor(ACCOUNT_SIZE × MAX_RISK_PCT / collateral_per_contract)
#   CSP collateral        : strike × 100  (cash secured per contract)
#   Credit spread collateral: (width - net_credit) × 100  (max loss per contract)
ACCOUNT_SIZE = 250_000    # Total account value in dollars — update to your actual size
MAX_RISK_PCT = 0.20       # Max fraction of account at risk per single trade (20%)
# Result: max $50,000 at risk per trade on a $250k account


# ─── Email Notification ───────────────────────────────────────────────────────
# Sends a summary email when qualifying CSP candidates are found.
# Set credentials in .env (see .env.example) — never hardcode passwords here.
# Gmail users: generate an App Password at myaccount.google.com/apppasswords
NOTIFY_EMAIL_ENABLED = os.getenv('NOTIFY_EMAIL_ENABLED', 'false').lower() == 'true'
NOTIFY_SMTP_HOST     = os.getenv('NOTIFY_SMTP_HOST', 'smtp.gmail.com')
NOTIFY_SMTP_PORT     = int(os.getenv('NOTIFY_SMTP_PORT', '587'))
NOTIFY_EMAIL_FROM    = os.getenv('NOTIFY_EMAIL_FROM', '')   # Sender address
NOTIFY_EMAIL_TO      = os.getenv('NOTIFY_EMAIL_TO', '')     # Recipient address
NOTIFY_EMAIL_PASS    = os.getenv('NOTIFY_EMAIL_PASS', '')   # SMTP password / app password
NOTIFY_TOP_N         = 10   # Number of top candidates to include in email body


# ─── Historical Results Logging ───────────────────────────────────────────────
# Each run's qualifying contracts are appended (not overwritten) to a master CSV in data/.
# Use this file for backtesting, trend analysis, and strategy refinement.
HISTORY_FILE = os.path.join(DATA_DIR, 'master_screener_results.csv')


# ─── Result caps (editable in the dashboard) ──────────────────────────────────
MAX_FINAL_TICKERS        = 0    # Overall cap on final tickers after ranking (0 = no cap)
MAX_CONTRACTS_PER_TICKER = 10   # Top N spreads and top N CSPs kept per ticker in the dashboard data


# ─── Stage-1 speed settings (Yahoo history + same-day cache) ─────────────────
# 'yahoo_history': price, volume, SMA and HV range come from ONE Yahoo daily-history call per
#                  symbol (no Finnhub /quote). 'legacy': the original Finnhub-quote path.
STAGE1_BACKEND       = 'yahoo_history'
STAGE1_CACHE_ENABLED = True    # False = ignore cached data (the run still refreshes the cache)

# Yahoo throttle protection (shared by all Yahoo calls: history, spot prices, option chains)
YAHOO_WORKERS        = 4       # parallel history downloads (4-8 is sensible)
YAHOO_MAX_RPS        = 3.0     # target requests/second across all workers (halves after a 429)
YAHOO_CHAIN_RPS      = 3.0     # same, but for option-chain requests (tune after benchmark_quotes.py; a 429 slows both)
YAHOO_BATCH_SIZE     = 150     # symbols per batch; the cache is checkpointed after every batch
YAHOO_PAUSE_START_S  = 60      # first pause after a 429; doubles each time
YAHOO_PAUSE_MAX_S    = 600     # longest single pause
YAHOO_MAX_PAUSES     = 6       # more pauses than this = stop cleanly (progress is saved; rerun later)
YAHOO_PROBE_WAIT_MIN = 10      # preflight waits up to this long for Yahoo to stop throttling

# ─── Market clock: start the option phase only after the open settles ───────
# Intended use: schedule the run for 9:00 AM ET. Stage 1 (prior closes) runs first; the option
# phase then waits until OPTION_PHASE_NOT_BEFORE so chains and live prices are post-open.
# Config-only (not editable on the dashboard). '' = no wait.
OPTION_PHASE_NOT_BEFORE = '09:45'          # 24h HH:MM in MARKET_TZ
MARKET_TZ               = 'America/New_York'   # Windows needs: python -m pip install tzdata
OPTION_WAIT_MAX_HOURS   = 5                # if the target is further away than this, skip the wait (and warn)
MARKET_CALENDAR_CHECK   = 'on'             # 'on' = honor NYSE weekends/holidays; 'off' = ignore the calendar
MARKET_CLOSED_BEHAVIOR  = 'stop'           # when closed: 'stop' (end the run at once, no Yahoo calls)
                                           #              'warm_cache' (run stage 1 to fill the caches, skip options)
                                           #              'run' (ignore and scan anyway, stale quotes)
EXTRA_MARKET_CLOSED_DATES = []             # unscheduled closures, e.g. ['2027-01-09'] (YYYY-MM-DD)

# Persistent caches (results/cache/)
SECTOR_CACHE_TTL_DAYS   = 90   # Finnhub sector by symbol
PROFILE_CACHE_TTL_DAYS  = 14   # Finnhub company profile (market cap) for the final tickers
ANALYST_CACHE_TTL_DAYS  = 2    # Finnhub analyst recommendation counts
TICKER_INFO_ENABLED     = True # collect the final-ticker info table data (name, change, volume, market cap, 52-week, analyst); fail-soft
SECTOR_UNKNOWN_TTL_DAYS = 7    # symbols Finnhub returned no industry for
EARNINGS_CACHE_TTL_DAYS = 2    # upcoming earnings dates by symbol
KNOWN_REJECT_TTL_DAYS   = 7    # structural rejects (no data) and rejects far outside the thresholds
KNOWN_REJECT_MARGIN     = 0.5  # price/volume rejects are reused only when this far beyond the limit


# ─── Dashboard (dashboard.py) ─────────────────────────────────────────────────
# Reach it from your phone over Tailscale: http://<this-PC-tailscale-name-or-IP>:5058
# Start / Stop / Save-settings are accepted from this PC without a token. From any
# other device they need DASHBOARD_TOKEN (set it in .env). Without a token, remote
# devices can view the page but cannot start, stop or change anything.
DASHBOARD_HOST      = os.getenv('DASHBOARD_HOST', '0.0.0.0')   # '127.0.0.1' = this PC only
DASHBOARD_PORT      = int(os.getenv('DASHBOARD_PORT', '5058'))
DASHBOARD_TOKEN     = os.getenv('DASHBOARD_TOKEN', '')
RESULTS_DIR         = os.path.join(BASE_DIR, 'results')        # status.json, latest.json, runs/, settings_override.json
SETTINGS_FILE       = os.path.join(RESULTS_DIR, 'settings_override.json')
DASHBOARD_KEEP_RUNS = 10


# ─── Dashboard setting overrides (must stay LAST) ─────────────────────────────
# Values saved from the dashboard's Settings section replace the defaults above.
from settings_schema import apply_overrides as _apply_overrides, SCHEMA as _SCHEMA
SETTING_DEFAULTS = {_s['key']: globals().get(_s['key']) for _s in _SCHEMA}   # config.py values BEFORE overrides
ACTIVE_OVERRIDES = _apply_overrides(globals(), SETTINGS_FILE)
