#!/usr/bin/env python3
"""Send Telegram reminders when selected instruments have fresh open-market rates.

This is read-only: it checks eToro quotes/rates and sends Telegram messages.
It treats the market as actually open only when eToro reports exchange_open and
rate timestamps are fresh, avoiding false positives from stale holiday quotes.
"""
from __future__ import annotations

import argparse
import time
from datetime import datetime, timezone

from check_live_rates import fetch_live_rates, resolve_symbols
from etoro_common import get_symbol_quote, now_iso, send_telegram_message


def parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def fmt_price(value: object) -> str:
    if value is None:
        return "-"
    try:
        return f"{float(value):.2f}"
    except (TypeError, ValueError):
        return str(value)


def snapshot(symbols: list[str]) -> tuple[list[dict], bool]:
    symbol_ids = resolve_symbols(symbols)
    rates_by_id = {int(r["instrumentID"]): r for r in fetch_live_rates([iid for _, iid in symbol_ids]).get("rates", [])}
    rows = []
    now = datetime.now(timezone.utc)
    all_fresh_open = True
    for symbol, iid in symbol_ids:
        quote = get_symbol_quote(symbol)
        rate = rates_by_id.get(int(iid), {})
        bid = rate.get("bid")
        ask = rate.get("ask")
        mid = (float(bid) + float(ask)) / 2 if bid is not None and ask is not None else None
        spread = (float(ask) - float(bid)) if bid is not None and ask is not None else None
        rate_dt = parse_dt(rate.get("date"))
        age_min = ((now - rate_dt).total_seconds() / 60.0) if rate_dt else None
        fresh = age_min is not None and age_min <= 15
        open_ok = bool(quote.get("exchange_open") and quote.get("tradable") and quote.get("buy_enabled") and fresh)
        all_fresh_open = all_fresh_open and open_ok
        rows.append({
            "symbol": symbol,
            "exchange_open": quote.get("exchange_open"),
            "tradable": quote.get("tradable"),
            "buy_enabled": quote.get("buy_enabled"),
            "bid": bid,
            "ask": ask,
            "mid": mid,
            "spread": spread,
            "spread_pct": (spread / mid * 100) if spread is not None and mid else None,
            "last_execution": rate.get("lastExecution"),
            "rate_date": rate.get("date"),
            "rate_age_min": age_min,
        })
    return rows, all_fresh_open


def format_message(title: str, rows: list[dict]) -> str:
    lines = [title, f"Checked: {now_iso()}"]
    for r in rows:
        age = "-" if r.get("rate_age_min") is None else f"{float(r['rate_age_min']):.1f}m"
        spread = fmt_price(r.get("spread"))
        if r.get("spread_pct") is not None:
            spread += f" ({float(r['spread_pct']):.3f}%)"
        lines.append(
            f"- {r['symbol']}: bid={fmt_price(r.get('bid'))} ask={fmt_price(r.get('ask'))} "
            f"last={fmt_price(r.get('last_execution'))} spread={spread} "
            f"rate_age={age} open={r.get('exchange_open')} tradable={r.get('tradable')}"
        )
    return "\n".join(lines)[:3900]


def send_or_print(message: str, dry_run: bool) -> None:
    print(message, flush=True)
    if not dry_run:
        send_telegram_message(message)


def main() -> None:
    p = argparse.ArgumentParser(description="Telegram reminder at real market open and again after a delay; read-only.")
    p.add_argument("symbols", nargs="+", help="Symbols to monitor")
    p.add_argument("--poll-seconds", type=int, default=300)
    p.add_argument("--after-minutes", type=int, default=30)
    p.add_argument("--max-hours", type=float, default=120, help="Stop if no fresh open rates after this many hours")
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()

    deadline = time.time() + args.max_hours * 3600
    send_or_print(f"⏳ Market-open reminder armed for {', '.join(s.upper() for s in args.symbols)}. Waiting for fresh eToro rates, not stale holiday quotes.", args.dry_run)
    while time.time() < deadline:
        rows, is_open = snapshot([s.upper() for s in args.symbols])
        if is_open:
            send_or_print(format_message("🟢 Market appears open — fresh eToro rates", rows), args.dry_run)
            time.sleep(args.after_minutes * 60)
            rows2, _ = snapshot([s.upper() for s in args.symbols])
            send_or_print(format_message(f"⏱️ {args.after_minutes}-minute follow-up price check", rows2), args.dry_run)
            return
        print(f"{now_iso()} not fresh/open yet; polling again in {args.poll_seconds}s", flush=True)
        time.sleep(args.poll_seconds)
    rows, _ = snapshot([s.upper() for s in args.symbols])
    send_or_print(format_message("⚠️ Market-open reminder timed out before fresh rates", rows), args.dry_run)


if __name__ == "__main__":
    main()
