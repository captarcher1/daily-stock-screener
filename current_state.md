# current_state.md — Daily Stock Screener savepoint

**Saved:** 2026-11-28 ~16:00 ET (supersedes the 2026-11-27 savepoint)
**Project folder:** `C:\Users\prana\OneDrive\Personal-Documents\My-Projects\outputs\trading\Daily_Stock_Screener`

## 1. Status at a glance
- BUILT and offline-tested (NOT run live): everything from 2026-11-27 PLUS the 9:45 ET option-phase wait, NYSE calendar check, dashboard countdown and `YAHOO_CHAIN_RPS`.
- Offline test results (sandbox): `test_stage1_offline.py` 65/0, `test_pipeline_offline.py` 21/0, `test_market_clock_offline.py` 52/0, plus a browser check of the countdown (desktop + mobile, no JS errors).
- BLOCKED: Yahoo still throttles this PC (`benchmark_quotes.py --probe` → 429 on 2026-11-28 ~14:40). No live run or benchmark possible yet.

## 2. What was added on 2026-11-28
- `market_clock.py` (new): NYSE holidays computed from rules (2026/2027 verified against nyse.com), weekends, `EXTRA_MARKET_CLOSED_DATES`, ET time zone handling, wait plan and wait loop (re-reads the real clock every 5 s; survives PC sleep/DST).
- `config.py`: `OPTION_PHASE_NOT_BEFORE='09:45'`, `MARKET_TZ`, `OPTION_WAIT_MAX_HOURS=5`, `MARKET_CALENDAR_CHECK='on'`, `MARKET_CLOSED_BEHAVIOR='stop'` ('stop' | 'warm_cache' | 'run'), `EXTRA_MARKET_CLOSED_DATES=[]`, `YAHOO_CHAIN_RPS=3.0` (config-only; same value as before, so no behavior change until tuned).
- `screener.py`: calendar check at start; `_hold_option_phase()` after stage 1 + pre-cap, before the live-price refresh; closed day raises `MarketClosed`.
- `main.py`: `MarketClosed` ends the run as `no_results` with the message; previous `latest.json` is NOT overwritten.
- `run_state.py`: `waiting` phase, `set_wait()` / `end_wait()`, status fields `wait_target`, `wait_target_label`.
- `yahoo_fetch.py` / `fetchers.py`: `ycall(fn, rate_cap)`; chain/spot calls use `YAHOO_CHAIN_RPS`, scaled by the same 429 slow-down factor.
- `dashboard.html` / `dashboard.py`: countdown box ("N candidates ready. Option chains refresh at 09:45 ET" + big mm:ss, ticks in the browser), "Waiting for open" step, "Waited for the open" card, summary shows "options after 09:45 ET", `no_results` message banner.
- `run_scheduler.bat`: tz-data check; `requirements.txt`: `tzdata` on Windows; README updated.
- Backups of touched files: `backup/<name>_20261128.<ext>` (earlier ones `_20261127`).

## 2b. Update 2026-11-28 evening
- Yahoo block CLEARED (probe OK after upgrading yfinance; raw HTTP test returned 200). Cause unknown (time, upgrade or fresh cookie). It may return.
- Environment unified: all three `.bat` files now use `.venv\Scripts\python.exe` and clear `PYTHONPATH` (backups `backup/*_20261128.bat`). `.venv` rebuilt in place (OneDrive paused) with uv; yfinance 1.8.0 (the version whose code I checked). A uv venv has no pip: install with `uv pip install --python .venv\Scripts\python.exe -r requirements.txt`.
- Next: run the 3 tests in the venv, then `python benchmark_quotes.py --skip-finnhub` (may re-trigger a block), set `YAHOO_MAX_RPS` / `YAHOO_CHAIN_RPS` from the result. Optional: Alpaca stage-1 fallback (not built; awaiting "go").

## 3. Your to-do
1. Run all three tests on your PC: `python test_stage1_offline.py` (65/0), `python test_pipeline_offline.py` (21/0), `python test_market_clock_offline.py` (52/0). On Windows first: `python -m pip install tzdata` if the clock test reports missing time zone data.
2. When Yahoo clears: ONE `python benchmark_quotes.py --probe` (try a phone hotspot to test whether the block is IP-based; don't loop). Then the real benchmarks; tune `YAHOO_MAX_RPS` / `YAHOO_CHAIN_RPS`.
3. Task Scheduler: weekday 9:00 AM trigger for `run_scheduler.bat` (Wake-the-PC option untested). Consider a weekend warm-up run with `MARKET_CLOSED_BEHAVIOR='warm_cache'` (set it back to 'stop' afterwards) to fill the sector cache (~36 min cold).
4. First live run: check log lines `type filter:`, `stage 1:`, "Holding the option phase until 09:45 ET", "Waited N min".
5. Security: rotate the Finnhub key; redact `csp_screener_20260925.log` and `csp_screener_20261126.log` (key in plain text). Never share `.env`.

## 4. Caveats (unverified)
- Yahoo option-quote delay (maybe ~15 min); a 9:45 scan may show ~9:30 quotes. Compare bid/ask with your broker; consider 10:00.
- Option phase time unmeasured: with 3 req/s and ~5 requests/ticker it could take ~22 min for ~830 tickers (estimate).
- Cold first run may pass 9:45 (then no wait). Early closes (1 pm) not modelled. Unscheduled closures need `EXTRA_MARKET_CLOSED_DATES`.
- Live Yahoo behavior, `^SPX`/`^XSP`/SPXW chains, Finnhub `type` meanings (inferred), yfinance 0.2.54 internals (`yf.shared._ERRORS`), Windows scheduler: all untested.
- yfinance upgrade could help with blocking (unverified); if you upgrade, rerun all tests.

## 5. Resume prompt
> "Resume from current_state.md. Yahoo status: <cleared / still blocked>. Test results: <paste>."

## 2026-11-29 update: UI redesign + news pager
- News pager: top 5, "More (n)" adds 5, "Collapse" always paired (disabled at 5 shown; More disabled when all shown).
- Redesign (CSS-only, no functional change): light = plain white + cool blue accent; dark = slate; hover/lift states on buttons, cards, rows, funnel, news; system font stack, tabular numerals.
- Backup of the pre-redesign file: backup/dashboard_20261129_preredesign.html (restore by copying it over dashboard.html).
- Not yet done: README note; hover-to-open candidate detail (would need JS); mock canvas still shows old Paper palette.

## 2026-11-29 (later): top-5 pager, click-to-filter news, zebra rows, Ticker snapshot table
- Dashboard: 5 ticker cards per column + More(n)/Collapse; clicking a card header or a trade line filters the news (checkbox still selects for the tray); zebra rows; new collapsible, filterable, sortable "Ticker snapshot" table (no P/E, no PEG).
- Backend: enrich.py (new). Reused from the scan: price at the post-09:45 refresh, prev close, volume / 52-wk hi-lo / 3M avg volume (same Yahoo fast_info read, no extra request), name + exchange (Finnhub symbol list). New Finnhub calls for final tickers only, cached: profile (market cap, 14 d), recommendation (2 d); /stock/metric only as 52-wk fallback. ETFs/pinned: analyst = N/A. Switch: config.TICKER_INFO_ENABLED.
- Analyst column was included (Phase C item) because ETF "N/A" was requested; Finnhub /stock/recommendation + profile2 marketCapitalization field names are UNVERIFIED -> run probe_finnhub_fields.py.
- Backups: backup/*_20261129b.* (pre-change .py/.html). Tests: test_enrich_offline.py (29), others unchanged and passing in sandbox.
- Next: user runs all 4 offline tests + probe; first live Monday run; check logs line "Ticker info table: ...".
- 2026-11-29: enrich.py now falls back to Finnhub 3MonthAverageTradingVolume (millions -> shares) when Yahoo's 3M avg volume is missing (same single /stock/metric call as the 52-wk fallback). test_enrich_offline.py = 31 tests. Backups: backup/*_20261129c.py. Probe confirmed Finnhub fields (profile2 name/marketCapitalization, recommendation counts, 52WeekHigh/Low). Next: Monday live run.

## 2026-11-30: UI pass after the first live run
- First live run OK (under 90 min; second run faster from the cached ticker universe).
- Dashboard: Screener Results (was Ticker snapshot) now above Candidates; intro renamed "How does it work?"; new subtitle; quote box has prev/next arrows; settings groups reordered (Stock filters, Scope and counts first); flow arrows and icons on phase chips; hourglass on Start and pill while running, Done state after; back-to-top button. Backup: backup/dashboard_20261130.html.

## 2026-11-30 - folder reorganization
- Modules moved to scripts/, tests to test_scripts/; main.py, dashboard.py, dashboard.html, .bat files stay in the root.
- config.BASE_DIR = project root (parent of scripts/); .env loaded from the root. main.py and dashboard.py add scripts/ to sys.path.
- dashboard.py opens the page in the default browser on start (--no-browser to skip; run_scheduler.bat passes it).
- Pre-move copies: backup/pre_scripts_move_20261130/

## 2026-11-30 - data/ folder
- Excel output is now data/pcs_csp_screener Results_<yyyymmddhhmmss>.xlsx (new file every run); master CSV renamed data/master_screener_results.csv.
- config: DATA_DIR (= OUTPUT_DIR), HISTORY_FILE updated.
