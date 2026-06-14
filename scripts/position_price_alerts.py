#!/usr/bin/env python3
"""Notify on configured live price thresholds for existing positions.

Read-only: checks eToro prices/portfolio and sends Telegram alerts. It never
opens or closes trades.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from etoro_common import ROOT, get_symbol_quote, now_iso, send_telegram_message

ALERTS_FILE = ROOT / "config" / "position_price_alerts.json"
QUEUE_FILE = ROOT / "config" / "confirmed_order_queue.json"
STATE_FILE = ROOT / "data" / "position_price_alert_state.json"


def load_json(path: Path, default):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def queue_close_approval(alert: dict, current: float, queue_path: Path) -> None:
    """Queue a close-trade approval request for the Telegram approval bot.

    The approval bot only records approve/reject decisions; it does not execute
    the close. This script remains notification/approval-only.
    """
    queue = load_json(queue_path, [])
    if not isinstance(queue, list):
        raise RuntimeError(f"Queue must be a JSON array: {queue_path}")

    approval_id = alert.get("approval_id") or f"{alert['id']}-close-approval"
    now = now_iso()
    for item in queue:
        if str(item.get("id")) == str(approval_id):
            item.update({
                "status": "pending_approval",
                "triggered_at": item.get("triggered_at") or now,
                "trigger_price": current,
                "updated_at": now,
            })
            save_json(queue_path, queue)
            return

    queue.append({
        "id": approval_id,
        "status": "pending_approval",
        "symbol": alert["symbol"].upper(),
        "side": "CLOSE",
        "order_type": "market_close_manual_approval",
        "trigger_rate": current,
        "threshold_condition": alert.get("condition", ">="),
        "threshold_price": float(alert["price"]),
        "created_at": now,
        "triggered_at": now,
        "updated_at": now,
        "reason": alert.get("approval_reason") or alert.get("message") or "Price threshold reached; approve closing the trade if still appropriate.",
        "notes": "Approval request only. No trade is executed automatically by this queue.",
    })
    save_json(queue_path, queue)


def triggered(current: float, condition: str, target: float) -> bool:
    if condition == ">=":
        return current >= target
    if condition == ">":
        return current > target
    if condition == "<=":
        return current <= target
    if condition == "<":
        return current < target
    raise ValueError(f"Unsupported condition: {condition}")


def main() -> None:
    p = argparse.ArgumentParser(description="Send Telegram alerts for configured price thresholds; no trading.")
    p.add_argument("--alerts", type=Path, default=ALERTS_FILE)
    p.add_argument("--state", type=Path, default=STATE_FILE)
    p.add_argument("--queue", type=Path, default=QUEUE_FILE)
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()

    alerts = load_json(args.alerts, [])
    state = load_json(args.state, {"sent": {}})
    sent = state.setdefault("sent", {})

    changed = False
    for alert in alerts:
        if not alert.get("enabled", True):
            continue
        alert_id = alert["id"]
        if alert_id in sent:
            continue
        symbol = alert["symbol"].upper()
        quote = get_symbol_quote(symbol)
        current = float(quote.get("price") or 0.0)
        condition = alert.get("condition", ">=")
        target = float(alert["price"])
        print(f"{symbol}: current={current:.2f}, alert {condition} {target:.2f}")
        if not triggered(current, condition, target):
            continue

        wants_close_approval = bool(alert.get("queue_close_approval"))
        message = (
            f"🔔 Price alert: {symbol} {condition} {target:.2f}\n"
            f"Current: {current:.2f}\n"
            f"{alert.get('message', '')}\n"
            "No trade was executed. "
            + ("A close-trade approval request will be sent via Telegram." if wants_close_approval else "Closing requires your approval/manual action.")
        ).strip()
        print(message)
        if not args.dry_run:
            send_telegram_message(message)
            if wants_close_approval:
                queue_close_approval(alert, current, args.queue)
            sent[alert_id] = {"sent_at": now_iso(), "price": current, "close_approval_queued": wants_close_approval}
            changed = True

    if changed:
        state["updated_at"] = now_iso()
        save_json(args.state, state)


if __name__ == "__main__":
    main()
