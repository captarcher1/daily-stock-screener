"""
benchmark_quotes.py (v2) -- READ-ONLY speed test for replacing the Finnhub /quote call.

Writes no files and places no orders. It only makes data requests and prints a report.

What it does
  0. Probe: ONE yfinance request. If Yahoo is throttling this IP, it stops (no point testing).
  A. Finnhub /quote, serial (today's step). Reports steady-state, not the initial burst.
  C. yfinance 1y history ramp: 1, 2, 4, 8, 16 workers. Stops at the first sign of throttling and
     reports the highest CLEAN worker count and its rate. One request returns price, 30d avg
     volume, SMA9 and 20d HV.
  D. yf.download, one batch (validated: a test with <90% good symbols is marked INVALID).
  E. yfinance fast_info last price x4 workers (for refreshing survivors).

Usage (from this folder):
    python scripts\benchmark_quotes.py --probe             # one request: is Yahoo throttling me right now?
    python scripts\benchmark_quotes.py --skip-finnhub      # yfinance tests only (recommended after test A)
    python scripts\benchmark_quotes.py --universe          # 100 random NYSE+NASDAQ symbols (2 Finnhub calls)
    python scripts\benchmark_quotes.py -n 50 --pause 60

A test is only VALID if at least 90% of symbols returned usable data. INVALID tests print no
projection and are ignored in the verdict. Projections are extrapolations, not measurements.
"""
import argparse
import math
import random
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np

SAMPLE = (
    "AAPL MSFT NVDA AMZN GOOGL META TSLA AVGO COST NFLX AMD INTC CSCO ORCL ADBE QCOM TXN PEP KO WMT "
    "JPM BAC WFC C GS MS V MA PYPL XOM CVX COP SLB PFE MRK JNJ ABBV LLY UNH CVS DIS NKE SBUX MCD HD "
    "LOW TGT F GM BA CAT DE GE HON UPS FDX T VZ TMUS CMCSA PLTR SOFI RIVN LCID NIO UBER LYFT SNAP PINS "
    "SQ SHOP ROKU ZM DOCU CRWD NET DDOG SNOW MU AMAT LRCX KLAC MRVL ON SMCI ARM RBLX COIN HOOD MARA "
    "RIOT CLF X AAL DAL UAL CCL"
).split()

VALID_FRACTION = 0.90


def is_rate_limited(exc):
    t = (type(exc).__name__ + " " + str(exc)).lower()
    return "ratelimit" in t or "429" in t or "too many" in t


def derive(df):
    """Fields the screener needs, from daily candles. Returns dict or None."""
    if df is None or len(df) < 30:
        return None
    close, vol = df["Close"].astype(float), df["Volume"].astype(float)
    lr = np.log(close / close.shift(1))
    hv = lr.rolling(20).std() * math.sqrt(252)
    hv = hv.dropna()
    return {
        "price": float(close.iloc[-1]),
        "avg_vol30": float(vol.tail(30).mean()),
        "sma9": float(close.tail(9).mean()),
        "hv_last": float(hv.iloc[-1]) if hv.size else None,
    }


def timed_map(fn, symbols, workers, progress=True):
    """Run fn over symbols. Returns (elapsed, results{sym:val}, errors{sym:exc})."""
    results, errors = {}, {}

    def one(s):
        try:
            results[s] = fn(s)
        except Exception as exc:          # noqa: BLE001 - benchmark must not crash
            errors[s] = exc

    t0 = time.perf_counter()
    if workers <= 1:
        for i, s in enumerate(symbols, 1):
            one(s)
            if progress and (i % 10 == 0 or i == len(symbols)):
                print(f"   ... {i}/{len(symbols)} done, {time.perf_counter() - t0:.0f}s elapsed", flush=True)
    else:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            list(ex.map(one, symbols))
    return time.perf_counter() - t0, results, errors


def judge(name, elapsed, n, ok, errors, total_universe, note="", steady_rate=None):
    """Print one result line. Returns dict(valid, throttled, rate)."""
    thr = sum(1 for e in errors.values() if is_rate_limited(e))
    valid = n > 0 and ok / n >= VALID_FRACTION
    rate_ok = ok / elapsed if elapsed else 0.0           # GOOD symbols per second
    status = "VALID" if valid else "INVALID"
    flag = "  << THROTTLED" if thr else ""
    print(f"{name:<36} {elapsed:6.1f}s  good {ok:>3}/{n}  errors {len(errors):>3} (rate-limit {thr})  [{status}]{flag}")
    if valid:
        eff = steady_rate if steady_rate else rate_ok
        proj = total_universe / eff / 60 if eff else float("inf")
        extra = f"measured {rate_ok:.2f} good sym/s" + (f"; steady-state {steady_rate:.2f}/s" if steady_rate else "")
        print(f"{'':<36} {extra}; projected for {total_universe:,} symbols: ~{proj:,.0f} min {note}")
    else:
        print(f"{'':<36} no projection: fewer than {VALID_FRACTION:.0%} of symbols returned data (speed would be meaningless)")
    return {"valid": valid, "throttled": thr > 0 or not valid, "rate": rate_ok}


def yahoo_probe(yf, symbol="AAPL"):
    """One cheap request. Returns (ok, message)."""
    try:
        df = yf.Ticker(symbol).history(period="5d", interval="1d")
        if df is None or df.empty:
            return False, "empty response (often means Yahoo is throttling)"
        return True, f"OK ({len(df)} rows)"
    except Exception as exc:              # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-n", type=int, default=100, help="number of symbols (default 100)")
    ap.add_argument("--universe", action="store_true", help="sample random NYSE+NASDAQ symbols via Finnhub")
    ap.add_argument("--skip-finnhub", action="store_true", help="skip test A (slow: rate-limited)")
    ap.add_argument("--probe", action="store_true", help="only check whether Yahoo is throttling, then exit")
    ap.add_argument("--force", action="store_true", help="run yfinance tests even if the probe fails")
    ap.add_argument("--pause", type=float, default=30.0, help="seconds between tests (default 30)")
    ap.add_argument("--total", type=int, default=8650, help="universe size for projections (default 8650)")
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()

    print("Loading libraries... (the first import of yfinance can take 1-2 minutes on Windows; do not press Ctrl+C)", flush=True)
    t_imp = time.perf_counter()
    import yfinance as yf
    print(f"Libraries loaded in {time.perf_counter() - t_imp:.1f}s  |  yfinance {yf.__version__}", flush=True)

    ok, msg = yahoo_probe(yf)
    print(f"Yahoo probe (1 request): {msg}", flush=True)
    if args.probe:
        return 0 if ok else 2
    if not ok and not args.force:
        print("\nYahoo is throttling this IP right now, so yfinance results would be meaningless and more requests may\n"
              "extend the block. Wait (30-60 min is a sensible first try), run with --probe until it says OK, then rerun.\n"
              "Use --force to run anyway.")
        return 2

    fh = None
    if not args.skip_finnhub or args.universe:
        print("Loading project modules (config, fetchers)...", flush=True)
        import fetchers as fh                     # project module: key, limiter, retry

    if args.universe:
        random.seed(args.seed)
        pool = []
        for ex_code in ("XNYS", "XNAS"):
            pool += [s.get("symbol", "").strip() for s in fh.fetch_symbols(ex_code)]
        pool = [s for s in pool if s and "." not in s]
        symbols = random.sample(pool, min(args.n, len(pool)))
        print(f"Sampled {len(symbols)} random symbols from {len(pool):,} (includes funds/junk, like the real run)")
    else:
        symbols = SAMPLE[: args.n]
        print(f"Using {len(symbols)} well-known tickers (cleaner than the real universe; use --universe for realism)")
    n = len(symbols)
    print("-" * 104)

    fin_prices, rates, best_c = {}, {}, {}

    # A. Finnhub /quote serial
    if not args.skip_finnhub:
        steady = fh.API_RATE_LIMIT / fh.API_RATE_PERIOD
        print(f"A. Finnhub /quote serial (cap {fh.API_RATE_LIMIT}/{fh.API_RATE_PERIOD}s; first calls are an instant burst)", flush=True)
        el, res, err = timed_map(fh.fetch_current_price, symbols, 1)
        fin_prices = {s: v for s, v in res.items() if v}
        r = judge("A. Finnhub /quote (serial)", el, n, len(fin_prices), err, args.total,
                  "(steady-state = the rate cap; a 100-symbol sample is burst-inflated)", steady_rate=steady)
        rates["A"] = steady if r["valid"] else None
        time.sleep(args.pause)

    def hist(s):
        return derive(yf.Ticker(s).history(period="1y", interval="1d", auto_adjust=True))

    # C. yfinance 1y history ramp, stop at first throttle
    aborted = False
    for w in (1, 2, 4, 8, 16):
        print(f"C. yfinance 1y history, {w} worker(s)...", flush=True)
        el, res, err = timed_map(hist, symbols, w, progress=(w == 1))
        good = {s: v for s, v in res.items() if v}
        r = judge(f"C. yfinance 1y history x{w}", el, n, len(good), err, args.total,
                  "(price, avg vol, SMA9, HV in one request)")
        if r["valid"]:
            rates[f"C{w}"] = r["rate"]
            best_c = good
        if r["throttled"]:
            print(f"   Throttling detected at {w} worker(s): stopping the ramp (and skipping D/E) to avoid deepening the block.")
            aborted = True
            break
        time.sleep(args.pause)

    if not aborted:
        # D. yf.download one batch
        t0 = time.perf_counter()
        d_ok, d_err = {}, {}
        try:
            df = yf.download(symbols, period="1y", interval="1d", group_by="ticker",
                             threads=True, progress=False, auto_adjust=True)
            for s in symbols:
                try:
                    v = derive(df[s].dropna(how="all"))
                    if v:
                        d_ok[s] = v
                except Exception:                     # noqa: BLE001
                    pass
        except Exception as exc:                      # noqa: BLE001
            d_err = {"batch": exc}
        el = time.perf_counter() - t0
        try:                                          # yfinance records per-symbol failures here (internal; best effort)
            shared = getattr(yf, "shared", None)
            e = getattr(shared, "_ERRORS", {}) if shared else {}
            for k, v in e.items():
                d_err[k] = v if isinstance(v, Exception) else RuntimeError(str(v))
        except Exception:                             # noqa: BLE001
            pass
        r = judge("D. yf.download (one batch)", el, n, len(d_ok), d_err, args.total)
        if r["valid"]:
            rates["D"] = r["rate"]
        time.sleep(args.pause)

        # E. fast_info
        el, res, err = timed_map(lambda s: float(yf.Ticker(s).fast_info["last_price"]), symbols, 4)
        ok_e = {s: v for s, v in res.items() if v}
        judge("E. yfinance fast_info x4", el, n, len(ok_e), err, args.total, "(live price only; use for survivors)")

    # Price agreement
    print("-" * 104)
    diffs = [abs(best_c[s]["price"] - fin_prices[s]) / fin_prices[s] * 100
             for s in best_c if s in fin_prices and fin_prices[s]]
    if diffs:
        print(f"Price agreement, yfinance last close vs Finnhub quote ({len(diffs)} symbols): "
              f"median {statistics.median(diffs):.2f}%, 95th pct {np.percentile(diffs, 95):.2f}%, max {max(diffs):.2f}%")
        print("  (a gap is expected during market hours: close = previous day, quote = live)")
    else:
        print("Price agreement not computed (needs a valid Finnhub test and a valid yfinance test).")

    # Verdict: valid tests only
    cands = {k: v for k, v in rates.items() if k != "A" and v}
    if rates.get("A") and cands:
        k, v = max(cands.items(), key=lambda kv: kv[1])
        print(f"Best VALID yfinance option: {k} at {v:.2f} good sym/s = {v / rates['A']:.1f}x the Finnhub quote cap "
              f"({rates['A']:.2f} sym/s)")
    elif cands:
        k, v = max(cands.items(), key=lambda kv: kv[1])
        print(f"Best VALID yfinance option: {k} at {v:.2f} good sym/s (no Finnhub baseline in this run)")
    else:
        print("No VALID yfinance test: nothing to conclude about speed. Wait for the Yahoo throttle to clear and rerun.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
