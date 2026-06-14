#!/usr/bin/env python3
"""Telegram polling chatbot for approving/rejecting queued orders.

This bot is intentionally approval-only: it never places trades. Approved orders
are marked in config/confirmed_order_queue.json for a separate, explicitly safe
executor/notifier to handle.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import time
from pathlib import Path
from typing import Any

import requests

from etoro_common import ROOT, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, now_iso, require_telegram_config, send_telegram_message

QUEUE_FILE = ROOT / "config" / "confirmed_order_queue.json"
STATE_FILE = ROOT / "data" / "telegram_order_approval_bot_state.json"

PENDING_STATUSES = {"pending", "pending_approval", "triggered", "signal_triggered", "awaiting_approval"}
APPROVAL_REQUESTED_STATUS = "approval_requested"
APPROVED_STATUS = "approved"
REJECTED_STATUS = "rejected"


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def load_queue(path: Path) -> list[dict]:
    data = load_json(path, [])
    if not isinstance(data, list):
        raise SystemExit(f"Queue must be a JSON array: {path}")
    return data


def item_id(item: dict) -> str:
    value = item.get("id") or item.get("order_id")
    if not value:
        value = hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()[:16]
        item["id"] = value
    return str(value)


def callback_key(item: dict) -> str:
    key = item.get("telegram_callback_key")
    if key:
        return str(key)
    key = hashlib.sha256(item_id(item).encode()).hexdigest()[:16]
    item["telegram_callback_key"] = key
    return key


def find_item(rows: list[dict], identifier: str) -> dict | None:
    ident = str(identifier)
    for item in rows:
        if item_id(item) == ident or str(item.get("telegram_callback_key") or "") == ident:
            return item
    return None


def fmt_money(value: Any) -> str:
    if value is None or value == "":
        return "-"
    try:
        return f"{float(value):.2f}"
    except (TypeError, ValueError):
        return str(value)


def order_summary(item: dict) -> str:
    symbol = str(item.get("symbol", "?")).upper()
    side = str(item.get("side") or item.get("transaction") or "BUY").upper()
    parts = [
        "🟡 Order approval requested",
        f"ID: {item_id(item)}",
        f"Symbol: {symbol}",
        f"Side: {side}",
        f"Status: {item.get('status', '-')}",
    ]
    if item.get("allocation_pct") is not None:
        parts.append(f"Allocation: {float(item['allocation_pct']):.1f}%")
    if item.get("amount") is not None:
        parts.append(f"Amount: {fmt_money(item.get('amount'))} {item.get('order_currency', 'USD')}")
    parts.extend([
        f"Order type: {item.get('order_type', '-')}",
        f"Limit/trigger: {fmt_money(item.get('limit_rate', item.get('trigger_rate')))}",
        f"SL: {fmt_money(item.get('stop_loss_rate', item.get('stop_loss')))}",
        f"TP: {fmt_money(item.get('take_profit_rate', item.get('take_profit')))}",
    ])
    if any(item.get(k) is not None for k in ("current_market_value", "current_bid", "current_ask", "current_spread")):
        spread = fmt_money(item.get("current_spread"))
        spread_pct = item.get("current_spread_pct")
        if spread_pct is not None:
            spread = f"{spread} ({float(spread_pct):.3f}%)"
        parts.extend([
            f"Current market value: {fmt_money(item.get('current_market_value'))}",
            f"Current bid: {fmt_money(item.get('current_bid'))}",
            f"Current ask: {fmt_money(item.get('current_ask'))}",
            f"Current spread: {spread}",
            f"Rate timestamp: {item.get('rate_date', '-')}",
        ])
    reason = item.get("reason") or item.get("signal") or item.get("notes")
    if reason:
        parts.append(f"Reason: {reason}")
    parts.append("Reply with buttons below, or /approve ID / /reject ID.")
    return "\n".join(parts)


def reply_markup(item: dict) -> dict:
    key = callback_key(item)
    return {
        "inline_keyboard": [[
            {"text": "✅ Approve", "callback_data": f"oq:a:{key}"},
            {"text": "❌ Reject", "callback_data": f"oq:r:{key}"},
        ]]
    }


def telegram_api(method: str, payload: dict) -> dict:
    token, _ = require_telegram_config()
    resp = requests.post(f"https://api.telegram.org/bot{token}/{method}", json=payload, timeout=35)
    if resp.status_code >= 400:
        raise RuntimeError(f"Telegram {method} failed: HTTP {resp.status_code}: {resp.text[:500]}")
    return resp.json() if resp.text else {}


def get_updates(offset: int | None, timeout: int) -> list[dict]:
    token, _ = require_telegram_config()
    payload = {"timeout": timeout, "allowed_updates": ["message", "callback_query"]}
    if offset is not None:
        payload["offset"] = offset
    resp = requests.post(f"https://api.telegram.org/bot{token}/getUpdates", json=payload, timeout=timeout + 10)
    if resp.status_code >= 400:
        raise RuntimeError(f"Telegram getUpdates failed: HTTP {resp.status_code}: {resp.text[:500]}")
    return resp.json().get("result", [])


def answer_callback(callback_id: str, text: str) -> None:
    telegram_api("answerCallbackQuery", {"callback_query_id": callback_id, "text": text, "show_alert": False})


def send_order_request(item: dict, *, dry_run: bool = False) -> bool:
    message = order_summary(item)
    print(message)
    if dry_run:
        return False
    result = send_telegram_message(message, reply_markup=reply_markup(item))
    item["status"] = APPROVAL_REQUESTED_STATUS
    item["approval_requested_at"] = item.get("approval_requested_at") or now_iso()
    item["telegram_message_id"] = result.get("result", {}).get("message_id")
    item["updated_at"] = now_iso()
    return True


def set_decision(item: dict, decision: str, *, actor: str | None = None) -> str:
    status = APPROVED_STATUS if decision == "approve" else REJECTED_STATUS
    if item.get("status") in {APPROVED_STATUS, REJECTED_STATUS}:
        return f"Order {item_id(item)} is already {item.get('status')}."
    item["status"] = status
    item["decision"] = decision
    item["decided_at"] = now_iso()
    item["decided_by"] = actor or "telegram"
    item["updated_at"] = now_iso()
    return f"Order {item_id(item)} {status}."


def authorized_chat(chat_id: Any) -> bool:
    return str(chat_id) == str(TELEGRAM_CHAT_ID)


def process_command(text: str, rows: list[dict]) -> tuple[bool, str]:
    parts = text.strip().split(maxsplit=1)
    cmd = parts[0].split("@", 1)[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""
    if cmd == "/help":
        return False, "Commands: /orders, /approve ID, /reject ID"
    if cmd == "/orders":
        pending = [x for x in rows if x.get("status") in PENDING_STATUSES | {APPROVAL_REQUESTED_STATUS}]
        if not pending:
            return False, "No pending approval orders."
        return False, "\n\n".join(order_summary(x) for x in pending[:10])
    if cmd in {"/approve", "/reject"}:
        if not arg:
            return False, f"Usage: {cmd} ID"
        item = find_item(rows, arg)
        if not item:
            return False, f"Order not found: {arg}"
        message = set_decision(item, "approve" if cmd == "/approve" else "reject", actor="telegram-command")
        return True, message
    return False, "Unknown command. Try /help"


def process_update(update: dict, rows: list[dict]) -> bool:
    changed = False
    if "callback_query" in update:
        cb = update["callback_query"]
        chat_id = cb.get("message", {}).get("chat", {}).get("id")
        if not authorized_chat(chat_id):
            answer_callback(cb["id"], "Unauthorized chat")
            return False
        data = cb.get("data", "")
        try:
            prefix, action, key = data.split(":", 2)
        except ValueError:
            answer_callback(cb["id"], "Invalid callback")
            return False
        if prefix != "oq" or action not in {"a", "r"}:
            answer_callback(cb["id"], "Invalid callback")
            return False
        item = find_item(rows, key)
        if not item:
            answer_callback(cb["id"], "Order not found")
            return False
        message = set_decision(item, "approve" if action == "a" else "reject", actor=str(cb.get("from", {}).get("id", "telegram-callback")))
        answer_callback(cb["id"], message)
        send_telegram_message(message)
        return True

    msg = update.get("message") or {}
    chat_id = msg.get("chat", {}).get("id")
    text = msg.get("text") or ""
    if text.startswith("/"):
        if not authorized_chat(chat_id):
            return False
        changed, reply = process_command(text, rows)
        send_telegram_message(reply)
    return changed


def notify_pending(rows: list[dict], *, dry_run: bool = False) -> bool:
    changed = False
    for item in rows:
        if item.get("status") in PENDING_STATUSES:
            changed = send_order_request(item, dry_run=dry_run) or changed
    return changed


def run_once(args: argparse.Namespace) -> None:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        raise SystemExit("Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID in .env")
    rows = load_queue(args.queue)
    state = load_json(args.state, {})
    changed = notify_pending(rows, dry_run=args.dry_run)
    updates = [] if args.dry_run else get_updates(state.get("offset"), args.poll_timeout)

    # On first startup, do not process old Telegram backlog unless explicitly requested;
    # stale /approve commands or button clicks should not change current orders.
    if "offset" not in state and not state.get("initialized") and not args.process_backlog:
        state["initialized"] = True
        if updates:
            state["offset"] = int(updates[-1]["update_id"]) + 1
            updates = []
        save_json(args.state, state)

    for update in updates:
        state["offset"] = int(update["update_id"]) + 1
        changed = process_update(update, rows) or changed
    if changed and not args.dry_run:
        save_json(args.queue, rows)
    if updates and not args.dry_run:
        save_json(args.state, state)


def main() -> None:
    parser = argparse.ArgumentParser(description="Poll Telegram for queued order approvals/rejections; never executes trades.")
    parser.add_argument("--queue", type=Path, default=QUEUE_FILE)
    parser.add_argument("--state", type=Path, default=STATE_FILE)
    parser.add_argument("--poll-timeout", type=int, default=25)
    parser.add_argument("--loop", action="store_true", help="Run continuously instead of one polling pass")
    parser.add_argument("--interval", type=float, default=2.0, help="Sleep seconds between loop passes")
    parser.add_argument("--dry-run", action="store_true", help="Print pending approval messages without sending/updating")
    parser.add_argument("--process-backlog", action="store_true", help="Process existing Telegram updates on first startup instead of skipping stale backlog")
    args = parser.parse_args()

    while True:
        run_once(args)
        if not args.loop:
            break
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
