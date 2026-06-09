#!/usr/bin/env python3
"""Build a normalized agent portfolio state and risk report.

Read-only against eToro. This script treats the live real portfolio as the
source of truth and evaluates it against config/strategy.json.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from check_etoro_portfolio import snapshot
from etoro_common import ROOT, require_user_key

DEFAULT_STRATEGY_FILE = ROOT / "config" / "strategy.json"


def load_strategy(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def pct(value: Any) -> float:
    return float(value or 0.0)


def theme_for(symbol: str, strategy: dict) -> str:
    return (strategy.get("theme_by_symbol") or {}).get(symbol.upper(), "unknown")


def normalize_position(p: dict, strategy: dict) -> dict:
    symbol = str(p.get("symbol") or "?").upper()
    return {
        "symbol": symbol,
        "instrument_id": p.get("instrument_id"),
        "position_id": p.get("position_id"),
        "side": p.get("side") or "BUY",
        "weight_pct": pct(p.get("weight_pct")),
        "theme": theme_for(symbol, strategy),
        "open_rate": p.get("open_rate"),
        "stop_loss": p.get("stop_loss"),
        "take_profit": p.get("take_profit"),
        "leverage": p.get("leverage"),
        "units": p.get("units"),
        "opened_at": p.get("opened_at"),
    }


def normalize_order(o: dict, strategy: dict) -> dict:
    symbol = str(o.get("symbol") or "?").upper()
    return {
        "symbol": symbol,
        "instrument_id": o.get("instrument_id"),
        "order_id": o.get("order_id"),
        "side": o.get("side") or "BUY",
        "weight_pct": pct(o.get("weight_pct")),
        "theme": theme_for(symbol, strategy),
        "rate": o.get("rate"),
        "stop_loss": o.get("stop_loss"),
        "take_profit": o.get("take_profit"),
        "leverage": o.get("leverage"),
        "units": o.get("units"),
        "opened_at": o.get("opened_at"),
    }


def build_risk_flags(positions: list[dict], orders: list[dict], cash_weight: float, strategy: dict) -> list[dict]:
    flags: list[dict] = []
    max_positions = int(strategy.get("max_positions", 999))
    max_single = pct(strategy.get("max_single_position_pct"))
    min_cash = pct(strategy.get("min_cash_pct"))
    max_total = pct(strategy.get("max_total_invested_pct"))
    allowed_sides = set(strategy.get("allowed_sides") or ["BUY"])
    require_sl = bool(strategy.get("require_stop_loss", False))
    allow_leverage = bool(strategy.get("allow_leverage", False))
    blocked = {str(s).upper() for s in strategy.get("blocked_symbols", [])}

    if len(positions) > max_positions:
        flags.append({"severity": "HIGH", "code": "TOO_MANY_POSITIONS", "message": f"{len(positions)} positions exceeds max {max_positions}"})

    if cash_weight < min_cash:
        flags.append({"severity": "HIGH", "code": "CASH_BELOW_MINIMUM", "message": f"Cash {cash_weight:.2f}% is below minimum {min_cash:.2f}%"})

    invested = 100.0 - cash_weight
    if max_total and invested > max_total:
        flags.append({"severity": "MEDIUM", "code": "INVESTED_ABOVE_MAX", "message": f"Invested {invested:.2f}% exceeds max {max_total:.2f}%"})

    theme_weights: dict[str, float] = {}
    for row in positions + orders:
        theme_weights[row.get("theme") or "unknown"] = theme_weights.get(row.get("theme") or "unknown", 0.0) + pct(row.get("weight_pct"))

    for p in positions:
        if max_single and p["weight_pct"] > max_single:
            flags.append({"severity": "HIGH", "code": "POSITION_OVER_MAX", "symbol": p["symbol"], "message": f"{p['symbol']} weight {p['weight_pct']:.2f}% exceeds max {max_single:.2f}%"})
        if require_sl and p.get("stop_loss") is None:
            flags.append({"severity": "MEDIUM", "code": "MISSING_STOP_LOSS", "symbol": p["symbol"], "message": f"{p['symbol']} has no stop-loss"})
        if p.get("side") not in allowed_sides:
            flags.append({"severity": "HIGH", "code": "SIDE_NOT_ALLOWED", "symbol": p["symbol"], "message": f"{p['symbol']} side {p.get('side')} is not allowed"})
        if not allow_leverage and pct(p.get("leverage")) > 1:
            flags.append({"severity": "HIGH", "code": "LEVERAGE_NOT_ALLOWED", "symbol": p["symbol"], "message": f"{p['symbol']} uses leverage {p.get('leverage')}"})
        if p["symbol"] in blocked:
            flags.append({"severity": "HIGH", "code": "BLOCKED_SYMBOL", "symbol": p["symbol"], "message": f"{p['symbol']} is blocked by strategy"})

    max_theme = strategy.get("max_theme_pct") or {}
    for theme, weight in sorted(theme_weights.items()):
        limit = pct(max_theme.get(theme, max_theme.get("unknown", 0)))
        if limit and weight > limit:
            flags.append({"severity": "MEDIUM", "code": "THEME_OVER_MAX", "theme": theme, "message": f"Theme {theme} weight {weight:.2f}% exceeds max {limit:.2f}%"})

    return flags


def build_state(strategy_path: Path = DEFAULT_STRATEGY_FILE, *, include_pnl: bool = True) -> dict:
    strategy = load_strategy(strategy_path)
    live = snapshot(include_pnl=include_pnl)
    positions = [normalize_position(p, strategy) for p in live.get("positions", []) or []]
    orders = [normalize_order(o, strategy) for o in live.get("pending_orders", []) or []]
    cash_weight = pct(live.get("cash_weight_pct"))
    theme_weights: dict[str, float] = {}
    for row in positions + orders:
        theme_weights[row["theme"]] = theme_weights.get(row["theme"], 0.0) + row["weight_pct"]

    return {
        "timestamp": live.get("timestamp"),
        "strategy_file": str(strategy_path),
        "objective": strategy.get("objective"),
        "cash_weight_pct": cash_weight,
        "invested_weight_pct": 100.0 - cash_weight,
        "positions": positions,
        "pending_orders": orders,
        "theme_weights_pct": theme_weights,
        "counts": {
            "positions": len(positions),
            "pending_orders": len(orders),
        },
        "risk_flags": build_risk_flags(positions, orders, cash_weight, strategy),
    }


def print_text(state: dict) -> None:
    print(f"Agent state @ {state.get('timestamp')}")
    print(f"Cash: {state['cash_weight_pct']:.2f}% | Invested: {state['invested_weight_pct']:.2f}%")
    print("\nPositions:")
    if not state["positions"]:
        print("- none")
    for p in state["positions"]:
        print(f"- {p['symbol']:<8} {p['weight_pct']:>6.2f}% theme={p['theme']} SL={p.get('stop_loss')} TP={p.get('take_profit')} id={p.get('position_id')}")
    if state["pending_orders"]:
        print("\nPending orders:")
        for o in state["pending_orders"]:
            print(f"- {o['symbol']:<8} {o['weight_pct']:>6.2f}% theme={o['theme']} rate={o.get('rate')} id={o.get('order_id')}")
    print("\nRisk flags:")
    if not state["risk_flags"]:
        print("- none")
    for f in state["risk_flags"]:
        print(f"- {f['severity']:<6} {f['code']}: {f['message']}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Print normalized live portfolio state and risk flags.")
    parser.add_argument("--strategy", type=Path, default=DEFAULT_STRATEGY_FILE)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    require_user_key()
    state = build_state(args.strategy)
    if args.json:
        print(json.dumps(state, indent=2, sort_keys=True))
    else:
        print_text(state)


if __name__ == "__main__":
    main()
