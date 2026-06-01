#!/usr/bin/env python3
"""Place eToro v2 open orders with optional TP, SL, and trailing SL.

Defaults to the demo endpoint. Use --real --yes-real only after explicit approval.

Examples:
  scripts/place_order.py --demo --symbol BTC --amount 50 --stop-loss-rate 100000 --take-profit-rate 130000 --stop-loss-type trailing
  scripts/place_order.py --demo --symbol AAPL --amount 100 --stop-loss-rate 180 --take-profit-rate 230 --stop-loss-type fixed
  scripts/place_order.py --demo --symbol BTC --amount 50 --dry-run
"""
from __future__ import annotations

import argparse
import json
import os
import uuid

from etoro_common import DATA_DIR, TRADES_FILE, V2_BASE_URL, api_post, append_jsonl, get_symbol_quote, now_iso


def build_order(args: argparse.Namespace, instrument_id: int) -> dict:
    payload = {
        "action": "open",
        "transaction": args.transaction,
        "instrumentId": instrument_id,
        "orderType": args.order_type,
        "leverage": args.leverage,
        "orderCurrency": args.order_currency,
    }

    size_fields = [("amount", args.amount), ("units", args.units), ("contracts", args.contracts)]
    provided = [(k, v) for k, v in size_fields if v is not None]
    if len(provided) != 1:
        raise SystemExit("Provide exactly one of --amount, --units, or --contracts")
    payload[provided[0][0]] = provided[0][1]

    if args.order_type == "mit":
        if args.trigger_rate is None:
            raise SystemExit("--trigger-rate is required for --order-type mit")
        payload["triggerRate"] = args.trigger_rate
    elif args.trigger_rate is not None:
        raise SystemExit("--trigger-rate can only be used with --order-type mit")

    if args.stop_loss_rate is not None:
        payload["stopLossRate"] = args.stop_loss_rate
        payload["stopLossType"] = args.stop_loss_type
    elif args.stop_loss_type != "fixed":
        raise SystemExit("--stop-loss-type requires --stop-loss-rate")

    if args.take_profit_rate is not None:
        payload["takeProfitRate"] = args.take_profit_rate

    if args.additional_margin is not None:
        payload["additionalMargin"] = args.additional_margin

    return payload


def response_id(result: dict, *names: str) -> str | None:
    """Best-effort extraction of an order/position ID from varying API response shapes."""
    candidates = [result]
    for key in ("order", "orders", "position", "positions", "data", "result"):
        value = result.get(key) if isinstance(result, dict) else None
        if isinstance(value, dict):
            candidates.append(value)
        elif isinstance(value, list):
            candidates.extend(x for x in value if isinstance(x, dict))
    for obj in candidates:
        for name in names:
            if obj.get(name) is not None:
                return str(obj[name])
    return None


def log_submitted_order(args: argparse.Namespace, instrument_id: int, quote: dict, result: dict) -> None:
    """Persist successful orders locally: real orders to trades.jsonl, demo orders to paper_orders.jsonl."""
    submitted_at = now_iso()
    side = "BUY" if args.transaction == "buy" else "SELL"
    order_id = response_id(result, "orderID", "orderId", "order_id", "id") or str(uuid.uuid4())
    position_id = response_id(result, "positionID", "positionId", "position_id")
    size = next(({"type": k, "value": v} for k, v in (("amount", args.amount), ("units", args.units), ("contracts", args.contracts)) if v is not None), None)
    estimated_entry = args.trigger_rate if args.order_type == "mit" else quote.get("price")

    if args.real:
        append_jsonl(TRADES_FILE, {
            "trade_id": str(uuid.uuid4()),
            "status": "PENDING" if args.order_type == "mit" else "OPEN",
            "opened_at": submitted_at,
            "submitted_at": submitted_at,
            "environment": "real",
            "source": "place_order.py",
            "symbol": args.symbol.upper(),
            "side": side,
            "allocation_pct": None,
            "entry_price": estimated_entry,
            "stop_loss": args.stop_loss_rate,
            "take_profit": args.take_profit_rate,
            "instrument_id": instrument_id,
            "position_id": position_id,
            "order_id": order_id,
            "order_type": args.order_type,
            "transaction": args.transaction,
            "size": size,
            "api_response": result,
        })
        print(f"Saved real order to {TRADES_FILE}")
        return

    paper_file = DATA_DIR / "paper_orders.jsonl"
    append_jsonl(paper_file, {
        "order_id": order_id,
        "status": "PENDING" if args.order_type == "mit" else "FILLED",
        "created_at": submitted_at,
        "filled_at": submitted_at if args.order_type == "mkt" else None,
        "environment": "demo",
        "source": "place_order.py",
        "strategy_id": args.strategy_id,
        "symbol": args.symbol.upper(),
        "side": side,
        "allocation_pct": None,
        "instrument_id": instrument_id,
        "limit_entry_price": args.trigger_rate if args.order_type == "mit" else estimated_entry,
        "paper_entry_price": estimated_entry if args.order_type == "mkt" else None,
        "stop_loss": args.stop_loss_rate,
        "take_profit": args.take_profit_rate,
        "order_type": args.order_type,
        "transaction": args.transaction,
        "size": size,
        "api_response": result,
    })
    print(f"Saved demo order to {paper_file}")


def main() -> None:
    p = argparse.ArgumentParser(description="Place an eToro v2 open order; demo by default.")
    env = p.add_mutually_exclusive_group()
    env.add_argument("--demo", action="store_true", default=True, help="Use demo endpoint (default)")
    env.add_argument("--real", action="store_true", help="Use real endpoint; requires --yes-real")
    p.add_argument("--yes-real", action="store_true", help="Required safety confirmation for --real")
    p.add_argument("--dry-run", action="store_true", help="Print payload without submitting")

    p.add_argument("--symbol", required=True, help="Ticker/internalSymbolFull used to resolve instrumentId, e.g. BTC or AAPL")
    p.add_argument("--transaction", choices=["buy", "sellShort"], default="buy")
    p.add_argument("--order-type", choices=["mkt", "mit"], default="mkt")
    p.add_argument("--trigger-rate", type=float, help="Required for MIT orders")
    p.add_argument("--leverage", type=int, default=1)
    p.add_argument("--order-currency", default="usd")

    size = p.add_mutually_exclusive_group(required=True)
    size.add_argument("--amount", type=float, help="Cash amount in order currency")
    size.add_argument("--units", type=float, help="Number of units")
    size.add_argument("--contracts", type=float, help="Number of contracts")

    p.add_argument("--stop-loss-rate", type=float, help="SL price/rate level")
    p.add_argument("--take-profit-rate", type=float, help="TP price/rate level")
    p.add_argument("--stop-loss-type", choices=["fixed", "trailing"], default="fixed")
    p.add_argument("--additional-margin", type=float)
    p.add_argument("--strategy-id", default="manual-demo-orders", help="Strategy ID used when saving demo orders to data/paper_orders.jsonl")
    p.add_argument("--no-log", action="store_true", help="Do not append successful submitted order to local JSONL files")
    args = p.parse_args()

    if args.real and not args.yes_real:
        raise SystemExit("Refusing real order without --yes-real")

    quote = get_symbol_quote(args.symbol)
    instrument_id = quote.get("instrument_id")
    if instrument_id is None:
        raise SystemExit(f"Could not resolve instrument ID for {args.symbol}")

    payload = build_order(args, int(instrument_id))
    endpoint = "/trading/execution/orders" if args.real else "/trading/execution/demo/orders"

    print("Endpoint:", f"{V2_BASE_URL}{endpoint}")
    print("Payload:")
    print(json.dumps(payload, indent=2, sort_keys=True))

    if args.dry_run:
        print("Dry run only; no order submitted.")
        return

    user_key = None if args.real else os.environ.get("ETORO_DEMO_KEY")
    try:
        result = api_post(endpoint, payload, base_url=V2_BASE_URL, user_key=user_key)
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from exc
    print("Response:")
    print(json.dumps(result, indent=2, sort_keys=True))

    if not args.no_log:
        log_submitted_order(args, int(instrument_id), quote, result)


if __name__ == "__main__":
    main()
