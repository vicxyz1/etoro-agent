#!/usr/bin/env python3
"""Print a compact report of open/closed logged trades and latest monitored PnL."""
from __future__ import annotations

from collections import defaultdict
from etoro_common import DATA_DIR, read_jsonl


def main() -> None:
    trades = read_jsonl(DATA_DIR / "trades.jsonl")
    evolution = read_jsonl(DATA_DIR / "trade_evolution.jsonl")
    latest = {}
    for e in evolution:
        latest[e["trade_id"]] = e

    if not trades:
        print("No trades logged yet.")
        return

    print("Open trades:")
    total_alloc = 0.0
    total_impact = 0.0
    for t in trades:
        if t.get("status") != "OPEN":
            continue
        e = latest.get(t["trade_id"], {})
        alloc = float(t.get("allocation_pct") or 0)
        total_alloc += alloc
        impact = float(e.get("portfolio_impact_pct") or 0)
        total_impact += impact
        print(
            f"- {t['symbol']:<6} alloc={alloc:>5.1f}% entry={float(t['entry_price']):>8.2f} "
            f"current={float(e.get('current_price') or 0):>8.2f} pnl={float(e.get('pnl_pct') or 0):>+7.2f}% "
            f"impact={impact:>+6.2f}% alert={e.get('alert') or '-'} id={t['trade_id'][:8]}"
        )
    print(f"Total open allocation: {total_alloc:.1f}%")
    print(f"Current portfolio impact from open trades: {total_impact:+.2f}%")

    closed = [t for t in trades if t.get("status") == "CLOSED"]
    if closed:
        print("\nClosed trades:")
        for t in closed:
            print(f"- {t['symbol']:<6} realized={float(t.get('realized_pnl_pct') or 0):+.2f}% id={t['trade_id'][:8]}")


if __name__ == "__main__":
    main()
