#!/usr/bin/env python3
"""Append/update a local trade record after an execution.

Use this immediately after any trade is executed. Values are portfolio percentages,
not internal dollar amounts.

Example:
  scripts/log_trade.py --symbol GFS --side BUY --allocation-pct 15 --entry-price 85.52 \
    --stop-loss 74 --take-profit 118 --instrument-id 8593 --notes "semi momentum"

Close example:
  scripts/log_trade.py --close TRADE_ID --exit-price 92.10 --notes "take profit/manual exit"
"""
from __future__ import annotations

import argparse
import uuid
from etoro_common import TRADES_FILE, now_iso, read_jsonl, rewrite_jsonl, append_jsonl


def close_trade(trade_id: str, exit_price: float, notes: str = "") -> None:
    rows = read_jsonl(TRADES_FILE)
    found = False
    for r in rows:
        if r.get("trade_id") == trade_id:
            found = True
            r["status"] = "CLOSED"
            r["closed_at"] = now_iso()
            r["exit_price"] = exit_price
            r["exit_notes"] = notes
            entry = float(r["entry_price"])
            side = r.get("side", "BUY")
            pnl = (exit_price / entry - 1) * 100
            if side == "SELL":
                pnl = -pnl
            r["realized_pnl_pct"] = pnl
            break
    if not found:
        raise SystemExit(f"Trade not found: {trade_id}")
    rewrite_jsonl(TRADES_FILE, rows)
    print(f"Closed {trade_id} at {exit_price}")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--close", dest="close_id", help="Trade ID to mark CLOSED")
    p.add_argument("--exit-price", type=float)
    p.add_argument("--symbol")
    p.add_argument("--side", choices=["BUY", "SELL"], default="BUY")
    p.add_argument("--allocation-pct", type=float)
    p.add_argument("--entry-price", type=float)
    p.add_argument("--stop-loss", type=float)
    p.add_argument("--take-profit", type=float)
    p.add_argument("--instrument-id", type=int)
    p.add_argument("--position-id", help="eToro positionID if available")
    p.add_argument("--order-id", help="eToro order ID if available")
    p.add_argument("--notes", default="")
    args = p.parse_args()

    if args.close_id:
        if args.exit_price is None:
            raise SystemExit("--exit-price is required with --close")
        close_trade(args.close_id, args.exit_price, args.notes)
        return

    required = ["symbol", "allocation_pct", "entry_price"]
    missing = [x for x in required if getattr(args, x) is None]
    if missing:
        raise SystemExit("Missing required args: " + ", ".join("--" + m.replace("_", "-") for m in missing))

    trade = {
        "trade_id": str(uuid.uuid4()),
        "status": "OPEN",
        "opened_at": now_iso(),
        "symbol": args.symbol.upper(),
        "side": args.side,
        "allocation_pct": args.allocation_pct,
        "entry_price": args.entry_price,
        "stop_loss": args.stop_loss,
        "take_profit": args.take_profit,
        "instrument_id": args.instrument_id,
        "position_id": args.position_id,
        "order_id": args.order_id,
        "notes": args.notes,
    }
    append_jsonl(TRADES_FILE, trade)
    print("Logged trade:")
    print(trade["trade_id"])


if __name__ == "__main__":
    main()
