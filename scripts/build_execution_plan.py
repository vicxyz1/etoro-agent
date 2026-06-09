#!/usr/bin/env python3
"""Build a safe, non-executing rebalance plan from target weights.

Inputs:
- live real portfolio via scripts/agent_state.py
- strategy constraints from config/strategy.json
- target weights either as --target-json or --target-file

This script never places orders. It is the bridge between research decisions and
execution: it says what should be bought/reduced/held and blocks unsafe plans.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from agent_state import DEFAULT_STRATEGY_FILE, build_state, load_strategy, theme_for
from etoro_common import now_iso, require_user_key


def pct(value: Any) -> float:
    return float(value or 0.0)


def parse_targets(args: argparse.Namespace) -> dict[str, float]:
    if args.target_json:
        raw = json.loads(args.target_json)
    elif args.target_file:
        with Path(args.target_file).open("r", encoding="utf-8") as f:
            raw = json.load(f)
    else:
        raise SystemExit("Provide --target-json or --target-file")

    if isinstance(raw, dict) and "targets" in raw:
        raw = raw["targets"]
    if not isinstance(raw, dict):
        raise SystemExit("Targets must be a JSON object, e.g. {'APLD': 15, 'CDE': 18, 'CASH': 67}")

    out: dict[str, float] = {}
    for symbol, weight in raw.items():
        sym = str(symbol).upper().strip()
        out[sym] = pct(weight)
    return out


def current_weights(state: dict) -> dict[str, float]:
    weights: dict[str, float] = {"CASH": pct(state.get("cash_weight_pct"))}
    for p in state.get("positions", []) or []:
        sym = str(p.get("symbol") or "?").upper()
        weights[sym] = weights.get(sym, 0.0) + pct(p.get("weight_pct"))
    for o in state.get("pending_orders", []) or []:
        sym = str(o.get("symbol") or "?").upper()
        weights[sym] = weights.get(sym, 0.0) + pct(o.get("weight_pct"))
    return weights


def validate_targets(targets: dict[str, float], strategy: dict) -> list[dict]:
    flags: list[dict] = []
    total = sum(targets.values())
    cash = targets.get("CASH", 0.0)
    min_cash = pct(strategy.get("min_cash_pct"))
    max_single = pct(strategy.get("max_single_position_pct"))
    max_total = pct(strategy.get("max_total_invested_pct"))
    blocked = {str(s).upper() for s in strategy.get("blocked_symbols", [])}
    max_theme = strategy.get("max_theme_pct") or {}
    theme_weights: dict[str, float] = {}

    if abs(total - 100.0) > 1.0:
        flags.append({"severity": "HIGH", "code": "TARGET_TOTAL_NOT_100", "message": f"Targets sum to {total:.2f}%, expected about 100%"})
    if cash < min_cash:
        flags.append({"severity": "HIGH", "code": "TARGET_CASH_BELOW_MINIMUM", "message": f"Target cash {cash:.2f}% is below minimum {min_cash:.2f}%"})
    invested = 100.0 - cash
    if max_total and invested > max_total:
        flags.append({"severity": "HIGH", "code": "TARGET_INVESTED_ABOVE_MAX", "message": f"Target invested {invested:.2f}% exceeds max {max_total:.2f}%"})

    symbols = [s for s in targets if s != "CASH" and targets[s] > 0]
    max_positions = int(strategy.get("max_positions", 999))
    if len(symbols) > max_positions:
        flags.append({"severity": "HIGH", "code": "TARGET_TOO_MANY_POSITIONS", "message": f"{len(symbols)} target positions exceeds max {max_positions}"})

    for sym in symbols:
        weight = targets[sym]
        if max_single and weight > max_single:
            flags.append({"severity": "HIGH", "code": "TARGET_POSITION_OVER_MAX", "symbol": sym, "message": f"{sym} target {weight:.2f}% exceeds max {max_single:.2f}%"})
        if sym in blocked:
            flags.append({"severity": "HIGH", "code": "TARGET_BLOCKED_SYMBOL", "symbol": sym, "message": f"{sym} is blocked by strategy"})
        theme = theme_for(sym, strategy)
        theme_weights[theme] = theme_weights.get(theme, 0.0) + weight

    for theme, weight in theme_weights.items():
        limit = pct(max_theme.get(theme, max_theme.get("unknown", 0)))
        if limit and weight > limit:
            flags.append({"severity": "MEDIUM", "code": "TARGET_THEME_OVER_MAX", "theme": theme, "message": f"Target theme {theme} weight {weight:.2f}% exceeds max {limit:.2f}%"})
    return flags


def build_plan(targets: dict[str, float], strategy_path: Path = DEFAULT_STRATEGY_FILE) -> dict:
    strategy = load_strategy(strategy_path)
    state = build_state(strategy_path)
    current = current_weights(state)
    threshold = pct(strategy.get("rebalance_threshold_pct", 0.0))
    max_new = pct(strategy.get("max_new_position_pct", 0.0))

    symbols = sorted((set(current) | set(targets)) - {"CASH"})
    actions: list[dict] = []
    for sym in symbols:
        cur = pct(current.get(sym))
        tgt = pct(targets.get(sym))
        delta = tgt - cur
        if abs(delta) < threshold:
            action = "HOLD"
        elif delta > 0:
            action = "BUY"
        else:
            action = "REDUCE"
        row = {
            "symbol": sym,
            "action": action,
            "current_weight_pct": cur,
            "target_weight_pct": tgt,
            "delta_weight_pct": delta,
            "theme": theme_for(sym, strategy),
        }
        if action == "BUY" and cur == 0 and max_new and tgt > max_new:
            row["safety_flag"] = f"New position target {tgt:.2f}% exceeds max_new_position_pct {max_new:.2f}%"
        actions.append(row)

    cash_delta = pct(targets.get("CASH")) - pct(current.get("CASH"))
    flags = validate_targets(targets, strategy)
    flags.extend(state.get("risk_flags", []))
    for a in actions:
        if a.get("safety_flag"):
            flags.append({"severity": "HIGH", "code": "NEW_POSITION_TOO_LARGE", "symbol": a["symbol"], "message": a["safety_flag"]})

    return {
        "timestamp": now_iso(),
        "strategy_file": str(strategy_path),
        "mode": "dry-run",
        "current_weights_pct": current,
        "target_weights_pct": targets,
        "cash_delta_pct": cash_delta,
        "actions": actions,
        "blocking_flags": [f for f in flags if f.get("severity") == "HIGH"],
        "warnings": [f for f in flags if f.get("severity") != "HIGH"],
        "execution_allowed": not any(f.get("severity") == "HIGH" for f in flags),
        "note": "This is a plan only. No orders were placed.",
    }


def print_text(plan: dict) -> None:
    print(f"Execution plan @ {plan['timestamp']} (dry-run)")
    print(f"Execution allowed by checks: {plan['execution_allowed']}")
    print(f"Cash delta: {plan['cash_delta_pct']:+.2f}%")
    print("\nActions:")
    for a in plan["actions"]:
        print(f"- {a['symbol']:<8} {a['action']:<6} current={a['current_weight_pct']:>6.2f}% target={a['target_weight_pct']:>6.2f}% delta={a['delta_weight_pct']:>+6.2f}% theme={a['theme']}")
        if a.get("safety_flag"):
            print(f"  flag: {a['safety_flag']}")
    print("\nBlocking flags:")
    if not plan["blocking_flags"]:
        print("- none")
    for f in plan["blocking_flags"]:
        print(f"- {f['code']}: {f['message']}")
    if plan["warnings"]:
        print("\nWarnings:")
        for f in plan["warnings"]:
            print(f"- {f['code']}: {f['message']}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build a safe dry-run execution plan from target weights.")
    parser.add_argument("--strategy", type=Path, default=DEFAULT_STRATEGY_FILE)
    parser.add_argument("--target-json", help='Target weights JSON, e.g. {"CASH":60,"CDE":20,"APLD":20}')
    parser.add_argument("--target-file", type=Path, help="JSON file with target weights")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    require_user_key()
    targets = parse_targets(args)
    plan = build_plan(targets, args.strategy)
    if args.json:
        print(json.dumps(plan, indent=2, sort_keys=True))
    else:
        print_text(plan)


if __name__ == "__main__":
    main()
