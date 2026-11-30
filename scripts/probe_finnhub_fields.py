#!/usr/bin/env python3
"""
Probe: which Finnhub fields does YOUR key return for the dashboard info table?
Prints field NAMES and sample values only (never the API key). Run:  python scripts\probe_finnhub_fields.py
Optional symbols:  python scripts\probe_finnhub_fields.py AAPL QQQ
"""
import sys
import fetchers


def main(symbols):
    for sym in symbols:
        print(f"\n===== {sym} =====")
        try:
            p = fetchers.fetch_company_profile(sym)
            print("profile2 keys:", sorted((p or {}).keys()))
            print("  name:", (p or {}).get('name'), "| exchange:", (p or {}).get('exchange'),
                  "| marketCapitalization (millions):", (p or {}).get('marketCapitalization'))
        except Exception as exc:                                   # noqa: BLE001
            print("profile2 failed:", type(exc).__name__, str(exc)[:120])
        try:
            r = fetchers.fetch_recommendation(sym)
            print("recommendation rows:", len(r or []))
            if r:
                print("  newest:", r[0])
        except Exception as exc:                                   # noqa: BLE001
            print("recommendation failed:", type(exc).__name__, str(exc)[:120])
        try:
            m = fetchers.fetch_basic_financials(sym)
            keys = sorted((m or {}).keys())
            print("metric keys:", len(keys))
            for k in ('52WeekHigh', '52WeekLow', '3MonthAverageTradingVolume'):
                print(f"  {k}:", (m or {}).get(k, 'MISSING'))
        except Exception as exc:                                   # noqa: BLE001
            print("metric failed:", type(exc).__name__, str(exc)[:120])


if __name__ == '__main__':
    main(sys.argv[1:] or ['AAPL', 'QQQ'])
