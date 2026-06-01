---
name: etoro-live-prices
description: Check eToro live bid/ask rates for symbols, instrument IDs, or saved paper strategies, and save periodic snapshots for monitoring. Use when the user asks for live eToro prices, bid/ask, spreads, or periodic price checks.
---

# eToro Live Prices Skill

## Purpose

Use this skill to retrieve eToro live market rates from:

`GET /api/v1/market-data/instruments/rates`

The endpoint returns bid, ask, spread inputs, last execution, conversion rates, and the rate timestamp.

## Local script

Preferred local command:

```bash
scripts/check_live_rates.py SMH AMD APLD RKLB IONQ
```

For a saved paper strategy:

```bash
scripts/check_live_rates.py --strategy-id alpha-30d-2026-05-22
```

Dry/no-save check:

```bash
scripts/check_live_rates.py --strategy-id alpha-30d-2026-05-22 --no-save
```

JSON output:

```bash
scripts/check_live_rates.py --strategy-id alpha-30d-2026-05-22 --json
```

Snapshots are appended to:

`data/live_rates.jsonl`

## Important endpoint gotcha

Build the `instrumentIds` query with raw comma separators:

```text
/api/v1/market-data/instruments/rates?instrumentIds=6357,1832,9453
```

Do **not** pass the comma-separated list through normal `requests` params encoding if it converts `,` into `%2C`; this has returned HTTP 500 from the eToro API in this project.

## Authentication

Headers required:

- `x-request-id`: UUID
- `x-api-key`: project default API key from `scripts/etoro_common.py`
- `x-user-key`: `ETORO_USER_KEY` from `.env`

Never print or expose `.env` or user key values.

## Resolving symbols

For unknown symbols, dynamically resolve instrument IDs first via:

```text
GET /api/v1/market-data/search?internalSymbolFull=<SYMBOL>
```

Then call the rates endpoint with the resolved IDs. Never hardcode new instrument IDs unless they are already saved in local strategy/order data.

## Periodic monitoring

For periodic paper-strategy monitoring, use:

```bash
scripts/paper_strategy_monitor.py --provider stooq
```

For periodic eToro bid/ask snapshots only, use:

```bash
scripts/check_live_rates.py --strategy-id alpha-30d-2026-05-22
```

A suitable weekday after-close cron example:

```cron
20 22 * * 1-5 cd /home/vic/etoro-agent && /usr/bin/python3 scripts/check_live_rates.py --strategy-id alpha-30d-2026-05-22 >> logs/live_rates.log 2>&1
```

Ask for explicit confirmation before installing or changing cron jobs.

## User-facing behavior

When reporting results, show:

- Ticker
- Bid
- Ask
- Spread
- Spread %
- eToro rate timestamp

Mention stale timestamps if some instruments have older rate dates than others.
