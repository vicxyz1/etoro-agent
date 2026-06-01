#!/usr/bin/env python3
"""Check eToro live bid/ask rates and optionally save snapshots.

Examples:
  scripts/check_live_rates.py SMH AMD APLD RKLB IONQ
  scripts/check_live_rates.py --strategy-id alpha-30d-2026-05-22
  scripts/check_live_rates.py --ids 6357,1832,9453 --json
"""
from __future__ import annotations

import argparse
import json
import uuid
from pathlib import Path

import requests

from etoro_common import API_KEY, BASE_URL, DATA_DIR, append_jsonl, get_symbol_quote, now_iso, read_jsonl, require_user_key, sleep_for_rate_limit

LIVE_RATES_FILE = DATA_DIR / "live_rates.jsonl"
PAPER_ORDERS_FILE = DATA_DIR / "paper_orders.jsonl"


def load_strategy_instruments(strategy_id: str) -> list[tuple[str, int]]:
    rows = [r for r in read_jsonl(PAPER_ORDERS_FILE) if r.get("strategy_id") == strategy_id]
    if not rows:
        raise SystemExit(f"No paper orders found for strategy_id={strategy_id}")
    out = []
    for r in rows:
        iid = r.get("instrument_id")
        if iid is None:
            raise SystemExit(f"Missing instrument_id for {r.get('symbol')} in {PAPER_ORDERS_FILE}")
        out.append((r["symbol"].upper(), int(iid)))
    return out


def resolve_symbols(symbols: list[str]) -> list[tuple[str, int]]:
    out = []
    for symbol in symbols:
        q = get_symbol_quote(symbol)
        iid = q.get("instrument_id")
        if iid is None:
            raise RuntimeError(f"No instrument ID resolved for {symbol}")
        out.append((symbol.upper(), int(iid)))
        sleep_for_rate_limit(3.5)
    return out


def fetch_live_rates(instrument_ids: list[int]) -> dict:
    """Fetch live eToro bid/ask rates.

    The endpoint currently fails for some requests when commas are URL-encoded as
    %2C, so build the query string with raw comma separators.
    """
    if not instrument_ids:
        raise ValueError("instrument_ids cannot be empty")
    if len(instrument_ids) > 100:
        raise ValueError("instrumentIds maxItems is 100")

    ids = ",".join(str(i) for i in instrument_ids)
    url = f"{BASE_URL}/market-data/instruments/rates?instrumentIds={ids}"
    headers = {
        "Accept": "application/json",
        "User-Agent": "Mozilla/5.0",
        "x-request-id": str(uuid.uuid4()),
        "x-api-key": API_KEY,
        "x-user-key": require_user_key(),
    }
    resp = requests.get(url, headers=headers, timeout=30)
    if resp.status_code >= 400:
        raise RuntimeError(f"GET {url} failed: HTTP {resp.status_code}: {resp.text[:1000]}")
    return resp.json() if resp.text else {}


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("symbols", nargs="*", help="Tickers, e.g. SMH AMD APLD RKLB IONQ")
    p.add_argument("--csv", help="Comma-separated tickers")
    p.add_argument("--ids", help="Comma-separated eToro instrument IDs")
    p.add_argument("--strategy-id", help="Load symbols/instrument IDs from data/paper_orders.jsonl")
    p.add_argument("--no-save", action="store_true", help=f"Do not append to {LIVE_RATES_FILE}")
    p.add_argument("--json", action="store_true", help="Print JSON instead of table")
    args = p.parse_args()

    symbol_ids: list[tuple[str, int]] = []
    if args.strategy_id:
        symbol_ids.extend(load_strategy_instruments(args.strategy_id))
    if args.ids:
        symbol_ids.extend((str(i), int(i)) for i in args.ids.split(",") if i.strip())

    symbols = [s.upper() for s in args.symbols]
    if args.csv:
        symbols += [s.strip().upper() for s in args.csv.split(",") if s.strip()]
    if symbols:
        symbol_ids.extend(resolve_symbols(symbols))

    # De-duplicate by instrument ID while preserving order.
    seen = set()
    deduped = []
    for symbol, iid in symbol_ids:
        if iid not in seen:
            deduped.append((symbol, iid))
            seen.add(iid)
    symbol_ids = deduped

    if not symbol_ids:
        raise SystemExit("Provide symbols, --csv, --ids, or --strategy-id")

    symbol_by_id = {iid: symbol for symbol, iid in symbol_ids}
    data = fetch_live_rates([iid for _, iid in symbol_ids])
    timestamp = now_iso()
    rows = []
    for r in data.get("rates", []):
        iid = int(r.get("instrumentID"))
        bid = r.get("bid")
        ask = r.get("ask")
        spread = ask - bid if ask is not None and bid is not None else None
        mid = (ask + bid) / 2 if ask is not None and bid is not None else None
        spread_pct = spread / mid * 100 if spread is not None and mid else None
        row = {
            "timestamp": timestamp,
            "symbol": symbol_by_id.get(iid, str(iid)),
            "instrument_id": iid,
            "bid": bid,
            "ask": ask,
            "spread": spread,
            "spread_pct": spread_pct,
            "last_execution": r.get("lastExecution"),
            "rate_date": r.get("date"),
            "conversion_rate_bid": r.get("conversionRateBid"),
            "conversion_rate_ask": r.get("conversionRateAsk"),
        }
        rows.append(row)
        if not args.no_save:
            append_jsonl(LIVE_RATES_FILE, row)

    if args.json:
        print(json.dumps(rows, indent=2))
        return

    print(f"{'Ticker':<7} {'ID':>7} {'Bid':>10} {'Ask':>10} {'Spread':>10} {'Spread%':>9} {'LastExec':>10}  Rate Date")
    for r in rows:
        print(
            f"{r['symbol']:<7} {r['instrument_id']:>7} "
            f"{(r['bid'] if r['bid'] is not None else 0):>10.2f} "
            f"{(r['ask'] if r['ask'] is not None else 0):>10.2f} "
            f"{(r['spread'] if r['spread'] is not None else 0):>10.2f} "
            f"{(r['spread_pct'] if r['spread_pct'] is not None else 0):>8.3f}% "
            f"{(r['last_execution'] if r['last_execution'] is not None else 0):>10.2f}  "
            f"{r['rate_date']}"
        )


if __name__ == "__main__":
    main()
