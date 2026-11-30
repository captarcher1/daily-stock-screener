#!/usr/bin/env python3
"""
================================================================================
Script Name  : test_option_chain.py
Purpose      : Manual smoke test for the option-chain providers (CBOE / yfinance /
               Finnhub). Read-only: prints results, writes no files, places no orders.
               Run this BEFORE the full screener to confirm real data looks right.
Usage        : python test_scripts\test_option_chain.py                       (AAPL DIS F, configured providers)
               python test_scripts\test_option_chain.py SPY KO --provider cboe
               python test_scripts\test_option_chain.py AAPL --provider yfinance
               python test_scripts\test_option_chain.py AAPL --raw             (show CBOE field names)
What to check:
    - IV values are decimals (about 0.20-0.80), not 20-80
    - delta is negative for puts, theta is negative, gamma small and positive
    - 'Passing option filters' is above 0 for at least one liquid ticker
================================================================================
"""
import argparse
import logging
from datetime import datetime

logging.basicConfig(level=logging.INFO, format='%(levelname)-7s %(message)s')

import fetchers
from config import MIN_DTE, MAX_DTE
from filters import passes_option_filters


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument('tickers', nargs='*', default=['AAPL', 'DIS', 'F'])
    ap.add_argument('--provider', choices=['cboe', 'yfinance', 'finnhub'])
    ap.add_argument('--raw', action='store_true', help='print first raw CBOE contract')
    args = ap.parse_args()

    for t in (x.upper() for x in args.tickers):
        print('\n' + '=' * 70)
        print(f'{t}')
        if args.raw:
            payload = fetchers._fetch_cboe_raw(t)
            data = (payload or {}).get('data') or {}
            print('  top-level data keys:', sorted(k for k in data if k != 'options'))
            opts = data.get('options') or []
            print('  contracts:', len(opts))
            if opts:
                print('  first contract:', opts[0])
        chain = (fetchers._chain_from_provider(args.provider, t) if args.provider
                 else fetchers.fetch_option_chain(t))
        if not chain:
            print('  NO USABLE CHAIN')
            continue
        now = datetime.now()
        in_window = []
        for b in chain:
            dte = (datetime.strptime(b['expirationDate'], '%Y-%m-%d') - now).days
            if MIN_DTE <= dte <= MAX_DTE:
                in_window += [(dte, b['expirationDate'], o) for o in b['options']]
        print(f'  expiries: {len(chain)}   puts in DTE window {MIN_DTE}-{MAX_DTE}: {len(in_window)}')
        reasons, passing = {}, 0
        for _, _, o in in_window:
            ok, m = passes_option_filters(o, 50.0)   # IV rank forced to 50 to test option filters only
            passing += ok
            if not ok and m.get('reject_reason') not in (None, 'iv_rank'):
                reasons[m['reject_reason']] = reasons.get(m['reject_reason'], 0) + 1
        print(f'  Passing option filters (IV rank assumed 50): {passing}')
        print(f'  Reject reasons: {dict(sorted(reasons.items(), key=lambda kv: -kv[1]))}')
        sample = sorted(in_window, key=lambda x: abs(abs(x[2]["greeks"]["delta"]) - 0.2))[:3]
        for dte, exp, o in sample:
            g = o['greeks']
            print(f"  sample {exp} (DTE {dte}) K={o['strikePrice']:<8} bid={o['bid']:<6} ask={o['ask']:<6} "
                  f"IV={o['impliedVolatility']:.3f} delta={g['delta']:.3f} gamma={g['gamma']:.4f} "
                  f"theta={g['theta']:.4f} OI={o['openInterest']}")
    print('\\nProviders used:', dict(fetchers.chain_provider_stats))


if __name__ == '__main__':
    main()
