#!/usr/bin/env python3
"""Check real eToro portfolio positions and pending orders.

Examples:
  scripts/check_etoro_portfolio.py
  scripts/check_etoro_portfolio.py --watch 300
  scripts/check_etoro_portfolio.py --json
"""
from __future__ import annotations

import argparse
import json
import time
import uuid
from datetime import datetime, timezone

import requests

from etoro_common import API_KEY, BASE_URL, api_get, api_headers, now_iso, require_user_key


def pct(part: float, total: float) -> float:
    return (part / total * 100.0) if total else 0.0


def fetch_instrument_map(instrument_ids: list[int]) -> dict[int, dict]:
    """Return instrument metadata keyed by ID.

    This endpoint requires raw comma separators; encoded commas may fail.
    """
    ids = sorted({int(i) for i in instrument_ids if i is not None})
    if not ids:
        return {}
    out: dict[int, dict] = {}
    for i in range(0, len(ids), 100):
        chunk = ids[i : i + 100]
        raw_ids = ",".join(str(x) for x in chunk)
        url = f"{BASE_URL}/market-data/instruments?instrumentIds={raw_ids}"
        headers = api_headers(require_auth=True)
        resp = requests.get(url, headers=headers, timeout=30)
        if resp.status_code >= 400:
            continue
        for item in resp.json().get("instrumentDisplayDatas", []):
            iid = item.get("instrumentID")
            if iid is not None:
                out[int(iid)] = item
    return out


def collect_ids(client_portfolio: dict) -> list[int]:
    ids = []
    for key in ("positions", "orders", "ordersForOpen", "ordersForClose", "ordersForCloseMultiple"):
        for row in client_portfolio.get(key, []) or []:
            iid = row.get("instrumentID") or row.get("instrumentId") or row.get("InstrumentID")
            if iid is not None:
                ids.append(int(iid))
    for mirror in client_portfolio.get("mirrors", []) or []:
        for key in ("positions", "ordersForOpen", "ordersForClose", "ordersForCloseMultiple"):
            for row in mirror.get(key, []) or []:
                iid = row.get("instrumentID") or row.get("instrumentId") or row.get("InstrumentID")
                if iid is not None:
                    ids.append(int(iid))
    return ids


def amount(row: dict) -> float:
    return float(row.get("amount") or row.get("initialAmountInDollars") or 0.0)


def portfolio_total(cp: dict) -> float:
    """Simple denominator for weights: cash + direct positions + direct pending orders."""
    cash = float(cp.get("credit") or 0.0)
    pos_amt = sum(amount(p) for p in cp.get("positions", []) or [])
    order_amt = sum(amount(o) for o in cp.get("orders", []) or [])
    order_open_amt = sum(amount(o) for o in cp.get("ordersForOpen", []) or [])
    return cash + pos_amt + order_amt + order_open_amt


def symbol_for(iid: int | None, instruments: dict[int, dict]) -> str:
    if iid is None:
        return "?"
    meta = instruments.get(int(iid), {})
    return meta.get("symbolFull") or meta.get("instrumentDisplayName") or str(iid)


def compact_order(row: dict, instruments: dict[int, dict], total: float) -> dict:
    iid = row.get("instrumentID") or row.get("instrumentId") or row.get("InstrumentID")
    amt = amount(row)
    return {
        "order_id": row.get("orderID") or row.get("orderId"),
        "symbol": symbol_for(iid, instruments),
        "instrument_id": iid,
        "side": "BUY" if row.get("isBuy", True) else "SELL/SHORT",
        "weight_pct": pct(amt, total),
        "rate": row.get("rate") or row.get("triggerRate"),
        "stop_loss": row.get("stopLossRate"),
        "take_profit": row.get("takeProfitRate"),
        "leverage": row.get("leverage"),
        "units": row.get("units"),
        "opened_at": row.get("openDateTime"),
    }


def compact_position(row: dict, instruments: dict[int, dict], total: float) -> dict:
    iid = row.get("instrumentID") or row.get("instrumentId") or row.get("InstrumentID")
    amt = amount(row)
    return {
        "position_id": row.get("positionID"),
        "symbol": symbol_for(iid, instruments),
        "instrument_id": iid,
        "side": "BUY" if row.get("isBuy", True) else "SELL/SHORT",
        "weight_pct": pct(amt, total),
        "open_rate": row.get("openRate"),
        "stop_loss": row.get("stopLossRate"),
        "take_profit": row.get("takeProfitRate"),
        "leverage": row.get("leverage"),
        "units": row.get("units"),
        "opened_at": row.get("openDateTime"),
    }


def snapshot() -> dict:
    data = api_get("/trading/info/portfolio")
    cp = data.get("clientPortfolio", {})
    instruments = fetch_instrument_map(collect_ids(cp))
    total = portfolio_total(cp)
    positions = [compact_position(p, instruments, total) for p in cp.get("positions", []) or []]
    orders = [compact_order(o, instruments, total) for o in cp.get("orders", []) or []]
    orders_for_open = [compact_order(o, instruments, total) for o in cp.get("ordersForOpen", []) or []]
    cash_weight = pct(float(cp.get("credit") or 0.0), total)
    return {
        "timestamp": now_iso(),
        "cash_weight_pct": cash_weight,
        "positions": positions,
        "pending_orders": orders + orders_for_open,
        "counts": {
            "positions": len(positions),
            "pending_orders": len(orders) + len(orders_for_open),
            "mirrors": len(cp.get("mirrors", []) or []),
        },
    }


def print_report(s: dict) -> None:
    print(f"\n{datetime.now(timezone.utc).isoformat()} eToro portfolio")
    print(f"Cash weight: {s['cash_weight_pct']:.2f}%")

    print("\nOpen positions:")
    if not s["positions"]:
        print("- none")
    for p in s["positions"]:
        print(
            f"- {p['symbol']:<6} {p['side']:<10} weight={p['weight_pct']:.2f}% "
            f"open={p.get('open_rate')} SL={p.get('stop_loss')} TP={p.get('take_profit')} "
            f"id={p.get('position_id')}"
        )

    print("\nPending orders:")
    if not s["pending_orders"]:
        print("- none")
    for o in s["pending_orders"]:
        print(
            f"- {o['symbol']:<6} {o['side']:<10} weight={o['weight_pct']:.2f}% "
            f"rate={o.get('rate')} SL={o.get('stop_loss')} TP={o.get('take_profit')} "
            f"id={o.get('order_id')}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Check real eToro positions and pending orders.")
    parser.add_argument("--watch", type=int, metavar="SECONDS", help="Repeat every N seconds until interrupted")
    parser.add_argument("--json", action="store_true", help="Print JSON instead of a compact report")
    args = parser.parse_args()

    require_user_key()
    while True:
        s = snapshot()
        if args.json:
            print(json.dumps(s, indent=2, sort_keys=True))
        else:
            print_report(s)
        if not args.watch:
            break
        time.sleep(args.watch)


if __name__ == "__main__":
    main()
