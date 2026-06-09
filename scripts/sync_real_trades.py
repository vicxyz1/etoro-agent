#!/usr/bin/env python3
"""Reconcile data/trades.jsonl with the live real eToro portfolio.

Default mode is a safe dry-run: it only prints the differences. Use
--apply --yes-update to rewrite data/trades.jsonl after creating a backup.

This script treats the live real eToro portfolio as the source of truth for
currently open positions and pending orders. It never deletes historical rows;
local rows that are no longer live are marked STALE_LOCAL_NOT_LIVE when applied.
"""
from __future__ import annotations

import argparse
import json
import shutil
import uuid
from pathlib import Path
from typing import Any

from check_etoro_portfolio import snapshot
from etoro_common import TRADES_FILE, now_iso, read_jsonl, require_user_key, rewrite_jsonl

LIVE_STATUSES = {"OPEN", "PENDING"}
STALE_STATUS = "STALE_LOCAL_NOT_LIVE"


def norm_id(value: Any) -> str | None:
    if value is None or value == "":
        return None
    return str(value)


def norm_side(value: Any) -> str:
    side = str(value or "BUY").upper()
    if side in {"SELL/SHORT", "SELLSHORT", "SHORT"}:
        return "SELL"
    return side


def key_by_position(row: dict) -> str | None:
    pid = norm_id(row.get("position_id") or row.get("positionID") or row.get("positionId"))
    return f"position:{pid}" if pid else None


def key_by_order(row: dict) -> str | None:
    oid = norm_id(row.get("order_id") or row.get("orderID") or row.get("orderId"))
    return f"order:{oid}" if oid else None


def soft_key(row: dict) -> str | None:
    iid = row.get("instrument_id") or row.get("instrumentID") or row.get("InstrumentID")
    if iid is None:
        return None
    status = "PENDING" if row.get("status") == "PENDING" else "OPEN"
    return f"{status}:{int(iid)}:{norm_side(row.get('side'))}"


def live_position_to_trade(p: dict) -> dict:
    ts = now_iso()
    return {
        "trade_id": str(uuid.uuid4()),
        "status": "OPEN",
        "environment": "real",
        "source": "sync_real_trades.py",
        "opened_at": p.get("opened_at") or ts,
        "synced_at": ts,
        "symbol": p.get("symbol"),
        "side": norm_side(p.get("side")),
        "allocation_pct": p.get("weight_pct"),
        "entry_price": p.get("open_rate"),
        "stop_loss": p.get("stop_loss"),
        "take_profit": p.get("take_profit"),
        "instrument_id": p.get("instrument_id"),
        "position_id": norm_id(p.get("position_id")),
        "order_id": None,
        "leverage": p.get("leverage"),
        "units": p.get("units"),
        "sync_note": "Added from live real portfolio",
    }


def live_order_to_trade(o: dict) -> dict:
    ts = now_iso()
    return {
        "trade_id": str(uuid.uuid4()),
        "status": "PENDING",
        "environment": "real",
        "source": "sync_real_trades.py",
        "opened_at": o.get("opened_at") or ts,
        "submitted_at": o.get("opened_at") or ts,
        "synced_at": ts,
        "symbol": o.get("symbol"),
        "side": norm_side(o.get("side")),
        "allocation_pct": o.get("weight_pct"),
        "entry_price": o.get("rate"),
        "stop_loss": o.get("stop_loss"),
        "take_profit": o.get("take_profit"),
        "instrument_id": o.get("instrument_id"),
        "position_id": None,
        "order_id": norm_id(o.get("order_id")),
        "leverage": o.get("leverage"),
        "units": o.get("units"),
        "sync_note": "Added from live real pending order",
    }


def update_from_live_position(row: dict, p: dict) -> dict:
    row = dict(row)
    row.update(
        {
            "status": "OPEN",
            "environment": row.get("environment") or "real",
            "synced_at": now_iso(),
            "symbol": p.get("symbol") or row.get("symbol"),
            "side": norm_side(p.get("side") or row.get("side")),
            "allocation_pct": p.get("weight_pct"),
            "entry_price": p.get("open_rate") or row.get("entry_price"),
            "stop_loss": p.get("stop_loss"),
            "take_profit": p.get("take_profit"),
            "instrument_id": p.get("instrument_id") or row.get("instrument_id"),
            "position_id": norm_id(p.get("position_id")) or row.get("position_id"),
            "leverage": p.get("leverage"),
            "units": p.get("units"),
        }
    )
    row.setdefault("sync_note", "Updated from live real portfolio")
    return row


def update_from_live_order(row: dict, o: dict) -> dict:
    row = dict(row)
    row.update(
        {
            "status": "PENDING",
            "environment": row.get("environment") or "real",
            "synced_at": now_iso(),
            "symbol": o.get("symbol") or row.get("symbol"),
            "side": norm_side(o.get("side") or row.get("side")),
            "allocation_pct": o.get("weight_pct"),
            "entry_price": o.get("rate") or row.get("entry_price"),
            "stop_loss": o.get("stop_loss"),
            "take_profit": o.get("take_profit"),
            "instrument_id": o.get("instrument_id") or row.get("instrument_id"),
            "order_id": norm_id(o.get("order_id")) or row.get("order_id"),
            "leverage": o.get("leverage"),
            "units": o.get("units"),
        }
    )
    row.setdefault("sync_note", "Updated from live real pending order")
    return row


def index_live(rows: list[dict], *, pending: bool) -> tuple[dict[str, dict], dict[str, list[dict]]]:
    exact: dict[str, dict] = {}
    soft: dict[str, list[dict]] = {}
    for row in rows:
        key = key_by_order(row) if pending else key_by_position(row)
        if key:
            exact[key] = row
        sk = soft_key({**row, "status": "PENDING" if pending else "OPEN"})
        if sk:
            soft.setdefault(sk, []).append(row)
    return exact, soft


def pop_soft(soft: dict[str, list[dict]], row: dict, status: str) -> dict | None:
    sk = soft_key({**row, "status": status})
    if not sk or not soft.get(sk):
        return None
    return soft[sk].pop(0)


def reconcile(local_rows: list[dict], live_snapshot: dict) -> tuple[list[dict], dict]:
    live_positions = live_snapshot.get("positions", []) or []
    live_orders = live_snapshot.get("pending_orders", []) or []
    pos_exact, pos_soft = index_live(live_positions, pending=False)
    order_exact, order_soft = index_live(live_orders, pending=True)

    used_live_positions: set[int] = set()
    used_live_orders: set[int] = set()
    new_rows: list[dict] = []
    actions: list[dict] = []

    for idx, row in enumerate(local_rows):
        if row.get("environment") not in (None, "real") or row.get("status") not in LIVE_STATUSES:
            new_rows.append(row)
            continue

        matched = None
        matched_kind = None
        pos_key = key_by_position(row)
        order_key = key_by_order(row)

        if row.get("status") == "OPEN" and pos_key and pos_key in pos_exact:
            matched = pos_exact[pos_key]
            matched_kind = "position"
        elif row.get("status") == "PENDING" and order_key and order_key in order_exact:
            matched = order_exact[order_key]
            matched_kind = "order"
        elif row.get("status") == "PENDING":
            # A pending local order may have filled and become a live position.
            matched = pop_soft(pos_soft, row, "OPEN")
            matched_kind = "position" if matched else None
            if not matched:
                matched = pop_soft(order_soft, row, "PENDING")
                matched_kind = "order" if matched else None
        else:
            matched = pop_soft(pos_soft, row, "OPEN")
            matched_kind = "position" if matched else None

        if matched_kind == "position":
            used_live_positions.add(id(matched))
            updated = update_from_live_position(row, matched)
            new_rows.append(updated)
            actions.append({"action": "UPDATE_FROM_LIVE_POSITION", "local_index": idx, "trade_id": row.get("trade_id"), "symbol": updated.get("symbol"), "position_id": updated.get("position_id")})
        elif matched_kind == "order":
            used_live_orders.add(id(matched))
            updated = update_from_live_order(row, matched)
            new_rows.append(updated)
            actions.append({"action": "UPDATE_FROM_LIVE_ORDER", "local_index": idx, "trade_id": row.get("trade_id"), "symbol": updated.get("symbol"), "order_id": updated.get("order_id")})
        else:
            stale = dict(row)
            stale["previous_status"] = row.get("status")
            stale["status"] = STALE_STATUS
            stale["synced_at"] = now_iso()
            stale["sync_note"] = "Local live row was not found in live real portfolio; verify trading history for final close details."
            new_rows.append(stale)
            actions.append({"action": "MARK_STALE_LOCAL_NOT_LIVE", "local_index": idx, "trade_id": row.get("trade_id"), "symbol": row.get("symbol"), "previous_status": row.get("status")})

    for p in live_positions:
        if id(p) in used_live_positions:
            continue
        # Skip if exact matched but not consumed via soft pop path.
        if key_by_position(p) and any(key_by_position(r) == key_by_position(p) for r in new_rows if r.get("status") == "OPEN"):
            continue
        added = live_position_to_trade(p)
        new_rows.append(added)
        actions.append({"action": "ADD_LIVE_POSITION", "trade_id": added.get("trade_id"), "symbol": added.get("symbol"), "position_id": added.get("position_id"), "allocation_pct": added.get("allocation_pct")})

    for o in live_orders:
        if id(o) in used_live_orders:
            continue
        if key_by_order(o) and any(key_by_order(r) == key_by_order(o) for r in new_rows if r.get("status") == "PENDING"):
            continue
        added = live_order_to_trade(o)
        new_rows.append(added)
        actions.append({"action": "ADD_LIVE_PENDING_ORDER", "trade_id": added.get("trade_id"), "symbol": added.get("symbol"), "order_id": added.get("order_id"), "allocation_pct": added.get("allocation_pct")})

    summary = {
        "timestamp": now_iso(),
        "trades_file": str(TRADES_FILE),
        "local_rows_before": len(local_rows),
        "local_rows_after": len(new_rows),
        "live_positions": len(live_positions),
        "live_pending_orders": len(live_orders),
        "actions": actions,
    }
    return new_rows, summary


def print_text(summary: dict) -> None:
    print(f"Reconcile {summary['trades_file']}")
    print(f"Local rows: {summary['local_rows_before']} -> {summary['local_rows_after']}")
    print(f"Live: positions={summary['live_positions']} pending_orders={summary['live_pending_orders']}")
    if not summary["actions"]:
        print("No changes needed.")
        return
    print("\nPlanned changes:")
    for a in summary["actions"]:
        print("- {action}: {symbol} trade_id={trade_id} position_id={position_id} order_id={order_id} allocation={allocation_pct}".format(
            action=a.get("action"),
            symbol=a.get("symbol"),
            trade_id=str(a.get("trade_id") or "")[:8],
            position_id=a.get("position_id", ""),
            order_id=a.get("order_id", ""),
            allocation_pct=(f"{float(a['allocation_pct']):.2f}%" if a.get("allocation_pct") is not None else ""),
        ))


def backup_file(path: Path) -> Path | None:
    if not path.exists():
        return None
    stamp = now_iso().replace(":", "").replace("+", "Z")
    backup = path.with_name(f"{path.name}.bak.{stamp}")
    shutil.copy2(path, backup)
    return backup


def main() -> None:
    parser = argparse.ArgumentParser(description="Safely reconcile local real trade ledger with live real eToro portfolio.")
    parser.add_argument("--apply", action="store_true", help="Rewrite data/trades.jsonl with the reconciled rows")
    parser.add_argument("--yes-update", action="store_true", help="Required together with --apply")
    parser.add_argument("--json", action="store_true", help="Print reconciliation summary as JSON")
    args = parser.parse_args()

    require_user_key()
    local_rows = read_jsonl(TRADES_FILE)
    live = snapshot(include_pnl=True)
    reconciled, summary = reconcile(local_rows, live)
    summary["mode"] = "apply" if args.apply else "dry-run"

    if args.json:
        print(json.dumps(summary, indent=2, sort_keys=True))
    else:
        print_text(summary)
        if not args.apply:
            print("\nDry run only. To update the ledger, run with: --apply --yes-update")

    if args.apply:
        if not args.yes_update:
            raise SystemExit("Refusing to rewrite trades.jsonl without --yes-update")
        backup = backup_file(TRADES_FILE)
        rewrite_jsonl(TRADES_FILE, reconciled)
        print(f"Updated {TRADES_FILE}")
        if backup:
            print(f"Backup saved to {backup}")


if __name__ == "__main__":
    main()
