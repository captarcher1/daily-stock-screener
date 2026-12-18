#!/usr/bin/env python3
"""
================================================================================
Script Name  : filters.py
Purpose      : Screening and filtering logic for CSP / credit spread candidates.
               Each filter is an independent, testable function returning bool
               plus an optional diagnostic value for logging.
               No API calls are made here -- all data is received as arguments.
Created      : 2026-05-28
Version      : 2.0
================================================================================

Data note: candles (volume, SMA, HV) come from yfinance via fetchers.py;
           quote, earnings and profile come from Finnhub; option chains come from
           CBOE (yfinance fallback). Theta is compared by magnitude (put theta is negative).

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

Filter execution order (cheapest API calls first to fail-fast):

NOTE (2026-11-27): the default stage 1 is now stage1.py (STAGE1_BACKEND = 'yahoo_history'): type filter,
one Yahoo history download per symbol, price/volume/trend on cached metrics, sector, sector pre-cap with
a lazy earnings check, then a live-price re-check. The list below is the LEGACY order (STAGE1_BACKEND = 'legacy').

Stock level (per ticker, screener._filter_stocks):
    1. Price          -- Finnhub /quote call
    2. Volume         -- 30-day candles (yfinance)
    3. Earnings       -- Finnhub earnings calendar
    4. SMA / Trend    -- candles (yfinance)
    5. Sector         -- Finnhub /stock/profile2 (after all other stock filters)

Per ticker, after the option chain is fetched (screener._screen_options):
    6. IV Rank        -- ATM IV vs. ~252-day rolling HV range (yfinance candles)

Option level (per contract):
    7.  DTE           -- checked in screener.py before these filters run
    8.  Bid = 0 check -- explicit liquidity guard (new)
    9.  Delta         -- from option greeks
    10. Theta         -- from option greeks
    11. Gamma         -- from option greeks
    12. Open Interest -- from option chain
    13. Bid-ask spread-- from option bid/ask
    14. Premium > $0  -- sanity check
================================================================================
"""

import logging
import numpy as np
from datetime import datetime, timedelta
from typing import List, Optional, Tuple

from config import (
    MAX_STOCK_PRICE,
    MIN_AVG_DAILY_VOLUME, VOLUME_LOOKBACK_DAYS,
    EARNINGS_BLACKOUT_DAYS, MAX_DTE,
    IV_RANK_MIN, IV_RANK_MAX,
    IV_RANK_LOOKBACK_DAYS, HV_ROLLING_WINDOW,
    DELTA_MIN, DELTA_MAX,
    THETA_MIN,
    GAMMA_MAX,
    MIN_OPEN_INTEREST,
    MAX_BID_ASK_SPREAD_PCT,
    SMA_PERIOD,
    ACCOUNT_SIZE, MAX_RISK_PCT
)
from fetchers import (
    fetch_avg_volume,
    fetch_upcoming_earnings,
    fetch_hv_series,
    fetch_daily_candles
)

logger = logging.getLogger('csp_screener')


# ==============================================================================
# STOCK-LEVEL FILTERS
# ==============================================================================

def passes_price_filter(price: Optional[float]) -> bool:
    """
    Accept stocks priced between $1.00 and MAX_STOCK_PRICE ($100).

    Upper bound: Keeps CSP collateral under $10,000 per contract (1 contract = 100 shares).
    Lower bound: Avoids penny stocks with poor liquidity and wide spreads.
    """
    if price is None:
        return False
    return 1.0 <= price <= MAX_STOCK_PRICE


def passes_volume_filter(symbol: str) -> Tuple[bool, float]:
    """
    Accept stocks with average daily volume >= 1,000,000 shares over the last 30 days.

    High volume = tight option bid-ask spreads = lower execution cost.

    Returns:
        Tuple of (passes: bool, avg_volume: float).
    """
    avg_vol = fetch_avg_volume(symbol, days=VOLUME_LOOKBACK_DAYS)
    passes  = avg_vol >= MIN_AVG_DAILY_VOLUME
    if not passes:
        logger.debug(f"{symbol}: avg volume {avg_vol:,.0f} < required {MIN_AVG_DAILY_VOLUME:,}")
    return passes, avg_vol


def passes_earnings_filter(symbol: str) -> bool:
    """
    Reject stocks with an earnings announcement within the next 30 days.

    Earnings create overnight binary risk -- a stock can gap 10-30% in either
    direction, blowing through a CSP strike regardless of how far OTM it is.

    Returns:
        True if no earnings in the next EARNINGS_BLACKOUT_DAYS days.
    """
    upcoming = fetch_upcoming_earnings(symbol, days_ahead=EARNINGS_BLACKOUT_DAYS)
    if upcoming is None:
        # API failure: earnings dates unknown, so the stock cannot be cleared
        logger.debug(f"{symbol}: earnings lookup failed -- treated as blocked")
        return False
    if upcoming:
        logger.debug(f"{symbol}: earnings within {EARNINGS_BLACKOUT_DAYS}d on {upcoming} -- filtered out")
    return len(upcoming) == 0


def earnings_status(symbol: str) -> Tuple[bool, List[str]]:
    """
    Earnings check that covers each contract's expiry.

    Looks ahead max(EARNINGS_BLACKOUT_DAYS, MAX_DTE) days. The stock passes only if
    no earnings fall within EARNINGS_BLACKOUT_DAYS; the full list of upcoming dates
    is returned so the option scan can also skip every expiry on or after an
    earnings date (the position would otherwise be held through the announcement).

    Returns:
        (passes, upcoming_dates). On an API failure returns (False, []) because
        the stock cannot be cleared.
    """
    dates = fetch_upcoming_earnings(symbol, days_ahead=max(EARNINGS_BLACKOUT_DAYS, MAX_DTE))
    if dates is None:
        logger.debug(f"{symbol}: earnings lookup failed -- treated as blocked")
        return False, []
    return earnings_verdict(symbol, dates)


def earnings_verdict(symbol: str, dates: List[str]) -> Tuple[bool, List[str]]:
    """Pure rule: pass only if no earnings date falls inside the blackout window. Returns (passes, sorted dates)."""
    dates  = sorted(dates)
    cutoff = (datetime.now() + timedelta(days=EARNINGS_BLACKOUT_DAYS)).strftime('%Y-%m-%d')
    if any(d <= cutoff for d in dates):
        logger.debug(f"{symbol}: earnings within {EARNINGS_BLACKOUT_DAYS}d {dates} -- filtered out")
        return False, dates
    return True, dates


_FETCH = object()   # sentinel: hv_range not supplied -> download the history here


def compute_iv_rank(symbol: str, current_iv: float, hv_range=_FETCH) -> Optional[float]:
    """
    Estimate IV rank (0-100 scale) using 252-day realized historical volatility
    as a proxy for the 52-week implied volatility range.

    Formula:
        IV_Rank = (current_IV - 52wk_HV_low) / (52wk_HV_high - 52wk_HV_low) x 100

    Interpretation:
        0   = Current IV at the lowest level of the past year
        50  = Current IV at the midpoint
        100 = Current IV at the highest level of the past year

    Note: Finnhub free tier does not provide historical daily IV snapshots.
    Realized HV is a strong correlate of IV (IV is forward-looking HV), so this
    gives a directionally accurate rank. For exact IV rank, a data provider with
    historical options data (e.g., CBOE, TastyWorks) is needed.

    Args:
        symbol    : Stock ticker
        current_iv: Current implied volatility as a decimal (e.g., 0.45 = 45%)

    Returns:
        IV rank float in [0, 100], or None if insufficient data.
    """
    if hv_range is _FETCH:
        hv_series = fetch_hv_series(
            symbol,
            lookback_days=IV_RANK_LOOKBACK_DAYS + 40,
            window=HV_ROLLING_WINDOW
        )
        hv_range = None if (hv_series is None or hv_series.empty) \
            else (float(hv_series.min()), float(hv_series.max()))
    # hv_range may also be precomputed by stage 1 ((min, max), or None = no usable history)
    if not hv_range:
        logger.debug(f"{symbol}: cannot compute IV rank -- HV data unavailable")
        return None

    hv_min, hv_max = float(hv_range[0]), float(hv_range[1])

    if hv_max == hv_min:
        logger.debug(f"{symbol}: flat HV over lookback period -- returning neutral rank 50")
        return 50.0

    iv_rank = (current_iv - hv_min) / (hv_max - hv_min) * 100
    iv_rank = round(float(np.clip(iv_rank, 0.0, 100.0)), 1)

    logger.debug(
        f"{symbol}: IV rank = {iv_rank} "
        f"(current_IV={current_iv:.2%}, HV min={hv_min:.2%}, max={hv_max:.2%})"
    )
    return iv_rank


def passes_iv_rank_filter(iv_rank: Optional[float]) -> bool:
    """
    Accept stocks with IV rank between 40 and 60 (the premium-selling sweet spot).

    Under 40: Options are cheap -- premium does not compensate for risk.
    40-60   : Elevated premium with manageable event risk (ideal).
    Over 60 : Options likely expensive due to a known upcoming catalyst.
    """
    if iv_rank is None:
        return False
    return IV_RANK_MIN <= iv_rank <= IV_RANK_MAX


def compute_sma(symbol: str, period: int = SMA_PERIOD) -> Optional[float]:
    """
    Compute the Simple Moving Average over the last `period` trading sessions.

    Returns:
        SMA value rounded to 2 decimal places, or None on insufficient data.
    """
    df = fetch_daily_candles(symbol, days=period + 15)
    if df is None or len(df) < period:
        logger.debug(f"{symbol}: not enough data for SMA{period} ({0 if df is None else len(df)} rows)")
        return None
    return round(float(df['close'].tail(period).mean()), 2)


def is_bullish_trend(price: float, sma: Optional[float]) -> bool:
    """
    True if the stock is in an uptrend context -- price at or near the SMA.

    For CSPs, selling into an uptrend improves probability of profit.

    Note: The original v1 script used price < sma9 as the bullish signal, which
    is reversed. Price below the SMA indicates a downtrend. This version correctly
    treats price >= sma * 0.97 as bullish (allows up to 3% pullback for consolidation).
    """
    if sma is None or sma == 0:
        return False
    return price >= sma * 0.97


# ==============================================================================
# POSITION SIZING
# ==============================================================================

def compute_max_contracts(collateral_per_contract: float) -> int:
    """
    Compute the maximum number of contracts based on account size and max risk %.

    Formula:
        max_risk_dollars  = ACCOUNT_SIZE x MAX_RISK_PCT
        max_contracts     = floor(max_risk_dollars / collateral_per_contract)

    Collateral inputs (caller provides the correct value):
        CSP (cash-secured put):  strike_price x 100
            e.g. $50 strike -> $5,000 collateral per contract
        Credit spread:           (spread_width - net_credit) x 100
            e.g. $5 wide spread, $1.50 credit -> $350 collateral per contract

    Args:
        collateral_per_contract: Capital at risk per contract in dollars.

    Returns:
        Max contracts as integer (minimum 1). Returns 0 for invalid input.

    Example (default: $100k account, 5% risk = $5,000 per trade):
        $50 strike CSP   -> $5,000 / $5,000 = 1 contract
        $30 strike CSP   -> $5,000 / $3,000 = 1 contract
        $5 spread, $1.50 credit -> $5,000 / $350 = 14 contracts
    """
    if collateral_per_contract <= 0:
        return 0
    max_risk_dollars = ACCOUNT_SIZE * MAX_RISK_PCT
    return max(1, int(max_risk_dollars / collateral_per_contract))


# ==============================================================================
# OPTION-LEVEL FILTERS
# ==============================================================================

def rules_missed(metrics: dict) -> list:
    """
    Every option-level rule a contract misses, as short readable notes (for relaxed rows).
    Uses the metrics dict from passes_option_filters (spread_pct there is already in percent).
    """
    out   = []
    delta = metrics.get('delta') or 0
    theta = metrics.get('theta') or 0
    gamma = metrics.get('gamma') or 0
    oi    = metrics.get('oi') or 0
    sp    = metrics.get('spread_pct') or 0
    if not DELTA_MIN <= delta <= DELTA_MAX:
        out.append(f"delta {delta:.2f} (rule {DELTA_MIN:.2f}-{DELTA_MAX:.2f})")
    if theta < THETA_MIN:
        out.append(f"theta {theta:.3f} < {THETA_MIN}")
    if gamma > GAMMA_MAX:
        out.append(f"gamma {gamma:.3f} > {GAMMA_MAX}")
    if oi < MIN_OPEN_INTEREST:
        out.append(f"OI {oi:,} < {MIN_OPEN_INTEREST:,}")
    if sp > MAX_BID_ASK_SPREAD_PCT * 100:
        out.append(f"bid-ask {sp:.0f}% > {MAX_BID_ASK_SPREAD_PCT * 100:.0f}%")
    return out


def passes_option_filters(option: dict, iv_rank: Optional[float],
                          check_iv_rank: bool = True) -> Tuple[bool, dict]:
    """
    Evaluate a single PUT contract against all option-level criteria.

    Filters applied (all must pass):
        - Type          : Must be a PUT contract
        - Bid > 0       : Market maker must be quoting a buy price (new explicit check)
        - Delta         : 0.15-0.30 absolute (OTM, ~70-85% probability of expiring worthless)
        - Theta         : |theta| >= 0.05 (meaningful daily time decay; put theta is negative)
        - Gamma         : <= 0.05 (low rate-of-delta-change)
        - Open Interest : >= 1,000 contracts (market liquidity)
        - Bid-ask Spread: <= 20% of mid (execution cost control)
        - Premium       : > $0 (valid, non-zero contract)
        - IV Rank       : 40-60 (confirmed at stock level, re-validated here)

    Args:
        option  : Single option contract dict (normalized chain from fetchers.fetch_option_chain).
        iv_rank : Pre-computed IV rank for the underlying stock.
        check_iv_rank : False for pinned symbols (SPX/SPY...), which ignore the IV-rank gate.

    Returns:
        Tuple of (passes: bool, metrics: dict).
        metrics always contains extracted values regardless of pass/fail.
    """
    greeks = option.get('greeks') or {}
    delta  = abs(greeks.get('delta', 0) or 0)
    theta  = abs(greeks.get('theta', 0) or 0)   # put theta is negative; compare magnitude
    gamma  = greeks.get('gamma', 0) or 0
    iv     = option.get('impliedVolatility', 0) or 0
    oi     = int(option.get('openInterest', 0) or 0)
    bid    = float(option.get('bid', 0) or 0)
    ask    = float(option.get('ask', 0) or 0)
    strike = option.get('strikePrice')

    mid = (bid + ask) / 2 if (bid and ask) else 0.0
    spread_pct = ((ask - bid) / mid) if mid > 0 else 1.0

    metrics = {
        'strike':     strike,
        'delta':      round(delta, 3),
        'theta':      round(theta, 4),
        'gamma':      round(gamma, 4),
        'iv':         round(iv, 3),
        'iv_rank':    iv_rank,
        'oi':         oi,
        'bid':        round(bid, 2),
        'ask':        round(ask, 2),
        'premium':    round(mid, 2),
        'spread_pct': round(spread_pct * 100, 1),
    }

    # Bid = 0 explicit check
    # bid = 0 means no market maker is quoting a buy price -- the contract is
    # effectively untradeable (you cannot close it without a counterparty).
    # This is distinct from a wide spread: bid=0 is a hard liquidity failure.
    # Note: spread_pct would be 200% which catches it downstream too, but this
    # explicit check provides a clear diagnostic log message.
    if bid == 0:
        logger.debug(
            f"Strike {strike}: bid=0 -- market maker not quoting, contract untradeable"
        )
        metrics['bid_valid'] = False
        metrics['reject_reason'] = 'bid_zero'
        return False, metrics

    metrics['bid_valid'] = True

    # First failing criterion is recorded so run summaries can show WHY contracts
    # are rejected (same checks and thresholds as before).
    if option.get('type') != 'PUT':               reason = 'not_put'
    elif not mid > 0:                             reason = 'no_valid_mid'
    elif not delta > 0:                           reason = 'no_delta'
    elif not DELTA_MIN <= delta <= DELTA_MAX:     reason = 'delta_range'
    elif theta < THETA_MIN:                       reason = 'theta_low'
    elif gamma > GAMMA_MAX:                       reason = 'gamma_high'
    elif oi < MIN_OPEN_INTEREST:                  reason = 'open_interest_low'
    elif spread_pct > MAX_BID_ASK_SPREAD_PCT:     reason = 'bid_ask_wide'
    elif check_iv_rank and not passes_iv_rank_filter(iv_rank):   reason = 'iv_rank'   # pinned: off
    else:                                         reason = None

    metrics['reject_reason'] = reason
    return reason is None, metrics
