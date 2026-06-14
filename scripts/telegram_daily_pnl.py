#!/usr/bin/env python3
"""Send a Telegram daily portfolio P&L summary.

Reads ETORO_USER_KEY, TELEGRAM_BOT_TOKEN, and TELEGRAM_CHAT_ID from .env.
This is read-only against eToro and only sends a Telegram message.
"""
from __future__ import annotations

import argparse
import json

from check_etoro_portfolio import snapshot
from etoro_common import require_user_key, send_telegram_message


def money(value) -> str:
    if value is None:
        return "n/a"
    return f"${float(value):.2f}"


def format_summary(s: dict) -> str:
    positions = s.get("positions", []) or []
    lines = [
        "📊 Daily eToro P&L",
        f"Time: {s.get('timestamp')}",
        f"Net value estimate: {money(s.get('net_value_estimate'))}",
        f"Cash: {money(s.get('cash'))} ({float(s.get('cash_weight_pct') or 0):.2f}%)",
        f"Invested: {money(s.get('invested'))} ({float(s.get('invested_weight_pct') or 0):.2f}%)",
        f"Unrealized P&L: {money(s.get('unrealized_pnl'))} ({float(s.get('unrealized_pnl_pct_of_invested') or 0):+.2f}% of invested)",
        f"Open positions: {len(positions)}",
    ]
    for p in positions:
        pnl = f" P&L={money(p.get('pnl'))}" if p.get("pnl") is not None else ""
        lines.append(
            f"- {p.get('symbol')} {p.get('side')} weight={float(p.get('weight_pct') or 0):.2f}% "
            f"amount={money(p.get('amount'))} open={p.get('open_rate')} id={p.get('position_id')}{pnl}"
        )
    if not positions:
        lines.append("- no open positions")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Send Telegram daily eToro P&L summary.")
    parser.add_argument("--demo", action="store_true", help="Use the demo P&L endpoint instead of real")
    parser.add_argument("--json", action="store_true", help="Print JSON snapshot instead of text summary")
    parser.add_argument("--no-send", action="store_true", help="Print only; do not send Telegram")
    args = parser.parse_args()

    require_user_key()
    pnl_path = "/trading/info/demo/pnl" if args.demo else "/trading/info/real/pnl"
    s = snapshot(include_pnl=True, pnl_path=pnl_path)

    if args.json:
        print(json.dumps(s, indent=2, sort_keys=True))
    else:
        text = format_summary(s)
        print(text)
        if not args.no_send:
            send_telegram_message(text)
            print("Telegram daily P&L sent")


if __name__ == "__main__":
    main()
