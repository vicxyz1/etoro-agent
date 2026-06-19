#!/usr/bin/env python3
"""Telegram webhook chatbot for approving/rejecting queued orders.

This bot is intentionally approval-only: it never places trades. Approved orders
are marked in config/confirmed_order_queue.json for a separate, explicitly safe
executor/notifier to handle.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests

from check_etoro_portfolio import snapshot as portfolio_snapshot
from check_live_rates import fetch_live_rates, resolve_symbols
from etoro_common import ROOT, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, api_get, now_iso, require_telegram_config, send_telegram_message

QUEUE_FILE = ROOT / "config" / "confirmed_order_queue.json"
STATE_FILE = ROOT / "data" / "telegram_order_approval_bot_state.json"
DEFAULT_WEBHOOK_HOST = "127.0.0.1"
DEFAULT_WEBHOOK_PORT = 8080
DEFAULT_WEBHOOK_PATH = "/telegram-order-approval"
TELEGRAM_WEBHOOK_SECRET = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "")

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


def set_webhook(url: str, *, secret: str = "", drop_pending_updates: bool = True) -> dict:
    payload: dict[str, Any] = {
        "url": url,
        "allowed_updates": ["message", "callback_query"],
        "drop_pending_updates": drop_pending_updates,
    }
    if secret:
        payload["secret_token"] = secret
    return telegram_api("setWebhook", payload)


def delete_webhook(*, drop_pending_updates: bool = False) -> dict:
    return telegram_api("deleteWebhook", {"drop_pending_updates": drop_pending_updates})


def get_webhook_info() -> dict:
    return telegram_api("getWebhookInfo", {})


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


def fmt_signed_money(value: Any) -> str:
    if value is None or value == "":
        return "-"
    try:
        return f"${float(value):+,.2f}"
    except (TypeError, ValueError):
        return str(value)


def format_pnl_report() -> str:
    s = portfolio_snapshot(include_pnl=True)
    positions = s.get("positions", [])
    lines = [
        "📊 Portfolio P&L",
        f"Net value: ${float(s.get('net_value_estimate') or 0):,.2f}",
        f"Cash: ${float(s.get('cash') or 0):,.2f} ({float(s.get('cash_weight_pct') or 0):.2f}%)",
        f"Invested: ${float(s.get('invested') or 0):,.2f} ({float(s.get('invested_weight_pct') or 0):.2f}%)",
        f"Unrealized P&L: {fmt_signed_money(s.get('unrealized_pnl'))} ({float(s.get('unrealized_pnl_pct_of_invested') or 0):+.2f}% of invested)",
        f"Updated: {s.get('timestamp', '-')}",
        "",
        "Open positions:",
    ]
    if not positions:
        lines.append("- none")
    for p in positions:
        lines.append(
            f"- {str(p.get('symbol', '?')).upper()} {p.get('side', '-')} "
            f"amount=${float(p.get('amount') or 0):,.2f} "
            f"P&L={fmt_signed_money(p.get('pnl'))} "
            f"open={fmt_money(p.get('open_rate'))} close={fmt_money(p.get('close_rate'))} "
            f"SL={fmt_money(p.get('stop_loss'))} TP={fmt_money(p.get('take_profit'))}"
        )
    pending_orders = s.get("pending_orders", [])
    if pending_orders:
        lines.extend(["", "Pending orders:"])
        for o in pending_orders:
            lines.append(
                f"- {str(o.get('symbol', '?')).upper()} {o.get('side', '-')} "
                f"amount=${float(o.get('amount') or 0):,.2f} "
                f"rate={fmt_money(o.get('rate'))} SL={fmt_money(o.get('stop_loss'))} TP={fmt_money(o.get('take_profit'))}"
            )
    return "\n".join(lines)[:3900]


def parse_tickers(arg: str) -> list[str]:
    return [x.strip().upper() for x in arg.replace(",", " ").split() if x.strip()]


def queue_item_is_active(item: dict) -> bool:
    status = str(item.get("status") or "").lower()
    return status not in {"cancelled", "canceled", "rejected", "closed", "executed_manual"}


def default_price_instruments(queue_rows: list[dict] | None) -> tuple[list[tuple[str, int]], dict[str, set[str]]]:
    """Return portfolio + active local queue instruments for bare /prices."""
    symbol_ids: list[tuple[str, int]] = []
    sources_by_symbol: dict[str, set[str]] = {}

    def add_source(symbol: Any, source: str) -> None:
        if symbol:
            sources_by_symbol.setdefault(str(symbol).upper(), set()).add(source)

    s = portfolio_snapshot(include_pnl=True)
    for p in s.get("positions", []) or []:
        symbol = str(p.get("symbol") or "?").upper()
        iid = p.get("instrument_id")
        if iid is not None:
            symbol_ids.append((symbol, int(iid)))
        add_source(symbol, "portfolio")
    for o in s.get("pending_orders", []) or []:
        symbol = str(o.get("symbol") or "?").upper()
        iid = o.get("instrument_id")
        if iid is not None:
            symbol_ids.append((symbol, int(iid)))
        add_source(symbol, "portfolio-order")

    queue_symbols_to_resolve: list[str] = []
    for item in queue_rows or []:
        if not queue_item_is_active(item):
            continue
        symbol = str(item.get("symbol") or "").upper().strip()
        if not symbol:
            continue
        iid = item.get("instrument_id") or item.get("instrumentID") or item.get("InstrumentID")
        if iid is not None:
            symbol_ids.append((symbol, int(iid)))
        else:
            queue_symbols_to_resolve.append(symbol)
        add_source(symbol, "queue")

    if queue_symbols_to_resolve:
        symbol_ids.extend(resolve_symbols(sorted(set(queue_symbols_to_resolve))))

    # De-duplicate by instrument ID while preserving order.
    seen: set[int] = set()
    deduped: list[tuple[str, int]] = []
    for symbol, iid in symbol_ids:
        if iid in seen:
            continue
        deduped.append((symbol, iid))
        seen.add(iid)
    return deduped, sources_by_symbol


def format_live_prices(arg: str, queue_rows: list[dict] | None = None) -> str:
    symbols = parse_tickers(arg)
    sources_by_symbol: dict[str, set[str]] = {}
    if symbols:
        if len(symbols) > 20:
            return "Please request at most 20 tickers at a time."
        symbol_ids = resolve_symbols(symbols)
    else:
        symbol_ids, sources_by_symbol = default_price_instruments(queue_rows)
        if len(symbol_ids) > 100:
            return "Portfolio/local queue has more than 100 instruments; request specific tickers."
        if not symbol_ids:
            return "No portfolio or active local queue instruments found. Usage: /prices TICKER [TICKER ...]"
    data = fetch_live_rates([iid for _, iid in symbol_ids])
    symbol_by_id = {iid: symbol for symbol, iid in symbol_ids}
    lines = ["💹 Live eToro prices" if symbols else "💹 Live eToro prices (portfolio + active local queue)"]
    for r in data.get("rates", []):
        iid = int(r.get("instrumentID"))
        symbol = symbol_by_id.get(iid, str(iid)).upper()
        bid = r.get("bid")
        ask = r.get("ask")
        spread = ask - bid if ask is not None and bid is not None else None
        mid = (ask + bid) / 2 if ask is not None and bid is not None else None
        spread_pct = spread / mid * 100 if spread is not None and mid else None
        spread_text = fmt_money(spread)
        if spread_pct is not None:
            spread_text = f"{spread_text} ({spread_pct:.3f}%)"
        source_text = ""
        sources = sorted(sources_by_symbol.get(symbol, set()))
        if sources:
            source_text = f" [{', '.join(sources)}]"
        lines.append(
            f"- {symbol}: "
            f"bid={fmt_money(bid)} ask={fmt_money(ask)} spread={spread_text} "
            f"last={fmt_money(r.get('lastExecution'))}{source_text}"
        )
    if len(lines) == 1:
        lines.append("No rates returned.")
    return "\n".join(lines)[:3900]


def compact_price(value: Any) -> str:
    if value is None or value == "":
        return "-"
    try:
        return f"{float(value):.2f}"
    except (TypeError, ValueError):
        return str(value)


def live_order_rows() -> list[dict]:
    """Return simplified live eToro position/order rows for /orders.

    This is read-only. It combines open positions, pending open orders, and
    pending close orders from the live portfolio endpoints.
    """
    s = portfolio_snapshot(include_pnl=True)
    by_position = {str(p.get("position_id")): p for p in s.get("positions", []) or []}
    by_instrument = {str(p.get("instrument_id")): p for p in s.get("positions", []) or []}
    out: list[dict] = []
    for p in s.get("positions", []) or []:
        amount = float(p.get("amount") or 0)
        pnl = p.get("pnl")
        price = p.get("close_rate") or p.get("open_rate")
        out.append({
            "source": "etoro",
            "id": str(p.get("position_id")),
            "type": p.get("side") or "BUY",
            "ticker": str(p.get("symbol") or "?").upper(),
            "price": price,
            "quantity": (amount / float(price)) if price and amount else None,
            "value": amount,
            "status": "open",
            "pnl_pct": (float(pnl) / amount * 100) if pnl is not None and amount else None,
            "details": p,
        })
    for o in s.get("pending_orders", []) or []:
        amount = float(o.get("amount") or 0)
        price = o.get("rate")
        quantity = o.get("units")
        value = (float(price) * float(quantity)) if price and quantity else amount
        out.append({
            "source": "etoro",
            "id": str(o.get("order_id")),
            "type": o.get("side") or "BUY",
            "ticker": str(o.get("symbol") or "?").upper(),
            "price": price,
            "quantity": quantity,
            "value": value,
            "status": "pending",
            "pnl_pct": None,
            "details": o,
        })

    try:
        cp = api_get("/trading/info/real/pnl").get("clientPortfolio", {})
    except Exception:
        cp = {}
    for o in cp.get("ordersForClose", []) or []:
        pos = by_position.get(str(o.get("positionID"))) or by_instrument.get(str(o.get("instrumentID"))) or {}
        amount = float(pos.get("amount") or 0)
        pnl = pos.get("pnl")
        price = pos.get("close_rate") or pos.get("open_rate") or o.get("rate")
        out.append({
            "source": "etoro",
            "id": str(o.get("orderID")),
            "type": "SELL",
            "ticker": str(pos.get("symbol") or o.get("instrumentID") or "?").upper(),
            "price": price,
            "quantity": (amount / float(price)) if price and amount else None,
            "value": amount,
            "status": "pending_close",
            "pnl_pct": (float(pnl) / amount * 100) if pnl is not None and amount else None,
            "details": o,
        })
    return out


def queued_order_rows(rows: list[dict], *, portfolio_basis: float | None = None) -> list[dict]:
    out: list[dict] = []
    for item in rows:
        price = item.get("limit_rate", item.get("trigger_rate", item.get("current_market_value")))
        value = item.get("amount")
        if value is None and item.get("allocation_pct") is not None and portfolio_basis is not None:
            value = portfolio_basis * float(item.get("allocation_pct") or 0) / 100.0
        quantity = None
        if price and value is not None:
            quantity = float(value) / float(price)
        out.append({
            "source": "queue",
            "id": str(item.get("id") or item.get("order_id") or item.get("etoro_order_id") or "-"),
            "type": str(item.get("side") or item.get("transaction") or "BUY").upper(),
            "ticker": str(item.get("symbol") or "?").upper(),
            "price": price,
            "quantity": quantity,
            "value": value,
            "status": str(item.get("status") or "-"),
            "details": item,
        })
    return out


ID_COL_WIDTH = 34


def short_id(value: Any) -> str:
    return str(value or "-")


def fmt_pct(value: Any) -> str:
    if value is None or value == "":
        return "-"
    try:
        return f"{float(value):+.2f}%"
    except (TypeError, ValueError):
        return str(value)


def fmt_qty(value: Any) -> str:
    if value is None or value == "":
        return "-"
    try:
        return f"{float(value):.4f}"
    except (TypeError, ValueError):
        return str(value)


def fmt_value(value: Any) -> str:
    if value is None or value == "":
        return "-"
    try:
        return f"{float(value):.2f}"
    except (TypeError, ValueError):
        return str(value)


def order_table(order_rows: list[dict], *, include_pnl: bool = False) -> str:
    lines = []
    if include_pnl:
        lines.extend([
            f"{'ID':<{ID_COL_WIDTH}} {'SIDE':<5} {'TICKER':<6} {'PRICE':>9} {'QTY':>9} {'VALUE':>9} {'STATUS':<15} {'P&L':>8}",
            f"{'-' * ID_COL_WIDTH} {'-' * 5} {'-' * 6} {'-' * 9} {'-' * 9} {'-' * 9} {'-' * 15} {'-' * 8}",
        ])
    else:
        lines.extend([
            f"{'ID':<{ID_COL_WIDTH}} {'SIDE':<5} {'TICKER':<6} {'PRICE':>9} {'QTY':>9} {'VALUE':>9} {'STATUS':<22}",
            f"{'-' * ID_COL_WIDTH} {'-' * 5} {'-' * 6} {'-' * 9} {'-' * 9} {'-' * 9} {'-' * 22}",
        ])
    for row in order_rows:
        base = (
            f"{short_id(row.get('id')):<{ID_COL_WIDTH}} "
            f"{str(row.get('type') or '-')[:5]:<5} "
            f"{str(row.get('ticker') or '-')[:6]:<6} "
            f"{compact_price(row.get('price')):>9} "
            f"{fmt_qty(row.get('quantity')):>9} "
            f"{fmt_value(row.get('value')):>9} "
        )
        if include_pnl:
            lines.append(base + f"{str(row.get('status') or '-')[:15]:<15} {fmt_pct(row.get('pnl_pct')):>8}")
        else:
            lines.append(base + f"{str(row.get('status') or '-')[:22]:<22}")
    content = chr(10).join(lines)
    if len(content) > 3800:
        content = content[:3770] + "\n… truncated"
    return f"<pre>{html.escape(content)}</pre>"


def all_order_rows(queue_rows: list[dict]) -> list[dict]:
    live = live_order_rows()
    basis = None
    try:
        s = portfolio_snapshot(include_pnl=True)
        basis = float(s.get("net_value_estimate") or s.get("portfolio_basis") or 0)
    except Exception:
        basis = None
    queued = queued_order_rows(queue_rows, portfolio_basis=basis)
    seen = {("etoro", r.get("id")) for r in live}
    deduped_queue = [r for r in queued if not (r.get("source") == "queue" and ("etoro", str(r.get("details", {}).get("etoro_order_id"))) in seen)]
    status_rank = {
        "pending_close": 0,
        "pending": 1,
        "pending_approval": 2,
        "approval_requested": 3,
        "open": 4,
        "approved": 5,
        "confirmed": 6,
        "confirmed_notify_only": 7,
        "executed_manual": 8,
        "submitted": 9,
        "closed": 10,
        "cancelled": 11,
        "rejected": 12,
    }
    return sorted(live + deduped_queue, key=lambda x: (status_rank.get(str(x.get("status", "")).lower(), 50), str(x.get("id"))))


def find_order_detail(identifier: str, queue_rows: list[dict]) -> dict | None:
    ident = str(identifier).strip()
    for row in all_order_rows(queue_rows):
        detail = row.get("details") or {}
        candidates = {
            str(row.get("id") or ""),
            str(detail.get("id") or ""),
            str(detail.get("order_id") or detail.get("orderID") or ""),
            str(detail.get("position_id") or detail.get("positionID") or ""),
            str(detail.get("etoro_order_id") or ""),
        }
        if ident in candidates:
            return row
    return None


def process_command(text: str, rows: list[dict]) -> tuple[bool, str]:
    parts = text.strip().split(maxsplit=1)
    cmd = parts[0].split("@", 1)[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""
    try:
        if cmd == "/help":
            return False, "Commands: /orders [status], /order ID, /pnl, /prices [TICKERS], /approve ID, /reject ID"
        if cmd == "/orders":
            status_filter = arg.lower().strip() if arg else ""
            combined = all_order_rows(rows)
            filtered = [x for x in combined if str(x.get("status", "")).lower() == status_filter] if status_filter else combined
            if not filtered:
                known = sorted({str(x.get("status", "-")) for x in combined})
                return False, f"No orders with status '{status_filter}'. Known statuses: {', '.join(known)}"
            live = [x for x in filtered if x.get("source") == "etoro"]
            queued = [x for x in filtered if x.get("source") == "queue"]
            parts = [f"Orders status={status_filter} ({len(filtered)}):" if status_filter else f"Orders ({len(filtered)}):"]
            if live:
                parts.append("\nEtoro live:")
                parts.append(order_table(live[:30], include_pnl=True))
            if queued:
                parts.append("\nQueued/local:")
                parts.append(order_table(queued[:30]))
            return False, "\n".join(parts)[:3900]
        if cmd == "/order":
            if not arg:
                return False, "Usage: /order ID"
            row = find_order_detail(arg, rows)
            if not row:
                return False, f"Order not found: {arg}"
            summary = order_table([row], include_pnl=row.get("source") == "etoro")
            details = json.dumps(row.get("details") or {}, indent=2, sort_keys=True, default=str)
            if len(details) > 2500:
                details = details[:2470] + "\n… truncated"
            return False, summary + "\n\nDetails:\n<pre>" + html.escape(details) + "</pre>"
        if cmd == "/pnl":
            return False, format_pnl_report()
        if cmd in {"/prices", "/price"}:
            return False, format_live_prices(arg, rows)
        if cmd in {"/approve", "/reject"}:
            if not arg:
                return False, f"Usage: {cmd} ID"
            item = find_item(rows, arg)
            if not item:
                return False, f"Order not found: {arg}"
            message = set_decision(item, "approve" if cmd == "/approve" else "reject", actor="telegram-command")
            return True, message
    except Exception as exc:
        return False, f"Command failed: {exc}"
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
        send_telegram_message(reply, parse_mode="HTML" if "<pre>" in reply else None)
    return changed


def notify_pending(rows: list[dict], *, dry_run: bool = False) -> bool:
    changed = False
    for item in rows:
        if item.get("status") in PENDING_STATUSES:
            changed = send_order_request(item, dry_run=dry_run) or changed
    return changed


def process_webhook_update(update: dict, queue_path: Path = QUEUE_FILE) -> bool:
    rows = load_queue(queue_path)
    changed = process_update(update, rows)
    if changed:
        save_json(queue_path, rows)
    return changed


def notify_pending_once(queue_path: Path = QUEUE_FILE, *, dry_run: bool = False) -> bool:
    rows = load_queue(queue_path)
    changed = notify_pending(rows, dry_run=dry_run)
    if changed and not dry_run:
        save_json(queue_path, rows)
    return changed


def run_webhook_server(args: argparse.Namespace) -> None:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        raise SystemExit("Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID in .env")
    webhook_path = urlparse(args.webhook_path).path or DEFAULT_WEBHOOK_PATH
    webhook_secret = args.webhook_secret or TELEGRAM_WEBHOOK_SECRET
    queue_path = args.queue
    queue_lock = threading.Lock()

    def scanner() -> None:
        while True:
            try:
                with queue_lock:
                    notify_pending_once(queue_path, dry_run=args.dry_run)
            except Exception as exc:
                print(f"Pending queue scan failed: {exc}")
            time.sleep(args.scan_interval)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - stdlib handler name
            if self.path == "/healthz":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"ok\n")
                return
            self.send_error(404)

        def do_POST(self) -> None:  # noqa: N802 - stdlib handler name
            if urlparse(self.path).path != webhook_path:
                self.send_error(404)
                return
            if webhook_secret and self.headers.get("X-Telegram-Bot-Api-Secret-Token") != webhook_secret:
                self.send_error(403)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                update = json.loads(self.rfile.read(length).decode("utf-8"))
                with queue_lock:
                    process_webhook_update(update, queue_path)
            except Exception as exc:  # Keep Telegram from retrying malformed/local errors forever.
                print(f"Webhook update failed: {exc}")
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"ok":false}\n')
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"ok":true}\n')

        def log_message(self, fmt: str, *values: Any) -> None:
            print(f"{self.address_string()} - {fmt % values}")

    if args.scan_interval > 0:
        threading.Thread(target=scanner, daemon=True).start()
    class ReusableHTTPServer(HTTPServer):
        allow_reuse_address = True

    server = ReusableHTTPServer((args.host, args.port), Handler)
    print(f"Listening for Telegram webhooks on http://{args.host}:{args.port}{webhook_path}")
    print("Health check: /healthz")
    server.serve_forever()


def run_once(args: argparse.Namespace) -> None:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        raise SystemExit("Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID in .env")
    rows = load_queue(args.queue)
    state = load_json(args.state, {})
    changed = notify_pending(rows, dry_run=args.dry_run)
    updates = [] if args.dry_run or not args.poll else get_updates(state.get("offset"), args.poll_timeout)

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
    parser = argparse.ArgumentParser(description="Telegram webhook bot for queued order approvals/rejections; never executes trades.")
    parser.add_argument("--queue", type=Path, default=QUEUE_FILE)
    parser.add_argument("--state", type=Path, default=STATE_FILE, help="Legacy polling offset state file")
    parser.add_argument("--dry-run", action="store_true", help="Print pending approval messages without sending/updating")
    parser.add_argument("--webhook-server", action="store_true", help="Run the local webhook HTTP server for Cloudflare Tunnel")
    parser.add_argument("--host", default=DEFAULT_WEBHOOK_HOST, help="Webhook server bind host")
    parser.add_argument("--port", type=int, default=DEFAULT_WEBHOOK_PORT, help="Webhook server bind port")
    parser.add_argument("--webhook-path", default=DEFAULT_WEBHOOK_PATH, help="Webhook URL path")
    parser.add_argument("--webhook-secret", default="", help="Telegram webhook secret token; defaults to TELEGRAM_WEBHOOK_SECRET")
    parser.add_argument("--scan-interval", type=float, default=30.0, help="Seconds between pending queue scans while serving webhooks; 0 disables")
    parser.add_argument("--set-webhook", metavar="PUBLIC_HTTPS_URL", help="Register the Telegram webhook URL, then exit")
    parser.add_argument("--delete-webhook", action="store_true", help="Delete the Telegram webhook, then exit")
    parser.add_argument("--drop-pending-updates", action="store_true", help="Drop pending Telegram updates when setting/deleting webhook")
    parser.add_argument("--webhook-info", action="store_true", help="Print Telegram webhook info, then exit")
    parser.add_argument("--notify-pending", action="store_true", help="Send approval buttons for pending queued orders, then exit")
    parser.add_argument("--poll", action="store_true", help="Legacy: use getUpdates polling instead of webhook")
    parser.add_argument("--poll-timeout", type=int, default=25)
    parser.add_argument("--loop", action="store_true", help="Legacy polling: run continuously instead of one polling pass")
    parser.add_argument("--interval", type=float, default=2.0, help="Legacy polling sleep seconds between loop passes")
    parser.add_argument("--process-backlog", action="store_true", help="Legacy polling: process existing updates on first startup")
    args = parser.parse_args()

    if args.set_webhook:
        print(json.dumps(set_webhook(args.set_webhook, secret=args.webhook_secret or TELEGRAM_WEBHOOK_SECRET, drop_pending_updates=args.drop_pending_updates), indent=2))
        return
    if args.delete_webhook:
        print(json.dumps(delete_webhook(drop_pending_updates=args.drop_pending_updates), indent=2))
        return
    if args.webhook_info:
        print(json.dumps(get_webhook_info(), indent=2))
        return
    if args.webhook_server:
        run_webhook_server(args)
        return
    if args.notify_pending or not args.poll:
        notify_pending_once(args.queue, dry_run=args.dry_run)
        return

    while True:
        run_once(args)
        if not args.loop:
            break
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
