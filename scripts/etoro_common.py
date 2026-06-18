#!/usr/bin/env python3
"""Shared helpers for eToro API scripts.

Secrets are loaded from the project .env file; do not hardcode user tokens here.
"""
from __future__ import annotations

import json
import os
import time
import uuid
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / ".env"


def load_dotenv(path: Path = ENV_FILE) -> None:
    """Load simple KEY=VALUE entries from .env without requiring python-dotenv."""
    if not path.exists():
        return
    with path.open("r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()
            if not key:
                continue
            if (value.startswith("'") and value.endswith("'")) or (value.startswith('"') and value.endswith('"')):
                value = value[1:-1]
            os.environ.setdefault(key, value)


load_dotenv()

API_HOST = os.environ.get("ETORO_API_HOST", "https://public-api.etoro.com")
BASE_URL = os.environ.get("ETORO_BASE_URL", API_HOST + "/api/v1")
V2_BASE_URL = os.environ.get("ETORO_V2_BASE_URL", API_HOST + "/api/v2")
DEFAULT_API_KEY = "sdgdskldFPLGfjHn1421dgnlxdGTbngdflg6290bRjslfihsjhSDsdgGHH25hjf"
API_KEY = os.environ.get("ETORO_API_KEY", DEFAULT_API_KEY)
USER_KEY = os.environ.get("ETORO_USER_KEY", "")
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")
ETORO_AGENT_REAL_BUDGET_USD = os.environ.get("ETORO_AGENT_REAL_BUDGET_USD", "")
ETORO_AGENT_VIRTUAL_BALANCE_USD = os.environ.get("ETORO_AGENT_VIRTUAL_BALANCE_USD", "10000")
DATA_DIR = ROOT / "data"
LOG_DIR = ROOT / "logs"
TRADES_FILE = DATA_DIR / "trades.jsonl"
SNAPSHOTS_FILE = DATA_DIR / "price_snapshots.jsonl"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def require_user_key(user_key: str | None = None) -> str:
    key = user_key if user_key is not None else USER_KEY
    if not key:
        raise SystemExit("Missing ETORO_USER_KEY in .env")
    return key


def require_telegram_config() -> tuple[str, str]:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        raise SystemExit("Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID in .env")
    return TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID


def send_telegram_message(text: str, *, disable_web_page_preview: bool = True, reply_markup: dict | None = None, parse_mode: str | None = None) -> dict:
    """Send a Telegram bot message using TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID from .env."""
    token, chat_id = require_telegram_config()
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": disable_web_page_preview,
    }
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup
    if parse_mode is not None:
        payload["parse_mode"] = parse_mode
    resp = requests.post(url, json=payload, timeout=30)
    if resp.status_code >= 400:
        raise RuntimeError(f"Telegram sendMessage failed: HTTP {resp.status_code}: {resp.text[:500]}")
    return resp.json() if resp.text else {}


def api_headers(require_auth: bool = True, content_type: bool = False, user_key: str | None = None) -> dict:
    headers = {
        "Accept": "application/json",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125 Safari/537.36",
        "x-request-id": str(uuid.uuid4()),
        "x-api-key": API_KEY,
    }
    if content_type:
        headers["Content-Type"] = "application/json"
    if require_auth:
        headers["x-user-key"] = require_user_key(user_key)
    return headers


def api_get(path: str, params: dict | None = None, require_auth: bool = True, base_url: str = BASE_URL, user_key: str | None = None) -> dict:
    url = base_url + path
    resp = requests.get(url, params=params or {}, headers=api_headers(require_auth=require_auth, user_key=user_key), timeout=30)
    if resp.status_code >= 400:
        raise RuntimeError(f"GET {resp.url} failed: HTTP {resp.status_code}: {resp.text[:1000]}")
    return resp.json() if resp.text else {}


def api_post(path: str, payload: dict, require_auth: bool = True, base_url: str = BASE_URL, user_key: str | None = None) -> dict:
    url = base_url + path
    resp = requests.post(url, json=payload, headers=api_headers(require_auth=require_auth, content_type=True, user_key=user_key), timeout=30)
    if resp.status_code >= 400:
        raise RuntimeError(f"POST {resp.url} failed: HTTP {resp.status_code}: {resp.text[:1000]}")
    return resp.json() if resp.text else {}


def get_symbol_quote(symbol: str) -> dict:
    """Return the exact eToro search item for internalSymbolFull=symbol."""
    symbol = symbol.upper().strip()
    data = api_get("/market-data/search", {"internalSymbolFull": symbol})
    items = data.get("items", [])
    exact = next((x for x in items if x.get("internalSymbolFull") == symbol), None)
    if not exact:
        raise RuntimeError(f"Symbol not found on eToro: {symbol}")
    return {
        "timestamp": now_iso(),
        "symbol": symbol,
        "name": exact.get("internalInstrumentDisplayName"),
        "instrument_id": exact.get("internalInstrumentId") or exact.get("instrumentId"),
        "price": exact.get("currentRate"),
        "closing_price": exact.get("internalClosingPrice"),
        "daily_change_pct": exact.get("dailyPriceChange"),
        "weekly_change_pct": exact.get("weeklyPriceChange"),
        "monthly_change_pct": exact.get("monthlyPriceChange"),
        "tradable": exact.get("isCurrentlyTradable"),
        "buy_enabled": exact.get("isBuyEnabled"),
        "exchange_open": exact.get("isExchangeOpen"),
        "exchange": exact.get("internalExchangeName"),
        "asset_class": exact.get("internalAssetClassName"),
        "industry": exact.get("internalStockIndustryName"),
    }


def append_jsonl(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(obj, sort_keys=True) + "\n")


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def rewrite_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    tmp.replace(path)


def sleep_for_rate_limit(seconds: float = 0.2) -> None:
    time.sleep(seconds)
