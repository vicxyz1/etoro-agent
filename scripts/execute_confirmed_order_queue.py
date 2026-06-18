#!/usr/bin/env python3
"""Queue Telegram approval requests for confirmed orders when markets open.

Safety policy: this script does not submit trades. It checks whether a confirmed
notify-only queued order is actionable, attaches live bid/ask data, and marks it
pending_approval for the Telegram approval bot.
All queued orders must be limit orders with an explicit limit_rate.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from check_live_rates import fetch_live_rates
from etoro_common import ROOT, get_symbol_quote, now_iso

QUEUE_FILE = ROOT / "config" / "confirmed_order_queue.json"
NOTIFIABLE_STATUSES = {"confirmed", "confirmed_notify_only"}


def load_queue(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def save_queue(path: Path, rows: list[dict]) -> None:
    path.write_text(json.dumps(rows, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def not_before_passed(item: dict) -> bool:
    value = item.get("not_before") or item.get("not_before_et")
    if not value:
        return True
    try:
        when = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return True
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) >= when.astimezone(timezone.utc)


def validate_limit_order(item: dict) -> list[str]:
    errors = []
    order_type = item.get("order_type")
    side = str(item.get("side", "")).upper()
    if order_type == "market_close_manual_approval":
        if side != "CLOSE":
            errors.append("side must be CLOSE for market_close_manual_approval")
        return errors
    if order_type != "limit":
        errors.append("order_type must be 'limit'")
    if item.get("limit_rate") is None:
        errors.append("limit_rate is required")
    if item.get("stop_loss_rate") is None:
        errors.append("stop_loss_rate is required")
    if item.get("take_profit_rate") is None:
        errors.append("take_profit_rate is required")
    return errors


def get_live_market_data(quote: dict) -> dict:
    instrument_id = quote.get("instrument_id")
    market = {
        "current_market_value": quote.get("price"),
        "exchange_open": quote.get("exchange_open"),
        "tradable": quote.get("tradable"),
        "buy_enabled": quote.get("buy_enabled"),
    }
    if instrument_id is None:
        return market

    rates = fetch_live_rates([int(instrument_id)]).get("rates", [])
    if not rates:
        return market
    rate = rates[0]
    bid = rate.get("bid")
    ask = rate.get("ask")
    spread = ask - bid if ask is not None and bid is not None else None
    mid = (ask + bid) / 2 if ask is not None and bid is not None else None
    market.update({
        "current_bid": bid,
        "current_ask": ask,
        "current_spread": spread,
        "current_spread_pct": spread / mid * 100 if spread is not None and mid else None,
        "last_execution": rate.get("lastExecution"),
        "rate_date": rate.get("date"),
    })
    return market


def build_message(item: dict) -> str:
    symbol = item["symbol"].upper()
    side = item.get("side", "BUY").upper()
    bid = item.get("current_bid")
    ask = item.get("current_ask")
    spread = item.get("current_spread")
    spread_pct = item.get("current_spread_pct")
    is_close = item.get("order_type") == "market_close_manual_approval"
    parts = [
        "🔔 Approval needed for pending order",
        f"Symbol: {symbol}",
        f"Side: {side}",
    ]
    if item.get("allocation_pct") is not None:
        parts.append(f"Allocation: {float(item['allocation_pct']):.1f}%")
    if is_close:
        parts.append("Order type: market close approval")
    else:
        parts.extend([
            f"Limit price: {float(item['limit_rate']):.2f}",
            f"SL: {float(item['stop_loss_rate']):.2f}",
            f"TP: {float(item['take_profit_rate']):.2f}",
            f"Leverage: {item.get('leverage', 1)}x",
        ])
    parts.extend([
        f"Current market value: {float(item.get('current_market_value') or 0):.2f}",
        f"Bid: {float(bid):.2f}" if bid is not None else "Bid: -",
        f"Ask: {float(ask):.2f}" if ask is not None else "Ask: -",
        f"Spread: {float(spread):.2f} ({float(spread_pct):.3f}%)" if spread is not None and spread_pct is not None else "Spread: -",
        f"Rate timestamp: {item.get('rate_date') or '-'}",
        f"Reason: {item.get('reason')}" if item.get("reason") else "Reason: -",
        "No order was executed automatically. Reply using the approval buttons from the Telegram approval bot.",
    ])
    return "\n".join(parts)


def notify_item(item: dict, *, dry_run: bool = False) -> tuple[bool, str]:
    symbol = item["symbol"].upper()
    errors = validate_limit_order(item)
    if errors:
        item["status"] = "invalid_limit_order"
        item["validation_errors"] = errors
        item["updated_at"] = now_iso()
        return True, f"{symbol}: invalid queued order: {', '.join(errors)}"

    quote = get_symbol_quote(symbol)
    market = get_live_market_data(quote)
    if not quote.get("exchange_open"):
        return False, f"{symbol}: market not open; no notification sent"
    if not quote.get("tradable"):
        return False, f"{symbol}: not currently tradable; no notification sent"
    if item.get("order_type") != "market_close_manual_approval" and not quote.get("buy_enabled"):
        return False, f"{symbol}: not currently buy-enabled; no notification sent"

    item.update(market)
    message = build_message(item)
    print(message)
    if dry_run:
        return False, f"{symbol}: dry-run only; approval not queued"

    item["status"] = "pending_approval"
    item["market_open_notified_at"] = item.get("market_open_notified_at") or now_iso()
    item["approval_requested_at"] = None
    item["updated_at"] = now_iso()
    item["reason"] = item.get("reason") or "Market is open; approve execution if the order details and live bid/ask are acceptable."
    return True, f"{symbol}: queued Telegram approval request"


def main() -> None:
    p = argparse.ArgumentParser(description="Queue Telegram approval requests for confirmed limit orders when markets open; never execute trades.")
    p.add_argument("--queue", type=Path, default=QUEUE_FILE)
    p.add_argument("--dry-run", action="store_true", help="Print what would be sent without sending Telegram")
    args = p.parse_args()

    rows = load_queue(args.queue)
    changed = False
    for item in rows:
        if item.get("status") not in NOTIFIABLE_STATUSES:
            continue
        if not not_before_passed(item):
            print(f"{item.get('symbol', '?')}: scheduled for {item.get('not_before') or item.get('not_before_et')}; no notification yet")
            continue
        did_change, message = notify_item(item, dry_run=args.dry_run)
        changed = changed or did_change
        print(message)
    if changed and not args.dry_run:
        save_queue(args.queue, rows)


if __name__ == "__main__":
    main()
