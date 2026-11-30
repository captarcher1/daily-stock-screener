#!/usr/bin/env python3
"""
================================================================================
Script Name  : test_stage1_offline.py
Purpose      : Offline unit tests for the faster stage 1 (stage1.py, yahoo_fetch.py, cache.py)
               and the new exchange multi-select setting. NO network, NO API keys, NO real Yahoo
               or Finnhub calls: Yahoo is replaced by a fake. Nothing is written to results/
               (a temporary folder is used for the caches).

HOW TO RUN (from the project folder, in PowerShell or a terminal):
    python test_scripts\test_stage1_offline.py

WHAT TO EXPECT
    - About 65 lines starting with PASS, then one summary line:
          65 passed, 0 failed
      and exit code 0 (PowerShell: echo $LASTEXITCODE  ->  0).
    - Lines like "Yahoo 429 (#1): pausing all Yahoo calls ..." and "50/50 symbols returned no data
      and the AAPL probe failed ..." are EXPECTED log noise: the tests simulate throttling.
    - Runtime: roughly 10-30 seconds.
    - Any line starting with FAIL (or a final "N failed") means something broke; the line shows the
      test name and the values it saw. Send me that output.

WHAT IT COVERS
    Exchange multi-select validation, type filter counts, metrics math (matches the old HV method),
    stage-1 rules, known-reject reuse rules, the Yahoo gate (pause, burst, abort), same-day cache,
    threshold changes without downloads, 429 recovery, clean abort and resume, silent-throttle
    canary, corrupt cache files, sector and earnings caches, lazy earnings cap, live-price refresh,
    pinned symbols, and the sector/ticker cap exemptions.
Requires     : the project's normal packages (pandas, numpy, yfinance, finnhub-python, python-dotenv).
================================================================================
"""
import os, sys, json, time, math, tempfile, types, logging, shutil
os.environ['FINNHUB_API_KEY'] = 'dummy'
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # project root
sys.path.insert(0, os.path.join(BASE, 'scripts'))
sys.path.insert(0, BASE)
os.chdir(BASE)
import numpy as np, pandas as pd
import yfinance
import config
config.MARKET_CALENDAR_CHECK = 'off'; config.OPTION_PHASE_NOT_BEFORE = ''; config.TICKER_INFO_ENABLED = False   # tests must not depend on today's date/time or the network
TMP = tempfile.mkdtemp()
config.RESULTS_DIR = TMP
config.YAHOO_PAUSE_START_S = 0.05; config.YAHOO_PAUSE_MAX_S = 0.2; config.YAHOO_MAX_PAUSES = 3
config.YAHOO_MAX_RPS = 500; config.YAHOO_WORKERS = 4; config.YAHOO_BATCH_SIZE = 50
config.YAHOO_PROBE_WAIT_MIN = 0
import yahoo_fetch as yfm, cache as cm, stage1, fetchers, filters, screener, settings_schema

PASS = FAIL = 0
def check(name, cond, extra=''):
    global PASS, FAIL
    if cond: PASS += 1; print('PASS', name)
    else: FAIL += 1; print('FAIL', name, extra)

class YFRateLimitError(Exception): pass

def make_hist(sym, price=50.0, vol=2_000_000, trend='up', n=252, seed=None):
    rng = np.random.default_rng(__import__('zlib').crc32(sym.encode()) if seed is None else seed)
    r = rng.normal(0.0004, 0.018, n)
    closes = 100 * np.exp(np.cumsum(r))
    if trend == 'down': closes[-9:] = closes[-10] * np.linspace(1, 0.80, 9)
    else: closes[-9:] = closes[-10] * np.linspace(1.0, 1.02, 9)
    closes = closes * (price / closes[-1])
    idx = pd.bdate_range(end=pd.Timestamp.today().normalize() - pd.Timedelta(days=1), periods=n, tz='America/New_York')
    return pd.DataFrame({'Open': closes, 'High': closes*1.01, 'Low': closes*0.99, 'Close': closes,
                         'Volume': np.full(n, float(vol))}, index=idx)

class World:
    def __init__(self): self.syms = {}; self.calls = 0; self.mode = 'ok'; self.fail_counts = {}; self.silent_all = False; self.always429 = False; self.throttle_until = 0
W = World()
class FakeFast(dict): pass
class FakeTicker:
    def __init__(self, sym): self.sym = sym
    def history(self, start=None, end=None, interval='1d', auto_adjust=True, period=None):
        W.calls += 1
        if W.always429: raise YFRateLimitError('Too Many Requests. Rate limited. Try after a while.')
        if W.silent_all: return pd.DataFrame()
        if time.time() < W.throttle_until:
            raise YFRateLimitError('Too Many Requests. Rate limited.')
        if self.sym == 'AAPL' and self.sym not in W.syms: return make_hist('AAPL')
        spec = W.syms.get(self.sym)
        if not spec: return pd.DataFrame()
        return make_hist(self.sym, **spec)
    @property
    def fast_info(self):
        W.calls += 1
        sp = W.syms.get(self.sym)
        if W.always429: raise YFRateLimitError('429 Too Many Requests')
        if not sp: raise KeyError('last_price')
        return {'last_price': sp.get('spot', sp['price'])}
yfinance.Ticker = FakeTicker

# ---------- schema
spec = settings_schema.BY_KEY['EXCHANGES']
check('multichoice ok', settings_schema.coerce(spec, ['XNAS','XNYS']) == ['XNYS','XNAS'])
for bad in ([], ['XXXX'], 'nope', None):
    try: settings_schema.coerce(spec, bad); check('multichoice rejects %r' % (bad,), False)
    except ValueError: check('multichoice rejects %r' % (bad,), True)
clean, errs = settings_schema.validate({'EXCHANGES': ['XASE'], 'STAGE1_CACHE_ENABLED': False})
check('validate exchanges+cache', clean == {'EXCHANGES': ['XASE'], 'STAGE1_CACHE_ENABLED': False} and not errs, (clean, errs))
check('defaults captured', config.SETTING_DEFAULTS['EXCHANGES'] == ['XNYS','XNAS'])

# ---------- type filter on the user's real distribution
syms = ([{'symbol': f'C{i}', 'type': 'Common Stock'} for i in range(1540)] + [{'symbol': f'P{i}', 'type': 'PUBLIC'} for i in range(479)] +
        [{'symbol': f'F{i}', 'type': 'Closed-End Fund'} for i in range(306)] + [{'symbol': f'A{i}', 'type': 'ADR'} for i in range(178)] +
        [{'symbol': f'R{i}', 'type': 'REIT'} for i in range(147)] + [{'symbol': f'E{i}', 'type': ''} for i in range(81)] +
        [{'symbol': f'T{i}', 'type': 'ETP'} for i in range(80)] + [{'symbol': f'U{i}', 'type': 'Unit'} for i in range(51)] +
        [{'symbol': f'W{i}', 'type': 'Equity WRT'} for i in range(47)] + [{'symbol': f'M{i}', 'type': 'MLP'} for i in range(18)])
kept = stage1.filter_by_type(syms, 'XNYS')
check('type filter XNYS count', len(kept) == 1540+178+147+81+80+18, len(kept))
check('no type setting keeps all', (setattr(config,'ALLOWED_SYMBOL_TYPES',[]) or len(stage1.filter_by_type(syms,'X')) == len(syms)))
config.ALLOWED_SYMBOL_TYPES = ['Common Stock','ADR','REIT','MLP','ETP','']

# ---------- metrics math
df = make_hist('AAA', price=50, vol=1_500_000)
m = yfm.metrics_from_history(df)
exp_sma = round(float(df['Close'].tail(9).mean()), 2)
check('metrics price/sma/vol', abs(m['price']-50) < 1e-6 and m['sma'] == exp_sma and abs(m['avg_vol']-1_500_000) < 1)
d2 = df[['Close','Volume']].copy(); d2.columns=['close','volume']; d2 = d2.reset_index(); d2.columns=['date','close','volume']; d2['date']=d2['date'].dt.tz_localize(None)
d2 = d2[d2['date'] >= pd.Timestamp.now() - pd.Timedelta(days=292)]
old = (fetchers.np.log(d2['close']/d2['close'].shift(1)).rolling(20).std()*np.sqrt(252)).dropna()
check('hv range equals legacy method', abs(m['hv_min']-old.min()) < 1e-3 and abs(m['hv_max']-old.max()) < 1e-3, (m['hv_min'], old.min(), m['hv_max'], old.max()))
check('empty/bad history -> None', yfm.metrics_from_history(pd.DataFrame()) is None)

# ---------- rules and known rejects
good = {'price': 50, 'avg_vol': 2e6, 'sma': 49, 'hv_min': .2, 'hv_max': .6}
check('eval pass', stage1.evaluate_metrics(good) is None)
check('eval price high', stage1.evaluate_metrics({**good,'price': 5000}) == 'price_out_of_range')
check('eval vol low', stage1.evaluate_metrics({**good,'avg_vol': 5e5}) == 'volume_low')
check('eval vol zero', stage1.evaluate_metrics({**good,'avg_vol': 0}) == 'volume_no_data')
check('eval trend', stage1.evaluate_metrics({**good,'sma': 80}) == 'trend_below_sma')
check('eval no sma', stage1.evaluate_metrics({**good,'sma': None}) == 'trend_no_sma_data')
check('eval nd', stage1.evaluate_metrics({'nd': 1}) == 'price_no_data')
check('reject reuse no_data', stage1.reject_still_valid({'reason':'price_no_data'}))
check('reject reuse price far', stage1.reject_still_valid({'reason':'price_out_of_range','value':3000}))
check('reject NOT reused price near', not stage1.reject_still_valid({'reason':'price_out_of_range','value':1300}))
check('reject reuse volume far', stage1.reject_still_valid({'reason':'volume_low','value':1e5}))
check('reject NOT reused volume near', not stage1.reject_still_valid({'reason':'volume_low','value':8e5}))
check('trend never reused', not stage1.reject_still_valid({'reason':'trend_below_sma','value':1}))

# ---------- gate
yfm.reset_gate(); g = yfm.get_gate()
t0 = time.time(); g.report_rate_limited(); g.acquire(); check('gate pauses after 429', time.time()-t0 >= 0.04)
check('gate halves speed', g.rps < g.base_rps)
yfm.reset_gate(); g = yfm.get_gate(); config.YAHOO_PAUSE_START_S = 0.5
g = yfm.YahooGate(500, 0.5, 1.0, 3); g.report_rate_limited(); g.report_rate_limited(); g.report_rate_limited()
check('burst of 429s = one pause', g.pauses == 1 and g.n429 == 3, (g.pauses, g.n429)); config.YAHOO_PAUSE_START_S = 0.05
yfm.reset_gate(); g = yfm.get_gate()
try:
    for _ in range(10):
        time.sleep(0.25); g.report_rate_limited()
    check('gate aborts after max pauses', False)
except yfm.YahooThrottled:
    check('gate aborts after max pauses', g.aborted)
try: g.acquire(); check('aborted gate refuses', False)
except yfm.YahooThrottled: check('aborted gate refuses', True)
check('is_rate_limited variants', yfm.is_rate_limited(YFRateLimitError('x')) and yfm.is_rate_limited(Exception('HTTP 429')) and not yfm.is_rate_limited(Exception('boom')))

# ---------- run_exchange
def mk_universe(n=120):
    W.syms = {}
    lst = []
    for i in range(n):
        s = f'S{i:03d}'
        kind = i % 6
        if kind == 0: W.syms[s] = dict(price=50, vol=2e6)                      # pass
        elif kind == 1: W.syms[s] = dict(price=5000, vol=2e6)                  # price high
        elif kind == 2: W.syms[s] = dict(price=40, vol=1e5)                    # volume low
        elif kind == 3: W.syms[s] = dict(price=40, vol=3e6, trend='down')      # trend
        elif kind == 4: pass                                                    # no data
        else: W.syms[s] = dict(price=30, vol=2e6)                              # pass
        lst.append({'symbol': s, 'type': 'Common Stock'})
    return lst
def fresh(): 
    yfm.reset_gate(); shutil.rmtree(os.path.join(TMP, 'cache'), ignore_errors=True)
config.STAGE1_CACHE_ENABLED = True
U = mk_universe(); fresh(); W.calls = 0
surv, st, info = stage1.run_exchange('XNYS', U)
check('run_exchange survivors', len(surv) == 40, len(surv))
check('run_exchange stats', st['price_out_of_range'] == 20 and st['volume_low'] == 20 and st['trend_below_sma'] == 20 and st['price_no_data'] == 20, dict(st))
check('survivor has hv_range', all(s['hv_range'] for s in surv))
calls1 = W.calls
yfm.reset_gate(); W.calls = 0
surv2, st2, info2 = stage1.run_exchange('XNYS', U)
check('same-day rerun: zero downloads', W.calls == 0 and len(surv2) == 40 and info2['cache_hits'] == 120, (W.calls, info2))
config.MAX_STOCK_PRICE = 40.0; filters.MAX_STOCK_PRICE = 40.0; yfm.reset_gate(); W.calls = 0
surv3, st3, _ = stage1.run_exchange('XNYS', U)
check('threshold change re-evaluates w/o downloads', W.calls == 0 and len(surv3) == 20, (W.calls, len(surv3)))
config.MAX_STOCK_PRICE = 1200.0; filters.MAX_STOCK_PRICE = 1200.0
config.STAGE1_CACHE_ENABLED = False; yfm.reset_gate(); W.calls = 0
stage1.run_exchange('XNYS', U); check('cache toggle off -> downloads again', W.calls >= 100, W.calls)
config.STAGE1_CACHE_ENABLED = True

# next-day known rejects: move cache to yesterday
fresh(); stage1.run_exchange('XNYS', U); 
for f in os.listdir(os.path.join(TMP,'cache')):
    if f.startswith('stage1_'): os.remove(os.path.join(TMP,'cache',f))
yfm.reset_gate(); W.calls = 0
surv4, st4, info4 = stage1.run_exchange('XNYS', U)
check('known rejects skip structural+far rejects next day', info4['known_reject_hits'] >= 40 and W.calls <= 80, (info4, W.calls))
check('next-day survivors identical', len(surv4) == 40)

# transient 429 mid-run: not rejects, retried
fresh(); U = mk_universe(); config.YAHOO_PAUSE_START_S = 0.3; W.throttle_until = time.time() + 0.15
yfm.reset_gate(); W.calls = 0
surv5, st5, info5 = stage1.run_exchange('XNYS', U)
check('429s recovered by retry, none rejected', len(surv5) == 40 and st5['price_no_data'] == 20, (len(surv5), dict(st5)))
check('429s counted separately', yfm.get_gate().n429 >= 1)
W.throttle_until = 0; config.YAHOO_PAUSE_START_S = 0.05

# persistent 429: clean abort, checkpoint saved, resume works
fresh(); U = mk_universe(); yfm.reset_gate(); W.always429 = True
try:
    stage1.run_exchange('XNYS', U); check('persistent 429 aborts', False)
except yfm.YahooThrottled as e:
    check('persistent 429 aborts cleanly', True)
W.always429 = False
# partially cached: simulate by pre-saving half
fresh(); U = mk_universe(); yfm.reset_gate()
store = cm.Stage1Cache('XNYS'); half = {}
for s_ in U[:60]:
    status, mm = yfm.fetch_stage1_metrics(s_['symbol']); half[s_['symbol']] = mm if status == 'ok' else {'nd': 1}
store.save(half); yfm.reset_gate(); W.calls = 0
surv6, _, info6 = stage1.run_exchange('XNYS', U)
check('resume only downloads the missing half', info6['cache_hits'] == 60 and len(surv6) == 40 and W.calls <= 62, (info6, W.calls))

# silent empty frames (version swallows 429): canary treats as throttled, not rejects
fresh(); U = mk_universe(); yfm.reset_gate(); W.silent_all = True
try:
    surv7, st7, _ = stage1.run_exchange('XNYS', U)
    check('silent empties: not recorded as rejects', st7['price_no_data'] == 0, dict(st7))
except yfm.YahooThrottled:
    check('silent empties: aborted not rejected', True)
W.silent_all = False
rj = cm.rejects(); check('no reject entries written during silent outage', len(rj.items) == 0, len(rj.items))

# corrupt cache file is ignored
fresh(); U = mk_universe()
os.makedirs(os.path.join(TMP,'cache'), exist_ok=True)
open(cm.Stage1Cache('XNYS').path,'w').write('{not json')
yfm.reset_gate(); s8,_,_ = stage1.run_exchange('XNYS', U); check('corrupt stage1 cache ignored', len(s8) == 40)

# ---------- sectors / earnings / cap
fetched = []
def fake_profile(sym):
    fetched.append(sym); 
    if sym.endswith('9'): return None
    return {'finnhubIndustry': 'Tech' if int(sym[1:]) % 2 == 0 else 'Health'}
stage1.fetch_company_profile = fake_profile
stocks = [{'symbol': f'S{i:03d}', 'avg_vol': 1e6 + i*1000, 'type': 'Common Stock', 'price': 50, 'sma': 49} for i in range(30)]
stocks += [{'symbol': f'E{i}', 'avg_vol': 5e6 + i, 'type': 'ETP', 'price': 50, 'sma': 49} for i in range(40)]
fresh(); st_s = stage1.assign_sectors(stocks)
check('ETFs get ETF bucket w/o profile calls', st_s['sector_etf'] == 40 and not any(s.startswith('E') for s in fetched))
check('failed profile not cached', st_s['sector_lookup_failed'] == 3 and cm.sectors().get('S009') is None)
fetched.clear(); st_s2 = stage1.assign_sectors(stocks)
check('sector cache hit on rerun (only failures refetched)', set(fetched) == {'S009','S019','S029'} and st_s2['sector_cache_hit'] == 27, (fetched, dict(st_s2)))
ecalls = []
def fake_earn(sym, days_ahead=30):
    ecalls.append(sym)
    n = int(sym[1:]) if sym[0] == 'S' else 0
    if n % 5 == 0: return [(pd.Timestamp.today()+pd.Timedelta(days=10)).strftime('%Y-%m-%d')]
    if n % 7 == 0: return None
    return []
stage1.fetch_upcoming_earnings = fake_earn
config.SECTOR_PRESCAN_TOP_N = 5
kept, cs = stage1.cap_with_earnings([dict(s) for s in stocks])
by = {}
for k in kept: by.setdefault(k['sector'], []).append(k['symbol'])
check('cap: each sector filled to N despite blackouts', all(len(by[k]) == 5 for k in ('Tech','Health','ETF')), {k: len(v) for k, v in by.items()})
check('cap: ETFs skipped earnings', not any(s.startswith('E') for s in ecalls) and cs['earnings_skipped_etf'] == 5)
check('cap: earnings only for candidates near the cap', len(ecalls) < 30, len(ecalls))
check('cap picks highest volume first', by['ETF'][0] == 'E39' and by['Tech'][0] == 'S028' or by['Tech'][0] == 'S026', by)
n_before = len(ecalls); kept2, _ = stage1.cap_with_earnings([dict(s) for s in stocks])
check('earnings cache: rerun makes only uncached lookups', len(ecalls) - n_before < n_before, (len(ecalls)-n_before, n_before))
config.SECTOR_PRESCAN_TOP_N = 0
kept3, _ = stage1.cap_with_earnings([dict(s) for s in stocks]); check('N=0 keeps all that pass earnings', len(kept3) > len(kept))
config.SECTOR_PRESCAN_TOP_N = 25

# ---------- spot refresh
W.syms = {'A': dict(price=50, vol=2e6, spot=51), 'B': dict(price=50, vol=2e6, spot=5000), 'C': dict(price=50, vol=2e6, spot=30),
          'D': dict(price=50, vol=2e6)}
st_in = [{'symbol': 'A','price':50,'sma':49}, {'symbol':'B','price':50,'sma':49}, {'symbol':'C','price':50,'sma':49},
         {'symbol':'D','price':50,'sma':49}, {'symbol':'NOPE','price':20,'sma':19}, {'symbol':'SPY','data_symbol':'D','price':1,'sma':None,'pinned':True}]
yfm.reset_gate(); out, ss = stage1.refresh_spots(st_in)
names = [o['symbol'] for o in out]
check('spot: refreshed ok', next(o for o in out if o['symbol']=='A')['price'] == 51)
check('spot: out-of-range dropped', 'B' not in names and ss['spot_price_out_of_range'] == 1)
check('spot: trend break dropped', 'C' not in names and ss['spot_trend_fail'] == 1)
check('spot: failure keeps last close flagged stale', next(o for o in out if o['symbol']=='NOPE')['price_stale'] and ss['spot_refresh_failed'] == 1)
check('spot: pinned never dropped', 'SPY' in names)

# ---------- pinned
W.syms = {'SPY': dict(price=600, vol=5e7), '^SPX': dict(price=6800, vol=0), '^XSP': dict(price=680, vol=0)}
yfm.reset_gate(); pins = stage1.pinned_stocks()
check('pinned: SPY, SPX, XSP (SPXW shares SPX chain)', [p['symbol'] for p in pins] == ['SPY','SPX','XSP'] and [p['data_symbol'] for p in pins][1:] == ['^SPX','^XSP'], [(p['symbol'], p.get('data_symbol')) for p in pins])
check('pinned: ETF sector, no earnings, flagged', all(p['sector']=='ETF' and p['earnings']==[] and p['pinned'] for p in pins))

# ---------- caps exempt pinned
rows = pd.DataFrame({'Ticker': ['A','B','C','D','SPY','SPX'], 'Sector': ['ETF']*6})
config_cap = screener.MAX_SECTOR_CONCENTRATION
out_df = screener._apply_sector_cap(rows)
check('sector cap: 3 ETF slots + all pinned', list(out_df['Ticker']) == ['A','B','C','SPY','SPX'] or set(out_df['Ticker']) == {'A','B','C','SPY','SPX'}, list(out_df['Ticker']))
screener.MAX_FINAL_TICKERS = 2
out2 = screener._apply_ticker_cap(rows); check('ticker cap exempts pinned', set(out2['Ticker']) == {'A','B','SPY','SPX'}, list(out2['Ticker']))
screener.MAX_FINAL_TICKERS = 0
check('news skips index symbols', screener._news_tickers(['SPY','SPX','XSP','SPXW','AAPL']) == ['SPY','AAPL'])

print(f'\n{PASS} passed, {FAIL} failed')
sys.exit(1 if FAIL else 0)
