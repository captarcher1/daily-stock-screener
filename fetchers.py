#!/usr/bin/env python3
"""
Script Name  : fetchers.py
Purpose      : All external data calls centralized here.
               Finnhub : symbols, quote, earnings, profile, news.
               CBOE    : option chains (free delayed JSON), via fetch_option_chain().
               yfinance: daily candles (avg volume, SMA, HV series) and the
                         option-chain fallback (greeks computed with Black-Scholes).
               Permanent HTTP errors (400/401/403/404) are not retried; API tokens
               are masked in all log messages.
               Includes rate limiter (55 calls/min, applied to Finnhub-decorated
               calls) and exponential-backoff retry (3 attempts).
               Historical daily candles use yfinance (Yahoo Finance) instead of
               Finnhub's /stock/candle endpoint, which requires a paid plan.
Author       : Pranay Srivastava
Created      : 2026-05-28
Version      : 2.1
"""

import re
import math
import time
import logging
from collections import Counter
import numpy as np
import pandas as pd
import requests
import yfinance as yf
import finnhub
from functools import wraps
from datetime import datetime, timedelta
from typing import Dict, List, Optional

import config
from config import (
    FINNHUB_API_KEY, FINNHUB_BASE_URL,
    API_RATE_LIMIT, API_RATE_PERIOD,
    HV_ROLLING_WINDOW,
    MIN_DTE, MAX_DTE,
    OPTION_DATA_PROVIDER, OPTION_FALLBACK_PROVIDER,
    CBOE_OPTIONS_URL, CBOE_RATE_LIMIT, CBOE_RATE_PERIOD, CBOE_TIMEOUT,
    RISK_FREE_RATE, PREFLIGHT_TICKER,
    PROVIDER_MAX_CONSECUTIVE_FAILURES
)

from yahoo_fetch import ycall, YahooRateLimited, YahooThrottled

logger = logging.getLogger('csp_screener')
_client = finnhub.Client(api_key=FINNHUB_API_KEY)


class _RateLimiter:
    """Token-bucket rate limiter for Finnhub API calls."""
    def __init__(self, max_calls, period):
        self.max_calls = max_calls
        self.period    = period
        self._log: List[float] = []

    def wait(self):
        now = time.time()
        self._log = [t for t in self._log if now - t < self.period]
        if len(self._log) >= self.max_calls:
            sleep_for = self.period - (now - self._log[0])
            if sleep_for > 0:
                logger.debug(f"Rate limit: sleeping {sleep_for:.1f}s")
                time.sleep(sleep_for)
        self._log.append(time.time())


_limiter = _RateLimiter(max_calls=API_RATE_LIMIT, period=API_RATE_PERIOD)


_TOKEN_RE = re.compile(r'(token=)[^&\s\'"]+')


def _scrub(text) -> str:
    """Mask API tokens so exception messages (which embed the URL) never leak keys."""
    return _TOKEN_RE.sub(r'\1***', str(text))


def _http_status(exc: Exception):
    """HTTP status code from a requests or finnhub exception, if it has one."""
    code = getattr(getattr(exc, 'response', None), 'status_code', None)
    return code if code is not None else getattr(exc, 'status_code', None)


_NO_RETRY_STATUS = {400, 401, 403, 404}   # permanent: retrying only wastes time


def _make_retry(limiter):
    """Build a decorator: rate limiting + retry (3 attempts) for transient errors only."""
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            sym = args[0] if args and isinstance(args[0], str) else ''
            for attempt in range(3):
                try:
                    limiter.wait()
                    return func(*args, **kwargs)
                except Exception as exc:
                    status = _http_status(exc)
                    if status in _NO_RETRY_STATUS:
                        logger.warning(f"{func.__name__}({sym}) HTTP {status} -- not retried: {_scrub(exc)}")
                        return None
                    wait_sec = 15 * (attempt + 1) if status == 429 else 2 ** attempt
                    logger.warning(
                        f"{func.__name__}({sym}) attempt {attempt+1}/3 failed: {_scrub(exc)} -- retry in {wait_sec}s"
                    )
                    time.sleep(wait_sec)
            logger.error(f"{func.__name__}({sym}) exhausted retries -- returning None")
            return None
        return wrapper
    return decorator


_with_retry       = _make_retry(_limiter)
_cboe_limiter     = _RateLimiter(max_calls=CBOE_RATE_LIMIT, period=CBOE_RATE_PERIOD)
_with_retry_cboe  = _make_retry(_cboe_limiter)


@_with_retry
def fetch_symbols(exchange: str) -> List[Dict]:
    """Fetch all US stock symbols on the specified exchange (e.g. 'XNYS', 'XNAS')."""
    logger.info(f"Fetching symbols for exchange: {exchange}")
    return _client.stock_symbols('US', exchange) or []


@_with_retry
def fetch_current_price(symbol: str) -> Optional[float]:
    """Return latest closing price for a symbol via /quote endpoint."""
    url  = f"{FINNHUB_BASE_URL}/quote?symbol={symbol}&token={FINNHUB_API_KEY}"
    resp = requests.get(url, timeout=10)
    resp.raise_for_status()
    price = resp.json().get('c')
    return float(price) if price else None


def fetch_daily_candles(symbol: str, days: int) -> Optional[pd.DataFrame]:
    """
    Fetch daily OHLCV candles going back `days` calendar days using yfinance.

    Switched from Finnhub stock_candles() (requires paid API tier) to Yahoo
    Finance via yfinance (free, no API key required). The returned DataFrame
    schema is identical to the previous implementation so all callers are
    unaffected: columns [open, high, low, close, volume, date].

    Returns DataFrame or None on failure / insufficient data.
    """
    try:
        from_date = (datetime.now() - timedelta(days=days)).strftime('%Y-%m-%d')
        to_date   = datetime.now().strftime('%Y-%m-%d')

        ticker_obj = yf.Ticker(symbol)
        raw = ticker_obj.history(
            start=from_date,
            end=to_date,
            interval='1d',
            auto_adjust=True,   # adjusts for splits/dividends automatically
        )

        if raw is None or raw.empty:
            logger.debug(f"{symbol}: yfinance returned no data for the requested window")
            return None

        df = raw[['Open', 'High', 'Low', 'Close', 'Volume']].copy()
        df.index.name = 'date'
        df.columns    = ['open', 'high', 'low', 'close', 'volume']
        df = df.reset_index()

        # yfinance returns timezone-aware DatetimeIndex; strip tz for consistency
        if hasattr(df['date'].dt, 'tz') and df['date'].dt.tz is not None:
            df['date'] = df['date'].dt.tz_localize(None)

        df = df.sort_values('date').reset_index(drop=True)
        return df

    except Exception as exc:
        logger.warning(f"fetch_daily_candles failed for {symbol}: {exc}")
        return None


def fetch_avg_volume(symbol: str, days: int = 30) -> float:
    """
    Calculate 30-day average daily share volume.
    More reliable than a single-day snapshot (v1 bug fix).
    """
    df = fetch_daily_candles(symbol, days=days + 20)
    if df is None or df.empty or 'volume' not in df.columns:
        return 0.0
    return float(df['volume'].tail(days).mean())


# ==============================================================================
# OPTION CHAINS  (CBOE primary -> yfinance fallback; Finnhub optional)
# ==============================================================================
# Every provider returns the SAME structure the screener already expects:
#   [ {'expirationDate': 'YYYY-MM-DD',
#      'options': [ {'type': 'PUT', 'strikePrice': float, 'bid': float, 'ask': float,
#                    'impliedVolatility': float (decimal, 0.35 = 35%), 'openInterest': int,
#                    'greeks': {'delta': float, 'gamma': float, 'theta': float}} ] } ]
# Only PUT contracts are returned (calls are never used by the screener).

class OptionDataUnavailable(RuntimeError):
    """Raised when no configured provider can supply usable option-chain data."""


chain_provider_stats: Counter = Counter()   # which provider answered, per run


def _num(x, default: float = 0.0) -> float:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return default
    return default if v != v else v          # NaN -> default


def _pick(d: Dict, *keys):
    for k in keys:
        if d.get(k) is not None:
            return d[k]
    return None


_OCC_TAIL = re.compile(r'(\d{6})([CP])(\d{8})$')


def _parse_occ(option_symbol):
    """'DIS261218P00100000' -> ('2026-12-18', 'PUT', 100.0); None if not OCC-formatted."""
    m = _OCC_TAIL.search(str(option_symbol or '').strip())
    if not m:
        return None
    ymd, cp, strike = m.groups()
    try:
        expiry = datetime.strptime(ymd, '%y%m%d').strftime('%Y-%m-%d')
    except ValueError:
        return None
    return expiry, ('PUT' if cp == 'P' else 'CALL'), int(strike) / 1000.0


def _chain_is_usable(chain) -> bool:
    """A chain is usable only if puts exist and at least one has both IV and delta."""
    if not chain:
        return False
    puts = [o for b in chain for o in b.get('options', []) if o.get('type') == 'PUT']
    return any(
        (o.get('impliedVolatility') or 0) > 0 and abs((o.get('greeks') or {}).get('delta') or 0) > 0
        for o in puts
    )


@_with_retry_cboe
def _fetch_cboe_raw(symbol: str) -> Optional[Dict]:
    """GET the CBOE delayed-quote JSON for one underlying (whole chain in one call)."""
    url  = CBOE_OPTIONS_URL.format(symbol=symbol.upper())
    resp = requests.get(url, timeout=CBOE_TIMEOUT, headers={'User-Agent': 'Mozilla/5.0'})
    resp.raise_for_status()
    return resp.json()


def _parse_cboe_chain(payload: Optional[Dict]) -> List[Dict]:
    """Convert CBOE's flat contract list into the expiry-bucket structure."""
    options = ((payload or {}).get('data') or {}).get('options') or []
    buckets: Dict[str, List[Dict]] = {}
    for o in options:
        parsed = _parse_occ(o.get('option'))
        if not parsed or parsed[1] != 'PUT':
            continue
        expiry, _, strike = parsed
        buckets.setdefault(expiry, []).append({
            'type':              'PUT',
            'strikePrice':       strike,
            'bid':               _num(o.get('bid')),
            'ask':               _num(o.get('ask')),
            'impliedVolatility': _num(_pick(o, 'iv', 'implied_volatility', 'impliedVolatility')),
            'openInterest':      int(_num(_pick(o, 'open_interest', 'openInterest', 'oi'))),
            'volume':            int(_num(o.get('volume'))),
            'greeks': {
                'delta': _num(o.get('delta')),
                'gamma': _num(o.get('gamma')),
                'theta': _num(o.get('theta')),
            },
        })

    # Guard against percent-style IV (e.g. 35 instead of 0.35)
    ivs = sorted(c['impliedVolatility'] for b in buckets.values() for c in b if c['impliedVolatility'] > 0)
    if ivs and ivs[len(ivs) // 2] > 5:
        for b in buckets.values():
            for c in b:
                c['impliedVolatility'] /= 100.0

    return [{'expirationDate': e, 'options': v} for e, v in sorted(buckets.items())]


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _norm_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def _bs_put_greeks(S: float, K: float, T: float, sigma: float, r: float):
    """
    Black-Scholes put greeks (no dividends). Returns (delta, gamma, theta_per_day)
    or None for invalid inputs. Delta is negative; theta is negative (per calendar day).
    """
    if min(S, K, T, sigma) <= 0:
        return None
    sqT = math.sqrt(T)
    d1  = (math.log(S / K) + (r + 0.5 * sigma ** 2) * T) / (sigma * sqT)
    d2  = d1 - sigma * sqT
    delta = _norm_cdf(d1) - 1.0
    gamma = _norm_pdf(d1) / (S * sigma * sqT)
    theta = (-(S * _norm_pdf(d1) * sigma) / (2.0 * sqT) + r * K * math.exp(-r * T) * _norm_cdf(-d2)) / 365.0
    return delta, gamma, theta


def _fetch_chain_yfinance(symbol: str, spot: Optional[float] = None) -> Optional[List[Dict]]:
    """
    Fallback chain from Yahoo Finance. Only expiries inside the DTE window are pulled
    (one call each). yfinance has no greeks, so they are computed from the quoted IV.
    IV below 1% (typical for stale off-hours quotes) is skipped as unreliable.
    """
    tk = yf.Ticker(symbol)
    # Every Yahoo request goes through the shared throttle gate (a 429 raises YahooRateLimited)
    expiries = ycall(lambda: tk.options, rate_cap=config.YAHOO_CHAIN_RPS) or ()
    if not expiries:
        return None
    if not spot:
        try:
            spot = _num(ycall(lambda: tk.fast_info['last_price'], rate_cap=config.YAHOO_CHAIN_RPS))
        except (YahooRateLimited, YahooThrottled):
            raise
        except Exception:
            spot = 0.0
    if not spot:
        return None

    now, chain = datetime.now(), []
    for exp in expiries:
        exp_dt = datetime.strptime(exp, '%Y-%m-%d')
        if not (MIN_DTE <= (exp_dt - now).days <= MAX_DTE):
            continue
        T = max((exp_dt + timedelta(hours=16) - now).total_seconds(), 3600.0) / (365.0 * 86400.0)
        contracts = []
        for rec in ycall(lambda: tk.option_chain(exp), rate_cap=config.YAHOO_CHAIN_RPS).puts.to_dict('records'):
            strike, iv = _num(rec.get('strike')), _num(rec.get('impliedVolatility'))
            if strike <= 0 or iv < 0.01:
                continue
            g = _bs_put_greeks(spot, strike, T, iv, RISK_FREE_RATE)
            if g is None:
                continue
            contracts.append({
                'type': 'PUT', 'strikePrice': strike,
                'bid': _num(rec.get('bid')), 'ask': _num(rec.get('ask')),
                'impliedVolatility': iv,
                'openInterest': int(_num(rec.get('openInterest'))),
                'volume': int(_num(rec.get('volume'))),
                'greeks': {'delta': g[0], 'gamma': g[1], 'theta': g[2]},
            })
        if contracts:
            chain.append({'expirationDate': exp, 'options': contracts})
    return chain


@_with_retry
def _fetch_chain_finnhub(symbol: str) -> List[Dict]:
    """Original Finnhub /stock/option-chain (premium endpoint; 403 on the current plan)."""
    url  = f"{FINNHUB_BASE_URL}/stock/option-chain?symbol={symbol}&token={FINNHUB_API_KEY}"
    resp = requests.get(url, timeout=15)
    resp.raise_for_status()
    return resp.json().get('data', [])


def _chain_from_provider(provider: str, symbol: str, spot: Optional[float] = None) -> Optional[List[Dict]]:
    """Fetch one provider's chain; returns None unless the result is usable."""
    if provider == 'cboe':
        payload = _fetch_cboe_raw(symbol)
        chain   = _parse_cboe_chain(payload)
        if payload and not _chain_is_usable(chain):
            first = (((payload.get('data') or {}).get('options')) or [{}])[0]
            logger.warning(f"{symbol}: CBOE payload unusable; contract fields seen: {sorted(first.keys())}")
    elif provider == 'yfinance':
        chain = _fetch_chain_yfinance(symbol, spot)
    elif provider == 'finnhub':
        chain = _fetch_chain_finnhub(symbol)
    else:
        raise ValueError(f"Unknown option provider: {provider!r}")
    return chain if _chain_is_usable(chain) else None


_provider_streak: Counter = Counter()      # consecutive failures per provider
_disabled_providers: set = set()           # providers skipped for the rest of the run


def _record_provider_result(provider: str, ok: bool) -> None:
    """Track consecutive failures; disable a provider that keeps failing."""
    if ok:
        _provider_streak[provider] = 0
        return
    _provider_streak[provider] += 1
    if (_provider_streak[provider] >= PROVIDER_MAX_CONSECUTIVE_FAILURES
            and provider not in _disabled_providers):
        _disabled_providers.add(provider)
        logger.warning(
            f"Option provider '{provider}' failed {_provider_streak[provider]} times in a row -- "
            f"skipping it for the rest of this run"
        )


def get_disabled_providers() -> list:
    return sorted(_disabled_providers)


last_chain_throttled = False     # True when the most recent chain fetch was cut short by a Yahoo 429
chain_throttled_count = 0        # chains skipped because of Yahoo 429s (not provider failures)


def fetch_option_chain(symbol: str, spot: Optional[float] = None) -> Optional[List[Dict]]:
    """
    Option chain for `symbol` from OPTION_DATA_PROVIDER, falling back to
    OPTION_FALLBACK_PROVIDER. Returns None if neither supplies usable data
    (including tickers that simply have no listed options).

    A Yahoo 429 is NOT a provider failure: the shared gate pauses, the fetch is retried
    (2 more tries), and if Yahoo still refuses the chain is skipped without counting toward
    the "N failures in a row" rule (see last_chain_throttled). Index symbols (^SPX) use yfinance only.
    """
    global last_chain_throttled, chain_throttled_count
    last_chain_throttled = False
    providers = [OPTION_DATA_PROVIDER]
    if OPTION_FALLBACK_PROVIDER and OPTION_FALLBACK_PROVIDER != OPTION_DATA_PROVIDER:
        providers.append(OPTION_FALLBACK_PROVIDER)
    if symbol.startswith('^'):
        providers = ['yfinance']          # CBOE/Finnhub do not use Yahoo's index naming

    for provider in providers:
        if provider in _disabled_providers:
            continue
        failed, chain, throttled = False, None, False
        for attempt in range(3):
            try:
                chain = _chain_from_provider(provider, symbol, spot)
                # yfinance returning nothing means "no listed options" (neutral);
                # an empty/blocked CBOE or Finnhub response counts as a failure.
                failed = chain is None and provider != 'yfinance'
                break
            except YahooThrottled:
                raise
            except YahooRateLimited:
                throttled = attempt == 2           # the gate already paused every worker
                continue
            except Exception as exc:
                logger.warning(f"{symbol}: option provider '{provider}' error -- {_scrub(exc)}")
                chain, failed = None, True
                break
        if throttled:
            last_chain_throttled = True
            chain_throttled_count += 1
            logger.warning(f"{symbol}: Yahoo kept answering 429 -- chain skipped (not counted as a provider failure)")
            return None
        if chain:
            _record_provider_result(provider, ok=True)
            chain_provider_stats[provider] += 1
            return chain
        if failed:
            _record_provider_result(provider, ok=False)
        logger.debug(f"{symbol}: no usable chain from '{provider}'")
    return None


def preflight_option_provider(ticker: str = PREFLIGHT_TICKER) -> bool:
    """Confirm option data is obtainable (used before the long stock filter and when failures pile up)."""
    chain = fetch_option_chain(ticker)
    if chain:
        puts = sum(len(b['options']) for b in chain)
        logger.info(f"Option-data preflight OK ({ticker}: {puts} puts across {len(chain)} expiries)")
        return True
    logger.error(
        f"Option-data preflight FAILED for {ticker} "
        f"(providers: {OPTION_DATA_PROVIDER} -> {OPTION_FALLBACK_PROVIDER or 'none'})"
    )
    return False


@_with_retry
def fetch_upcoming_earnings(symbol: str, days_ahead: int = 30) -> List[str]:
    """
    Return list of earnings dates within the next `days_ahead` days.
    Empty list means no upcoming earnings in the window.
    """
    from_date = datetime.now().strftime('%Y-%m-%d')
    to_date   = (datetime.now() + timedelta(days=days_ahead)).strftime('%Y-%m-%d')
    result = _client.earnings_calendar(_from=from_date, to=to_date, symbol=symbol)
    events = (result or {}).get('earningsCalendar', [])
    return [e['date'] for e in events if e.get('symbol') == symbol and e.get('date')]


def fetch_hv_series(symbol: str, lookback_days: int = 282, window: int = HV_ROLLING_WINDOW) -> Optional[pd.Series]:
    """
    Compute rolling annualized historical volatility (HV) series.
    Used as IV rank proxy since Finnhub free tier has no historical IV snapshots.

    Method: rolling std of log returns * sqrt(252)
    Returns pd.Series of HV floats or None if insufficient data.
    """
    df = fetch_daily_candles(symbol, days=lookback_days)
    if df is None or len(df) < window + 5:
        return None
    df['log_ret'] = np.log(df['close'] / df['close'].shift(1))
    df['hv']      = df['log_ret'].rolling(window=window).std() * np.sqrt(252)
    hv_series = df['hv'].dropna()
    return hv_series if len(hv_series) >= 20 else None


@_with_retry
def fetch_company_profile(symbol: str) -> Dict:
    """
    Fetch company profile via /stock/profile2.
    Used for sector concentration filter.
    Key field: 'finnhubIndustry' (e.g. 'Technology', 'Healthcare', 'Finance').
    """
    url  = f"{FINNHUB_BASE_URL}/stock/profile2?symbol={symbol}&token={FINNHUB_API_KEY}"
    resp = requests.get(url, timeout=10)
    resp.raise_for_status()
    return resp.json() or {}


@_with_retry
def fetch_recommendation(symbol: str) -> List[Dict]:
    """Analyst recommendation counts by month via /stock/recommendation (newest first).
    Fields (per Finnhub docs, to be confirmed with probe_finnhub_fields.py): strongBuy, buy, hold, sell, strongSell, period."""
    url  = f"{FINNHUB_BASE_URL}/stock/recommendation?symbol={symbol}&token={FINNHUB_API_KEY}"
    resp = requests.get(url, timeout=10)
    resp.raise_for_status()
    data = resp.json()
    return data if isinstance(data, list) else []


@_with_retry
def fetch_basic_financials(symbol: str) -> Dict:
    """/stock/metric?metric=all; only the 52-week high/low fallback is used (keys '52WeekHigh'/'52WeekLow')."""
    url  = f"{FINNHUB_BASE_URL}/stock/metric?symbol={symbol}&metric=all&token={FINNHUB_API_KEY}"
    resp = requests.get(url, timeout=10)
    resp.raise_for_status()
    return (resp.json() or {}).get('metric') or {}


@_with_retry
def fetch_company_news(symbol: str, days_back: int = 7) -> List[Dict]:
    """Fetch recent company news articles for a symbol."""
    from_date = (datetime.now() - timedelta(days=days_back)).strftime('%Y-%m-%d')
    to_date   = datetime.now().strftime('%Y-%m-%d')
    return _client.company_news(symbol, _from=from_date, to=to_date) or []
