#!/usr/bin/env python3
"""Monitor live eToro portfolio positions and pending orders.

- Fetches the read-only /trading/info/portfolio endpoint
- Prints a compact report for cron logs
- Appends one JSON snapshot to data/portfolio_snapshots.jsonl by default

This does not place, cancel, open, or close trades.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from check_etoro_portfolio import snapshot
from etoro_common import DATA_DIR, append_jsonl, now_iso, require_user_key, send_telegram_message

SNAPSHOTS_FILE = DATA_DIR / "portfolio_snapshots.jsonl"
STATE_FILE = DATA_DIR / "portfolio_alert_state.json"
ACTION_STATE_FILE = DATA_DIR / "portfolio_action_alert_state.json"


def position_key(p: dict) -> str:
    return str(p.get("position_id") or f"{p.get('instrument_id')}:{p.get('side')}:{p.get('opened_at')}")


def format_position(p: dict) -> str:
    pnl = f" P&L=${float(p['pnl']):.2f}" if p.get("pnl") is not None else ""
    return (
        f"{p.get('symbol')} {p.get('side')} weight={float(p.get('weight_pct') or 0):.2f}% "
        f"amount=${float(p.get('amount') or 0):.2f} "
        f"open={p.get('open_rate')} SL={p.get('stop_loss')} TP={p.get('take_profit')} "
        f"TSL={p.get('trailing_sl')} id={p.get('position_id')}{pnl}"
    )


def load_state(path: Path) -> dict | None:
    if not path.exists():
        return None
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def save_state(path: Path, s: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    positions = {position_key(p): p for p in s.get("positions", []) or []}
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump({"timestamp": s.get("timestamp"), "positions": positions}, f, sort_keys=True, indent=2)
    tmp.replace(path)


def notify_position_changes(s: dict, state_file: Path) -> None:
    previous = load_state(state_file)
    current = {position_key(p): p for p in s.get("positions", []) or []}
    if previous is None:
        save_state(state_file, s)
        print(f"Initialized alert state at {state_file}")
        return

    old = previous.get("positions", {}) or {}
    opened = [current[k] for k in sorted(set(current) - set(old))]
    closed = [old[k] for k in sorted(set(old) - set(current))]

    for p in opened:
        send_telegram_message(f"🟢 Position opened\n{format_position(p)}")
        print(f"Telegram alert sent: opened {p.get('symbol')} id={p.get('position_id')}")
    for p in closed:
        send_telegram_message(f"🔴 Position closed\n{format_position(p)}")
        print(f"Telegram alert sent: closed {p.get('symbol')} id={p.get('position_id')}")

    save_state(state_file, s)


def rate_change_pct(p: dict) -> float | None:
    open_rate = p.get("open_rate")
    close_rate = p.get("close_rate")
    if open_rate in (None, 0) or close_rate in (None, 0):
        return None
    pct = (float(close_rate) / float(open_rate) - 1.0) * 100.0
    return -pct if p.get("side") == "SELL/SHORT" else pct


def distance_to_level_pct(p: dict, level: float | None) -> float | None:
    close_rate = p.get("close_rate")
    if close_rate in (None, 0) or level in (None, 0):
        return None
    return abs(float(close_rate) / float(level) - 1.0) * 100.0


def action_alerts(s: dict, *, near_pct: float, profit_pct: float) -> list[dict]:
    alerts: list[dict] = []
    for p in s.get("positions", []) or []:
        key = position_key(p)
        symbol = p.get("symbol")
        sl = p.get("stop_loss")
        tp = p.get("take_profit")
        gain_pct = rate_change_pct(p)

        if sl is None:
            alerts.append({"key": f"{key}:NO_SL", "message": f"⚠️ {symbol}: no stop-loss set. Review downside protection.\n{format_position(p)}"})
        else:
            sl_distance = distance_to_level_pct(p, sl)
            if sl_distance is not None and sl_distance <= near_pct:
                alerts.append({"key": f"{key}:NEAR_SL", "message": f"⚠️ {symbol}: within {sl_distance:.2f}% of stop-loss. Consider reviewing/closing if thesis changed.\n{format_position(p)}"})

        if tp is not None:
            tp_distance = distance_to_level_pct(p, tp)
            if tp_distance is not None and tp_distance <= near_pct:
                alerts.append({"key": f"{key}:NEAR_TP", "message": f"🎯 {symbol}: within {tp_distance:.2f}% of take-profit. Consider trimming, raising TP, or letting it execute.\n{format_position(p)}"})

        if gain_pct is not None and gain_pct >= profit_pct and not p.get("trailing_sl"):
            alerts.append({"key": f"{key}:TRAIL_CANDIDATE:{int(gain_pct // profit_pct)}", "message": f"🔒 {symbol}: up {gain_pct:.2f}% with fixed/no trailing SL. Consider moving SL up or using trailing SL on future orders.\n{format_position(p)}"})
    return alerts


def notify_action_alerts(s: dict, state_file: Path, *, near_pct: float, profit_pct: float) -> None:
    alerts = action_alerts(s, near_pct=near_pct, profit_pct=profit_pct)
    previous = load_state(state_file) or {}
    old_keys = set((previous.get("alert_keys") or {}).keys())
    new_alerts = [a for a in alerts if a["key"] not in old_keys]

    for alert in new_alerts:
        send_telegram_message(alert["message"])
        print(f"Telegram action alert sent: {alert['key']}")

    state_file.parent.mkdir(parents=True, exist_ok=True)
    with state_file.open("w", encoding="utf-8") as f:
        json.dump({"timestamp": now_iso(), "alert_keys": {a["key"]: now_iso() for a in alerts}}, f, sort_keys=True, indent=2)


def print_summary(s: dict) -> None:
    counts = s.get("counts", {})
    positions = s.get("positions", []) or []
    orders = s.get("pending_orders", []) or []

    print(
        f"{s.get('timestamp') or now_iso()} portfolio "
        f"positions={counts.get('positions', len(positions))} "
        f"pending_orders={counts.get('pending_orders', len(orders))} "
        f"mirrors={counts.get('mirrors', 0)} "
        f"cash=${float(s.get('cash') or 0):.2f} ({float(s.get('cash_weight_pct') or 0):.2f}%) "
        f"invested=${float(s.get('invested') or 0):.2f} ({float(s.get('invested_weight_pct') or 0):.2f}%)"
    )
    if s.get("unrealized_pnl") is not None:
        print(
            f"Unrealized P&L: ${float(s.get('unrealized_pnl') or 0):.2f} "
            f"({float(s.get('unrealized_pnl_pct_of_invested') or 0):+.2f}% of invested)"
        )

    if positions:
        print("Open positions:")
        for p in positions:
            print(f"- {format_position(p)} units={p.get('units')}")
    else:
        print("Open positions: none")

    if orders:
        print("Pending orders:")
        for o in orders:
            print(
                f"- {o['symbol']:<8} {o['side']:<10} weight={o['weight_pct']:.2f}% "
                f"amount=${float(o.get('amount') or 0):.2f} "
                f"rate={o.get('rate')} SL={o.get('stop_loss')} TP={o.get('take_profit')} "
                f"units={o.get('units')} id={o.get('order_id')}"
            )
    else:
        print("Pending orders: none")


def main() -> None:
    parser = argparse.ArgumentParser(description="Log live eToro portfolio positions and pending orders.")
    parser.add_argument("--json", action="store_true", help="Print full JSON snapshot instead of compact text")
    parser.add_argument("--no-save", action="store_true", help="Do not append to data/portfolio_snapshots.jsonl")
    parser.add_argument("--output", type=Path, default=SNAPSHOTS_FILE, help="JSONL snapshot file")
    parser.add_argument("--notify-changes", action="store_true", help="Send Telegram alerts when positions open or close")
    parser.add_argument("--notify-actions", action="store_true", help="Send Telegram alerts when positions may need manual action")
    parser.add_argument("--near-pct", type=float, default=2.0, help="Action alert when price is within this percent of SL/TP")
    parser.add_argument("--profit-pct", type=float, default=8.0, help="Action alert when fixed/non-trailing positions are up at least this percent")
    parser.add_argument("--state-file", type=Path, default=STATE_FILE, help="Position alert state file")
    parser.add_argument("--action-state-file", type=Path, default=ACTION_STATE_FILE, help="Manual-action alert state file")
    parser.add_argument("--pnl", action="store_true", help="Use the PnL portfolio endpoint")
    args = parser.parse_args()

    require_user_key()
    s = snapshot(include_pnl=args.pnl or args.notify_actions)

    if args.json:
        print(json.dumps(s, indent=2, sort_keys=True))
    else:
        print_summary(s)

    if args.notify_changes:
        notify_position_changes(s, args.state_file)

    if args.notify_actions:
        notify_action_alerts(s, args.action_state_file, near_pct=args.near_pct, profit_pct=args.profit_pct)

    if not args.no_save:
        append_jsonl(args.output, s)
        print(f"Logged to {args.output}")


if __name__ == "__main__":
    main()
