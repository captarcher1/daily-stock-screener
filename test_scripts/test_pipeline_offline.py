#!/usr/bin/env python3
"""
================================================================================
Script Name  : test_pipeline_offline.py
Purpose      : Offline END-TO-END test of run_screener() with the new stage 1: fake Yahoo (prices,
               history, option chains), fake Finnhub sector/earnings. NO network, NO API keys.
               Nothing is written to results/ (a temporary folder is used).

HOW TO RUN (from the project folder, in PowerShell or a terminal):
    python test_scripts\test_pipeline_offline.py

WHAT TO EXPECT
    - 21 lines starting with PASS, then:   21 passed, 0 failed     (exit code 0).
    - A line "tickers: [...]" listing the tickers in the result (about 7: a few NY*/NQ* test stocks,
      ETFA, and the pinned SPY, SPX, XSP). The exact stock names can vary; SPY/SPX/XSP and ETFA
      should be present.
    - Log lines about Yahoo 429 / "Yahoo throttling stopped the option scan" are EXPECTED: the test
      simulates throttling during the option phase.
    - Runtime: roughly 10-30 seconds.
    - Any FAIL line shows the check name and the values it saw.

WHAT IT COVERS
    Type filter (a PUBLIC symbol is never downloaded), stage-1 cache files, ETF bucket, pinned symbols
    shown as SPX/XSP (not ^SPX), spreads produced, a same-day re-run with zero stage-1 downloads,
    IV rank from the stage-1 HV range, Yahoo 429 pause-and-retry in option chains, index chains using
    yfinance only, and a clean partial result when Yahoo stays throttled during the option scan.
    Also: a closed-market day (stop / warm_cache / run behaviors) and the held option phase (no option
    scan starts before the target time).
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
from collections import Counter
from datetime import datetime, timedelta

PASS = FAIL = 0
def check(name, cond, extra=''):
    global PASS, FAIL
    if cond: PASS += 1; print('PASS', name)
    else: FAIL += 1; print('FAIL', name, extra)

class YFRateLimitError(Exception): pass

def make_hist(sym, price=50.0, vol=2_000_000, trend='up', n=252, seed=None):
    rng = np.random.default_rng(abs(hash(sym)) % 2**32 if seed is None else seed)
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


# ---- option-chain capable fake
from math import erf, sqrt, exp, log
def N(x): return 0.5*(1+erf(x/sqrt(2)))
def bs_put(S,K,T,sig,r=0.045):
    d1=(log(S/K)+(r+.5*sig*sig)*T)/(sig*sqrt(T)); d2=d1-sig*sqrt(T)
    return K*exp(-r*T)*N(-d2)-S*N(-d1)
HIST_CALLS = Counter(); CHAIN_CALLS = Counter()
_orig_hist = FakeTicker.history
def counted_hist(self, *a, **k):
    HIST_CALLS[self.sym] += 1
    return _orig_hist(self, *a, **k)
FakeTicker.history = counted_hist
def _exps():
    out=[]
    for d in (21, 35):
        x=datetime.now()+timedelta(days=d); out.append(x.strftime('%Y-%m-%d'))
    return tuple(out)
def _options(self):
    if self.sym not in W.syms: return ()
    return _exps()
class Chain: 
    def __init__(self, puts): self.puts=puts
def _option_chain(self, exp):
    CHAIN_CALLS[self.sym]+=1
    if time.time() < W.throttle_until or W.always429: raise YFRateLimitError('Too Many Requests')
    sp=W.syms[self.sym]; p=sp['price']; m=yfm.metrics_from_history(make_hist(self.sym, **{k:v for k,v in sp.items() if k in ('price','vol','trend')}))
    iv=(m['hv_min']+m['hv_max'])/2
    T=max((datetime.strptime(exp,'%Y-%m-%d')-datetime.now()).days,1)/365
    step=5.0
    ks=sorted({round(p*f/step)*step for f in np.arange(0.70,1.0,0.0125)})
    rows=[]
    for k in ks:
        th=bs_put(p,k,T,iv); rows.append({'strike':k,'bid':round(th*0.97,2),'ask':round(th*1.03,2)+0.01,'impliedVolatility':iv,'openInterest':5000,'volume':100})
    return Chain(pd.DataFrame(rows))
FakeTicker.options = property(_options); FakeTicker.option_chain = _option_chain
fetchers.OPTION_FALLBACK_PROVIDER = ''

# ---- world
W.syms = {'AAPL': dict(price=150, vol=5e7)}
def mk(sym, **kw): W.syms[sym]=kw
for i in range(6): mk(f'NY{i}', price=150, vol=3e6+i)
for i in range(3): mk(f'NQ{i}', price=160, vol=4e6+i)
mk('ETFA', price=150, vol=9e6); mk('SPY', price=600, vol=5e7); mk('^SPX', price=6800, vol=0); mk('^XSP', price=680, vol=0)
lists = {'XNYS': [{'symbol': f'NY{i}', 'type': 'Common Stock'} for i in range(6)] + [{'symbol':'ETFA','type':'ETP'}, {'symbol':'PREF','type':'PUBLIC'}, {'symbol':'FUNDX','type':''}],
         'XNAS': [{'symbol': f'NQ{i}', 'type': 'Common Stock'} for i in range(3)] + [{'symbol':'SPY','type':'ETP'}]}
screener.fetch_symbols = lambda ex: list(lists[ex])
stage1.fetch_company_profile = lambda s: {'finnhubIndustry': 'Tech' if s.startswith('NY') else 'Health'}
stage1.fetch_upcoming_earnings = lambda s, days_ahead=30: []
screener.export_news = lambda tickers, output_dir=None: {}
config.SECTOR_PRESCAN_TOP_N = 25
screener.SECTOR_PRESCAN_TOP_N = 25

def run():
    yfm.reset_gate(); fetchers._provider_streak.clear(); fetchers._disabled_providers.clear()
    HIST_CALLS.clear(); CHAIN_CALLS.clear()
    return screener.run_screener()

df = run()
check('e2e: produced rows', df is not None and len(df) > 0, 0 if df is None else len(df))
tick = set(df['Ticker']) if len(df) else set()
print('tickers:', sorted(tick))
check('e2e: regular stocks scanned', any(t.startswith('NY') for t in tick) and any(t.startswith('NQ') for t in tick), tick)
check('e2e: ETF bucket label', set(df.loc[df['Ticker']=='ETFA','Sector']) <= {'ETF'} and 'ETFA' in tick, tick)
check('e2e: pinned shown with display names (no ^)', not any(t.startswith('^') for t in tick) and {'SPY','SPX','XSP'} <= tick, tick)
check('e2e: PUBLIC type never downloaded', HIST_CALLS['PREF'] == 0 and HIST_CALLS['FUNDX'] >= 1)
check('e2e: stage-1 cache files written', len([f for f in os.listdir(os.path.join(TMP,'cache')) if f.startswith('stage1_')]) == 2)
check('e2e: spread rows exist', 'CS_Net_Credit' in df.columns and df['CS_Net_Credit'].notna().any())
first_hist = sum(HIST_CALLS.values())

df2 = run()
second_hist = sum(HIST_CALLS.values())
print('history calls run1/run2:', first_hist, second_hist, dict(HIST_CALLS))
check('e2e rerun: no stage-1 downloads (only AAPL probe + pinned metrics)', all(HIST_CALLS[s] == 0 for s in ('NY0','NQ0','ETFA','FUNDX')) and second_hist < 12, second_hist)
check('e2e rerun: same tickers', set(df2['Ticker']) == tick)
check('e2e: IV rank from stage-1 HV range (no per-ticker history in option phase)', HIST_CALLS['NY0'] == 0)

# legacy backend must still import/run its path structure (smoke: attribute exists)
check('legacy path kept', hasattr(screener, '_filter_stocks'))

# ---- chain throttle behavior
fetchers._provider_streak.clear(); fetchers._disabled_providers.clear(); yfm.reset_gate()
config.YAHOO_PAUSE_START_S = 0.3; yfm.reset_gate(); W.throttle_until = time.time() + 0.1
ch = fetchers.fetch_option_chain('NY0', spot=150)
check('chain: pause then success', ch is not None and fetchers.last_chain_throttled is False)
W.throttle_until = 0; config.YAHOO_PAUSE_START_S = 0.05; yfm.reset_gate(); W.always429 = True
before = dict(fetchers._provider_streak); n0 = fetchers.chain_throttled_count
try:
    r = fetchers.fetch_option_chain('NY0', spot=150)
    check('chain: persistent 429 -> skipped, flagged, no provider failure', r is None and fetchers.last_chain_throttled and fetchers.chain_throttled_count == n0+1 and dict(fetchers._provider_streak) == before)
except yfm.YahooThrottled:
    check('chain: persistent 429 -> clean YahooThrottled (pause budget exhausted)', True)
W.always429 = False
check('index chain uses yfinance only', fetchers.fetch_option_chain('^SPX', spot=6800) is not None)

# ---- option scan stops cleanly when Yahoo stays throttled
yfm.reset_gate(); fetchers._provider_streak.clear()
orig = screener._screen_options
def boom(stock, stats=None):
    if stock['symbol'] == 'NQ1': raise yfm.YahooThrottled('test')
    return orig(stock, stats)
screener._screen_options = boom
df3 = run()
check('option scan keeps earlier results when throttled', df3 is not None and len(df3) > 0)
screener._screen_options = orig


# ---- market clock integration: closed day, and the held option phase
import market_clock
today_et = market_clock.now_market().date().isoformat()
config.MARKET_CALENDAR_CHECK = 'on'; config.EXTRA_MARKET_CLOSED_DATES = [today_et]
config.MARKET_CLOSED_BEHAVIOR = 'stop'
try:
    run(); check('closed day + stop: raises MarketClosed', False)
except market_clock.MarketClosed as exc:
    check('closed day + stop: raises MarketClosed before any Yahoo call', sum(HIST_CALLS.values()) == 0 and sum(CHAIN_CALLS.values()) == 0, dict(HIST_CALLS))
    check('closed day message names the next trading day', 'Next trading day' in str(exc), str(exc))
config.MARKET_CLOSED_BEHAVIOR = 'warm_cache'
try:
    run(); check('closed day + warm_cache: raises MarketClosed', False)
except market_clock.MarketClosed as exc:
    check('closed day + warm_cache: stage 1 ran, no option chains', sum(v for k, v in CHAIN_CALLS.items() if k != 'AAPL') == 0 and 'caches' in str(exc), (dict(CHAIN_CALLS), str(exc)))   # AAPL = the option preflight
config.MARKET_CLOSED_BEHAVIOR = 'run'
dfc = run()
check('closed day + run: scans anyway', dfc is not None and len(dfc) > 0)
config.MARKET_CALENDAR_CHECK = 'off'; config.EXTRA_MARKET_CLOSED_DATES = []; config.MARKET_CLOSED_BEHAVIOR = 'stop'

# held option phase: no chain request may happen before the target
first_chain = []
_orig_so = screener._screen_options
def stamp(stock, stats=None):
    if not first_chain: first_chain.append(time.time())
    return _orig_so(stock, stats)
screener._screen_options = stamp
tgt = [0.0]
_orig_plan = market_clock.plan_wait
def fake_plan(now_fn=None):
    tgt[0] = time.time() + 1.5
    return {'action': 'wait', 'target': tgt[0], 'remaining_s': 1.5, 'label': '09:45 ET'}
market_clock.plan_wait = fake_plan
dfw = run()
market_clock.plan_wait = _orig_plan
screener._screen_options = _orig_so
check('wait: first option scan starts only after the target time', first_chain and first_chain[0] >= tgt[0] - 0.01, (first_chain, tgt))
check('wait: results unaffected', dfw is not None and len(dfw) > 0)

print(f'\n{PASS} passed, {FAIL} failed'); sys.exit(1 if FAIL else 0)
