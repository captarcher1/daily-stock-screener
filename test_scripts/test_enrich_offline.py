#!/usr/bin/env python3
"""
================================================================================
Script Name  : test_enrich_offline.py
Purpose      : Offline tests for the dashboard "ticker snapshot" data (enrich.py, the extra fields
               captured with the live-price refresh, and the latest.json payload). NO network,
               NO API keys; Finnhub and Yahoo are replaced by fakes; caches go to a temp folder.
HOW TO RUN   : python test_scripts\test_enrich_offline.py     (expect "N passed, 0 failed", runtime under 10 s)
================================================================================
"""
import os, sys, tempfile, shutil, logging
os.environ['FINNHUB_API_KEY'] = 'dummy'
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # project root
sys.path.insert(0, os.path.join(BASE, 'scripts'))
sys.path.insert(0, BASE); os.chdir(BASE)
import pandas as pd
import config
config.TICKER_INFO_ENABLED = True
TMP = tempfile.mkdtemp(prefix='enrich_test_'); config.RESULTS_DIR = TMP
logging.disable(logging.CRITICAL)
import yahoo_fetch as yfm, fetchers, enrich, stage1, main

P = F = 0
def check(name, cond, extra=''):
    global P, F
    if cond: P += 1; print('PASS', name)
    else: F += 1; print('FAIL', name, extra)

# ---- analyst_summary
check('analyst: buy majority', enrich.analyst_summary([{'strongBuy': 10, 'buy': 8, 'hold': 5, 'sell': 1, 'strongSell': 0, 'period': '2026-11-01'}])['label'] == 'Buy')
check('analyst: hold majority', enrich.analyst_summary([{'strongBuy': 1, 'buy': 2, 'hold': 9, 'sell': 1, 'strongSell': 0}])['label'] == 'Hold')
check('analyst: sell majority', enrich.analyst_summary([{'strongBuy': 0, 'buy': 1, 'hold': 2, 'sell': 5, 'strongSell': 3}])['label'] == 'Sell')
check('analyst: counts', enrich.analyst_summary([{'strongBuy': 2, 'buy': 3, 'hold': 4, 'sell': 1, 'strongSell': 1}])['buy'] == 5)
check('analyst: empty -> None', enrich.analyst_summary([]) is None and enrich.analyst_summary(None) is None)
check('analyst: all zero -> None', enrich.analyst_summary([{'buy': 0}]) is None)

# ---- fetch_spot extras (fake yfinance: previous_close must never be read)
class FI:
    def __init__(self, d): self.d = d; self.touched = []
    def __getitem__(self, k):
        self.touched.append(k)
        if k not in self.d: raise KeyError(k)
        return self.d[k]
fis = {}
class FT:
    def __init__(self, sym):
        self.fast_info = fis.setdefault(sym, FI({'last_price': 101.5, 'last_volume': 2_500_000, 'year_high': 120.0,
                                                  'year_low': 80.0, 'three_month_average_volume': 4_000_000}))
yfm.yf.Ticker = FT
yfm.reset_gate(); yfm.QUOTE_EXTRAS.clear()
st_, px = yfm.fetch_spot('AAA')
check('spot: price ok', st_ == 'ok' and px == 101.5)
check('spot: extras captured', yfm.QUOTE_EXTRAS['AAA'] == {'volume': 2500000.0, 'hi52': 120.0, 'lo52': 80.0, 'avg_vol_3m': 4000000.0}, yfm.QUOTE_EXTRAS.get('AAA'))
check('spot: previous_close never touched', 'previous_close' not in fis['AAA'].touched and 'regular_market_previous_close' not in fis['AAA'].touched)
fis['BBB'] = FI({'last_price': 50.0})
st_, px = yfm.fetch_spot('BBB')
check('spot: missing extras tolerated', st_ == 'ok' and yfm.QUOTE_EXTRAS['BBB'] == {})

# ---- refresh_spots attaches quote to the stock
stocks = [{'symbol': 'AAA', 'price': 100.0, 'avg_vol': 1e6, 'sma': 90.0, 'type': 'Common Stock', 'exchange': 'XNAS', 'name': 'Alpha Inc'}]
config.MIN_STOCK_PRICE = 1 if hasattr(config, 'MIN_STOCK_PRICE') else None
kept, _ = stage1.refresh_spots(stocks)
check('refresh: quote attached', kept and kept[0].get('quote', {}).get('volume') == 2500000.0, kept)
check('refresh: close kept', kept and kept[0].get('price_close') == 100.0 and kept[0]['price'] == 101.5)

# ---- build_info with fake Finnhub
calls = {'profile': 0, 'rec': 0, 'metric': 0}
def fake_profile(sym): calls['profile'] += 1; return {'name': 'Alpha Corp', 'marketCapitalization': 1500.0, 'exchange': 'NASDAQ'}
def fake_rec(sym): calls['rec'] += 1; return [{'strongBuy': 5, 'buy': 5, 'hold': 2, 'sell': 0, 'strongSell': 0, 'period': '2026-11-01'}]
def fake_metric(sym): calls['metric'] += 1; return {'52WeekHigh': 130.0, '52WeekLow': 70.0, '3MonthAverageTradingVolume': 45.287}
fetchers.fetch_company_profile, fetchers.fetch_recommendation, fetchers.fetch_basic_financials = fake_profile, fake_rec, fake_metric

scan = [
  {'symbol': 'AAA', 'price': 101.5, 'price_close': 100.0, 'type': 'Common Stock', 'exchange': 'XNAS', 'name': 'Alpha Inc',
   'quote': {'volume': 2.5e6, 'hi52': 120.0, 'lo52': 80.0, 'avg_vol_3m': 4e6}},
  {'symbol': 'QQQ', 'price': 650.0, 'price_close': 640.0, 'type': 'ETP', 'exchange': 'XNAS', 'name': 'Invesco QQQ Trust',
   'quote': {'volume': 1e6, 'hi52': 700.0, 'lo52': 500.0, 'avg_vol_3m': 3e7}},
  {'symbol': 'SPX', 'data_symbol': '^SPX', 'price': 6000.0, 'price_close': 5990.0, 'type': 'ETP', 'exchange': 'PINNED', 'pinned': True, 'quote': {}},
  {'symbol': 'STL', 'price': 20.0, 'price_close': 20.0, 'price_stale': True, 'type': 'Common Stock', 'exchange': 'XNYS', 'name': 'Stale Co', 'quote': {}},
]
info = enrich.build_info(['AAA', 'QQQ', 'SPX', 'STL', 'ZZZ'], scan)
a = info['AAA']
check('info: change math', a['change'] == 1.5 and a['change_pct'] == 1.5, a)
check('info: stock fields', a['name'] == 'Alpha Inc' and a['exchange'] == 'Nasdaq' and a['volume'] == 2.5e6 and a['avg_vol_3m'] == 4e6)
check('info: 52wk from quote, no metric call for AAA', a['hi52'] == 120.0 and a['lo52'] == 80.0)
check('info: market cap USD (millions x 1e6)', a['market_cap'] == 1.5e9, a['market_cap'])
check('info: analyst summary', a['analyst']['label'] == 'Buy' and a['analyst']['n'] == 12)
q = info['QQQ']
check('info: ETF analyst N/A, no market cap', q['analyst'] == 'N/A' and q['market_cap'] is None and q['etf'] is True)
check('info: pinned treated as ETF', info['SPX']['analyst'] == 'N/A' and info['SPX']['etf'] is True)
check('info: no profile/rec calls for ETFs', calls['profile'] == 2 and calls['rec'] == 2, calls)   # AAA + STL only
check('info: Finnhub 52wk fallback used when missing', info['STL']['hi52'] == 130.0 and info['STL']['lo52'] == 70.0 and calls['metric'] >= 2, calls)
check('info: stale price -> no change', info['STL']['change'] is None and info['STL']['change_pct'] is None)
check('info: Finnhub 3M avg volume fallback (millions -> shares)', info['STL']['avg_vol_3m'] == 45287000, info['STL']['avg_vol_3m'])
check('info: Yahoo avg volume wins when present', info['AAA']['avg_vol_3m'] == 4e6)
check('info: unknown ticker skipped', 'ZZZ' not in info)
check('info: exchange label for NYSE', info['STL']['exchange'] == 'NYSE')

before = dict(calls)
info2 = enrich.build_info(['AAA'], scan)
check('info: second run served from cache (no new profile/analyst calls)', calls['profile'] == before['profile'] and calls['rec'] == before['rec'], calls)

# ---- failures are soft
def boom(sym): raise RuntimeError('boom')
def none_fn(sym): return None
fetchers.fetch_company_profile, fetchers.fetch_recommendation, fetchers.fetch_basic_financials = none_fn, none_fn, none_fn
for f in os.listdir(os.path.join(TMP, 'cache')) if os.path.isdir(os.path.join(TMP, 'cache')) else []:
    os.remove(os.path.join(TMP, 'cache', f))
import cache as cm
info3 = enrich.build_info(['AAA'], [dict(scan[0], quote={})])
check('soft: all lookups None -> values None, no crash', info3['AAA']['market_cap'] is None and info3['AAA']['analyst'] is None and info3['AAA']['hi52'] is None, info3)
fetchers.fetch_company_profile = boom
info4 = enrich.build_info(['AAA', 'QQQ'], scan)
check('soft: one ticker raising does not stop others', 'QQQ' in info4 and 'AAA' not in info4, list(info4))

# ---- payload carries info
df = pd.DataFrame([{'Ticker': 'AAA', 'Sector': 'Technology', 'Price': 101.5, 'SMA9': 99.0, 'Avg_Vol': 1000000, 'Premium': 1.2,
                    'CS_Net_Credit': 1.1, 'CS_Return_On_Risk_Pct': 25.0, 'CS_POP_Pct': 70.0, 'Strike': 95.0, 'Expiry': '2026-12-19'}])
pl = main.build_payload(df, {'AAA': []}, {'AAA': a, 'OTHER': a})
check('payload: info only for listed tickers', list(pl['info'].keys()) == ['AAA'] and pl['info']['AAA']['name'] == 'Alpha Inc')
check('payload: works without info (old callers)', main.build_payload(df, {'AAA': []})['info'] == {})

shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{P} passed, {F} failed")
sys.exit(1 if F else 0)
