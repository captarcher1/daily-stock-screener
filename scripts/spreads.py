#!/usr/bin/env python3
"""
================================================================================
Script Name  : spreads.py
Purpose      : Bull put credit spread analysis for qualifying short puts.
               For each short put that passes all filters, finds the best long
               put (same expiry, lower strike) to form a defined-risk spread and
               estimates its probability of profit.
Created      : 2026-05-28
Version      : 2.2   (2026-11-27: strict long-leg checks, conservative credit,
                      probability of profit, return-on-risk ranking)
================================================================================

Bull Put Spread mechanics:
    - Sell an OTM put (higher strike) -- collect premium
    - Buy a lower put (lower strike)  -- pay premium, cap downside risk

    Net credit    = short price - long price         (see pricing basis below)
    Max risk      = spread width - net credit
    Max reward    = net credit (if both options expire worthless)
    Breakeven     = short strike - net credit
    Return on risk= net credit / max risk

Pricing basis (config.SPREAD_CREDIT_BASIS):
    'natural' (default, conservative): sell the short put at its BID and buy the
              long put at its ASK -- the credit you can realistically expect.
    'mid'     : mid-price on both legs (optimistic; the old behavior).
    The mid-based credit is always reported as CS_Mid_Credit for reference.

Long-leg liquidity (strict by default, same bar as the short leg):
    open interest >= LONG_LEG_MIN_OI, bid > 0, bid-ask <= LONG_LEG_MAX_BID_ASK_PCT.

Spread selection (one spread per short put):
    - width between SPREAD_WIDTH_MIN and SPREAD_WIDTH_MAX
    - net credit >= MIN_SPREAD_RETURN_ON_RISK x max risk (width - credit)
    - among valid long legs, the highest return on risk wins. Note this tends to
      favor narrower widths; widen SPREAD_WIDTH_MIN if you want more room.

Probability of profit (probability_of_profit):
    P(stock price at expiry > breakeven) under a lognormal model, using the short
    put's implied volatility and the risk-free rate (risk-neutral). It is a model
    estimate, not a forecast: real-world odds differ, and it ignores early exits.
================================================================================
"""

import logging
import math
from collections import Counter
from typing import Dict, Optional

from config import (
    SPREAD_WIDTH_MIN, SPREAD_WIDTH_MAX, MIN_SPREAD_RETURN_ON_RISK,
    SPREAD_CREDIT_BASIS,
    LONG_LEG_MIN_OI, LONG_LEG_MAX_BID_ASK_PCT, LONG_LEG_REQUIRE_BID,
    RISK_FREE_RATE
)

logger = logging.getLogger('csp_screener')


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def probability_of_profit(spot: float, breakeven: float, dte: float, iv: float,
                          r: float = RISK_FREE_RATE) -> Optional[float]:
    """
    Probability (0-1) that the stock closes ABOVE the spread's breakeven at expiry.

    Lognormal model: P(S_T > B) = N(d2), d2 = [ln(S/B) + (r - iv^2/2) T] / (iv sqrt(T)).

    Args:
        spot     : current stock price
        breakeven: short strike minus net credit
        dte      : days to expiration
        iv       : implied volatility as a decimal (0.35 = 35%)
    Returns None for invalid inputs.
    """
    if not spot or not breakeven or not iv or spot <= 0 or breakeven <= 0 or iv <= 0:
        return None
    T = max(float(dte), 0.5) / 365.0
    d2 = (math.log(spot / breakeven) + (r - 0.5 * iv ** 2) * T) / (iv * math.sqrt(T))
    return _norm_cdf(d2)


def find_best_spread(
    short_put: Dict,
    option_chain_entry: Dict,
    stats: Optional[Counter] = None,
    relaxed: bool = False
) -> Optional[Dict]:
    """
    For a qualifying short PUT, find the best long PUT to form a bull put credit spread.

    Args:
        short_put:
            Dict with 'strike', 'premium' (mid) and 'bid' of the short put.
        option_chain_entry:
            Expiry bucket dict with an 'options' list (all contracts at that expiry).
        stats:
            Optional Counter; rejected long-leg candidates are tallied by reason.
        relaxed:
            True for pinned symbols (SPX/SPY...) when no strict spread exists: the long-leg
            liquidity rules and the minimum return on risk become preferences instead of
            gates. Width and a positive credit are still required. The spread missing the
            fewest rules wins, then the best return on risk; its misses are in 'rules_missed'.

    Returns:
        Dict with spread metrics, or None if no valid spread exists.

        short_strike, long_strike, width
        net_credit        : credit per share on the configured basis (default natural)
        mid_credit        : credit per share using mid prices (reference)
        max_risk          : max loss per contract in dollars = (width - net_credit) x 100
        breakeven         : short strike - net credit
        credit_pct        : net credit as % of width
        reward_risk       : net credit / max risk (ratio)
        return_on_risk_pct: reward_risk expressed as a percentage
        long_bid, long_ask, long_spread_pct (percent), long_oi
    """
    stats = stats if stats is not None else Counter()
    short_strike = short_put.get('strike')
    short_mid    = float(short_put.get('premium') or 0)
    short_bid    = float(short_put.get('bid') or 0)
    natural      = (SPREAD_CREDIT_BASIS == 'natural')

    # A spread needs a valid short leg (natural basis also needs a live short bid)
    if not short_strike or short_mid <= 0 or (natural and short_bid <= 0):
        logger.debug("Invalid short put data -- cannot build spread")
        return None

    candidate_longs = [
        opt for opt in option_chain_entry.get('options', [])
        if (
            opt.get('type') == 'PUT'
            and opt.get('strikePrice')
            and float(opt['strikePrice']) < short_strike
            and float(opt.get('ask', 0) or 0) > 0
        )
    ]
    if not candidate_longs:
        stats['spread_no_long_candidates'] += 1
        return None

    best_spread, best_score = None, (-99, -1.0)   # (minus rules missed, return on risk)

    for long_opt in candidate_longs:
        long_strike = float(long_opt['strikePrice'])
        long_bid    = float(long_opt.get('bid', 0) or 0)
        long_ask    = float(long_opt.get('ask', 0) or 0)
        long_oi     = int(long_opt.get('openInterest', 0) or 0)

        # Width (cheapest check first)
        width = round(short_strike - long_strike, 2)
        if not (SPREAD_WIDTH_MIN <= width <= SPREAD_WIDTH_MAX):
            stats['spread_leg_rej_width'] += 1
            continue

        # Strict long-leg liquidity
        long_mid = (long_bid + long_ask) / 2 if (long_bid and long_ask) else long_ask
        long_spread_pct = ((long_ask - long_bid) / long_mid) if long_mid > 0 else 1.0
        # In relaxed mode a failed rule is noted instead of rejecting the leg
        missed = []
        if LONG_LEG_REQUIRE_BID and long_bid <= 0:
            if not relaxed:
                stats['spread_leg_rej_no_bid'] += 1
                continue
            missed.append("long leg bid 0")
        if long_oi < LONG_LEG_MIN_OI:
            if not relaxed:
                stats['spread_leg_rej_open_interest'] += 1
                continue
            missed.append(f"long leg OI {long_oi:,} < {LONG_LEG_MIN_OI:,}")
        if long_spread_pct > LONG_LEG_MAX_BID_ASK_PCT:
            if not relaxed:
                stats['spread_leg_rej_bid_ask_wide'] += 1
                continue
            missed.append(f"long leg bid-ask {long_spread_pct * 100:.0f}% > {LONG_LEG_MAX_BID_ASK_PCT * 100:.0f}%")

        # Credit on the configured basis (natural = short bid - long ask)
        mid_credit = round(short_mid - long_mid, 2)
        net_credit = round(short_bid - long_ask, 2) if natural else mid_credit
        max_risk   = round(width - net_credit, 2)
        if net_credit <= 0 or max_risk <= 0:
            stats['spread_leg_rej_no_credit'] += 1
            continue

        credit_pct = round(net_credit / width, 4)
        ror = net_credit / max_risk          # return on risk
        if net_credit < MIN_SPREAD_RETURN_ON_RISK * max_risk - 1e-9:
            if not relaxed:
                stats['spread_leg_rej_return_below_min'] += 1
                continue
            missed.append(f"ROR {ror * 100:.1f}% < {MIN_SPREAD_RETURN_ON_RISK * 100:.0f}%")

        score = (-len(missed), ror)          # strict mode: missed is empty, so this ranks by ROR only
        if score > best_score:
            best_score  = score
            best_spread = {
                'short_strike':       short_strike,
                'long_strike':        long_strike,
                'width':              width,
                'net_credit':         net_credit,
                'mid_credit':         mid_credit,
                'max_risk':           round(max_risk * 100, 2),   # per-contract $
                'breakeven':          round(short_strike - net_credit, 2),
                'credit_pct':         round(credit_pct * 100, 1),
                'reward_risk':        round(ror, 3),
                'return_on_risk_pct': round(ror * 100, 1),
                'long_bid':           round(long_bid, 2),
                'long_ask':           round(long_ask, 2),
                'long_spread_pct':    round(long_spread_pct * 100, 1),
                'long_oi':            long_oi,
                'rules_missed':       missed,
            }

    if best_spread:
        logger.debug(
            f"Best spread: {best_spread['short_strike']}/{best_spread['long_strike']} "
            f"width=${best_spread['width']} credit=${best_spread['net_credit']} "
            f"ROR={best_spread['return_on_risk_pct']}%"
        )
    else:
        stats['spread_none_valid'] += 1
        logger.debug(f"No qualifying spread found for short strike {short_strike}")

    return best_spread
