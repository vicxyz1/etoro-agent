#!/usr/bin/env python3
"""Check real eToro portfolio positions and pending orders.

Examples:
  scripts/check_etoro_portfolio.py
  scripts/check_etoro_portfolio.py --watch 300
  scripts/check_etoro_portfolio.py --json
"""
from __future__ import annotations

import argparse
import json
import os
import time
import uuid
from datetime import datetime, timezone

import requests

from etoro_common import (
    API_KEY,
    BASE_URL,
    ETORO_AGENT_REAL_BUDGET_USD,
    ETORO_AGENT_VIRTUAL_BALANCE_USD,
    api_get,
    api_headers,
    now_iso,
    require_user_key,
)


def pct(part: float, total: float) -> float:
    return (part / total * 100.0) if total else 0.0


def fetch_instrument_map(instrument_ids: list[int]) -> dict[int, dict]:
    """Return instrument metadata keyed by ID.

    This endpoint requires raw comma separators; encoded commas may fail.
    """
    ids = sorted({int(i) for i in instrument_ids if i is not None})
    if not ids:
        return {}
    out: dict[int, dict] = {}
    for i in range(0, len(ids), 100):
        chunk = ids[i : i + 100]
        raw_ids = ",".join(str(x) for x in chunk)
        url = f"{BASE_URL}/market-data/instruments?instrumentIds={raw_ids}"
        headers = api_headers(require_auth=True)
        resp = requests.get(url, headers=headers, timeout=30)
        if resp.status_code >= 400:
            continue
        for item in resp.json().get("instrumentDisplayDatas", []):
            iid = item.get("instrumentID")
            if iid is not None:
                out[int(iid)] = item
    return out


def collect_ids(client_portfolio: dict) -> list[int]:
    ids = []
    for key in ("positions", "orders", "ordersForOpen", "ordersForClose", "ordersForCloseMultiple"):
        for row in client_portfolio.get(key, []) or []:
            iid = row.get("instrumentID") or row.get("instrumentId") or row.get("InstrumentID")
            if iid is not None:
                ids.append(int(iid))
    for mirror in client_portfolio.get("mirrors", []) or []:
        for key in ("positions", "ordersForOpen", "ordersForClose", "ordersForCloseMultiple"):
            for row in mirror.get(key, []) or []:
                iid = row.get("instrumentID") or row.get("instrumentId") or row.get("InstrumentID")
                if iid is not None:
                    ids.append(int(iid))
    return ids


def row_get(row: dict, *keys: str):
    for key in keys:
        if key in row:
            return row.get(key)
    return None


def amount(row: dict) -> float:
    return float(row_get(row, "amount", "initialAmountInDollars") or 0.0)


def optional_float(value: str | None) -> float | None:
    if value in (None, ""):
        return None
    return float(value)


def display_scale() -> dict:
    """Return scaling metadata for agent-portfolio virtual dollars.

    eToro agent portfolios expose their own fixed virtual balance. If the
    caller invested a smaller real budget into the agent, positions are mirrored
    proportionally. Display reports should show that real-dollar budget, while
    keeping the raw virtual API values available for audit/debugging.
    """
    explicit_scale = optional_float(os.environ.get("ETORO_AGENT_DISPLAY_SCALE"))
    if explicit_scale is not None:
        return {
            "mode": "real_scaled",
            "scale": explicit_scale,
            "real_budget_usd": None,
            "virtual_balance_usd": None,
        }

    real_budget = optional_float(ETORO_AGENT_REAL_BUDGET_USD)
    virtual_balance = optional_float(ETORO_AGENT_VIRTUAL_BALANCE_USD)
    if real_budget is None or virtual_balance in (None, 0):
        return {
            "mode": "api_virtual",
            "scale": 1.0,
            "real_budget_usd": None,
            "virtual_balance_usd": virtual_balance,
        }

    return {
        "mode": "real_scaled",
        "scale": real_budget / virtual_balance,
        "real_budget_usd": real_budget,
        "virtual_balance_usd": virtual_balance,
    }


def portfolio_total(cp: dict) -> float:
    """Simple denominator for weights: cash + direct positions + direct pending orders."""
    cash = float(cp.get("credit") or 0.0)
    pos_amt = sum(amount(p) for p in cp.get("positions", []) or [])
    order_amt = sum(amount(o) for o in cp.get("orders", []) or [])
    order_open_amt = sum(amount(o) for o in cp.get("ordersForOpen", []) or [])
    return cash + pos_amt + order_amt + order_open_amt


def symbol_for(iid: int | None, instruments: dict[int, dict]) -> str:
    if iid is None:
        return "?"
    meta = instruments.get(int(iid), {})
    return meta.get("symbolFull") or meta.get("instrumentDisplayName") or str(iid)


def compact_order(row: dict, instruments: dict[int, dict], total: float, scale: float) -> dict:
    iid = row.get("instrumentID") or row.get("instrumentId") or row.get("InstrumentID")
    amt = amount(row)
    return {
        "order_id": row_get(row, "orderID", "orderId"),
        "symbol": symbol_for(iid, instruments),
        "instrument_id": iid,
        "side": "BUY" if row.get("isBuy", True) else "SELL/SHORT",
        "amount": amt * scale,
        "api_virtual_amount": amt,
        "weight_pct": pct(amt, total),
        "rate": row_get(row, "rate", "triggerRate"),
        "stop_loss": row_get(row, "stopLossRate", "stopLossrate"),
        "take_profit": row_get(row, "takeProfitRate", "takeProfitrate"),
        "leverage": row.get("leverage"),
        "units": row_get(row, "units", "amountInUnits"),
        "opened_at": row.get("openDateTime"),
    }


def compact_position(row: dict, instruments: dict[int, dict], total: float, scale: float) -> dict:
    iid = row.get("instrumentID") or row.get("instrumentId") or row.get("InstrumentID")
    amt = amount(row)
    unrealized = row.get("unrealizedPnL") or {}
    pnl = row_get(row, "pnL", "pnl", "profit")
    if pnl is None:
        pnl = row_get(unrealized, "pnL", "pnl", "profit")
    close_rate = row_get(row, "closeRate", "currentRate")
    if close_rate is None:
        close_rate = row_get(unrealized, "closeRate", "currentRate")
    return {
        "position_id": row_get(row, "positionID", "positionId"),
        "symbol": symbol_for(iid, instruments),
        "instrument_id": iid,
        "side": "BUY" if row.get("isBuy", True) else "SELL/SHORT",
        "amount": amt * scale,
        "api_virtual_amount": amt,
        "weight_pct": pct(amt, total),
        "open_rate": row.get("openRate"),
        "stop_loss": row.get("stopLossRate"),
        "take_profit": row.get("takeProfitRate"),
        "trailing_sl": row.get("isTslEnabled"),
        "leverage": row.get("leverage"),
        "units": row.get("units"),
        "opened_at": row.get("openDateTime"),
        "pnl": (float(pnl) * scale) if pnl is not None else None,
        "api_virtual_pnl": pnl,
        "close_rate": close_rate,
    }


def snapshot(include_pnl: bool = False, pnl_path: str = "/trading/info/real/pnl") -> dict:
    data = api_get(pnl_path if include_pnl else "/trading/info/portfolio")
    cp = data.get("clientPortfolio", {})
    instruments = fetch_instrument_map(collect_ids(cp))
    api_virtual_total = portfolio_total(cp)
    scale_meta = display_scale()
    scale = float(scale_meta["scale"])
    positions = [compact_position(p, instruments, api_virtual_total, scale) for p in cp.get("positions", []) or []]
    orders = [compact_order(o, instruments, api_virtual_total, scale) for o in cp.get("orders", []) or []]
    orders_for_open = [compact_order(o, instruments, api_virtual_total, scale) for o in cp.get("ordersForOpen", []) or []]
    api_virtual_cash = float(cp.get("credit") or 0.0)
    api_virtual_unrealized_pnl = cp.get("unrealizedPnL")
    cash_weight = pct(api_virtual_cash, api_virtual_total)
    invested = api_virtual_total - api_virtual_cash
    unrealized_pnl = (float(api_virtual_unrealized_pnl) * scale) if api_virtual_unrealized_pnl is not None else None
    return {
        "timestamp": now_iso(),
        "display_mode": scale_meta["mode"],
        "display_scale": scale,
        "real_budget_usd": scale_meta["real_budget_usd"],
        "agent_virtual_balance_usd": scale_meta["virtual_balance_usd"],
        "cash_weight_pct": cash_weight,
        "invested_weight_pct": pct(invested, api_virtual_total),
        "cash": api_virtual_cash * scale,
        "invested": invested * scale,
        "portfolio_basis": api_virtual_total * scale,
        "net_value_estimate": ((api_virtual_total + float(api_virtual_unrealized_pnl)) * scale) if api_virtual_unrealized_pnl is not None else None,
        "unrealized_pnl": unrealized_pnl,
        "unrealized_pnl_pct_of_invested": pct(unrealized_pnl or 0.0, invested * scale),
        "unrealized_pnl_pct_of_portfolio_basis": pct(unrealized_pnl or 0.0, api_virtual_total * scale),
        "api_virtual_cash": api_virtual_cash,
        "api_virtual_invested": invested,
        "api_virtual_portfolio_basis": api_virtual_total,
        "api_virtual_net_value_estimate": (api_virtual_total + float(api_virtual_unrealized_pnl)) if api_virtual_unrealized_pnl is not None else None,
        "api_virtual_unrealized_pnl": api_virtual_unrealized_pnl,
        "positions": positions,
        "pending_orders": orders + orders_for_open,
        "counts": {
            "positions": len(positions),
            "pending_orders": len(orders) + len(orders_for_open),
            "mirrors": len(cp.get("mirrors", []) or []),
        },
    }


def print_report(s: dict) -> None:
    print(f"\n{datetime.now(timezone.utc).isoformat()} eToro portfolio")
    if s.get("display_mode") == "real_scaled":
        print(
            f"Display: real scaled dollars "
            f"(scale={float(s.get('display_scale') or 1):.6f}, "
            f"virtual_balance=${float(s.get('agent_virtual_balance_usd') or 0):.2f}, "
            f"real_budget=${float(s.get('real_budget_usd') or 0):.2f})"
        )
    else:
        print("Display: raw eToro API virtual dollars")
    print(f"Net value estimate: ${float(s.get('net_value_estimate') or 0):.2f}")
    print(f"Cash: ${float(s.get('cash') or 0):.2f} ({s['cash_weight_pct']:.2f}%)")
    print(f"Invested: ${float(s.get('invested') or 0):.2f} ({float(s.get('invested_weight_pct') or 0):.2f}%)")
    if s.get("unrealized_pnl") is not None:
        print(
            f"Unrealized P&L: ${float(s['unrealized_pnl']):.2f} "
            f"({float(s.get('unrealized_pnl_pct_of_invested') or 0):+.2f}% of invested, "
            f"{float(s.get('unrealized_pnl_pct_of_portfolio_basis') or 0):+.2f}% of portfolio basis)"
        )

    print("\nOpen positions:")
    if not s["positions"]:
        print("- none")
    for p in s["positions"]:
        pnl = f" P&L=${float(p['pnl']):.2f}" if p.get("pnl") is not None else ""
        print(
            f"- {p['symbol']:<6} {p['side']:<10} weight={p['weight_pct']:.2f}% "
            f"amount=${float(p.get('amount') or 0):.2f} "
            f"open={p.get('open_rate')} SL={p.get('stop_loss')} TP={p.get('take_profit')} "
            f"id={p.get('position_id')}{pnl}"
        )

    print("\nPending orders:")
    if not s["pending_orders"]:
        print("- none")
    for o in s["pending_orders"]:
        print(
            f"- {o['symbol']:<6} {o['side']:<10} weight={o['weight_pct']:.2f}% "
            f"amount=${float(o.get('amount') or 0):.2f} "
            f"rate={o.get('rate')} SL={o.get('stop_loss')} TP={o.get('take_profit')} "
            f"id={o.get('order_id')}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Check real eToro positions and pending orders.")
    parser.add_argument("--watch", type=int, metavar="SECONDS", help="Repeat every N seconds until interrupted")
    parser.add_argument("--json", action="store_true", help="Print JSON instead of a compact report")
    parser.add_argument("--pnl", action="store_true", help="Use the PnL portfolio endpoint")
    parser.add_argument("--demo-pnl", action="store_true", help="Use the demo PnL portfolio endpoint")
    args = parser.parse_args()

    require_user_key()
    pnl_path = "/trading/info/demo/pnl" if args.demo_pnl else "/trading/info/real/pnl"
    while True:
        s = snapshot(include_pnl=args.pnl or args.demo_pnl, pnl_path=pnl_path)
        if args.json:
            print(json.dumps(s, indent=2, sort_keys=True))
        else:
            print_report(s)
        if not args.watch:
            break
        time.sleep(args.watch)


if __name__ == "__main__":
    main()
