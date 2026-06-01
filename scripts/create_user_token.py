#!/usr/bin/env python3
"""Create an eToro agent-portfolio user token.

Requires ETORO_USER_KEY to be the owning/main account key that can manage the
agent-portfolio, not an agent-portfolio token.

Demo trading scope is 203 (etoro-public:demo:write).
Real trading scope is 202; avoid unless explicitly needed.

Examples:
  scripts/create_user_token.py --agent-portfolio-id UUID --name demo-trading-key --demo-write --output /tmp/etoro-demo-token.json
  scripts/create_user_token.py --agent-portfolio-id UUID --name demo-read-key --scopes 201 --print-token
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from etoro_common import api_post

SCOPE_IDS = {
    "real-read": 200,
    "demo-read": 201,
    "real-write": 202,
    "demo-write": 203,
}


def parse_scopes(args: argparse.Namespace) -> list[int]:
    scopes: list[int] = []
    if args.demo_write:
        scopes.append(SCOPE_IDS["demo-write"])
    if args.demo_read:
        scopes.append(SCOPE_IDS["demo-read"])
    if args.scopes:
        scopes.extend(int(x.strip()) for x in args.scopes.split(",") if x.strip())
    if not scopes:
        scopes.append(SCOPE_IDS["demo-write"])
    # Preserve order, remove duplicates.
    return list(dict.fromkeys(scopes))


def main() -> None:
    p = argparse.ArgumentParser(description="Create an agent-portfolio user token; demo-write by default.")
    p.add_argument("--agent-portfolio-id", required=True, help="Agent portfolio UUID")
    p.add_argument("--name", required=True, help="Human-readable token name")
    p.add_argument("--demo-write", action="store_true", help="Grant demo:write scope 203 (default if no scopes provided)")
    p.add_argument("--demo-read", action="store_true", help="Grant demo:read scope 201")
    p.add_argument("--scopes", help="Comma-separated numeric scope IDs, e.g. 203 or 201,203")
    p.add_argument("--ip", action="append", dest="ips", help="Optional IPv4 whitelist entry; repeatable")
    p.add_argument("--expires-at", help="Optional UTC expiration, e.g. 2026-12-31T23:59:59Z")
    p.add_argument("--output", help="Write full token response to this file with mode 0600")
    p.add_argument("--print-token", action="store_true", help="Print token secret to stdout (unsafe in shared logs)")
    args = p.parse_args()

    payload: dict = {
        "userTokenName": args.name,
        "scopeIds": parse_scopes(args),
    }
    if args.ips:
        payload["ipsWhitelist"] = args.ips
    if args.expires_at:
        payload["expiresAt"] = args.expires_at

    result = api_post(f"/agent-portfolios/{args.agent_portfolio_id}/user-tokens", payload)

    safe = {k: v for k, v in result.items() if k != "userToken"}
    if "userToken" in result:
        safe["userToken"] = "<hidden; use --output or --print-token>"

    if args.output:
        path = Path(args.output).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.chmod(path, 0o600)
        safe["savedTo"] = str(path)

    if args.print_token:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print(json.dumps(safe, indent=2, sort_keys=True))
        if "userToken" in result and not args.output:
            print("WARNING: token secret was created but not displayed. Re-run with --output to save it or --print-token to display it.")


if __name__ == "__main__":
    main()
