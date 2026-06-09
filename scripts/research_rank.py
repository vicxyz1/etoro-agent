#!/usr/bin/env python3
"""Rank research candidates with repeatable technical/risk scoring.

This is a research-only script. It does not place orders. It combines:
- eToro symbol/tradability metadata
- Yahoo daily history for trend, momentum, volatility, and drawdown
- strategy constraints from config/strategy.json

Output is intended to feed a human/agent decision log, then
scripts/build_execution_plan.py can validate proposed target weights.
"""
from __future__ import annotations

import argparse
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean, pstdev
from typing import Any

import requests

from agent_state import DEFAULT_STRATEGY_FILE, load_strategy, theme_for
from etoro_common import DATA_DIR, ROOT, append_jsonl, get_symbol_quote, now_iso, sleep_for_rate_limit

DEFAULT_WATCHLIST_FILE = ROOT / "config" / "watchlist.json"
RANKINGS_FILE = DATA_DIR / "research_rankings.jsonl"

YAHOO_SYMBOL_MAP = {
    "BTC": "BTC-USD",
    "ETH": "ETH-USD",
}


def pct(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def load_watchlist(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def yahoo_symbol(symbol: str) -> str:
    return YAHOO_SYMBOL_MAP.get(symbol.upper(), symbol.upper())


def fetch_yahoo_daily(symbol: str, *, range_: str = "6mo") -> list[dict]:
    """Return daily Yahoo bars. Empty list means unavailable, not fatal."""
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{yahoo_symbol(symbol)}"
    resp = requests.get(
        url,
        params={"range": range_, "interval": "1d"},
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=30,
    )
    if resp.status_code >= 400:
        return []
    result = resp.json().get("chart", {}).get("result", [])
    if not result:
        return []
    r = result[0]
    timestamps = r.get("timestamp", []) or []
    quote = (r.get("indicators", {}).get("quote", []) or [{}])[0]
    closes = quote.get("close", []) or []
    highs = quote.get("high", []) or []
    lows = quote.get("low", []) or []
    volumes = quote.get("volume", []) or []
    bars = []
    for i, ts in enumerate(timestamps):
        close = closes[i] if i < len(closes) else None
        if close is None:
            continue
        bars.append(
            {
                "date": datetime.fromtimestamp(ts, tz=timezone.utc).date().isoformat(),
                "close": float(close),
                "high": float(highs[i]) if i < len(highs) and highs[i] is not None else None,
                "low": float(lows[i]) if i < len(lows) and lows[i] is not None else None,
                "volume": float(volumes[i]) if i < len(volumes) and volumes[i] is not None else None,
            }
        )
    return bars


def simple_return(closes: list[float], periods: int) -> float | None:
    if len(closes) <= periods or closes[-periods - 1] == 0:
        return None
    return (closes[-1] / closes[-periods - 1] - 1.0) * 100.0


def sma(values: list[float], periods: int) -> float | None:
    if len(values) < periods:
        return None
    return mean(values[-periods:])


def max_drawdown_from_high(closes: list[float], lookback: int = 63) -> float | None:
    if not closes:
        return None
    window = closes[-lookback:]
    high = max(window)
    if high <= 0:
        return None
    return (window[-1] / high - 1.0) * 100.0


def annualized_volatility(closes: list[float], lookback: int = 63) -> float | None:
    if len(closes) < 3:
        return None
    window = closes[-lookback:]
    returns = []
    for prev, cur in zip(window, window[1:]):
        if prev > 0:
            returns.append(math.log(cur / prev))
    if len(returns) < 2:
        return None
    return pstdev(returns) * math.sqrt(252) * 100.0


def score_candidate(symbol: str, strategy: dict) -> dict:
    symbol = symbol.upper().strip()
    reasons: list[str] = []
    warnings: list[str] = []

    try:
        quote = get_symbol_quote(symbol)
    except Exception as exc:
        quote = {"symbol": symbol, "quote_error": str(exc)[:300]}
        warnings.append(f"eToro quote unavailable: {str(exc)[:120]}")

    bars = fetch_yahoo_daily(symbol)
    closes = [b["close"] for b in bars]
    current = pct(quote.get("price")) or (closes[-1] if closes else None)

    ret_5d = simple_return(closes, 5)
    ret_21d = simple_return(closes, 21)
    ret_63d = simple_return(closes, 63)
    sma20 = sma(closes, 20)
    sma50 = sma(closes, 50)
    dd = max_drawdown_from_high(closes, 63)
    vol = annualized_volatility(closes, 63)

    score = 0.0

    # Momentum: reward positive but not absurdly extended moves.
    if ret_21d is not None:
        score += clamp((ret_21d + 5.0) / 25.0 * 25.0, 0, 25)
        reasons.append(f"1m momentum {ret_21d:+.1f}%")
    else:
        warnings.append("missing 1m momentum")

    if ret_63d is not None:
        score += clamp((ret_63d + 10.0) / 45.0 * 20.0, 0, 20)
        reasons.append(f"3m momentum {ret_63d:+.1f}%")
    else:
        warnings.append("missing 3m momentum")

    if ret_5d is not None:
        # Small positive near-term strength is good; huge 5d spikes are penalized as chase risk.
        if ret_5d > 18:
            score += 2
            warnings.append(f"near-term extension risk: 5d {ret_5d:+.1f}%")
        else:
            score += clamp((ret_5d + 4.0) / 16.0 * 10.0, 0, 10)
        reasons.append(f"5d {ret_5d:+.1f}%")

    # Trend quality.
    if current is not None and sma20:
        if current > sma20:
            score += 10
            reasons.append("above 20d average")
        else:
            warnings.append("below 20d average")
    if current is not None and sma50:
        if current > sma50:
            score += 10
            reasons.append("above 50d average")
        else:
            warnings.append("below 50d average")
    if sma20 and sma50:
        if sma20 > sma50:
            score += 8
            reasons.append("20d trend above 50d")
        else:
            warnings.append("20d trend below 50d")

    # Risk penalties / quality points.
    if vol is not None:
        vol_points = clamp((90.0 - vol) / 70.0 * 10.0, 0, 10)
        score += vol_points
        if vol > 80:
            warnings.append(f"high volatility {vol:.1f}% annualized")
        reasons.append(f"volatility {vol:.1f}%")
    else:
        warnings.append("missing volatility")

    if dd is not None:
        dd_points = clamp((dd + 35.0) / 35.0 * 7.0, 0, 7)
        score += dd_points
        if dd < -20:
            warnings.append(f"deep drawdown {dd:.1f}% from 3m high")
        reasons.append(f"drawdown {dd:.1f}%")

    # eToro tradability / strategy constraints.
    if quote.get("buy_enabled") is True and quote.get("tradable") is not False:
        score += 10
        reasons.append("eToro buy enabled")
    elif "quote_error" not in quote:
        warnings.append("not currently buy-enabled/tradable on eToro")

    blocked = {str(s).upper() for s in strategy.get("blocked_symbols", [])}
    if symbol in blocked:
        score = min(score, 20)
        warnings.append("blocked by strategy")

    return {
        "symbol": symbol,
        "score": round(clamp(score), 2),
        "theme": theme_for(symbol, strategy),
        "price": current,
        "instrument_id": quote.get("instrument_id"),
        "name": quote.get("name"),
        "asset_class": quote.get("asset_class"),
        "exchange_open": quote.get("exchange_open"),
        "buy_enabled": quote.get("buy_enabled"),
        "tradable": quote.get("tradable"),
        "metrics": {
            "return_5d_pct": ret_5d,
            "return_21d_pct": ret_21d,
            "return_63d_pct": ret_63d,
            "sma20": sma20,
            "sma50": sma50,
            "drawdown_63d_pct": dd,
            "annualized_volatility_63d_pct": vol,
            "history_bars": len(bars),
        },
        "reasons": reasons[:8],
        "warnings": warnings[:8],
    }


def classify(score: float) -> str:
    if score >= 75:
        return "STRONG_CANDIDATE"
    if score >= 60:
        return "WATCHLIST_POSITIVE"
    if score >= 45:
        return "NEUTRAL"
    return "AVOID_FOR_NOW"


def build_research(symbols: list[str], strategy_path: Path) -> dict:
    strategy = load_strategy(strategy_path)
    rows = []
    seen = set()
    for symbol in symbols:
        sym = symbol.upper().strip()
        if not sym or sym in seen:
            continue
        seen.add(sym)
        row = score_candidate(sym, strategy)
        row["rating"] = classify(float(row["score"]))
        rows.append(row)
        sleep_for_rate_limit(0.5)
    rows.sort(key=lambda r: r["score"], reverse=True)
    return {
        "timestamp": now_iso(),
        "mode": "research_only",
        "strategy_file": str(strategy_path),
        "symbols": [r["symbol"] for r in rows],
        "rankings": rows,
        "note": "Research ranking only. Validate target weights with build_execution_plan.py before any execution.",
    }


def print_text(report: dict, limit: int) -> None:
    print(f"Research ranking @ {report['timestamp']}")
    print("No orders placed.\n")
    print(f"{'Rank':>4} {'Symbol':<8} {'Score':>7} {'Rating':<20} {'Theme':<22} Notes")
    for i, r in enumerate(report["rankings"][:limit], start=1):
        notes = "; ".join(r.get("reasons", [])[:3])
        warn = "; ".join(r.get("warnings", [])[:2])
        if warn:
            notes = f"{notes} | warnings: {warn}" if notes else f"warnings: {warn}"
        print(f"{i:>4} {r['symbol']:<8} {r['score']:>7.2f} {r['rating']:<20} {r['theme']:<22} {notes}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Rank research candidates; does not execute trades.")
    parser.add_argument("symbols", nargs="*", help="Symbols to rank")
    parser.add_argument("--csv", help="Comma-separated symbols")
    parser.add_argument("--watchlist", type=Path, default=DEFAULT_WATCHLIST_FILE)
    parser.add_argument("--strategy", type=Path, default=DEFAULT_STRATEGY_FILE)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--save", action="store_true", help=f"Append full report to {RANKINGS_FILE}")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    symbols = [s.upper() for s in args.symbols]
    if args.csv:
        symbols.extend(s.strip().upper() for s in args.csv.split(",") if s.strip())
    if not symbols:
        watchlist = load_watchlist(args.watchlist)
        symbols = [str(s).upper() for s in watchlist.get("default_symbols", [])]
    if not symbols:
        raise SystemExit("Provide symbols, --csv, or config/watchlist.json default_symbols")

    report = build_research(symbols, args.strategy)
    if args.save:
        append_jsonl(RANKINGS_FILE, report)
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print_text(report, args.limit)
        if args.save:
            print(f"\nSaved to {RANKINGS_FILE}")


if __name__ == "__main__":
    main()
