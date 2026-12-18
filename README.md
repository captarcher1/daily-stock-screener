# 📈 Daily Stock Screener

**A rules-based scanner for bull put credit spreads and cash-secured puts on NYSE + NASDAQ, with a live dashboard you can open from your phone.**

Liquid. Uptrending. Conservatively priced. No AI picking trades, no orders placed.

![Python](https://img.shields.io/badge/Python-3.14-3776AB?logo=python&logoColor=white) [![License: 0BSD](https://img.shields.io/badge/license-0BSD-green)](LICENSE) ![Orders](https://img.shields.io/badge/orders-none%20placed-success) ![AI](https://img.shields.io/badge/AI%2FLLM-not%20used-informational) ![Data](https://img.shields.io/badge/data-Finnhub%20%2B%20yfinance-blue) [![Safety](https://img.shields.io/badge/read-safety%20notes-orange)](#safety-notes)

[![Dashboard: scanner](docs/screenshots/dashboard-scanner.png)](docs/screenshots/dashboard-scanner.png)

> 🖼️ Screenshots show the dashboard's built-in **demo mode** (`dashboard.html?demo=1`) with generated sample data, not real market data.

## 🎯 Why this exists

Finding a handful of decent bull put spreads by hand means opening thousands of option chains. This tool does the grind: it filters ~3,000+ listed symbols down to liquid, moderately volatile, uptrending stocks, scans their option chains, and hands you a short ranked list to look at. You make every trade decision.

- Bull put credit spreads are the primary strategy. Cash-secured puts are the secondary one.
- Pricing is conservative (short bid − long ask), long-leg liquidity is strict, and earnings through expiry are excluded.
- There is no AI/LLM step in this folder, and it places no orders.

## 💎 What you get: hours back, every trading day

**One tool replaces a day of tab-hopping.** Instead of screening thousands of symbols in one site, checking charts and earnings dates in another, opening option chains at your broker and rebuilding spreads by hand, you press **Start scan** and come back to a ranked, news-annotated shortlist.

| | Manual, multi-app workflow | This tool |
|---|---|---|
| Starting universe | You pick a few dozen names you happen to know | Every listed symbol on the exchanges you choose (thousands), checked the same way every time |
| Stock screening (price, volume, trend, earnings blackout) | 30-60 min to set up and re-run a web screener, then eyeball results | Automatic, rule-based, repeatable |
| Chart / earnings / sector sanity checks | ~3 min per ticker × ~40-60 tickers = **2-3 h** | Built in; nothing to open |
| Option chains (pick expiry, scan strikes, check open interest and bid-ask, build the spread, work out credit, risk and return) | ~8 min per ticker × ~30-40 tickers = **4-5 h** | Chains scanned for you, spreads built and priced conservatively (short bid minus long ask) |
| Return on risk and probability of profit | Calculator or spreadsheet per trade | Calculated and ranked for every candidate |
| News check | ~2 min per ticker = **~40 min** | Headlines next to each candidate |
| Writing it all up / comparing across brokers | 30-45 min | Sort, filter, tick, **copy or export CSV** |
| **Your hands-on time per day** | **roughly 4-5 hours** (estimate) | **about 10-20 minutes to review the results** |
| Unattended machine time | none | roughly 90 minutes for a cold run (observed on a live run); later runs the same day reuse the cache and finish faster |

**Estimated time saved:** about **4 hours per scan day** versus doing the same screen by hand. Over a trading week that is on the order of **12-15 hours**, and it makes a full-market screen practical at all: a person cannot realistically open thousands of option chains.

### What this changes in practice
- 🧹 **Guesswork out.** The same filters (liquidity, uptrend, price cap, earnings blackout, strict long-leg liquidity) are applied to every symbol, every day, so nothing is skipped because you were tired or in a hurry.
- 🎯 **Only the best candidates surface.** Of thousands of symbols, you see a short list that passed *your* configured rules, ranked by **return on risk** with the **modeled probability of profit** beside it, so you can compare trades on risk and reward rather than on a hunch.
- 🧩 **Multiple ideas per ticker.** Several bull put credit spreads and cash-secured puts are listed per ticker (top 5 tickers first, expand for more), so you can choose strikes and expiries that fit your risk.
- 🧭 **One screen instead of five apps.** Results table, candidate contracts, company headlines and the Copy/Export tray are on one page, reachable from your phone.
- 🔁 **Repeatable.** Change a rule, hit Start, and the cached stock-filter stage means the re-run does not repeat the heavy download.

> It saves research time. It does not predict outcomes or guarantee profit; probabilities are model estimates from delayed quotes, you make every trade decision, and it places no orders.

## ✨ Features

- 🔎 **Full-market scan** — NYSE, Nasdaq and NYSE American (pick the exchanges on the dashboard), narrowed by symbol type, price, volume, trend and earnings blackout, then a per-sector option scan. ETFs are included in their own `ETF` bucket.
- ⚡ **Faster stage 1** — one Yahoo history download per symbol instead of several calls, a same-day cache (re-running with new settings re-downloads nothing), persistent sector/earnings/reject caches, and throttle protection (shared pacer, pause-and-backoff on HTTP 429, clean resume).
- 📌 **Always-shown symbols** — SPY, SPX, XSP and SPXW skip the stock filters and the IV-rank gate, never use up a sector slot, and always show strikes: when nothing meets every option rule, the closest contracts appear, flagged **Relaxed** with the rules they miss.
- 🧮 **Spreads ranked by return on risk** — modeled probability of profit (N(d2)) as the tiebreaker; minimum credit is 10% of max risk.
- 🛡️ **Guardrails** — strict long-leg liquidity, earnings-through-expiry check, sector cap, optional total ticker cap, provider health checks and a circuit breaker.
- 📰 **News next to every candidate** — headlines attached to each ticker, also exported to CSV.
- 📊 **Two-sheet Excel output** — Bull Put Spreads, then CSP Candidates, with position sizing.
- 📱 **Live dashboard** — start and stop scans, watch progress and the log, pick contracts and copy or export them; works on a phone over Tailscale. Clean white-and-blue light theme, slate dark theme, and hover and focus feedback on every control.
- 🏆 **Top 5 first** — each candidate column shows the 5 best tickers with **More (5)** and **Collapse**; clicking a ticker or a trade line filters the news to that ticker.
- 📋 **Screener Results table** — a collapsible, sortable, filterable table of the final tickers: last price, change, volume, 3-month average volume, market cap, 52-week range, exchange and analyst consensus.
- 📖 **Built-in documentation** — ☰ menu > Documentation opens this whole README at the bottom of the page, one collapsible section per heading, with Expand all / Collapse all and a floating Collapse button inside each open section. It is read from `README.md` by the dashboard server, so it never goes out of date.
- ⚙️ **Editable settings** — change credit %, caps, DTE, delta and more from the page; no code edits. Compact tiles; each setting's help, "next run / default" and "modified" note sits behind an (i) icon next to its title (hover, tap or keyboard).
- 🌗 **Light, dark or auto theme** and a first-visit "not financial advice" gate.

## 🖼️ Visual tour

### Scanner
Start/Stop, phase chips with ➜ arrows (a flipping hourglass on the active step, a check when finished), progress bar, live log, metric cards and the funnel. The quote/fact box at the top has ‹ › buttons.

[![Dashboard: scanner](docs/screenshots/dashboard-scanner.png)](docs/screenshots/dashboard-scanner.png)

### Screener Results table
One row per final ticker. **Click or tap a column name to sort** (again for descending, again to clear); the boxes under the names filter by text, number range, 52-week position, exchange or analyst view.

[![Screener Results](docs/screenshots/dashboard-results.png)](docs/screenshots/dashboard-results.png)

**Analyst filter:** pick Buy, Hold, Sell or N/A (ETFs and index symbols have no analyst data).

[![Analyst filter open](docs/screenshots/dashboard-results-analyst-filter.png)](docs/screenshots/dashboard-results-analyst-filter.png)

### Candidates in two columns
Bull put spreads on the left, cash-secured puts on the right, top 5 tickers first (More / Collapse). Tap a ticker to expand its contracts and filter the news to it, tick the ones you like, then copy or export them.

[![Dashboard: candidates](docs/screenshots/dashboard-candidates.png)](docs/screenshots/dashboard-candidates.png)

**Sector filter:** narrow the candidates to one sector (sort and search sit beside it).

[![Sector filter open](docs/screenshots/dashboard-candidates-sector-filter.png)](docs/screenshots/dashboard-candidates-sector-filter.png)

### On your phone
One scrollable page; the two columns become a toggle on narrow screens. Dark theme shown.

<img src="docs/screenshots/dashboard-mobile-dark.png" alt="Dashboard on a phone, dark theme" width="320">

> Dropdown screenshots show the list expanded for illustration; on your device the browser draws its own native list.

## 📡 Data Sources

| Data | Source |
|------|--------|
| Symbol lists (with type), earnings calendar, company profile (sector), company news | **Finnhub** (API key required -- Free tier works) |
| Option chains (IV, greeks, bid/ask, open interest) | **yfinance** (primary), falling back to **CBOE delayed quotes** (public JSON, no key) |
| Price (last close, live refresh for survivors), 30-day avg volume, SMA, 252-day HV for the IV-rank proxy | **yfinance** (Yahoo Finance, no key), one history download per symbol |
| Screener Results table, from the live-price refresh: volume so far, 52-week high/low, 3-month average volume | **yfinance** `fast_info`, read from the same 1-year price frame as the live price (no extra request; `previous_close` is deliberately not used because it triggers a separate request) |
| Screener Results table, final tickers only: market cap, name fallback | **Finnhub** `/stock/profile2` (market cap in USD millions), cached 14 days |
| Screener Results table: analyst recommendation counts (strong buy / buy / hold / sell / strong sell, newest month) | **Finnhub** `/stock/recommendation`, cached 2 days. ETFs return nothing and show N/A |
| Screener Results table fallback: 52-week high/low, 3-month average volume (in millions of shares) | **Finnhub** `/stock/metric`, only when Yahoo's value is missing |
| Screener Results table: name and exchange | The Finnhub symbol list already loaded in stage 1 (exchange code mapped to NYSE, Nasdaq, NYSE American, NYSE Arca, Cboe BZX) |

## Build Notes


> ⚠️ Finnhub's candle endpoint requires a paid plan, so candles use yfinance. Stage 1 uses `yahoo_fetch.fetch_stage1_metrics`; `fetchers.fetch_daily_candles` remains for the legacy path.
>
> ⚠️ Finnhub's `/stock/option-chain` data is not available on the free tier plan. Option chains come from yfinance, with CBOE as fallback. Set `OPTION_DATA_PROVIDER = 'finnhub'` only if you upgrade.
>
> ⚠️ **CBOE sometimes  returns a Cloudflare 403 block**. It is kept only as a fallback; the screener does not try to evade the block. It is also disabled automatically after repeated failures (see Provider health).
>
> ⚠️ yfinance quotes can be stale or show zero bid/ask outside market hours, so run during US market hours.
>
> ⚠️  CBOE's JSON is a public but undocumented endpoint with no service guarantee. yfinance chains carry no greeks, so delta/gamma/theta are computed with Black-Scholes from the quoted IV (using `RISK_FREE_RATE`).

## 🚀 Quick Start

### Setup

1. Copy this folder to your machine (the batch file is configured for Windows, Python 3.14).

2. Install dependencies:

```bash
pip install -r requirements.txt
```

Packages: `finnhub-python`, `yfinance`, `pandas`, `numpy`, `requests`, `openpyxl`, `python-dotenv`.

3. Copy `.env.example` to `.env` and fill in your values:

```bash
cp .env.example .env
```

4. Set your Finnhub API key (free tier works for the endpoints used here; candles come from yfinance):

```
FINNHUB_API_KEY=your_key_here
```

Get a key at: https://finnhub.io/register

5. (Optional) Email notifications in `.env`:

```
NOTIFY_EMAIL_ENABLED=true
NOTIFY_SMTP_HOST=smtp.gmail.com
NOTIFY_SMTP_PORT=587
NOTIFY_EMAIL_FROM=your_email@gmail.com
NOTIFY_EMAIL_TO=your_email@gmail.com
NOTIFY_EMAIL_PASS=your_app_password_here
```

Gmail users: generate an App Password at myaccount.google.com/apppasswords (requires 2-Step Verification). Outlook / Office 365: `NOTIFY_SMTP_HOST=smtp.office365.com`. The email lists the top 10 contracts (`NOTIFY_TOP_N`) and is sent only when results exist and `NOTIFY_EMAIL_ENABLED=true`.

6. Review `config.py` (account size and risk % especially):

```python
ACCOUNT_SIZE = 250_000   # account value in dollars
MAX_RISK_PCT = 0.20      # 20% of account per trade = $50,000
```

### Run it

There is **one scan** — it has no command-line flags or modes — and **three ways to start it**: `python main.py`, the scheduled `run_scheduler.bat`, or the Start button on the dashboard (which runs the same `main.py`):

```bash
python main.py
```

Every run does all of the following:
1. Fetches NYSE (`XNYS`) and NASDAQ (`XNAS`) symbols
2. Applies the stock filters, then scans option chains for the survivors
3. Exports the company-news CSV (always; there is no switch for it)
4. If at least one contract qualifies: saves the Excel file, appends to the history CSV, and sends the email (if enabled)

A full run makes several API calls per ticker and is rate-limited, so it is long-running (a cold run took about 90 minutes on a live market day; runs that reuse the same-day cache are faster); watch the dated `.log` file for progress.

Built-in safeguards:
- **Preflight:** option data is checked before the stock filter; a failure stops the run (exit code 1) in seconds.
- **Circuit breaker:** after 25 consecutive tickers without a usable chain, the provider is re-probed; if the probe fails the option scan aborts (news is still exported) and the run exits with an error. If the probe works, those tickers simply have no listed options and the scan continues.
- **Run summaries (INFO):** per exchange, how many symbols each stock filter removed and why option contracts were rejected.

Smoke test for the option data (read-only; writes nothing):

```bash
python test_scripts\test_option_chain.py                      # AAPL, DIS, F via the configured providers
python test_scripts\test_option_chain.py SPY --provider cboe  # force one provider
python test_scripts\test_option_chain.py AAPL --raw           # show CBOE's raw field names
```

Check that IV is a decimal (about 0.2–0.8), delta and theta are negative, and "Passing option filters" is above 0 for a liquid ticker.

To change behavior, edit `config.py` (filters, `EXCHANGES`, news lookback, sizing) or `.env` (API key, email on/off). Changing what runs (for example, skipping news) requires a code change.

### Scheduled runs (Windows)

`run_scheduler.bat` runs `main.py` with no arguments and appends its output to `logs\scheduler.log` (same `logs/` folder as the run logs). Schedule it in Windows Task Scheduler (for example, weekday mornings before the open). Before first use, check the top of the file:

- `PYTHON_EXE` is `.venv\Scripts\python.exe` inside the project folder (all three `.bat` files), and `PYTHONPATH` is cleared, so scheduled runs, the dashboard, the tests and the benchmark all use the same packages. Create it once with `uv venv .venv`, then `uv pip install --python .venv\Scripts\python.exe -r requirements.txt` (a uv venv has no pip). Pause OneDrive while installing: syncing inside `.venv` caused access-denied errors.
- It verifies the packages `finnhub, yfinance, pandas, numpy, requests, openpyxl, dotenv` and the presence of `.env` before running.
- **Recommended schedule:** a weekday trigger at **9:00 AM** local (Eastern) time. Stage 1 runs on the prior close; the option phase then waits until `OPTION_PHASE_NOT_BEFORE` (09:45 ET) and shows a countdown on the dashboard. A task named **Daily Stock Screener** was created on 2026-12-18: Mon–Fri 9:00 AM, runs `run_scheduler.bat` from the project folder, **wakes the PC** from sleep, runs only while you are logged on (no stored password; a locked screen is fine, but after a reboot it waits for you to log in), starts late if a 9:00 run was missed, ignores a second start while one is running, and stops after 6 hours. Wake timers must be allowed in the Windows power plan (they are, on AC and battery). Waking from full shutdown or hibernate is not possible. To recreate it, see "Creating the scheduled task" below. On NYSE holidays and weekends the run stops at once (see `MARKET_CLOSED_BEHAVIOR`).
- On Windows, time zone data needs `python -m pip install tzdata` (listed in `requirements.txt`).
- Before the scan it starts the dashboard in the background if it is not already running (best effort). Windows Task Scheduler can end processes a task started once the task finishes, so for an always-available dashboard also add a Task Scheduler entry that runs `start_dashboard.bat` **At log on**. This behavior is untested here.

**Creating the scheduled task** (PowerShell, from the project folder; no admin needed):

```powershell
$dir = (Get-Location).Path
$action   = New-ScheduledTaskAction -Execute "$dir\run_scheduler.bat" -WorkingDirectory $dir
$trigger  = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At 9:00AM
$settings = New-ScheduledTaskSettingsSet -WakeToRun -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 6) -MultipleInstances IgnoreNew
$user     = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive
Register-ScheduledTask -TaskName "Daily Stock Screener" -Action $action -Trigger $trigger -Settings $settings -Principal $user
```

Check it with `Get-ScheduledTaskInfo "Daily Stock Screener"` (NextRunTime). Check that wake timers are allowed with `powercfg /q SCHEME_CURRENT SUB_SLEEP RTCWAKE` (index 1 = Enable).

## 🖥️ Dashboard

A single scrollable, self-contained web page (`dashboard.html`, no external files or CDNs) served by `dashboard.py`. It works on a phone.

```bash
start_dashboard.bat          # or: python dashboard.py     ->  http://localhost:5058 (opens in your browser; add --no-browser to skip)
stop_dashboard.bat           # stops the web server only; a running scan keeps going
```

**Sections, top to bottom:** Scanner (Start/Stop, phase progress with ETA, live log, five metric cards, funnel, "why stocks were dropped") → Screener Results (collapsed table, see below) → Candidates (bull put spreads and cash-secured puts in two columns; tap a ticker to expand its contracts; tick contracts to total them and copy or export CSV) → News (per-ticker chips and headline cards; the top headlines also sit inside each expanded ticker) → Settings, Help, About (the ☰ menu jumps to them, plus a collapsible **How it works** card with the end goal, a four-step "How to use it" list and key features at the very top of the page). On a narrow screen the two columns become a Bull put spreads / Cash-secured puts toggle.

**Metrics:** tickers screened (symbols fetched on both exchanges), tickers in the final cut, universe scan time (stock filters), option-chain time, and total time to output. Past runs (last 10) are in the run selector.

**Disclaimer:** the first visit in each browser shows a full disclaimer pop-up (educational tool, hobbyist-built, no advice, simplified model, as-is, at your own risk) that must be ticked before the page is usable. The acknowledgement is stored in that browser; if the wording is ever updated, earlier acknowledgements are asked again.

**Theme:** Auto (follows the device), Light or Dark; stored per browser.

**How it works:** `main.py` writes `results/status.json` (live) and `results/latest.json` (finished run) itself, so a run started by the Windows scheduler appears on the page too. Only one scan can run at a time (`results/run.lock`). Stop ends the scan and keeps the previous results; a stopped or crashed run is shown as Interrupted/Stopped. The dashboard always launches scans with `STRATEGY_MODE='both'` so both columns fill.

### Candidates: top 5, click-to-filter, zebra rows
- Each column shows the **top 5 tickers**. **More (n)** adds 5 more each click; **Collapse** returns to 5 and scrolls back to the candidates. Both buttons are always shown once a column has more than 5 tickers; Collapse is greyed out at 5 and More once everything is shown. Changing the search, sector or sort resets both columns to 5. Contracts you ticked in tickers that are currently hidden still count in the tray and exports.
- **Click-to-filter:** clicking a ticker header filters the News section to that ticker (clicking again, or collapsing it, clears the filter); clicking a trade line filters the news and highlights the line (clicking it again clears). The News heading shows `filtered: XYZ`. Clicking does not scroll; the 📰 chip still jumps to the news.
- **Tick the checkbox** to select a trade for the Copy / Export tray. Clicking the line itself does not toggle the checkbox; it filters the news and highlights the line instead.
- Tickers and trade lines alternate background colours; hovering and keyboard focus highlight a row.

### Screener Results table 
A collapsed card between the Scanner and Candidates. One row per final ticker: **Symbol, Name, Last Price, Change, Change %, Volume, Avg Vol (3M), Market Cap, 52-Week Range (with a position marker), Exchange, Analyst**.
- **Meaning of the numbers:** price, change and volume are as of the live-price refresh at the start of the option phase (after the 09:45 ET wait), **not live**. Change = last price minus the previous day's close (blank if the live refresh failed). Volume is the partial day at that moment. Gains and losses carry ▲/▼ as well as colour.
- **Analyst:** majority label (Buy / Hold / Sell) from the newest month of Finnhub counts, with the counts beside it and the exact split in the tooltip. ETFs and the always-scanned index symbols show **N/A**. This is third-party opinion, not advice.
- **Dashes** mean the data was not available (for example ETF market cap).
- **Filters:** text boxes for Symbol and Name; min/max boxes for price, change, change %, volume, average volume and market cap (accept `k`, `m`, `b`, `t`, e.g. `2.5t`, `200m`); dropdowns for the 52-week position (near low / middle / near high), exchange and analyst. **Clear filters** resets everything. Click or tap a column name to sort ascending, again for descending, again to clear.
- **Click or tap a column name to sort.** Clicking a symbol filters the news to it. On a phone the table scrolls sideways with the Symbol column pinned.
- The data is collected by `enrich.py` after ranking and caps, stored under `info` in `results/latest.json`, and is fail-soft: a failed lookup leaves a dash and never stops a scan. Switch it off with `TICKER_INFO_ENABLED = False` in `config.py`.

### Documentation
The ☰ menu has a **Documentation** item. It scrolls to a collapsed Documentation section at the bottom of the page and opens it. The section shows the whole `README.md`: each `##` heading is its own collapsible section (all collapsed at first); tap or click a title to open it, use the floating **▲ Collapse** button at the bottom of an open section to close it again, or **Expand all / Collapse all** at the top. Tables scroll sideways on a phone, and the README screenshots are served by the dashboard (`/docs-img/`). The text comes from `README.md` at request time (`/api/docs`), so editing the README updates it with no rebuild; it supports the Markdown the README itself uses (headings, lists, tables, code blocks, quotes, bold, italic, code, links, screenshots). It needs the dashboard server: opened straight from the file, the section explains that.

### Look and feel
**UI changes, 2026-11-29 / 30:**
- Header subtitle: "A rules-based configurable candidates scanner for put credit spreads and cash-secured puts".
- Section order: How it works → Scanner → **Screener Results** (renamed from "Ticker snapshot", moved above Candidates) → Candidates → News → Settings → Help → About → Documentation. The ☰ menu follows the same order.
- Phase progress chips in the Scanner have icons and flow arrows between the steps.
- Settings groups are ordered **Stock filters, Scope and counts, Spread rules, Option filters, Position sizing**.
- Candidate lines for SPX/SPY/XSP/SPXW that bend a rule carry an amber **Relaxed** chip and a line naming the rules missed (see "Always scanned" under How a scan works).
- Backups of earlier page versions: `backup/dashboard_20261129_preredesign.html`, `backup/dashboard_20261130.html`.

Light theme: plain white with a cool blue accent. Dark theme: slate with a soft blue accent. Fonts are the system font stack (no web fonts, so the page stays self-contained); numbers use tabular figures. Buttons, cards, rows, funnel bars, progress steps and news cards respond to hover and keyboard focus; motion switches off when the system asks for reduced motion.

### Page behavior notes
- **Start scan** greys out and reads "⌛ Running…" (with a turning hourglass) while a scan is in progress, including scans started by the scheduler; the status pill in the header shows the hourglass too. When a scan you watched finishes, the button reads "✔ Done · scan again" for about 15 seconds, then returns to "▶ Start scan".
- The Scanner heading shows a one-line summary of the active scan settings (credit %, per-sector scan and keep counts, ticker cap, DTE, delta, IV rank, width, credit basis).
- **Live log** (green, bold, above the metric cards) shows the latest log line at all times; open it for the last 15 lines.
- A floating **Top** button appears after a short scroll and returns to the top of the page.
- A banner above the Scanner rotates through 100 facts, quotes and sayings every 5 seconds. Click it or the **›** arrow for the next one, **‹** for the previous one. They are from general knowledge, not independently verified; "often attributed" marks an uncertain attribution.

### Settings you can change from the page

Settings are shown as compact tiles. Hover (or tap, or Tab to) the (i) beside a title for its help text, whether it applies on the next run or instantly, its default and whether you have modified it; modified settings keep a blue outline. Esc or a tap elsewhere closes the popup.

Edits are saved to `results/settings_override.json` and applied on top of `config.py` at import time, so dashboard-launched and scheduler-launched runs both use them. `config.py` keeps your defaults; "Reset to defaults" deletes the override file. Values are validated (type, range, min ≤ max) and saving is locked while a scan runs. Editable: spread rules (minimum credit as % of max risk, credit basis, widths, long-leg rules), option and stock filters, DTE, delta, IV rank, position sizing, **stocks option-scanned per sector** (`SECTOR_PRESCAN_TOP_N`), **final tickers per sector** (`MAX_SECTOR_CONCENTRATION`), **max final tickers overall** (`MAX_FINAL_TICKERS`, 0 = no cap) and **max contracts per ticker** (`MAX_CONTRACTS_PER_TICKER`). Never editable: API keys, e-mail credentials, file paths, URLs, rate limits.

A **Strategies to show** checkbox pair (Bull put spreads, Cash-secured puts, or both) chooses which candidate columns appear; the scan always covers both, this only changes the view, at least one stays ticked, and a single column fills the width (the phone toggle disappears). Three display filters (minimum return on risk, minimum probability of profit, max contracts per ticker) apply instantly to the loaded results and are stored in your browser. They can only tighten what the last scan found; loosening needs a new scan.

### Reaching it from your phone over Tailscale

1. The App server must be on, with Tailscale running and the dashboard started (`start_dashboard.bat`). The server listens on `0.0.0.0:5058` by default (`DASHBOARD_HOST` / `DASHBOARD_PORT` in `.env` or `config.py`; `127.0.0.1` = local machine install only).
2. On the phone, open `http://<PC Tailscale name or 100.x IP>:5058`. Windows Firewall may ask to allow Python on private networks the first time.
3. **Reading is open to anything that can reach the port** (your tailnet). **Start, Stop and Save settings from any other device require `DASHBOARD_TOKEN`** (set it in `.env`; the page asks for it once and keeps it in that browser). With no token set, other devices are view-only. 
4. Requests that arrive through a proxy such as `tailscale serve` carry forwarding headers and are treated as remote, so the token is still required.
5. Every change request must carry an `X-Dashboard` header and a matching origin (blocks cross-site requests). The page sets a restrictive Content-Security-Policy.
6. Do not expose the port to the public internet (no port forwarding, no public tunnel). It is plain HTTP; inside Tailscale the traffic is encrypted by the tailnet, and Tailscale access rules (ACLs) can further limit which of your devices reach this PC.

## 🔬 How a scan works

### Screening pipeline (current values from `config.py`)

```
Stage 1 (stock-level; STAGE1_BACKEND = 'yahoo_history'):
    Type filter (Common Stock, ADR, REIT, MLP, ETF, unlabeled)       -- Finnhub symbol list, no calls
    →  ONE Yahoo daily-history download per symbol (about 1 year): last close, 30-day avg volume,
       SMA(9), HV range                                               -- cached per exchange per day
    →  Price $1 – $1,200  →  Avg Daily Volume (30d) ≥ 1,000,000  →  Price ≥ SMA(9) × 0.97
    →  Sector (Finnhub profile, persistent cache; ETFs = their own "ETF" bucket)
    →  Pre-cap: top 25 per sector by volume, with the earnings check applied in volume order
       until 25 pass (no earnings within 30 days; ETFs skip it)
    →  Live price refresh for the capped list, then price and trend re-checked
    (symbols containing '.' are skipped, e.g. BRK.A; the final sector cap of 3/sector is applied after ranking)
    STAGE1_BACKEND = 'legacy' keeps the original path (Finnhub /quote, earnings before trend).

Always scanned: SPY, SPX (^SPX), XSP (^XSP) and SPXW (shares the ^SPX chain). They skip stage 1 and are not
    counted in the pre-cap or the final sector/ticker caps.
    They always show strikes (PINNED_ALWAYS_SHOW = True): they ignore the IV-rank gate, and if the
    normal option rules find no put (or no spread) the closest contracts are shown instead:
    up to PINNED_RELAXED_MAX_ROWS (3) puts, one per expiry, delta nearest 0.15-0.30, then fewest
    rules missed; each gets the spread missing the fewest long-leg/ROR rules, then the best ROR.
    The 14-45 DTE window and $5-$25 widths are never relaxed. Such rows have a Relaxed_Note
    (Excel column, amber "Relaxed" chip on the dashboard) listing every rule they miss.

Market clock (config-only): the NYSE calendar is checked first (weekends, the 10 NYSE holidays computed from
    the rules, plus EXTRA_MARKET_CLOSED_DATES). Closed day: 'stop' ends the run before any Yahoo call (default),
    'warm_cache' runs stage 1 only to fill the caches, 'run' scans anyway. After stage 1 and the pre-cap the
    option phase is held until OPTION_PHASE_NOT_BEFORE (09:45 ET). Already past that time = no wait; further
    than OPTION_WAIT_MAX_HOURS away = no wait (warned). The dashboard shows a countdown while it waits.
    Early closes (1 pm) are not modelled.

Preflight (before Stage 1): a Yahoo probe (waits up to YAHOO_PROBE_WAIT_MIN if Yahoo is throttling), then an
    option chain for PREFLIGHT_TICKER (AAPL). If either fails the run stops with an error immediately.

Stage 2 (IV rank, per ticker, after the option chain is fetched):
    ATM put IV (expiry nearest 30 DTE)  →  rank vs. ~252-day rolling 20-day HV range
    →  IV Rank 40 – 60

Stage 3 (option-level, per PUT contract):
    DTE 14 – 45  →  Bid > 0  →  Delta 0.15 – 0.30  →  |Theta| ≥ 0.05 (put theta is negative)
    →  Gamma ≤ 0.05  →  Open Interest ≥ 1,000  →  Bid-ask spread ≤ 20% of mid
    →  Premium (mid) > 0

Stage 4 (credit spread, per qualifying short put, same expiry):
    Long put at a lower strike, width $5 – $25
    →  Net credit ≥ 10% of max risk  →  best reward/risk (net credit ÷ max risk) wins

Stage 5 (position sizing):
    CSP collateral    = strike × 100
    Spread collateral = (width − net_credit) × 100
    Max contracts     = max(1, floor(ACCOUNT_SIZE × MAX_RISK_PCT / collateral))
                      = $250,000 × 20% = $50,000 risk budget per trade

Stage 6 (output):
    Results sorted by Premium (descending)

Screener Results data (after ranking and caps, before news; config.TICKER_INFO_ENABLED):
    enrich.py reuses what the scan already holds (live price and previous close, volume / 52-week range /
    3-month average volume from the live-price read, name and exchange from the symbol list) and adds
    cached Finnhub calls for the FINAL tickers only: profile (market cap) and analyst counts, plus one
    /stock/metric call only when a Yahoo value is missing. ETFs and pinned symbols make no profile or
    analyst call. The log line "Ticker info table: ..." reports the extra calls. Never stops a run.
```

Notes:
- `Max_Contracts` has a floor of 1, so a contract whose collateral exceeds the risk budget still shows 1.
- Company news is exported for **every ticker that gets an option-chain scan** (the capped list), even if none of its option contracts qualify. Index symbols (SPX, XSP, SPXW) have no company news.
- **The sector cap is applied after ranking** so the best-ranked candidates win the cap slots, and one exchange cannot use up the sector slots before the other is scanned.
- The Finnhub lists also hold preferreds (`PUBLIC`), closed-end funds, warrants, units, rights and mutual-fund tickers (for example `FHAKIX`, which has an empty type). The type filter removes most of these before any price download; the allow-list is `ALLOWED_SYMBOL_TYPES` in `config.py`.
- SPX, XSP and SPXW are index options, not stock tickers. Yahoo names them `^SPX` / `^XSP`; SPXW weeklies are expected inside the `^SPX` chain (unverified), so SPX and SPXW are scanned once.
- Sector comes from Finnhub's `finnhubIndustry`; tickers with no value are grouped under `Unknown` and share one concentration bucket. ETFs have no Finnhub sector, so they get their own `ETF` bucket with the same caps (25 pre-scan, 3 final).

### Strategy modes and spread logic

`STRATEGY_MODE` in `config.py` (default `'both'`):

| Mode | Result |
|------|--------|
| `'both'` | Excel sheet 1 = **Bull Put Spreads**, sheet 2 = **CSP Candidates** |
| `'spread'` | Only rows with a valid spread; one sheet |
| `'csp'` | CSP sheet only, sorted by premium |

For each short put that passes the option filters, `spreads.find_best_spread` evaluates every lower strike within $5–$25 width:

- **Long-leg liquidity (strict)**: bid > 0, open interest ≥ `LONG_LEG_MIN_OI` (1,000), bid-ask ≤ `LONG_LEG_MAX_BID_ASK_PCT` (20%).
- **Credit basis** (`SPREAD_CREDIT_BASIS`, default `'natural'`): net credit = short **bid** − long **ask** (conservative). `'mid'` uses mid prices. Mid credit is always reported as `CS_Mid_Credit`.
- Net credit must be ≥ `MIN_SPREAD_RETURN_ON_RISK` (10%) of max risk, where max risk = (width − credit) × 100 per contract. Example: $2,000 risk requires ≥ $200 credit. Rejections are counted as `spread_leg_rej_return_below_min`.
- The best long leg per short put is the one with the highest **return on risk** (net credit ÷ max risk). This tends to favor narrower widths.
- Rows are ranked by return on risk, then probability of profit.

**Probability of profit (`CS_POP_Pct`)** is a model estimate, not a forecast: lognormal price at expiry, P(S_T > breakeven) = N(d2), using the short put's IV and `RISK_FREE_RATE`. It ignores skew, early assignment and fat tails. `CS_Prob_OTM_Pct` is 1 − |delta| of the short put.

**Earnings**: stocks with earnings within 30 days are rejected, and any contract whose expiry is on or after an upcoming earnings date is skipped (`expiry_spans_earnings` in the run stats). The `Next_Earnings` column shows the dates.

**Sector pre-cap and cap**: stock filters run on both exchanges first. Then only the top `SECTOR_PRESCAN_TOP_N` (25) stocks per sector by average daily volume are option-scanned (volume is used because IV rank needs the option chain; `0` disables the pre-cap). After ranking, the final results keep the 3 best-ranked tickers per sector (`MAX_SECTOR_CONCENTRATION`; all rows of a kept ticker stay). The run is still longer than the old first-come cap because more tickers are scanned.

**Provider health**: a provider is skipped for the rest of the run after `PROVIDER_MAX_CONSECUTIVE_FAILURES` (5) consecutive failures. For yfinance, an empty chain is treated as "no listed options" and is not a failure; errors are.

## 📦 Output Files

Paths are anchored to the script folder (set in `config.py`: `DATA_DIR`, `LOG_DIR`, `NEWS_DIR`), so they do not depend on where you launch the script from. Layout:

```
Daily_Stock_Screener/
├── data/
│   ├── pcs_csp_screener Results_YYYYMMDDHHMMSS.xlsx   one file per run
│   └── master_screener_results.csv                    cumulative history
├── logs/                                              run logs (csp_screener_YYYYMMDD.log, scheduler.log)
├── news/                                              company_news_YYYYMMDD.csv
└── results/                                           dashboard data: status.json, latest.json (tickers, news, info, metrics), runs/ (last 10), run.lock, settings_override.json, dashboard.pid, cache/
```

Dated files use `YYYYMMDD` unless noted:

| File | Description |
|------|-------------|
| `data/pcs_csp_screener Results_YYYYMMDDHHMMSS.xlsx` | A new file every run (timestamp = run time). Sheet 1 "Bull Put Spreads", sheet 2 "CSP Candidates" (depends on `STRATEGY_MODE`; only written if there are results). Files from earlier runs stay in `data/`; delete them whenever you like |
| `news/company_news_YYYYMMDD.csv` | Last 7 days of news for tickers that passed Stage 1 (pipe-delimited: Ticker, DateTime, Headline, Summary ≤500 chars, URL) |
| `data/master_screener_results.csv` | Cumulative history, append-only, with `Run_Date` and `Run_Timestamp` columns |
| `logs/csp_screener_YYYYMMDD.log` | Run log (appends if run twice in one day) |
| `logs/scheduler.log` | Batch-launcher log (scheduled runs only) |

### Excel Column Reference

| Column | Description |
|--------|-------------|
| Ticker | Stock symbol |
| Sector | Finnhub industry classification |
| Relaxed_Note | Pinned symbols (SPX/SPY/XSP/SPXW) only: every rule this row misses, e.g. `IV rank 31 (rule 40-60); long leg OI 400 < 1,000`. Blank = meets every rule. |
| Price | Current stock price |
| SMA9 | 9-day simple moving average |
| Avg_Vol | 30-day average daily share volume |
| IV_Rank | Estimated IV rank (0–100) via HV proxy |
| Expiry | Option expiration date |
| DTE | Days to expiration |
| Strike | Put strike price |
| Delta | Option delta (absolute) |
| Theta | Daily time decay |
| Gamma | Rate of delta change |
| IV | Implied volatility |
| OI | Open interest |
| Bid / Ask | Market quotes |
| Premium | Mid-price (entry credit) |
| Spread_Pct | Bid-ask spread as % of mid |
| CSP_Collateral | Capital required per CSP contract |
| CSP_Max_Contracts | Max CSP contracts within risk budget (min 1) |
| CS_Long_Strike | Credit spread long put strike |
| CS_Width | Spread width in dollars |
| CS_Net_Credit | Net credit received (spread), per `SPREAD_CREDIT_BASIS` (default short bid − long ask) |
| CS_Max_Risk_$ | Max loss per spread contract |
| CS_Breakeven | Spread breakeven at expiry |
| CS_Credit_Pct | Credit as % of spread width |
| CS_Reward_Risk | Net credit ÷ max risk |
| CS_Long_OI | Open interest on the long leg |
| CS_Long_Bid / CS_Long_Ask / CS_Long_Spread_Pct | Long-leg quote and bid-ask % |
| CS_Mid_Credit | Net credit at mid prices (for comparison with the natural credit) |
| CS_Return_On_Risk_Pct | Net credit ÷ max risk, % (ranking key) |
| CS_POP_Pct | Model probability of profit, % |
| CS_Prob_OTM_Pct | 1 − \|short delta\|, % |
| CS_Breakeven_Cushion_Pct | Distance from price to breakeven, % |
| Next_Earnings | Upcoming earnings dates found |
| CS_Max_Contracts | Max spread contracts within risk budget (min 1) |

The `CS_*` columns are blank when no valid spread exists for that put. In the Excel file, the Bull Put Spreads sheet adds a `Rank` column and renames short-leg columns (for example `Short_Strike`); the CSP sheet drops the `CS_*` columns.

## ⚙️ Configuration Reference

Current values in `config.py`:

| Parameter | Value | Description |
|-----------|-------|-------------|
| `EXCHANGES` | `['XNYS', 'XNAS']` | Exchanges screened: New York Stock Exchange (XNYS), Nasdaq (XNAS), NYSE American (XASE). Multi-select on the dashboard |
| `MAX_STOCK_PRICE` | $1,200 | Upper price cap (lower bound $1 is fixed in `filters.py`) |
| `MIN_AVG_DAILY_VOLUME` | 1,000,000 | Minimum average daily share volume |
| `VOLUME_LOOKBACK_DAYS` | 30 | Days used for average volume |
| `EARNINGS_BLACKOUT_DAYS` | 30 | Reject stocks with earnings within N days |
| `SMA_PERIOD` | 9 | SMA length for trend filter (price ≥ SMA × 0.97) |
| `IV_RANK_MIN / MAX` | 40 / 60 | IV rank window |
| `IV_RANK_LOOKBACK_DAYS` | 252 | HV history used for the IV-rank proxy |
| `HV_ROLLING_WINDOW` | 20 | Rolling window for realized HV |
| `MIN_DTE / MAX_DTE` | 14 / 45 | Option expiration window |
| `DELTA_MIN / MAX` | 0.15 / 0.30 | Target OTM delta range |
| `THETA_MIN` | 0.05 | Minimum daily time decay |
| `GAMMA_MAX` | 0.05 | Maximum gamma |
| `MIN_OPEN_INTEREST` | 1,000 | Minimum open interest |
| `MAX_BID_ASK_SPREAD_PCT` | 20% | Maximum bid-ask spread as % of mid |
| `SPREAD_WIDTH_MIN / MAX` | $5 / $25 | Credit spread width range |
| `MIN_SPREAD_RETURN_ON_RISK` | 10% | Minimum net credit as % of max risk (replaces the old 25%-of-width rule) |
| `STRATEGY_MODE` | `'both'` | `'both'`, `'spread'` or `'csp'` |
| `SPREAD_CREDIT_BASIS` | `'natural'` | `'natural'` (short bid − long ask) or `'mid'` |
| `LONG_LEG_MIN_OI` | 1,000 | Minimum open interest on the long leg |
| `LONG_LEG_MAX_BID_ASK_PCT` | 20% | Maximum long-leg bid-ask % of mid |
| `LONG_LEG_REQUIRE_BID` | True | Long leg must have a bid > 0 |
| `PROVIDER_MAX_CONSECUTIVE_FAILURES` | 5 | Failures before a provider is skipped for the run |
| `SECTOR_PRESCAN_TOP_N` | 25 | Option-scan only the top N stocks per sector by avg volume before scanning (0 = off) |
| `MAX_SECTOR_CONCENTRATION` | 3 | Max tickers per sector, applied **after ranking** across both exchanges |
| `ACCOUNT_SIZE` | $250,000 | Account size for sizing |
| `MAX_RISK_PCT` | 20% | Max risk per trade (= $50,000) |
| `NEWS_LOOKBACK_DAYS` | 7 | Days of news pulled per ticker |
| `OPTION_DATA_PROVIDER` | `'yfinance'` | Primary option-chain source (`'cboe'`, `'yfinance'`, `'finnhub'`) |
| `OPTION_FALLBACK_PROVIDER` | `'cboe'` | Used when the primary returns nothing (`''` disables) |
| `CBOE_OPTIONS_URL` | `cdn.cboe.com/.../{symbol}.json` | CBOE delayed-quote endpoint |
| `CBOE_RATE_LIMIT / PERIOD / TIMEOUT` | 120 / 60s / 20s | Courtesy rate limit and request timeout |
| `RISK_FREE_RATE` | 4.5% | Assumption used for yfinance greeks; update to current T-bill yields |
| `PREFLIGHT_TICKER` | `AAPL` | Ticker used for the startup option-data check |
| `MAX_CONSECUTIVE_CHAIN_FAILURES` | 25 | Failures in a row before the provider is re-probed |
| `API_RATE_LIMIT / PERIOD` | 55 / 60s | Finnhub calls per window |
| `NOTIFY_TOP_N` | 10 | Contracts included in the email |
| `MAX_FINAL_TICKERS` | 0 | Overall cap on final tickers after ranking (0 = no cap) |
| `MAX_CONTRACTS_PER_TICKER` | 10 | Top N spreads and top N CSPs kept per ticker in the dashboard data |
| `DASHBOARD_HOST / PORT` | `0.0.0.0` / 5058 | Where the dashboard listens (`.env` can override) |
| `DASHBOARD_TOKEN` | (empty) | Required to Start/Stop/Save from other devices; none = view-only remotely |
| `DASHBOARD_KEEP_RUNS` | 10 | Past runs kept in `results/runs/` |
| `LOG_LEVEL` / `LOG_TO_CONSOLE` | INFO / True | Logging |
| `HISTORY_FILE` | `data/master_screener_results.csv` | Cumulative results file |

Environment variables (`.env`): `FINNHUB_API_KEY`, `DASHBOARD_TOKEN`, `NOTIFY_EMAIL_ENABLED`, `NOTIFY_SMTP_HOST`, `NOTIFY_SMTP_PORT`, `NOTIFY_EMAIL_FROM`, `NOTIFY_EMAIL_TO`, `NOTIFY_EMAIL_PASS`.

### Speed, cache and throttle settings (`config.py` only, except the two noted)

| Parameter | Default | Description |
|-----------|---------|-------------|
| `STAGE1_BACKEND` | `'yahoo_history'` | `'legacy'` restores the original Finnhub-quote path |
| `STAGE1_CACHE_ENABLED` | `True` | Same-day stock-filter cache (also a dashboard setting). Off = ignore cached data; the run still refreshes it |
| `ALLOWED_SYMBOL_TYPES` | Common Stock, ADR, REIT, MLP, ETP, `''` | Finnhub types kept; `[]` disables the type filter |
| `ETF_TYPES` / `ETF_SECTOR_LABEL` | `['ETP']` / `'ETF'` | ETFs skip the earnings check and form their own sector bucket |
| `PINNED_SYMBOLS` / `PINNED_DATA_SYMBOLS` | SPY, SPX, XSP, SPXW / `^SPX`, `^XSP` | Always scanned, outside every cap |
| `PINNED_ALWAYS_SHOW` / `PINNED_RELAXED_MAX_ROWS` | `True` / `3` | Pinned symbols ignore IV rank and fall back to the closest (flagged) contracts |
| `YAHOO_WORKERS` / `YAHOO_MAX_RPS` | 4 / 3.0 | Parallel downloads and target requests per second (halves after a 429) |
| `YAHOO_CHAIN_RPS` | 3.0 | Same, for option-chain requests only (tune after the benchmark; a 429 slows both) |
| `YAHOO_BATCH_SIZE` | 150 | Symbols per batch; the cache is checkpointed after every batch |
| `YAHOO_PAUSE_START_S` / `_MAX_S` / `YAHOO_MAX_PAUSES` | 60 / 600 / 6 | Pause after a 429 (doubling), and how many pauses before the run stops cleanly |
| `YAHOO_PROBE_WAIT_MIN` | 10 | Preflight waits this long for Yahoo to stop throttling |
| `OPTION_PHASE_NOT_BEFORE` / `MARKET_TZ` | `'09:45'` / `'America/New_York'` | Option phase starts no earlier than this ET time; `''` disables the wait. Shown in the dashboard summary, not editable there |
| `OPTION_WAIT_MAX_HOURS` | 5 | A target further away than this is not waited for (warned) |
| `MARKET_CALENDAR_CHECK` / `MARKET_CLOSED_BEHAVIOR` | `'on'` / `'stop'` | NYSE calendar check; closed day: `'stop'`, `'warm_cache'` or `'run'` |
| `EXTRA_MARKET_CLOSED_DATES` | `[]` | Unscheduled closures, `'YYYY-MM-DD'` |
| `SECTOR_CACHE_TTL_DAYS` / `SECTOR_UNKNOWN_TTL_DAYS` | 90 / 7 | Sector cache lifetimes |
| `TICKER_INFO_ENABLED` | `True` | Collect the Screener Results data for the final tickers (fail-soft). `False` = no extra calls, table shows a note |
| `PROFILE_CACHE_TTL_DAYS` | 14 | Finnhub company profile (market cap) cache lifetime |
| `ANALYST_CACHE_TTL_DAYS` | 2 | Finnhub analyst-recommendation cache lifetime |
| `EARNINGS_CACHE_TTL_DAYS` | 2 | Upcoming-earnings cache lifetime |
| `KNOWN_REJECT_TTL_DAYS` / `KNOWN_REJECT_MARGIN` | 7 / 0.5 | Structural rejects, and price/volume rejects only when 50% beyond the limit, are skipped for a week. Trend rejects are never reused |

Cache files live in `results/cache/` (`stage1_<date>_<exchange>.json` kept 3 days, `sectors.json`, `earnings.json`, `known_rejects.json`, `profiles.json`, `analyst.json`). Writes are atomic and a corrupt file is simply ignored. HTTP 429s from Yahoo are never treated as rejects and never count toward the option-provider failure rule.

## 🧰 Tech stack

| Layer | Stack |
|-------|-------|
| Language | Python 3.14 (the batch launcher is configured for it) |
| Data | Finnhub · yfinance · CBOE delayed quotes (fallback) |
| Number crunching | pandas · numpy · Black-Scholes greeks · lognormal N(d2) probability |
| Output | openpyxl (Excel) · CSV · optional SMTP email |
| Dashboard server | Python standard library `http.server` (no web framework) |
| Dashboard page | One self-contained HTML file, vanilla JS and CSS, no CDNs |
| Remote access | Tailscale, token-protected changes |

## 🗂️ Project structure

```
Daily_Stock_Screener/
├── main.py                             entry point: logging, run lock, screen, Excel, history, email, dashboard data
├── scripts/screener.py                 pipeline orchestration (stock filters -> IV rank -> option filters -> spreads -> sizing)
├── scripts/filters.py                  stock-level and option-level filters; compute_max_contracts
├── scripts/spreads.py                  best long-put leg for each qualifying short put
├── scripts/fetchers.py                 Finnhub, CBOE and yfinance calls; rate limits, retries, preflight
├── scripts/yahoo_fetch.py              shared Yahoo throttle gate, one-call history metrics, spot price, probe
├── scripts/market_clock.py             NYSE calendar and the 9:45 ET option-phase gate
├── scripts/stage1.py                   type filter, cached stage 1, sectors, pre-cap with lazy earnings, live price refresh
├── scripts/cache.py                    atomic JSON caches (stage-1 metrics, sectors, earnings, known rejects, profiles, analyst)
├── scripts/enrich.py                   Screener Results data for the final tickers (reuses scan data + cached Finnhub calls)
├── scripts/config.py                   all tunable parameters
├── dashboard.py                        local web server (status, results, settings, start/stop)
├── dashboard.html                      the dashboard page (self-contained)
├── scripts/run_state.py                live status, run lock, results files
├── scripts/settings_schema.py          which settings are editable, limits, override loading
├── scripts/news_fetcher.py             company news -> pipe-delimited CSV
├── scripts/notifier.py                 optional HTML email via SMTP
├── scripts/historical_logger.py        appends each run's results to data/master_screener_results.csv
├── scripts/logger_setup.py             shared logger factory
├── test_scripts/           offline tests (no network): test_stage1_offline, test_pipeline_offline, test_market_clock_offline, test_enrich_offline;
│                           test_option_chain.py is a read-only smoke test for the option-chain providers
├── scripts/benchmark_quotes.py         read-only Yahoo/Finnhub speed benchmark (--probe first)
├── scripts/probe_finnhub_fields.py     read-only check of which Finnhub fields your key returns (profile, analyst, metric); prints no key
├── LICENSE                 0BSD
├── backup/                 dated copies of files before a change (e.g. screener_20261127.py)
├── run_scheduler.bat       scheduled-run launcher (also starts the dashboard)
├── start_dashboard.bat     start the dashboard
├── stop_dashboard.bat      stop the dashboard web server only
├── docs/screenshots/       README images (demo mode)
└── Archive/                v1 script and old logs/symbol lists; not used by v2
```

## 🧪 Known gaps and things to verify

- [ ] Windows-specific pieces (process checks, `taskkill`, the `.bat` launchers, Task Scheduler child-process behavior) have not been tested on a real Windows run.
- [ ] Tailscale access, and whether `tailscale serve` adds forwarding headers, has not been tested end to end.
- [ ] Throughput under Yahoo's limits varies with the day and with throttling (run `python scripts\benchmark_quotes.py --probe` first, and do not retry in a loop while throttled).
- [ ] The 9:45 wait, countdown and NYSE calendar are tested offline only (fake clock); the 2026-2027 holidays were checked against nyse.com, later years are computed from the rules. Unscheduled closures need `EXTRA_MARKET_CLOSED_DATES`.
- [ ] Yahoo's option-quote delay is unverified; a 9:45 scan may show quotes up to ~15 minutes old. Compare a few bid/ask values with your broker.
- [ ] SPX, XSP and SPXW rely on Yahoo's `^SPX` / `^XSP` price history and option chains; that these work, and that SPXW weeklies appear inside the `^SPX` chain, is unverified.
- [ ] The Finnhub `type` meanings (for example `PUBLIC` = preferreds, empty = mixed) are inferred from samples, not documented.
- [ ] `yfinance` internals used for 429 detection (`yf.shared._ERRORS`) are best-effort; a silent throttle is caught by an AAPL canary check instead.
- [ ] The Finnhub news `source` field is unverified against a live response.
- [ ] `MAX_CONTRACTS_PER_TICKER` trims only the dashboard data; the Excel file is unaffected.
- [ ] Stopping the dashboard does not stop a running scan (by design).
- [ ] The Screener Results data comes from Yahoo `fast_info` and Finnhub profile, analyst and metric calls. Check the "Ticker info table:" log line after a run, and treat unexpected dashes as missing data from those providers.
- [ ] Screener Results volume is the partial day at the time of the price refresh, and Yahoo's volume and 52-week figures can differ slightly from your broker's; Finnhub's 52-week range and Yahoo's use different methods.
- [ ] Analyst "Buy/Hold/Sell" is a simple majority of the newest month's counts from Finnhub; it is not a price target and not advice.
- [ ] Layout checks (including the Settings (i) popups) used a headless browser at desktop and phone widths; verify on your own phone over Tailscale.

## 🔌 API Notes

- **Finnhub rate limit**: the free tier allows 60 calls/min; the limiter holds at 55. It applies to Finnhub calls only (symbols, sector, earnings, news). Yahoo calls go through their own shared pacer (`YAHOO_MAX_RPS`).
- **Retries**: transient failures retry 3 times (1s → 2s → 4s; HTTP 429 waits 15s, 30s, 45s). Permanent errors (400/401/403/404) are not retried. A failed call returns `None` and the ticker is skipped or fails its filter.
- **No price history**: symbols Yahoo has no data for are counted as `price_no_data` in the run summary (and remembered as known rejects for a week).
- **IV Rank proxy**: no historical daily IV is available, so IV rank is `(current ATM IV − 52-week HV low) ÷ (HV high − HV low) × 100`, using 20-day realized volatility from yfinance. This is directionally useful but is not a true IV rank; a paid options-data provider is needed for that.
- **Sector data**: Finnhub's `finnhubIndustry`, not formal GICS.
- **Extra Finnhub calls (Screener Results table)**: about 2 per non-ETF final ticker on a cold cache (profile, analyst), plus at most 1 metric call when a Yahoo value is missing; cached afterwards, and all of them go through the same 55-calls-per-minute limiter.

<a id="safety-notes"></a>

## ⚠️ Safety Notes

- No order execution; no brokerage credentials are used.
- The dashboard is unauthenticated for reading and token-protected for changes from other devices; keep it inside Tailscale (see Dashboard). `results/` can hold trade candidates and your setting overrides; keep it out of version control as well.
- `.env` holds your API key, dashboard token and email password — never commit it. Add it to `.gitignore` before pushing anywhere.
- Logs mask tokens. If a key ever appears in an old log or in OneDrive version history, rotate the key and delete those logs or versions.
- Analyst data in the Screener Results table is third-party opinion from published ratings; it is context, not a recommendation.
- `data/master_screener_results.csv` is append-only.
- Conservative (natural) pricing plus strict long-leg checks and the 10% minimum return on risk can leave few or no spreads on a given day. Check the run-log rejection counts (`spread_leg_rej_*`) before loosening settings.
- `CS_Max_Contracts` / `CSP_Max_Contracts` have a floor of 1, so a trade can exceed the risk budget.
- The screener may return zero results when no stock has an IV rank in the 40–60 window. That is expected, not a bug.
- With the current `MAX_STOCK_PRICE` and `MAX_RISK_PCT`, results can include high-priced stocks and sub-$5 stocks, and the per-trade risk budget is large. Review these settings against your intent before acting on any output.

## 📄 License

0BSD (BSD Zero Clause License): use, copy, modify and distribute freely, with no attribution required. See [LICENSE](LICENSE).

Permission to use, copy, modify, and/or distribute this software for any purpose with or without fee is hereby granted.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY SPECIAL, DIRECT, INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR PERFORMANCE OF THIS SOFTWARE.

## 📜 Disclaimer

> This tool is an educational, rule-based pre-trade screener and not financial advice.
>
> It was built by a hobbyist with no financial, tax, legal, or investment credentials, and it may contain errors or wrong assumptions. It provides no investment, tax, or legal advice and recommends no securities, strikes, or trading strategies.
>
> Every verdict is an estimate from a simplified model: delayed (not real-time) quotes, Greeks computed from a simplified model, and a model-based probability of profit. Verify anything important with a qualified professional, and against your own broker's live data, before acting on it.
>
> Provided as-is, with no warranty of accuracy or fitness for any purpose. You use it entirely at your own risk.

---

**Connect With me: [LinkedIn](https://www.linkedin.com/in/pranaysrivastava/)** · [GitHub](https://github.com/captarcher1) · [Portfolio](https://pranaysrivastava.vercel.app)
