#!/usr/bin/env python3
"""
================================================================================
Script Name  : market_clock.py
Purpose      : NYSE trading-day calendar and the "do not start the option phase
               before HH:MM ET" wait used by screener.run_screener().
Notes        :
    * Holidays are computed from the NYSE rules, not downloaded. The 2026 and 2027
      lists were checked against nyse.com/markets/hours-calendars (2026-11-28).
      Unscheduled closures (national days of mourning, storms) cannot be computed:
      add them to config.EXTRA_MARKET_CLOSED_DATES as 'YYYY-MM-DD'.
    * Early closes (1 pm) are not modelled; they do not affect a 9:45 start.
    * Juneteenth is applied from 2022 on. Years before 2022 are not supported
      beyond the other holidays.
    * The wait re-reads the real clock every few seconds, so a PC sleep or a DST
      change cannot make it overshoot or hang. Stopping a run from the dashboard
      kills the process, so the loop needs no stop flag.
Author       : Pranay Srivastava
Version      : 1.0 (2026-11-28)
================================================================================
"""

import logging
import time
from datetime import date, datetime, timedelta
from typing import Callable, Dict, Optional, Set, Tuple

import config

logger = logging.getLogger(__name__)


class MarketClosed(Exception):
    """The NYSE is closed today; the run ends cleanly (not a failure)."""


# ----------------------------------------------------------------------------
# Time zone
# ----------------------------------------------------------------------------

def get_tz():
    """ZoneInfo for config.MARKET_TZ. Raises a clear error if the tz database is missing
    (Windows has none by default: pip install tzdata)."""
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(config.MARKET_TZ)
    except Exception as exc:                               # noqa: BLE001
        raise RuntimeError(
            f"Time zone data for '{config.MARKET_TZ}' is not available ({type(exc).__name__}). "
            f"On Windows run:  python -m pip install tzdata"
        ) from exc


def now_market(now_fn: Optional[Callable[[], float]] = None) -> datetime:
    """Current time in the market time zone (now_fn returns epoch seconds; tests inject it)."""
    epoch = (now_fn or time.time)()
    return datetime.fromtimestamp(epoch, get_tz())


# ----------------------------------------------------------------------------
# NYSE calendar
# ----------------------------------------------------------------------------

def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """n-th (1-based) given weekday (Mon=0) of a month."""
    d = date(year, month, 1)
    d += timedelta(days=(weekday - d.weekday()) % 7)
    return d + timedelta(weeks=n - 1)


def _last_weekday(year: int, month: int, weekday: int) -> date:
    d = date(year + (month == 12), (month % 12) + 1, 1) - timedelta(days=1)
    return d - timedelta(days=(d.weekday() - weekday) % 7)


def _easter(year: int) -> date:
    """Western Easter (anonymous Gregorian algorithm)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = (h + l - 7 * m + 114) % 31 + 1
    return date(year, month, day)


def _observed(d: date) -> Optional[date]:
    """Saturday holiday -> Friday, Sunday holiday -> Monday."""
    if d.weekday() == 5:
        return d - timedelta(days=1)
    if d.weekday() == 6:
        return d + timedelta(days=1)
    return d


def nyse_holidays(year: int) -> Dict[date, str]:
    """NYSE full-day closures that fall in `year`."""
    out: Dict[date, str] = {}

    def add(d: Optional[date], name: str) -> None:
        if d is not None and d.year == year:
            out[d] = name

    # New Year's Day: a Saturday Jan 1 is NOT observed on the Friday (NYSE Rule 7.2)
    jan1 = date(year, 1, 1)
    if jan1.weekday() != 5:
        add(_observed(jan1), "New Year's Day")
    add(_nth_weekday(year, 1, 0, 3), "Martin Luther King Jr. Day")
    add(_nth_weekday(year, 2, 0, 3), "Washington's Birthday")
    add(_easter(year) - timedelta(days=2), "Good Friday")
    add(_last_weekday(year, 5, 0), "Memorial Day")
    if year >= 2022:
        add(_observed(date(year, 6, 19)), "Juneteenth")
    add(_observed(date(year, 7, 4)), "Independence Day")
    add(_nth_weekday(year, 9, 0, 1), "Labor Day")
    add(_nth_weekday(year, 11, 3, 4), "Thanksgiving Day")
    add(_observed(date(year, 12, 25)), "Christmas Day")
    return out


def _extra_closed() -> Set[date]:
    out: Set[date] = set()
    for s in getattr(config, 'EXTRA_MARKET_CLOSED_DATES', []) or []:
        try:
            out.add(date.fromisoformat(str(s)))
        except ValueError:
            logger.warning(f"EXTRA_MARKET_CLOSED_DATES: ignoring invalid date {s!r} (use YYYY-MM-DD)")
    return out


def closed_reason(d: date) -> Optional[str]:
    """Why the NYSE is closed on this date, or None if it is a normal trading day."""
    if d.weekday() >= 5:
        return d.strftime('%A')
    # a holiday observed in the previous/next year (e.g. Jan 1 on Saturday is skipped; Dec 31 case)
    for y in (d.year - 1, d.year, d.year + 1):
        name = nyse_holidays(y).get(d)
        if name:
            return name
    if d in _extra_closed():
        return 'special closure (EXTRA_MARKET_CLOSED_DATES)'
    return None


def is_trading_day(d: date) -> bool:
    return closed_reason(d) is None


def next_trading_day(d: date) -> date:
    d += timedelta(days=1)
    while not is_trading_day(d):
        d += timedelta(days=1)
    return d


# ----------------------------------------------------------------------------
# Start-of-run check
# ----------------------------------------------------------------------------

def check_today(now_fn: Optional[Callable[[], float]] = None) -> Tuple[bool, str]:
    """(open_today, message). Honors config.MARKET_CALENDAR_CHECK == 'off' (always open)."""
    if str(getattr(config, 'MARKET_CALENDAR_CHECK', 'on')).lower() == 'off':
        return True, ''
    today = now_market(now_fn).date()
    why = closed_reason(today)
    if why is None:
        return True, ''
    nxt = next_trading_day(today)
    return False, (f"The NYSE is closed today ({today:%a %Y-%m-%d}: {why}). "
                   f"Next trading day: {nxt:%a %Y-%m-%d}.")


# ----------------------------------------------------------------------------
# The 9:45 gate
# ----------------------------------------------------------------------------

def parse_hhmm(value: str) -> Optional[Tuple[int, int]]:
    """'09:45' -> (9, 45); '' / None -> None. Raises ValueError on a bad value."""
    s = str(value or '').strip()
    if not s:
        return None
    try:
        hh, mm = s.split(':')
        h, m = int(hh), int(mm)
    except ValueError:
        raise ValueError(f"OPTION_PHASE_NOT_BEFORE must look like '09:45' (got {value!r})") from None
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise ValueError(f"OPTION_PHASE_NOT_BEFORE out of range: {value!r}")
    return h, m


def target_epoch(now_fn: Optional[Callable[[], float]] = None) -> Optional[float]:
    """Epoch seconds of today's OPTION_PHASE_NOT_BEFORE in the market time zone, or None if disabled."""
    hm = parse_hhmm(getattr(config, 'OPTION_PHASE_NOT_BEFORE', ''))
    if hm is None:
        return None
    now = now_market(now_fn)
    tgt = now.replace(hour=hm[0], minute=hm[1], second=0, microsecond=0)
    return tgt.timestamp()


def plan_wait(now_fn: Optional[Callable[[], float]] = None) -> Dict:
    """Decide what to do right now. Returns
        {'action': 'none'|'wait'|'skip_too_long', 'target': epoch|None, 'remaining_s': float, 'label': '09:45 ET'}"""
    now = (now_fn or time.time)()
    tgt = target_epoch(now_fn)
    label = f"{str(config.OPTION_PHASE_NOT_BEFORE).strip()} ET" if tgt else ''
    if tgt is None:
        return {'action': 'none', 'target': None, 'remaining_s': 0.0, 'label': ''}
    remaining = tgt - now
    if remaining <= 0:
        return {'action': 'none', 'target': tgt, 'remaining_s': 0.0, 'label': label}
    cap = float(getattr(config, 'OPTION_WAIT_MAX_HOURS', 5)) * 3600.0
    if remaining > cap:
        return {'action': 'skip_too_long', 'target': tgt, 'remaining_s': remaining, 'label': label}
    return {'action': 'wait', 'target': tgt, 'remaining_s': remaining, 'label': label}


def wait_for_target(target: float, tick: Optional[Callable[[float, float], None]] = None,
                    now_fn: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep,
                    slice_s: float = 5.0) -> float:
    """Block until `target` (epoch). Re-reads the clock every slice, so sleep/DST cannot overshoot.
    tick(elapsed_s, total_s) is called every slice (dashboard heartbeat). Returns seconds waited."""
    start = now_fn()
    total = max(1.0, target - start)
    while True:
        now = now_fn()
        if now >= target:
            return max(0.0, now - start)
        if tick:
            tick(min(total, max(0.0, now - start)), total)
        sleep(min(slice_s, max(0.5, target - now)))
