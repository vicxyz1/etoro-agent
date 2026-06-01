#!/usr/bin/env python3
"""Check eToro live/current prices for symbols and save a snapshot.

Usage:
  scripts/check_prices.py RKLB GFS IONQ
  scripts/check_prices.py --csv RKLB,GFS,IONQ
"""
from __future__ import annotations

import argparse
import json
from etoro_common import SNAPSHOTS_FILE, append_jsonl, get_symbol_quote, sleep_for_rate_limit


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("symbols", nargs="*", help="Tickers, e.g. RKLB GFS IONQ")
    p.add_argument("--csv", help="Comma-separated tickers")
    p.add_argument("--no-save", action="store_true", help="Do not append to data/price_snapshots.jsonl")
    p.add_argument("--json", action="store_true", help="Print JSON instead of table")
    args = p.parse_args()

    symbols = list(args.symbols)
    if args.csv:
        symbols += [s.strip() for s in args.csv.split(",") if s.strip()]
    symbols = [s.upper() for s in symbols]
    if not symbols:
        raise SystemExit("Provide at least one symbol")

    rows = []
    for sym in symbols:
        q = get_symbol_quote(sym)
        rows.append(q)
        if not args.no_save:
            append_jsonl(SNAPSHOTS_FILE, q)
        sleep_for_rate_limit()

    if args.json:
        print(json.dumps(rows, indent=2))
        return

    print(f"{'Ticker':<7} {'Price':>10} {'Daily%':>9} {'Weekly%':>9} {'Monthly%':>9} {'Buy':>5} {'Open':>5}  Name")
    for r in rows:
        print(
            f"{r['symbol']:<7} "
            f"{(r['price'] if r['price'] is not None else 0):>10.2f} "
            f"{(r['daily_change_pct'] if r['daily_change_pct'] is not None else 0):>9.2f} "
            f"{(r['weekly_change_pct'] if r['weekly_change_pct'] is not None else 0):>9.2f} "
            f"{(r['monthly_change_pct'] if r['monthly_change_pct'] is not None else 0):>9.2f} "
            f"{str(r['buy_enabled']):>5} {str(r['exchange_open']):>5}  {r.get('name') or ''}"
        )


if __name__ == "__main__":
    main()
