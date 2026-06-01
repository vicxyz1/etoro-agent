#!/usr/bin/env python3
"""Monitor open logged trades using eToro prices.

- Reads data/trades.jsonl
- Fetches current eToro prices for OPEN trades
- Appends snapshots to data/trade_evolution.jsonl
- Prints alerts for stop-loss / take-profit thresholds

Intended for cron/background execution.
"""
from __future__ import annotations

import json
from pathlib import Path
from etoro_common import DATA_DIR, get_symbol_quote, now_iso, read_jsonl, append_jsonl, sleep_for_rate_limit

EVOLUTION_FILE = DATA_DIR / "trade_evolution.jsonl"


def pct_change(side: str, entry: float, current: float) -> float:
    pct = (current / entry - 1) * 100
    return -pct if side == "SELL" else pct


def main() -> None:
    trades = [t for t in read_jsonl(DATA_DIR / "trades.jsonl") if t.get("status") == "OPEN"]
    if not trades:
        print(f"{now_iso()} no open trades")
        return

    print(f"{now_iso()} monitoring {len(trades)} open trades")
    for t in trades:
        q = get_symbol_quote(t["symbol"])
        current = float(q["price"])
        entry = float(t["entry_price"])
        pnl_pct = pct_change(t.get("side", "BUY"), entry, current)
        allocation = float(t.get("allocation_pct") or 0)
        portfolio_impact_pct = pnl_pct * allocation / 100.0

        alert = None
        sl = t.get("stop_loss")
        tp = t.get("take_profit")
        if t.get("side", "BUY") == "BUY":
            if sl is not None and current <= float(sl):
                alert = "STOP_LOSS_HIT"
            elif tp is not None and current >= float(tp):
                alert = "TAKE_PROFIT_HIT"
        else:
            if sl is not None and current >= float(sl):
                alert = "STOP_LOSS_HIT"
            elif tp is not None and current <= float(tp):
                alert = "TAKE_PROFIT_HIT"

        row = {
            "timestamp": now_iso(),
            "trade_id": t["trade_id"],
            "symbol": t["symbol"],
            "side": t.get("side", "BUY"),
            "entry_price": entry,
            "current_price": current,
            "pnl_pct": pnl_pct,
            "allocation_pct": allocation,
            "portfolio_impact_pct": portfolio_impact_pct,
            "stop_loss": sl,
            "take_profit": tp,
            "alert": alert,
            "buy_enabled": q.get("buy_enabled"),
            "exchange_open": q.get("exchange_open"),
        }
        append_jsonl(EVOLUTION_FILE, row)
        msg = (
            f"{t['symbol']:<6} current={current:.2f} "
            f"pnl={pnl_pct:+.2f}% impact={portfolio_impact_pct:+.2f}%"
        )
        if alert:
            msg += f" ALERT={alert}"
        print(msg)
        sleep_for_rate_limit()


if __name__ == "__main__":
    main()
