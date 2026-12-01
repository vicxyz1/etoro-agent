# eToro Agent

> **Not financial advice.** This software is a personal trading utility. It can read a live eToro account and, if you run `scripts/place_order.py --real --yes-real`, it can place real orders with real money. You use it at your own risk. Nothing here is a recommendation to buy or sell anything. Test against eToro demo or virtual mode before using a real key, and read every command before you run it.

Local Python scripts for an [eToro](https://www.etoro.com/) agent portfolio. They check live prices and bid/ask rates, record trades on disk, compare the live portfolio with a strategy file, build a rebalance plan without sending it, and send Telegram alerts. Order placement is a separate, explicit command and defaults to the demo endpoint. The Telegram approval bot only records approve or reject. It does not submit trades.

Licensed under the [MIT License](LICENSE). Copyright 2026 Vic (vicxyz1). The files under `docs/etoro-api/` and `docs/etoro/` are a local mirror of eToro's public API documentation and are not covered by that copyright.

## Features

- Live last prices, daily/weekly/monthly change, and bid/ask rates from the eToro public API.
- Live real-portfolio positions, pending orders, and P&L. A demo P&L view is available with a flag.
- A local trade ledger (`data/trades.jsonl`) with stop-loss and take-profit monitoring.
- A paper-order monitor that marks simulated limit fills from Stooq, Yahoo, or eToro quotes and never sends orders.
- Research ranking from eToro instrument metadata and Yahoo daily history. It does not trade.
- A normalized portfolio state checked against `config/strategy.json`, and a dry-run rebalance plan from target weights.
- Demo order entry by default, with optional fixed or trailing stop-loss and take-profit. Real orders require both `--real` and `--yes-real`.
- Telegram messages for position open/close, positions that may need review, daily P&L, price thresholds, and market-open reminders.
- A local Telegram webhook that shows queued orders and stores approve/reject decisions. It does not place trades.
- Cron installers for the monitors and the approval-queue scan.

## Overview

`scripts/etoro_common.py` loads `.env`, then calls `https://public-api.etoro.com` with `x-api-key` and `x-user-key`. Every other script is a command-line tool on top of that module.

Reads and plans stay local. `scripts/place_order.py` is the only script that submits an order. `scripts/execute_confirmed_order_queue.py` and `scripts/position_price_alerts.py` can move a local queue item to `pending_approval` and message Telegram. They stop there. `scripts/sync_real_trades.py` prints a reconciliation unless you pass both `--apply` and `--yes-update`.

```text
eToro public API
       |
       v
scripts/etoro_common.py  <--- .env
       |
       +-- prices, rates, portfolio, P&L
       +-- place_order.py          demo by default; real only with --real --yes-real
       +-- local JSONL ledgers     data/
       +-- strategy checks         config/strategy.json
       +-- Telegram alerts and     TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID
           approval webhook
```

`config/strategy.json` and `config/watchlist.json` are tracked starting points. Replace the symbols and limits with your own. They are not a portfolio recommendation.

## Requirements

- Python 3.10 or newer (`str | None` type hints).
- The third-party package `requests`.
- An eToro user key from Settings > Trading: https://www.etoro.com/settings/trade
- For alerts and the approval bot: a Telegram bot token and the chat id that is allowed to use it.
- `cron`, only if you install the schedulers. They edit the current user's crontab.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install requests

cp env.example .env
cp config/confirmed_order_queue.example.json config/confirmed_order_queue.json
cp config/position_price_alerts.example.json config/position_price_alerts.json
```

Edit `.env`. `ETORO_USER_KEY` is the account key. Leave `ETORO_API_KEY` unset unless eToro has given you a different public application id. The built-in default is the public id published with eToro's agent-portfolio skill, not a user secret.

`ETORO_DEMO_KEY` is optional. `scripts/place_order.py` uses it for the demo endpoint when it is set, and otherwise uses `ETORO_USER_KEY`. Real orders always use `ETORO_USER_KEY`.

Agent portfolios report a virtual balance (10000 by default). Set `ETORO_AGENT_REAL_BUDGET_USD` to the dollars you actually allocated so reports can show that scale. `ETORO_AGENT_DISPLAY_SCALE` overrides the scale if you set it.

The scripts read `config/confirmed_order_queue.json` and `config/position_price_alerts.json` only. A missing file is an empty list. The `*.example.json` files are not loaded on their own, so the samples are not sent for approval. Sample alerts ship with `"enabled": false`. The sample queue includes one `pending_approval` row; delete it if you do not want the bot to offer that example. Both live files are gitignored.

### Telegram

1. Create a bot with [@BotFather](https://t.me/BotFather) and put the token in `TELEGRAM_BOT_TOKEN`.
2. Message the bot, then put that chat's numeric id in `TELEGRAM_CHAT_ID`. The approval bot ignores every other chat.
3. For button callbacks, run the local webhook and expose it with any HTTPS tunnel. The server binds to `127.0.0.1:8080` and path `/telegram-order-approval` unless you change the flags.

```bash
scripts/telegram_order_approval_bot.py --webhook-server --host 127.0.0.1 --port 8080
scripts/telegram_order_approval_bot.py --set-webhook https://bot.example.com/telegram-order-approval --drop-pending-updates
scripts/telegram_order_approval_bot.py --webhook-info
```

Set `TELEGRAM_WEBHOOK_SECRET` in `.env` and run `--set-webhook` again if you want Telegram to send `X-Telegram-Bot-Api-Secret-Token`. Without a webhook, `--notify-pending` can still push approval messages, and `--poll` is a legacy `getUpdates` mode.

Commands, from the authorized chat only: `/help`, `/orders [status]`, `/order ID`, `/pnl`, `/prices [TICKERS]`, `/approve ID`, `/reject ID`.

## Usage

Prices and rates. Snapshots append under `data/` unless you pass `--no-save`.

```bash
scripts/check_prices.py AAPL MSFT
scripts/check_prices.py --csv AAPL,MSFT,SPY --no-save --json
scripts/check_live_rates.py AAPL MSFT --no-save
scripts/check_live_rates.py --ids INSTRUMENT_ID
```

`--strategy-id` on `check_live_rates.py` loads instrument ids already stored in `data/paper_orders.jsonl`.

Portfolio and P&L:

```bash
scripts/check_etoro_portfolio.py --pnl
scripts/check_etoro_portfolio.py --demo-pnl
scripts/portfolio_monitor.py --no-save --pnl
scripts/agent_state.py
scripts/agent_state.py --json
```

Research and planning. Neither script submits an order.

```bash
scripts/research_rank.py AAPL MSFT SPY
scripts/research_rank.py --save
scripts/build_execution_plan.py --target-json '{"AAPL":20,"MSFT":15,"CASH":65}'
```

`research_rank.py` with no symbols uses `config/watchlist.json`. Rankings can be appended to `data/research_rankings.jsonl` with `--save`.

Local trade ledger:

```bash
scripts/log_trade.py \
  --symbol AAPL \
  --side BUY \
  --allocation-pct 10 \
  --entry-price 180 \
  --stop-loss 165 \
  --take-profit 210 \
  --instrument-id INSTRUMENT_ID \
  --notes 'example entry'

scripts/log_trade.py --close TRADE_ID --exit-price 190 --notes 'example exit'
scripts/monitor_trades.py
scripts/portfolio_report.py
scripts/sync_real_trades.py
scripts/sync_real_trades.py --apply --yes-update
```

`monitor_trades.py` reads open rows in `data/trades.jsonl`, fetches eToro prices, and appends `data/trade_evolution.jsonl`. `sync_real_trades.py` only prints until both `--apply` and `--yes-update` are present. Applied rows that are no longer live are marked, not deleted.

Paper orders:

```bash
scripts/paper_strategy_monitor.py --provider stooq
scripts/paper_strategy_monitor.py --provider etoro --strategy-id your-strategy-id
```

Quote providers are `stooq` (default), `yahoo`, and `etoro`. This script never places an eToro order.

Place an order. Demo is the default. `--dry-run` prints the payload and does not submit.

```bash
scripts/place_order.py --symbol AAPL --amount 100 \
  --stop-loss-rate 165 --take-profit-rate 210

scripts/place_order.py --dry-run --symbol AAPL --amount 100 \
  --stop-loss-rate 165 --take-profit-rate 210 --stop-loss-type trailing

scripts/place_order.py --real --yes-real --symbol AAPL --amount 100 \
  --stop-loss-rate 165 --take-profit-rate 210
```

`--real` without `--yes-real` exits before any request. Size is one of `--amount`, `--units`, or `--contracts`. Trailing stop-loss is available when opening an order. These scripts do not change the stop on a position that is already open.

Approval queue and alerts:

```bash
scripts/execute_confirmed_order_queue.py --dry-run
scripts/position_price_alerts.py --dry-run
scripts/market_open_price_reminder.py AAPL MSFT --dry-run
scripts/telegram_daily_pnl.py --no-send
scripts/telegram_order_approval_bot.py --dry-run --notify-pending
```

`execute_confirmed_order_queue.py` looks at queue rows with status `confirmed` or `confirmed_notify_only` and, when the market looks open, marks them `pending_approval`. It does not submit the order.

Create an agent-portfolio user token with the owning account key. The token is hidden unless you pass `--output` or `--print-token`. Demo write is the default scope. Do not request real-write scope unless you mean to.

```bash
scripts/create_user_token.py --agent-portfolio-id PORTFOLIO_UUID --name demo-trading-key --demo-write --output /tmp/etoro-demo-token.json
```

`scripts/prepare_mrvl_smh_momentum_plan.py` is a one-off planner for a hardcoded MRVL/SMH approval list. `--json` prints it. `--write-queue` appends it to the local queue. It does not submit orders.

## Cron

The installers append jobs to the current user's crontab. They call `python3` from `PATH` at install time, and cron will not activate a virtualenv later. Install `requests` for that same interpreter, or point the crontab at `.venv/bin/python3` after installing.

Each script prints the line it installed. Remove a job by editing `crontab -e`. A later installer can drop an earlier portfolio-monitor line if both match `scripts/portfolio_monitor.py`, so install the schedule you actually want last.

| Script | Default schedule | What it runs |
|---|---|---|
| `scripts/install_cron_monitor.sh` | `*/5 * * * 1-5` | `monitor_trades.py` to `logs/monitor.log` |
| `scripts/install_cron_portfolio_monitor.sh` | `*/5 * * * 1-5` | `portfolio_monitor.py` to `logs/portfolio_monitor.log` |
| `scripts/install_cron_telegram_notifications.sh` | `*/5 * * * *` and `5 21 * * *` | `portfolio_monitor.py --notify-changes --pnl`, then `telegram_daily_pnl.py` |
| `scripts/install_cron_order_approval_bot.sh` | `* * * * *` | `telegram_order_approval_bot.py --notify-pending` |

Shell overrides, read when you run the installer, not from `.env`:

- `TELEGRAM_ALERTS_CRON`
- `TELEGRAM_DAILY_PNL_CRON`
- `TELEGRAM_ORDER_BOT_CRON`

`install_cron_telegram_notifications.sh` does not pass `--notify-actions`. Add that flag yourself if you also want alerts for a missing stop, a price within 2% of stop or target, or an open profit of at least 8%. Those defaults are flags on `portfolio_monitor.py`.

Logs go to `logs/`. That directory is gitignored.

## Project layout

```text
env.example                 placeholders; copy to .env
config/strategy.json        risk limits and symbol themes
config/watchlist.json       default research symbols
config/*.example.json       synthetic queue and price alerts
scripts/etoro_common.py     API client and .env loading
scripts/*.py                commands listed above
scripts/install_cron_*.sh   crontab installers
data/                       local JSONL history (gitignored)
logs/                       cron output (gitignored)
docs/etoro-api/             mirror of eToro's public API docs
docs/etoro/                 shorter mirrored trading notes
.agents/skills/             agent-skill notes for the eToro API
```

Optional secret scanning: [gitleaks](https://github.com/gitleaks/gitleaks) `v8.30.1` is configured in `.pre-commit-config.yaml`. `.gitleaks.toml` extends the default rules and allowlists only eToro's published public application id. After `pip install pre-commit`, run `pre-commit install`.

## License

[MIT](LICENSE). Copyright 2026 Vic (vicxyz1).
