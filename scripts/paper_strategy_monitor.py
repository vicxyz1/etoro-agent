#!/usr/bin/env python3
"""Monitor paper/limit-order strategies without placing real eToro orders.

- Reads data/paper_orders.jsonl
- Treats BUY limit orders as filled when current price <= limit_entry_price
- Logs one weekday snapshot per strategy/day to data/paper_strategy_evolution.jsonl
- Never places real orders
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
from io import StringIO

import requests

from etoro_common import DATA_DIR, get_symbol_quote, now_iso, read_jsonl, append_jsonl, rewrite_jsonl, sleep_for_rate_limit

ORDERS_FILE = DATA_DIR / "paper_orders.jsonl"
EVOLUTION_FILE = DATA_DIR / "paper_strategy_evolution.jsonl"


def today_utc() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def is_weekday_utc() -> bool:
    return datetime.now(timezone.utc).weekday() < 5


def pnl_pct(side: str, entry: float, current: float) -> float:
    pct = (current / entry - 1) * 100
    return -pct if side == "SELL" else pct


def get_stooq_quote(symbol: str) -> dict:
    """Fetch a delayed/current quote from Stooq's public CSV endpoint."""
    resp = requests.get(
        "https://stooq.com/q/l/",
        params={"s": f"{symbol.lower()}.us", "f": "sd2t2ohlcv", "h": "", "e": "csv"},
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=30,
    )
    resp.raise_for_status()
    rows = list(csv.DictReader(StringIO(resp.text)))
    if not rows or rows[0].get("Close") in (None, "N/D"):
        raise RuntimeError(f"No Stooq quote found for {symbol}")
    return {
        "symbol": symbol,
        "price": float(rows[0]["Close"]),
        "buy_enabled": None,
        "exchange_open": None,
        "provider": "stooq",
    }


def get_yahoo_quote(symbol: str) -> dict:
    """Fetch a compact current quote from Yahoo Finance's public chart endpoint."""
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
    resp = requests.get(url, params={"range": "1d", "interval": "1m"}, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    resp.raise_for_status()
    result = resp.json().get("chart", {}).get("result", [])
    if not result:
        raise RuntimeError(f"No Yahoo quote found for {symbol}")
    meta = result[0].get("meta", {})
    price = meta.get("regularMarketPrice")
    if price is None:
        closes = result[0].get("indicators", {}).get("quote", [{}])[0].get("close", [])
        price = next((x for x in reversed(closes) if x is not None), None)
    if price is None:
        raise RuntimeError(f"Yahoo quote has no price for {symbol}")
    return {
        "symbol": symbol,
        "price": price,
        "buy_enabled": None,
        "exchange_open": meta.get("marketState") == "REGULAR",
        "provider": "yahoo",
    }


def get_quote(symbol: str, provider: str) -> dict:
    if provider == "stooq":
        return get_stooq_quote(symbol)
    if provider == "yahoo":
        return get_yahoo_quote(symbol)
    q = get_symbol_quote(symbol)
    q["provider"] = "etoro"
    return q


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--strategy-id", default="alpha-30d-2026-05-22")
    parser.add_argument("--provider", choices=["stooq", "yahoo", "etoro"], default="stooq", help="Quote provider to use; stooq/yahoo avoid eToro API/rate limits")
    parser.add_argument("--force", action="store_true", help="Log even on weekends or if today's snapshot already exists")
    args = parser.parse_args()

    if not args.force and not is_weekday_utc():
        print(f"{now_iso()} weekend UTC; skipping")
        return

    orders = [o for o in read_jsonl(ORDERS_FILE) if o.get("strategy_id") == args.strategy_id]
    if not orders:
        raise SystemExit(f"No paper orders found for strategy_id={args.strategy_id}")

    today = today_utc()
    end_dates = [o.get("test_end_date") for o in orders if o.get("test_end_date")]
    if end_dates and today > max(end_dates) and not args.force:
        print(f"{now_iso()} strategy {args.strategy_id} ended on {max(end_dates)}; skipping")
        return

    existing = read_jsonl(EVOLUTION_FILE)
    if not args.force and any(e.get("strategy_id") == args.strategy_id and e.get("date") == today for e in existing):
        print(f"{now_iso()} snapshot already logged for {args.strategy_id} on {today}; use --force to override")
        return

    all_orders = read_jsonl(ORDERS_FILE)
    updated_by_id = {}
    total_active_alloc = 0.0
    total_paper_impact = 0.0
    order_rows = []

    print(f"{now_iso()} monitoring paper strategy {args.strategy_id}")
    for order in orders:
        side = order.get("side", "BUY")
        status = order.get("status", "PENDING")
        limit_entry = float(order["limit_entry_price"])
        fill_event = None
        try:
            q = get_quote(order["symbol"], args.provider)
            current = float(q["price"])
            quote_error = None
        except Exception as exc:
            q = {}
            current = None
            quote_error = str(exc)[:500]

        if current is not None and status == "PENDING":
            should_fill = current <= limit_entry if side == "BUY" else current >= limit_entry
            if should_fill:
                status = "ACTIVE"
                order["status"] = status
                order["filled_at"] = now_iso()
                order["paper_entry_price"] = limit_entry
                fill_event = "PAPER_FILLED"

        entry = float(order.get("paper_entry_price") or limit_entry)
        alloc = float(order.get("allocation_pct") or 0)
        trade_pnl = 0.0
        impact = 0.0
        alert = None

        if current is not None and status == "ACTIVE":
            trade_pnl = pnl_pct(side, entry, current)
            impact = trade_pnl * alloc / 100.0
            total_active_alloc += alloc
            total_paper_impact += impact
            sl = order.get("stop_loss")
            tp = order.get("take_profit")
            if side == "BUY":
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
            "date": today,
            "strategy_id": args.strategy_id,
            "order_id": order["order_id"],
            "symbol": order["symbol"],
            "side": side,
            "status": status,
            "allocation_pct": alloc,
            "limit_entry_price": limit_entry,
            "paper_entry_price": order.get("paper_entry_price"),
            "current_price": current,
            "quote_error": quote_error,
            "pnl_pct": trade_pnl,
            "portfolio_impact_pct": impact,
            "stop_loss": order.get("stop_loss"),
            "take_profit": order.get("take_profit"),
            "alert": alert,
            "event": fill_event,
            "quote_provider": q.get("provider", args.provider),
            "buy_enabled": q.get("buy_enabled"),
            "exchange_open": q.get("exchange_open"),
        }
        order_rows.append(row)
        updated_by_id[order["order_id"]] = order
        if current is None:
            print(f"{order['symbol']:<6} {status:<7} quote_error={quote_error}")
        else:
            print(f"{order['symbol']:<6} {status:<7} current={current:>8.2f} limit={limit_entry:>8.2f} pnl={trade_pnl:+6.2f}% impact={impact:+6.2f}% alert={alert or '-'}")
        sleep_for_rate_limit(3.5)

    summary = {
        "timestamp": now_iso(),
        "date": today,
        "strategy_id": args.strategy_id,
        "row_type": "SUMMARY",
        "active_allocation_pct": total_active_alloc,
        "cash_or_unfilled_pct": 100.0 - total_active_alloc,
        "portfolio_impact_pct": total_paper_impact,
        "order_count": len(orders),
    }

    for row in order_rows:
        append_jsonl(EVOLUTION_FILE, row)
    append_jsonl(EVOLUTION_FILE, summary)

    if updated_by_id:
        rewritten = [updated_by_id.get(o.get("order_id"), o) for o in all_orders]
        rewrite_jsonl(ORDERS_FILE, rewritten)

    print(f"Total active allocation: {total_active_alloc:.1f}%")
    print(f"Paper strategy impact: {total_paper_impact:+.2f}%")
    print(f"Logged to {EVOLUTION_FILE}")


if __name__ == "__main__":
    main()
