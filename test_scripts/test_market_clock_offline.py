#!/usr/bin/env python3
"""
================================================================================
Script Name  : test_market_clock_offline.py
Purpose      : Offline test of the NYSE calendar, the 9:45 ET option-phase gate, the run-state
               'waiting' fields and the dashboard countdown wiring. NO network, NO API keys.
               Nothing is written to results/ (a temporary folder is used).

HOW TO RUN (from the project folder, in PowerShell or a terminal):
    python test_scripts\test_market_clock_offline.py

WHAT TO EXPECT
    - Lines starting with PASS, then:   <N> passed, 0 failed     (exit code 0).
      N is printed at the end; expect 40 or more.
    - It never depends on today's date or time (a fake clock is used).
    - On Windows, if you see "Time zone data ... is not available", run:
          python -m pip install tzdata
    - Runtime: about 1 second.

WHAT IT COVERS
    NYSE holidays 2026 and 2027 equal the lists published on nyse.com (checked 2026-11-28),
    observed-holiday rules, Good Friday/Easter, EXTRA_MARKET_CLOSED_DATES, the closed-day message,
    HH:MM parsing, the wait plan (before / after / disabled / too far away), DST correctness,
    a clock that jumps (PC sleep), the run-state 'waiting' status fields, and the dashboard
    countdown markup. See test_pipeline_offline.py for the end-to-end wait test.
================================================================================
"""
import os, sys, tempfile, json
os.environ['FINNHUB_API_KEY'] = 'dummy'
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # project root
sys.path.insert(0, os.path.join(BASE, 'scripts'))
sys.path.insert(0, BASE); os.chdir(BASE)
from datetime import date, datetime, timezone
import config
TMP = tempfile.mkdtemp(); config.RESULTS_DIR = TMP
import market_clock as mc
import run_state

PASS = FAIL = 0
def check(name, cond, extra=''):
    global PASS, FAIL
    if cond: PASS += 1; print('PASS', name)
    else: FAIL += 1; print('FAIL', name, extra)

D = date.fromisoformat
# ---- calendar vs nyse.com
h26 = {d.isoformat() for d in mc.nyse_holidays(2026)}
h27 = {d.isoformat() for d in mc.nyse_holidays(2027)}
check('2026 holidays match nyse.com', h26 == {'2026-01-01','2026-01-19','2026-02-16','2026-04-03','2026-05-25','2026-06-19','2026-07-03','2026-09-07','2026-11-26','2026-12-25'}, sorted(h26))
check('2027 holidays match nyse.com', h27 == {'2027-01-01','2027-01-18','2027-02-15','2027-03-26','2027-05-31','2027-06-18','2027-07-05','2027-09-06','2027-11-25','2027-12-24'}, sorted(h27))
check('Easter 2024/2026/2027', (mc._easter(2024), mc._easter(2026), mc._easter(2027)) == (D('2024-03-31'), D('2026-04-05'), D('2027-03-28')))
check('Jan 1 on a Saturday is not observed on the Friday (Dec 31 2027 open)', mc.is_trading_day(D('2027-12-31')))
check('Sunday holiday moves to Monday (Christmas 2022 -> Dec 26)', not mc.is_trading_day(D('2022-12-26')))
check('Juneteenth not applied before 2022', mc.is_trading_day(D('2021-06-18')) and not mc.is_trading_day(D('2022-06-20')))
check('weekend closed', mc.closed_reason(D('2026-11-28')) == 'Saturday' and mc.closed_reason(D('2026-11-29')) == 'Sunday')
check('normal day open', mc.is_trading_day(D('2026-11-30')))
check('Black Friday 2026 is open (early close only)', mc.is_trading_day(D('2026-11-27')))
check('next trading day skips weekend', mc.next_trading_day(D('2026-11-27')) == D('2026-11-30'))
check('next trading day skips holiday weekend', mc.next_trading_day(D('2026-12-24')) == D('2026-12-28'))
config.EXTRA_MARKET_CLOSED_DATES = ['2026-12-01', 'not-a-date']
check('EXTRA_MARKET_CLOSED_DATES honored, bad entries ignored', not mc.is_trading_day(D('2026-12-01')) and mc.is_trading_day(D('2026-12-02')))
config.EXTRA_MARKET_CLOSED_DATES = []

# ---- fake clock helpers (epoch seconds from a New York wall time)
from zoneinfo import ZoneInfo
NY = ZoneInfo('America/New_York')
def ep(s): return datetime.fromisoformat(s).replace(tzinfo=NY).timestamp()

config.MARKET_CALENDAR_CHECK = 'on'
ok, msg = mc.check_today(lambda: ep('2026-11-28 09:00'))
check('check_today: Saturday is closed with message', (not ok) and 'Saturday' in msg and 'Mon 2026-11-30' in msg, msg)
ok, msg = mc.check_today(lambda: ep('2026-11-26 09:00'))
check('check_today: Thanksgiving closed', (not ok) and 'Thanksgiving' in msg, msg)
ok, msg = mc.check_today(lambda: ep('2026-11-30 09:00'))
check('check_today: Monday open', ok and msg == '')
config.MARKET_CALENDAR_CHECK = 'off'
check('check_today: calendar check off = always open', mc.check_today(lambda: ep('2026-11-28 09:00'))[0])
config.MARKET_CALENDAR_CHECK = 'on'
check('late-evening ET date is the ET date, not UTC (Fri 20:30 ET = Sat UTC)', mc.check_today(lambda: ep('2026-11-27 20:30'))[0])

# ---- HH:MM parsing
check('parse 09:45', mc.parse_hhmm('09:45') == (9, 45) and mc.parse_hhmm(' 9:05 ') == (9, 5))
check('parse empty = disabled', mc.parse_hhmm('') is None and mc.parse_hhmm(None) is None)
for bad in ('25:00', '9:75', 'abc', '945', '09:45:00'):
    try: mc.parse_hhmm(bad); check(f'parse rejects {bad!r}', False)
    except ValueError: check(f'parse rejects {bad!r}', True)

# ---- wait plan
config.OPTION_PHASE_NOT_BEFORE = '09:45'; config.OPTION_WAIT_MAX_HOURS = 5
p = mc.plan_wait(lambda: ep('2026-11-30 09:00'))
check('plan: 9:00 -> wait 45 min', p['action'] == 'wait' and abs(p['remaining_s'] - 2700) < 1 and p['label'] == '09:45 ET', p)
p = mc.plan_wait(lambda: ep('2026-11-30 09:45:00'))
check('plan: exactly 9:45 -> no wait', p['action'] == 'none')
p = mc.plan_wait(lambda: ep('2026-11-30 10:20'))
check('plan: after 9:45 -> no wait', p['action'] == 'none')
p = mc.plan_wait(lambda: ep('2026-11-30 03:00'))
check('plan: 6h45m away (> cap) -> skip_too_long', p['action'] == 'skip_too_long', p)
p = mc.plan_wait(lambda: ep('2026-11-30 04:50'))
check('plan: 4h55m away (< cap) -> wait', p['action'] == 'wait', p)
config.OPTION_PHASE_NOT_BEFORE = ''
check('plan: disabled -> none', mc.plan_wait(lambda: ep('2026-11-30 09:00'))['action'] == 'none')
config.OPTION_PHASE_NOT_BEFORE = '09:45'

# ---- DST: 9:45 ET is 14:45 UTC in winter and 13:45 UTC in summer
t_w = datetime.fromtimestamp(mc.target_epoch(lambda: ep('2026-11-30 09:00')), timezone.utc)
t_s = datetime.fromtimestamp(mc.target_epoch(lambda: ep('2026-03-09 09:00')), timezone.utc)
check('DST: winter target = 14:45 UTC', (t_w.hour, t_w.minute) == (14, 45), t_w)
check('DST: summer target = 13:45 UTC', (t_s.hour, t_s.minute) == (13, 45), t_s)
# DST change day itself (Sunday 2026-11-01 01:30 EDT/EST ambiguity does not matter at 09:45; Monday after is plain)
p = mc.plan_wait(lambda: ep('2026-11-02 09:00'))
check('plan right after fall-back is still 45 min', abs(p['remaining_s'] - 2700) < 1, p)

# ---- wait loop with a fake clock
class Clock:
    def __init__(self, t): self.t = t; self.sleeps = []
    def now(self): return self.t
    def sleep(self, s): self.sleeps.append(s); self.t += s
c = Clock(1000.0); ticks = []
waited = mc.wait_for_target(1060.0, tick=lambda e, t: ticks.append((e, t)), now_fn=c.now, sleep=c.sleep, slice_s=5)
check('wait loop: reaches the target, never overshoots by more than a slice', 60 <= waited <= 65, waited)
check('wait loop: heartbeat every slice', len(ticks) >= 11 and ticks[0][1] == 60.0, ticks[:2])
check('wait loop: elapsed in tick never exceeds total', all(e <= t for e, t in ticks))
c = Clock(1000.0)
def jump(s):                       # PC slept: the clock leaps far past the target during one sleep
    c.t += 3600
w2 = mc.wait_for_target(1060.0, now_fn=c.now, sleep=jump)
check('wait loop: survives a clock jump (PC sleep) and returns at once', w2 >= 3600 and c.t == 1000.0 + 3600)
c = Clock(2000.0)
check('wait loop: target in the past returns immediately', mc.wait_for_target(1000.0, now_fn=c.now, sleep=c.sleep) == 0.0 and c.sleeps == [])

# ---- run_state waiting fields
run_state.begin_run({})
run_state.set_phase('universe', total=10, label='x')
run_state.set_wait(__import__('time').time() + 100, '09:45 ET')
st = run_state.read_json(run_state.STATUS_FILE)
check('status: phase waiting with target + label', st['phase'] == 'waiting' and st['wait_target_label'] == '09:45 ET' and st['wait_target'] > 0, st)
check('status: server can read wait_target as a number', isinstance(st['wait_target'], (int, float)))
check('status: waiting is a known phase', 'waiting' in run_state.PHASES)
run_state.tick(30, 100)
run_state.end_wait()
st = run_state.read_json(run_state.STATUS_FILE)
check('status: end_wait clears the target', 'wait_target' not in st)
run_state.set_phase('options', total=5, label='x')
st = run_state.read_json(run_state.STATUS_FILE)
check("status: 'waiting_s' timing banked when the phase changes", 'waiting_s' in st['timings'], st['timings'])
run_state.end_run('done')
run_state._active = False

# ---- yahoo gate: separate chain rate
import yahoo_fetch as yf
import time as _t
config.YAHOO_MAX_RPS = 50.0; config.YAHOO_CHAIN_RPS = 5.0
yf.reset_gate(); g = yf.get_gate()
t0 = _t.time()
for _ in range(6): g.acquire(5.0)
dt = _t.time() - t0
check('chain rate cap spaces calls (~0.2 s apart, 5 calls >= 0.7 s)', dt >= 0.7, dt)
t0 = _t.time()
for _ in range(6): g.acquire()
check('default rate stays fast (50 rps)', _t.time() - t0 < 0.5)
g.rps = g.base_rps / 2
t0 = _t.time(); g.acquire(5.0); g.acquire(5.0)
check('after a 429 the chain rate is slowed by the same factor', _t.time() - t0 >= 0.3, _t.time() - t0)

# ---- dashboard markup
html = open(os.path.join(BASE, 'dashboard.html'), encoding='utf-8').read()
for needle in ('id="waitBox"', "['waiting','Waiting for open']", 'function renderWait', 'wait_target', 'Waited for the open', 'OPTION_PHASE_NOT_BEFORE'):
    check(f'dashboard.html contains {needle}', needle in html)

print(f'\n{PASS} passed, {FAIL} failed'); sys.exit(1 if FAIL else 0)
