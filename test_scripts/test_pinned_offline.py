#!/usr/bin/env python3
"""
================================================================================
Script Name  : test_pinned_offline.py
Purpose      : Offline tests for "SPX/SPY always show strikes" (added 2026-12-18):
               pinned symbols ignore the IV-rank gate, fall back to the closest contracts when
               nothing meets every rule, and flag those rows in Relaxed_Note.
               NO network, NO API keys: the option chain and IV rank are fakes.
               The rule thresholds are pinned to the config.py defaults below, so dashboard
               overrides (results/settings_override.json) do not change the outcome.
HOW TO RUN   : python test_scripts\\test_pinned_offline.py   (expect "N passed, 0 failed", under 5 s)
================================================================================
"""
import os, sys, logging
from collections import Counter
from datetime import datetime, timedelta
os.environ['FINNHUB_API_KEY'] = 'dummy'
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # project root
sys.path.insert(0, os.path.join(BASE, 'scripts'))
sys.path.insert(0, BASE); os.chdir(BASE)
logging.disable(logging.CRITICAL)
import config, filters, spreads, screener

# Default rule values (same as config.py), set on every module that imported them by name
RULES = dict(DELTA_MIN=0.15, DELTA_MAX=0.30, THETA_MIN=0.05, GAMMA_MAX=0.05, MIN_OPEN_INTEREST=1000,
             MAX_BID_ASK_SPREAD_PCT=0.20, IV_RANK_MIN=40, IV_RANK_MAX=60, MIN_DTE=14, MAX_DTE=45,
             SPREAD_WIDTH_MIN=5.0, SPREAD_WIDTH_MAX=25.0, MIN_SPREAD_RETURN_ON_RISK=0.10,
             LONG_LEG_MIN_OI=1000, LONG_LEG_MAX_BID_ASK_PCT=0.20, LONG_LEG_REQUIRE_BID=True,
             SPREAD_CREDIT_BASIS='natural', PINNED_ALWAYS_SHOW=True, PINNED_RELAXED_MAX_ROWS=3)
for mod in (config, filters, spreads, screener):
    for k, v in RULES.items():
        if hasattr(mod, k) or mod is config:
            setattr(mod, k, v)

P = F = 0
def check(name, cond, extra=''):
    global P, F
    if cond: P += 1; print('PASS', name)
    else: F += 1; print('FAIL', name, extra)

# ---- fake chain: SPY at 600, puts 540-590, two expiries inside 14-45 DTE and one outside
DELTAS = {590: .40, 585: .33, 580: .27, 575: .22, 570: .18, 565: .14, 560: .11, 555: .08, 550: .06, 545: .05, 540: .04}
def exp(days): return (datetime.now() + timedelta(days=days)).strftime('%Y-%m-%d')

def chain(oi=5000, theta=0.08):
    out = []
    for d in (22, 36, 70):
        opts = []
        for k, dl in DELTAS.items():
            mid = dl * 20
            opts.append({'type': 'PUT', 'strikePrice': float(k), 'bid': round(mid - .05, 2), 'ask': round(mid + .05, 2),
                         'openInterest': oi, 'impliedVolatility': .18,
                         'greeks': {'delta': -dl, 'theta': -theta, 'gamma': .01}})
        out.append({'expirationDate': exp(d), 'options': opts})
    return out

STATE = {}
screener.fetch_option_chain = lambda sym, spot=None: STATE['chain']
screener.compute_iv_rank = lambda sym, iv, hv_range=None: STATE['ivr']
screener._get_atm_iv = lambda price, ch: .18

def scan(pinned=True, ivr=50, **kw):
    STATE['chain'] = chain(**kw); STATE['ivr'] = ivr
    stock = {'symbol': 'SPY', 'price': 600.0, 'sma': 595.0, 'avg_vol': 5e7, 'sector': 'ETF',
             'earnings': [], 'hv_range': (0.1, 0.3), 'pinned': pinned}
    stats = Counter()
    rows, ok = screener._screen_options(stock, stats)
    return rows, stats

# 1. normal day: IV rank in range, everything passes -> strict rows, no notes
rows, st = scan(ivr=50)
check('strict: rows found', len(rows) > 0, len(rows))
check('strict: no Relaxed_Note', all(r['Relaxed_Note'] == '' for r in rows))
check('strict: spreads attached', any(r.get('CS_Net_Credit') is not None for r in rows))
check('strict: DTE window kept (70-day expiry excluded)', all(14 <= r['DTE'] <= 45 for r in rows))

# 2. non-pinned ticker with IV rank out of range -> skipped, as before
rows, st = scan(pinned=False, ivr=30)
check('non-pinned: IV rank gate still applies', rows == [] and st['iv_rank_out_of_range'] == 1)

# 3. pinned, IV rank out of range -> scanned anyway, every row flagged with the IV rank
rows, st = scan(ivr=31)
check('pinned: IV rank waived', len(rows) > 0 and st['iv_rank_waived_pinned'] == 1)
check('pinned: IV rank note on every row', all(r['Relaxed_Note'].startswith('IV rank 31 (rule 40-60)') for r in rows),
      rows[0]['Relaxed_Note'] if rows else '')
check('pinned: deltas still 0.15-0.30', all(.15 <= r['Delta'] <= .30 for r in rows))

# 4. pinned, nothing meets every rule (OI too low everywhere) -> closest contracts
rows, st = scan(oi=100)
check('fallback: one row per expiry, max 3', len(rows) == 2, len(rows))
check('fallback: delta inside the range', all(.15 <= r['Delta'] <= .30 for r in rows), [r['Delta'] for r in rows])
check('fallback: note names the OI miss', all('OI 100 < 1,000' in r['Relaxed_Note'] for r in rows),
      [r['Relaxed_Note'] for r in rows])
check('fallback: relaxed spread attached', all(r.get('CS_Net_Credit') is not None for r in rows))
check('fallback: spread note names the long-leg miss', all('long leg OI 100' in r['Relaxed_Note'] for r in rows))
check('fallback: spread width 5-25', all(5 <= r['CS_Width'] <= 25 for r in rows))

# 5. pinned, delta range unreachable (all deltas outside) -> nearest delta chosen
saved = dict(DELTAS); DELTAS.clear(); DELTAS.update({590: .45, 585: .40, 560: .11, 555: .08})
rows, st = scan()
check('fallback: nearest delta picked (0.11 is 0.04 away vs 0.40 at 0.10)', rows and all(r['Delta'] == .11 for r in rows),
      [r['Delta'] for r in rows])
check('fallback: delta miss noted', rows and all('delta 0.11' in r['Relaxed_Note'] for r in rows))
DELTAS.clear(); DELTAS.update(saved)

# 6. pinned, strict puts but no strict spread (ROR floor too high) -> relaxed spreads added
spreads.MIN_SPREAD_RETURN_ON_RISK = 0.90
rows, st = scan()
with_cs = [r for r in rows if r.get('CS_Net_Credit') is not None]
check('spread fallback: 1-3 relaxed spreads', 1 <= len(with_cs) <= 3, len(with_cs))
check('spread fallback: ROR miss noted', all('ROR' in r['Relaxed_Note'] and '< 90%' in r['Relaxed_Note'] for r in with_cs),
      [r['Relaxed_Note'] for r in with_cs])
check('spread fallback: puts without spread stay unflagged',
      all(r['Relaxed_Note'] == '' for r in rows if r.get('CS_Net_Credit') is None))
spreads.MIN_SPREAD_RETURN_ON_RISK = 0.10

# 7. switch off -> old behavior
config.PINNED_ALWAYS_SHOW = False
rows, st = scan(ivr=31)
check('switch off: pinned follows the IV rank gate', rows == [])
rows, st = scan(oi=100)
check('switch off: no fallback rows', rows == [])
config.PINNED_ALWAYS_SHOW = True

# 8. strict spread search unchanged by the new code path
sp = spreads.find_best_spread({'strike': 575.0, 'premium': 4.4, 'bid': 4.35}, chain()[0])
check('find_best_spread strict: no misses', sp is not None and sp['rules_missed'] == [])

print(f'\n{P} passed, {F} failed')
sys.exit(1 if F else 0)
