#!/usr/bin/env python3
"""
================================================================================
Script Name  : run_state.py
Purpose      : Shared run state for the dashboard: live status.json, single-run
               lock file, phase timers, result payload (latest.json + run history),
               and process helpers used to stop a run.
Notes        : All status calls are no-ops until begin_run() is called, so the
               screener modules work unchanged when imported elsewhere (tests).
Files (in config.RESULTS_DIR):
    status.json   live progress (written atomically, throttled)
    run.lock      {"pid", "started"} while a run is active
    latest.json   payload of the last finished run
    runs/         archive of recent runs (config.DASHBOARD_KEEP_RUNS kept)
Author       : Pranay Srivastava
Version      : 1.0 (2026-11-27)
================================================================================
"""

import json
import os
import signal
import subprocess
import sys
import time
from datetime import datetime
from typing import Any, Dict, Optional

import config

RESULTS_DIR = config.RESULTS_DIR
STATUS_FILE = os.path.join(RESULTS_DIR, 'status.json')
LOCK_FILE   = os.path.join(RESULTS_DIR, 'run.lock')
LATEST_FILE = os.path.join(RESULTS_DIR, 'latest.json')
RUNS_DIR    = os.path.join(RESULTS_DIR, 'runs')

PHASES = ['preflight', 'universe', 'waiting', 'options', 'output']

_state: Dict[str, Any] = {}
_active = False
_last_write = 0.0
_phase_started: Dict[str, float] = {}


# ----------------------------------------------------------------------------
# Small helpers
# ----------------------------------------------------------------------------

def _now_iso() -> str:
    return datetime.now().isoformat(timespec='seconds')


def _atomic_write(path: str, data: Any) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(data, fh, default=str)
    os.replace(tmp, path)


def read_json(path: str) -> Optional[Dict]:
    try:
        with open(path, 'r', encoding='utf-8') as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def pid_alive(pid: int) -> bool:
    """True if a process with this PID exists. (os.kill(pid, 0) is NOT safe on Windows.)"""
    if not pid or pid <= 0:
        return False
    if os.name == 'nt':
        import ctypes
        k32 = ctypes.windll.kernel32
        handle = k32.OpenProcess(0x1000, False, pid)        # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        ok = k32.GetExitCodeProcess(handle, ctypes.byref(code))
        k32.CloseHandle(handle)
        return bool(ok) and code.value == 259               # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # A zombie child still "exists"; treat it as dead
    try:
        with open(f'/proc/{pid}/stat') as fh:
            return fh.read().split(')')[-1].split()[0] != 'Z'
    except OSError:
        return True


def stop_process_tree(pid: int, tree: bool = True) -> bool:
    """Terminate a process (and its children when tree=True). Returns True if a kill was attempted."""
    if not pid_alive(pid):
        return False
    if os.name == 'nt':
        subprocess.run(['taskkill', '/PID', str(pid)] + (['/T'] if tree else []) + ['/F'],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
    else:
        try:
            if tree:
                os.killpg(os.getpgid(pid), signal.SIGTERM)
            else:
                os.kill(pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            os.kill(pid, signal.SIGTERM)
    return True


# ----------------------------------------------------------------------------
# Lock (one run at a time)
# ----------------------------------------------------------------------------

def lock_info() -> Optional[Dict]:
    info = read_json(LOCK_FILE)
    if info and pid_alive(int(info.get('pid', 0))):
        return info
    return None


def acquire_lock() -> bool:
    if lock_info():
        return False
    _atomic_write(LOCK_FILE, {'pid': os.getpid(), 'started': _now_iso()})
    return True


def release_lock() -> None:
    info = read_json(LOCK_FILE)
    if info and int(info.get('pid', 0)) == os.getpid():
        try:
            os.remove(LOCK_FILE)
        except OSError:
            pass


# ----------------------------------------------------------------------------
# Live status
# ----------------------------------------------------------------------------

def is_active() -> bool:
    return _active


def begin_run(settings_snapshot: Optional[Dict] = None) -> None:
    global _active, _state, _last_write, _phase_started
    _active = True
    _phase_started = {}
    _state = {
        'state': 'running', 'pid': os.getpid(), 'started': _now_iso(), 'finished': None,
        'phase': 'preflight', 'phase_t0': time.time(), 'phase_done': 0, 'phase_total': 0, 'phase_label': '',
        'timings': {}, 'metrics': {}, 'providers': {}, 'message': '',
        'settings': settings_snapshot or {},
        '_t0': time.time(),
    }
    _phase_started['preflight'] = time.time()
    _last_write = 0.0
    _flush(force=True)


def _public() -> Dict:
    out = {k: v for k, v in _state.items() if not k.startswith('_')}
    out['elapsed_s'] = round(time.time() - _state.get('_t0', time.time()), 1)
    return out


def _flush(force: bool = False) -> None:
    global _last_write
    if not _active:
        return
    if not force and time.time() - _last_write < 1.0:
        return
    _last_write = time.time()
    try:
        _atomic_write(STATUS_FILE, _public())
    except OSError:
        pass                      # status is best-effort; never break a run over it


def snapshot() -> Dict:
    """Current public state (also usable after end_run for the results payload)."""
    return _public()


def set_phase(name: str, total: int = 0, label: str = '') -> None:
    """Switch phase; closes the timer of the previous phase."""
    if not _active:
        return
    prev = _state.get('phase')
    if prev and prev in _phase_started and prev != name:
        _state['timings'][f'{prev}_s'] = round(
            _state['timings'].get(f'{prev}_s', 0) + time.time() - _phase_started[prev], 1)
    _phase_started[name] = time.time()
    _state.update(phase=name, phase_done=0, phase_total=total, phase_label=label, phase_t0=time.time())
    _flush(force=True)


def tick(done: int, total: Optional[int] = None, label: str = '') -> None:
    if not _active:
        return
    _state['phase_done'] = done
    if total is not None:
        _state['phase_total'] = total
    if label:
        _state['phase_label'] = label
    _flush()


def set_wait(target_epoch: float, target_label: str) -> None:
    """Enter the 'waiting' phase (option phase held until target_epoch). The dashboard counts down
    from wait_target using the server clock; phase_done/phase_total drive the progress bar."""
    if not _active:
        return
    _state['wait_target'] = target_epoch
    _state['wait_target_label'] = target_label
    set_phase('waiting', total=max(1, int(target_epoch - time.time())), label=f'until {target_label}')


def end_wait() -> None:
    """Leave the waiting state (the next set_phase closes the 'waiting' timer)."""
    if _active:
        _state.pop('wait_target', None)
        _state.pop('wait_target_label', None)
        _flush(force=True)


def sub_phase(total: int, label: str) -> None:
    """Start a new progress bar inside the current phase: resets done/total/label and the ETA
    clock, keeps the phase's own timer running (its elapsed time so far is banked)."""
    if not _active:
        return
    ph = _state.get('phase')
    if ph:
        pause_phase_timer(ph)
    _state.update(phase_done=0, phase_total=total, phase_label=label, phase_t0=time.time())
    _flush(force=True)


def pause_phase_timer(name: str) -> None:
    """Close a phase timer without switching phase (used when phases interleave)."""
    if _active and name in _phase_started:
        _state['timings'][f'{name}_s'] = round(
            _state['timings'].get(f'{name}_s', 0) + time.time() - _phase_started[name], 1)
        _phase_started[name] = time.time()


def add_metrics(**kw: Any) -> None:
    if not _active:
        return
    _state['metrics'].update(kw)
    _flush()


def set_providers(**kw: Any) -> None:
    if _active:
        _state['providers'].update(kw)
        _flush()


_extra: Dict[str, Any] = {}


def set_extra(key: str, value: Any) -> None:
    """Hand data (e.g. the news dict) from the screener to main.py; works even when inactive."""
    _extra[key] = value


def get_extra(key: str, default: Any = None) -> Any:
    return _extra.get(key, default)


def message(text: str) -> None:
    if _active:
        _state['message'] = text
        _flush()


def _close_timers() -> None:
    cur = _state.get('phase')
    if cur and cur in _phase_started:
        _state['timings'][f'{cur}_s'] = round(
            _state['timings'].get(f'{cur}_s', 0) + time.time() - _phase_started[cur], 1)
        _phase_started.pop(cur, None)
    _state['timings']['total_s'] = round(time.time() - _state['_t0'], 1)


def end_run(state: str, message_text: str = '') -> None:
    """state: 'done' | 'no_results' | 'failed' | 'stopped'."""
    global _active
    if not _active:
        return
    _close_timers()
    _state.update(state=state, finished=_now_iso(), phase='finished')
    if message_text:
        _state['message'] = message_text
    _flush(force=True)
    _active = False


# ----------------------------------------------------------------------------
# Results payload
# ----------------------------------------------------------------------------

def write_results(payload: Dict, keep: int = config.DASHBOARD_KEEP_RUNS) -> str:
    """Write latest.json and archive a copy; prune old archives. Returns the run id."""
    run_id = datetime.now().strftime('%Y%m%d_%H%M%S')
    payload = dict(payload, run_id=run_id)
    _atomic_write(LATEST_FILE, payload)
    _atomic_write(os.path.join(RUNS_DIR, f'{run_id}.json'), payload)
    try:
        files = sorted(f for f in os.listdir(RUNS_DIR) if f.endswith('.json'))
        for old in files[:-keep]:
            os.remove(os.path.join(RUNS_DIR, old))
    except OSError:
        pass
    return run_id


def list_runs() -> list:
    try:
        files = sorted((f for f in os.listdir(RUNS_DIR) if f.endswith('.json')), reverse=True)
    except OSError:
        return []
    runs = []
    for f in files:
        data = read_json(os.path.join(RUNS_DIR, f)) or {}
        m = data.get('metrics', {})
        runs.append({'id': f[:-5], 'started': data.get('started'),
                     'final_tickers': m.get('final_tickers'), 'total_s': (data.get('timings') or {}).get('total_s')})
    return runs


def read_run(run_id: str) -> Optional[Dict]:
    if run_id in ('', 'latest'):
        return read_json(LATEST_FILE)
    if not run_id.replace('_', '').isdigit():       # path-traversal guard: digits and '_' only
        return None
    return read_json(os.path.join(RUNS_DIR, f'{run_id}.json'))
