#!/usr/bin/env python3
"""
================================================================================
Script Name  : dashboard.py
Purpose      : Local web dashboard for the Daily Stock Screener. Serves
               dashboard.html and a small JSON API: start / stop a scan, live
               status, results, news, log tail, editable settings, and the
               README text and screenshots for the in-page Documentation.
Run          : python dashboard.py            (start_dashboard.bat does this)
               python dashboard.py --check    (exit 0 if already running)
               python dashboard.py --stop     (stop a running dashboard)
               python dashboard.py --no-browser   (do not open the page automatically)
Reach        : http://localhost:5058  or over Tailscale: http://<PC-name-or-IP>:5058
Security     : - Reading is open to anyone who can reach the port (your tailnet).
               - Start / Stop / Save settings: allowed from this PC (a direct
                 localhost request) without a token; from any other device they
                 need DASHBOARD_TOKEN (.env). No token set = remote writes refused.
               - Requests relayed by a proxy (e.g. `tailscale serve`) carry
                 forwarding headers and are treated as REMOTE even though they
                 arrive from 127.0.0.1.
               - POSTs need an X-Dashboard header (blocks cross-site requests).
Dependencies : Python standard library + the screener's own modules. No Flask.
Version      : 1.0 (2026-11-27)
================================================================================
"""

import hmac
import json
import os
import subprocess
import sys
import threading
import time
import webbrowser
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'scripts'))   # modules live in scripts/

import config
import run_state
import settings_schema

BASE_DIR  = config.BASE_DIR
HTML_FILE = os.path.join(BASE_DIR, 'dashboard.html')
README_FILE = os.path.join(BASE_DIR, 'README.md')
DOCS_IMG_DIR = os.path.join(BASE_DIR, 'docs', 'screenshots')
DOCS_IMG_TYPES = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg'}
PID_FILE  = os.path.join(config.RESULTS_DIR, 'dashboard.pid')
MAX_BODY  = 64 * 1024
LOCAL_HOSTS = ('localhost', '127.0.0.1', '[::1]', '::1')
PROXY_HEADERS = ('x-forwarded-for', 'x-forwarded-host', 'forwarded', 'tailscale-user-login', 'x-real-ip')


# ----------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------

def effective_settings() -> dict:
    """config.py defaults + saved overrides, read fresh from disk."""
    base = dict(config.SETTING_DEFAULTS)
    base.update(settings_schema.load_overrides(config.SETTINGS_FILE))
    return base


def effective_status() -> dict:
    """status.json, corrected when the run process died without finishing."""
    st = run_state.read_json(run_state.STATUS_FILE) or {'state': 'idle'}
    lock = run_state.lock_info()
    st['lock'] = bool(lock)
    st['server_epoch'] = time.time()
    if st.get('state') == 'running' and not run_state.pid_alive(int(st.get('pid') or 0)):
        st['state'] = 'interrupted'
        st['message'] = st.get('message') or 'The run process ended without finishing (stopped or crashed).'
    if st.get('state') == 'running' and st.get('started'):
        try:   # keep elapsed live between status writes
            st['elapsed_s'] = round((datetime.now() - datetime.fromisoformat(st['started'])).total_seconds(), 1)
        except ValueError:
            pass
    return st


def tail_log(max_lines: int = 200) -> list:
    path = os.path.join(config.LOG_DIR, f"csp_screener_{datetime.now().strftime('%Y%m%d')}.log")
    try:
        with open(path, 'rb') as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - 96 * 1024))
            data = fh.read().decode('utf-8', errors='replace')
    except OSError:
        return []
    return data.splitlines()[-max_lines:]


def start_scan() -> tuple:
    if run_state.lock_info():
        return 409, {'ok': False, 'error': 'A scan is already running.'}
    os.makedirs(config.LOG_DIR, exist_ok=True)
    env = dict(os.environ, SCREENER_STRATEGY_MODE='both', PYTHONUNBUFFERED='1')
    out = open(os.path.join(config.LOG_DIR, 'dashboard_run.log'), 'a', encoding='utf-8')
    kw = {}
    if os.name == 'nt':
        kw['creationflags'] = 0x00000200 | 0x08000000      # NEW_PROCESS_GROUP | NO_WINDOW
    else:
        kw['start_new_session'] = True
    proc = subprocess.Popen([sys.executable, os.path.join(BASE_DIR, 'main.py')], cwd=BASE_DIR,
                            env=env, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **kw)
    return 202, {'ok': True, 'pid': proc.pid}


def stop_scan() -> tuple:
    lock = run_state.lock_info()
    if not lock:
        return 409, {'ok': False, 'error': 'No scan is running.'}
    pid = int(lock['pid'])
    run_state.stop_process_tree(pid)
    for _ in range(50):
        if not run_state.pid_alive(pid):
            break
        time.sleep(0.1)
    if run_state.pid_alive(pid):
        return 500, {'ok': False, 'error': 'Process did not stop; try again.'}
    st = run_state.read_json(run_state.STATUS_FILE) or {}
    st.update(state='stopped', finished=datetime.now().isoformat(timespec='seconds'),
              message='Stopped from the dashboard. Previous results were kept.')
    run_state._atomic_write(run_state.STATUS_FILE, st)
    try:
        os.remove(run_state.LOCK_FILE)
    except OSError:
        pass
    return 200, {'ok': True}


# ----------------------------------------------------------------------------
# HTTP handler
# ----------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = 'ScreenerDashboard/1.0'

    def log_message(self, fmt, *args):      # keep the console quiet
        pass

    # ---- plumbing
    def _send(self, code: int, body, ctype: str = 'application/json; charset=utf-8') -> None:
        if not isinstance(body, (bytes, bytearray)):
            body = json.dumps(body, default=str).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy',
                         "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                         "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(body)

    def _host_name(self) -> str:
        host = (self.headers.get('Host') or '').strip().lower()
        return host.rsplit(':', 1)[0] if not host.endswith(']') else host

    def _is_direct_local(self) -> bool:
        if self.client_address[0] not in ('127.0.0.1', '::1', '::ffff:127.0.0.1'):
            return False
        if any(h in self.headers for h in PROXY_HEADERS):
            return False                       # relayed (e.g. tailscale serve): treat as remote
        return self._host_name() in LOCAL_HOSTS

    def _write_allowed(self) -> bool:
        """POST authorisation: CSRF guards, then local-or-token."""
        if self.headers.get('X-Dashboard') != '1':
            self._send(400, {'ok': False, 'error': 'Missing X-Dashboard header.'})
            return False
        origin = self.headers.get('Origin')
        if origin and urlparse(origin).netloc.lower() != (self.headers.get('Host') or '').lower():
            self._send(403, {'ok': False, 'error': 'Cross-origin request refused.'})
            return False
        if self._is_direct_local():
            return True
        token = config.DASHBOARD_TOKEN
        supplied = self.headers.get('X-Dashboard-Token', '')
        if token and hmac.compare_digest(supplied.encode(), token.encode()):
            return True
        time.sleep(1.0)                        # slow down guessing
        if not token:
            self._send(403, {'ok': False, 'error': 'Remote changes are disabled: set DASHBOARD_TOKEN in .env on the PC.'})
        else:
            self._send(401, {'ok': False, 'error': 'Token required or incorrect.', 'need_token': True})
        return False

    def _body(self) -> dict:
        try:
            n = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            n = 0
        if n <= 0 or n > MAX_BODY:
            return {}
        try:
            data = json.loads(self.rfile.read(n).decode('utf-8'))
            return data if isinstance(data, dict) else {}
        except ValueError:
            return {}

    # ---- GET
    def do_GET(self) -> None:                  # noqa: N802
        url = urlparse(self.path)
        q = parse_qs(url.query)
        path = url.path
        try:
            if path in ('/', '/index.html'):
                with open(HTML_FILE, 'rb') as fh:
                    return self._send(200, fh.read(), 'text/html; charset=utf-8')
            if path == '/api/status':
                st = effective_status()
                st['write_enabled'] = self._is_direct_local() or bool(config.DASHBOARD_TOKEN)
                st['token_required'] = not self._is_direct_local()
                st['server_time'] = datetime.now().isoformat(timespec='seconds')
                return self._send(200, st)
            if path == '/api/docs':                 # README.md, shown in the in-page Documentation section
                with open(README_FILE, 'r', encoding='utf-8') as fh:
                    return self._send(200, {'text': fh.read()})
            if path.startswith('/docs-img/'):       # README screenshots only (plain file name, png/jpg)
                name = path[len('/docs-img/'):]
                ext = os.path.splitext(name)[1].lower()
                if not name or name != os.path.basename(name) or ext not in DOCS_IMG_TYPES:
                    return self._send(404, {'error': 'Not found'})
                try:
                    with open(os.path.join(DOCS_IMG_DIR, name), 'rb') as fh:
                        return self._send(200, fh.read(), DOCS_IMG_TYPES[ext])
                except OSError:
                    return self._send(404, {'error': 'Not found'})
            if path == '/api/results':
                data = run_state.read_run((q.get('run', ['latest'])[0]))
                return self._send(200, data) if data else self._send(404, {'error': 'No results yet.'})
            if path == '/api/runs':
                return self._send(200, run_state.list_runs())
            if path == '/api/log':
                try:
                    n = max(10, min(500, int(q.get('lines', ['200'])[0])))
                except ValueError:
                    n = 200
                return self._send(200, {'lines': tail_log(n)})
            if path == '/api/settings':
                eff, ov = effective_settings(), settings_schema.load_overrides(config.SETTINGS_FILE)
                eff = dict(eff, OPTION_PHASE_NOT_BEFORE=getattr(config, 'OPTION_PHASE_NOT_BEFORE', ''))   # config-only, shown in the summary
                return self._send(200, {'schema': settings_schema.SCHEMA, 'effective': eff,
                                        'defaults': config.SETTING_DEFAULTS, 'overrides': ov,
                                        'running': bool(run_state.lock_info())})
            self._send(404, {'error': 'Not found'})
        except Exception as exc:               # noqa: BLE001
            self._send(500, {'error': f'{type(exc).__name__}: {exc}'})

    # ---- POST
    def do_POST(self) -> None:                 # noqa: N802
        path = urlparse(self.path).path
        if not self._write_allowed():
            return
        try:
            if path == '/api/start':
                code, body = start_scan()
                return self._send(code, body)
            if path == '/api/stop':
                code, body = stop_scan()
                return self._send(code, body)
            if path == '/api/settings':
                if run_state.lock_info():
                    return self._send(409, {'ok': False, 'errors': ['A scan is running; settings are locked until it ends.']})
                values = self._body().get('values', {})
                clean, errors = settings_schema.validate(values, base=effective_settings())
                if errors:
                    return self._send(400, {'ok': False, 'errors': errors})
                ov = settings_schema.load_overrides(config.SETTINGS_FILE)
                ov.update(clean)
                ov = {k: v for k, v in ov.items() if v != config.SETTING_DEFAULTS.get(k)}   # drop no-op overrides
                settings_schema.save_overrides(config.SETTINGS_FILE, ov)
                return self._send(200, {'ok': True, 'overrides': ov})
            if path == '/api/settings/reset':
                if run_state.lock_info():
                    return self._send(409, {'ok': False, 'errors': ['A scan is running.']})
                try:
                    os.remove(config.SETTINGS_FILE)
                except OSError:
                    pass
                return self._send(200, {'ok': True, 'overrides': {}})
            self._send(404, {'error': 'Not found'})
        except Exception as exc:               # noqa: BLE001
            self._send(500, {'ok': False, 'error': f'{type(exc).__name__}: {exc}'})


# ----------------------------------------------------------------------------
# Process management / entry point
# ----------------------------------------------------------------------------

def _read_pid() -> int:
    try:
        with open(PID_FILE) as fh:
            return int(fh.read().strip())
    except (OSError, ValueError):
        return 0


def main() -> int:
    args = sys.argv[1:]
    if '--check' in args:
        return 0 if run_state.pid_alive(_read_pid()) else 1
    if '--stop' in args:
        pid = _read_pid()
        if run_state.pid_alive(pid):
            run_state.stop_process_tree(pid, tree=False)     # leave a running scan alone
            print(f'Dashboard (PID {pid}) stopped.')
        else:
            print('Dashboard is not running.')
        try:
            os.remove(PID_FILE)
        except OSError:
            pass
        return 0

    if run_state.pid_alive(_read_pid()) and _read_pid() != os.getpid():
        print(f'Dashboard already running (PID {_read_pid()}).')
        return 0
    os.makedirs(config.RESULTS_DIR, exist_ok=True)
    try:
        httpd = ThreadingHTTPServer((config.DASHBOARD_HOST, config.DASHBOARD_PORT), Handler)
    except OSError as exc:
        print(f'Cannot listen on {config.DASHBOARD_HOST}:{config.DASHBOARD_PORT}: {exc}')
        return 1
    httpd.daemon_threads = True
    with open(PID_FILE, 'w') as fh:
        fh.write(str(os.getpid()))
    print(f'Dashboard listening on {config.DASHBOARD_HOST}:{config.DASHBOARD_PORT}  '
          f'(remote writes: {"token required" if config.DASHBOARD_TOKEN else "DISABLED - set DASHBOARD_TOKEN"})')
    try:
        if '--no-browser' not in args:
            host = 'localhost' if config.DASHBOARD_HOST in ('0.0.0.0', '::', '') else config.DASHBOARD_HOST
            url = f'http://{host}:{config.DASHBOARD_PORT}'
            threading.Timer(1.0, lambda: webbrowser.open(url)).start()   # open the page in the default browser
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            os.remove(PID_FILE)
        except OSError:
            pass
    return 0


if __name__ == '__main__':
    sys.exit(main())
