#!/usr/bin/env python3
"""Prepare approval-gated MRVL/SMH momentum execution plan.

This script is intentionally non-executing: it never submits/cancels eToro
orders. It inspects live pending orders plus the local approval queue, then
builds Telegram-approval queue items for:
  1) cancelling stale live eToro pending orders,
  2) retiring stale local queued order approvals, and
  3) reviewing fresh post-open limit-order candidates.

Use --write-queue only when you want the Telegram approval bot to request
approval. Approval still does not execute trades automatically.
"""
from __future__ import annotations

import argparse
import json
from copy import deepcopy
from pathlib import Path

from check_etoro_portfolio import snapshot as portfolio_snapshot
from check_live_rates import fetch_live_rates, resolve_symbols
from etoro_common import ROOT, now_iso

QUEUE_FILE = ROOT / "config" / "confirmed_order_queue.json"
STALE_LEVELS = {
    "MRVL": {303.0, 308.0},
    "SMH": {648.0, 655.0},
}
ACTIVE_LOCAL_STATUSES = {"confirmed", "confirmed_notify_only", "pending", "pending_approval", "approval_requested", "approved"}


def load_queue(path: Path) -> list[dict]:
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise SystemExit(f"Queue must be a JSON array: {path}")
    return data


def save_queue(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def approx_level(value: object) -> float | None:
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return None


def is_stale(symbol: str, level: object) -> bool:
    rounded = approx_level(level)
    return rounded is not None and rounded in STALE_LEVELS.get(symbol.upper(), set())


def live_stale_orders() -> list[dict]:
    snap = portfolio_snapshot(include_pnl=True)
    stale = []
    for order in snap.get("pending_orders", []) or []:
        symbol = str(order.get("symbol") or "").upper()
        if is_stale(symbol, order.get("rate")):
            stale.append(order)
    return stale


def local_stale_orders(queue_rows: list[dict]) -> list[dict]:
    stale = []
    for item in queue_rows:
        symbol = str(item.get("symbol") or "").upper()
        status = str(item.get("status") or "").lower()
        if status in ACTIVE_LOCAL_STATUSES and is_stale(symbol, item.get("limit_rate")):
            stale.append(item)
    return stale


def current_rates() -> dict[str, dict]:
    ids = resolve_symbols(["MRVL", "SMH"])
    by_id = {iid: sym for sym, iid in ids}
    rates = {}
    for rate in fetch_live_rates([iid for _, iid in ids]).get("rates", []) or []:
        symbol = by_id.get(int(rate.get("instrumentID")), str(rate.get("instrumentID")))
        rates[symbol] = rate
    return rates


def cancel_live_item(order: dict) -> dict:
    symbol = str(order.get("symbol") or "?").upper()
    level = approx_level(order.get("rate"))
    oid = str(order.get("order_id"))
    return {
        "id": f"2026-06-19-cancel-live-{symbol.lower()}-{oid}",
        "created_at": now_iso(),
        "status": "pending_approval",
        "order_type": "cancel_pending_order_manual_approval",
        "side": "CANCEL",
        "symbol": symbol,
        "etoro_order_id": oid,
        "stale_limit_rate": level,
        "notes": "Approval request only. If approved, cancel this stale live eToro pending order manually or with a separate approved cancel command.",
        "reason": f"Cancel stale {symbol} pending BUY order at {level}; levels were invalidated by the revised post-open volatility plan.",
    }


def cancel_local_item(item: dict) -> dict:
    symbol = str(item.get("symbol") or "?").upper()
    level = approx_level(item.get("limit_rate"))
    local_id = str(item.get("id") or item.get("order_id") or f"{symbol}-{level}")
    return {
        "id": f"2026-06-19-retire-local-{local_id}",
        "created_at": now_iso(),
        "status": "pending_approval",
        "order_type": "retire_local_queue_manual_approval",
        "side": "CANCEL",
        "symbol": symbol,
        "local_queue_id": local_id,
        "stale_limit_rate": level,
        "notes": "Approval request only. If approved, mark the old local queue item cancelled/stale; do not submit a real trade.",
        "reason": f"Retire stale local approval item for {symbol} at {level}; superseded by revised MRVL/SMH plan.",
    }


def new_candidate_items(not_before: str) -> list[dict]:
    created = now_iso()
    return [
        {
            "id": "2026-06-19-mrvl-post-open-buy-313",
            "created_at": created,
            "status": "confirmed_notify_only",
            "not_before": not_before,
            "symbol": "MRVL",
            "side": "BUY",
            "order_type": "limit",
            "limit_rate": 313.0,
            "stop_loss_rate": 300.0,
            "take_profit_rate": 340.0,
            "leverage": 1,
            "allocation_pct": 25.0,
            "notes": "Approval-gated candidate only. Requires fresh live bid/ask after the first 30-60 minutes of regular trading.",
            "reason": "Primary MRVL momentum entry only if post-open volatility settles and price pulls back/stabilizes near 312-314. Do not chase above the approved band.",
        },
        {
            "id": "2026-06-19-mrvl-post-open-buy-314-review",
            "created_at": created,
            "status": "confirmed_notify_only",
            "not_before": not_before,
            "symbol": "MRVL",
            "side": "BUY",
            "order_type": "limit",
            "limit_rate": 314.0,
            "stop_loss_rate": 300.0,
            "take_profit_rate": 340.0,
            "leverage": 1,
            "allocation_pct": 25.0,
            "notes": "Approval-gated candidate only. R:R is below a clean 2:1 at this entry; approve only if live setup justifies it.",
            "reason": "Secondary MRVL tranche only if intraday structure is constructive. Above 314, reward/risk deteriorates; do not approve as a chase.",
        },
        {
            "id": "2026-06-19-smh-post-open-buy-648",
            "created_at": created,
            "status": "confirmed_notify_only",
            "not_before": not_before,
            "symbol": "SMH",
            "side": "BUY",
            "order_type": "limit",
            "limit_rate": 648.0,
            "stop_loss_rate": 625.0,
            "take_profit_rate": 695.0,
            "leverage": 1,
            "allocation_pct": 25.0,
            "notes": "Approval-gated candidate only. This replaces the weaker 655-660 idea with a level closer to 2:1 reward/risk.",
            "reason": "SMH entry only on a pullback toward 648-650; skip 655-660 because the evaluated reward/risk is not strong enough.",
        },
        {
            "id": "2026-06-19-smh-post-open-buy-650-review",
            "created_at": created,
            "status": "confirmed_notify_only",
            "not_before": not_before,
            "symbol": "SMH",
            "side": "BUY",
            "order_type": "limit",
            "limit_rate": 650.0,
            "stop_loss_rate": 625.0,
            "take_profit_rate": 695.0,
            "leverage": 1,
            "allocation_pct": 25.0,
            "notes": "Approval-gated candidate only. Marginally below 2:1; approve only if sector momentum and live structure are strong.",
            "reason": "Secondary SMH tranche only if price pulls back and holds. Do not approve at 655-660 unless the target/stop are explicitly reworked.",
        },
    ]


def dedupe_additions(existing: list[dict], additions: list[dict]) -> list[dict]:
    existing_ids = {str(x.get("id")) for x in existing}
    return [x for x in additions if str(x.get("id")) not in existing_ids]


def main() -> None:
    p = argparse.ArgumentParser(description="Prepare approval-gated MRVL/SMH momentum plan; never executes trades.")
    p.add_argument("--queue", type=Path, default=QUEUE_FILE)
    p.add_argument("--not-before", default="2026-06-19T10:00:00-04:00", help="Earliest time to request post-open entry approvals")
    p.add_argument("--write-queue", action="store_true", help="Append approval request items to the local Telegram queue")
    p.add_argument("--json", action="store_true", help="Print planned additions as JSON")
    args = p.parse_args()

    queue_rows = load_queue(args.queue)
    live_stale = live_stale_orders()
    local_stale = local_stale_orders(queue_rows)
    rates = current_rates()

    additions = [cancel_live_item(o) for o in live_stale]
    additions.extend(cancel_local_item(i) for i in local_stale)
    additions.extend(new_candidate_items(args.not_before))
    additions = dedupe_additions(queue_rows, additions)

    plan = {
        "generated_at": now_iso(),
        "live_stale_order_count": len(live_stale),
        "local_stale_order_count": len(local_stale),
        "current_rates": rates,
        "planned_queue_additions": additions,
    }

    if args.json:
        print(json.dumps(plan, indent=2, sort_keys=True))
    else:
        print(f"Live stale orders detected: {len(live_stale)}")
        for order in live_stale:
            print(f"- live cancel approval: {order.get('symbol')} order_id={order.get('order_id')} rate={order.get('rate')}")
        print(f"Local stale queue items detected: {len(local_stale)}")
        for item in local_stale:
            print(f"- local retire approval: {item.get('symbol')} id={item.get('id')} limit={item.get('limit_rate')} status={item.get('status')}")
        print("Fresh approval-gated candidates:")
        for item in additions:
            if item.get("side") == "BUY":
                print(f"- {item['symbol']} BUY limit={item['limit_rate']} SL={item['stop_loss_rate']} TP={item['take_profit_rate']} status={item['status']}")
        print(f"Planned queue additions: {len(additions)}")
        if not args.write_queue:
            print("Dry run only. Re-run with --write-queue to stage Telegram approval requests; no real trades will execute.")

    if args.write_queue:
        updated = deepcopy(queue_rows) + additions
        save_queue(args.queue, updated)
        print(f"Appended {len(additions)} approval item(s) to {args.queue}")


if __name__ == "__main__":
    main()
