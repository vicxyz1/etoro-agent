# eToro Agent Local Scripts

Local utilities to reduce token usage while checking live eToro prices, tracking executed trades, monitoring the live portfolio, and sending action-needed alerts.

## Setup

Do not commit or paste secrets into tracked files. Put the agent-portfolio key in `.env`:

```bash
ETORO_USER_KEY='your-agent-portfolio-user-token'
ETORO_AGENT_REAL_BUDGET_USD=200
ETORO_AGENT_VIRTUAL_BALANCE_USD=10000
```

The default `x-api-key` is built in from the eToro skill. Add `ETORO_API_KEY` to `.env` only if needed.

Agent portfolios use a fixed virtual balance from eToro. Set `ETORO_AGENT_REAL_BUDGET_USD` to the actual amount allocated to the agent portfolio so reports show real dollars instead of the API's virtual balance scale.

For Telegram notifications, add:

```bash
TELEGRAM_BOT_TOKEN='your-telegram-bot-token'
TELEGRAM_CHAT_ID='your-chat-id'
```

Live order-queue and price-alert files stay on your machine. The scripts read only `config/confirmed_order_queue.json` and `config/position_price_alerts.json`. If either file is missing, that list is treated as empty. The example files are not loaded automatically, so sample orders are not sent for approval.

```bash
cp config/confirmed_order_queue.example.json config/confirmed_order_queue.json
cp config/position_price_alerts.example.json config/position_price_alerts.json
```

Edit the copies before use. Sample alerts ship with `"enabled": false`. The sample queue includes one `pending_approval` row; remove it if you do not want the approval bot to offer that example order.

## Always check live eToro data

Before making trade decisions, portfolio comments, rebalance suggestions, or action alerts, check current eToro data rather than relying on old snapshots or chat history.

Check live/current eToro prices:

```bash
scripts/check_prices.py RKLB GFS IONQ
scripts/check_prices.py --csv RKLB,NVTS,RGTI,APLD,GFS,IONQ,DELL,IRDM
scripts/check_prices.py --no-save --json RKLB
```

This appends quote snapshots to `data/price_snapshots.jsonl` unless `--no-save` is used.

Check live bid/ask rates:

```bash
scripts/check_live_rates.py SMH AMD APLD RKLB IONQ
scripts/check_live_rates.py --strategy-id alpha-30d-2026-05-22 --no-save
```

Live bid/ask snapshots are saved to `data/live_rates.jsonl` unless `--no-save` is used.

Check live portfolio positions and P&L:

```bash
scripts/check_etoro_portfolio.py --pnl
scripts/portfolio_monitor.py --no-save --pnl
```

## Log a trade after execution

```bash
scripts/log_trade.py \
  --symbol GFS \
  --side BUY \
  --allocation-pct 15 \
  --entry-price 85.52 \
  --stop-loss 74 \
  --take-profit 118 \
  --instrument-id 8593 \
  --notes 'semi momentum'
```

Close a trade:

```bash
scripts/log_trade.py --close TRADE_ID --exit-price 92.10 --notes 'manual/take-profit/stop-loss'
```

Trades are saved in `data/trades.jsonl`.

## Monitor trade evolution and live portfolio risk

Local logged trade monitoring:

```bash
scripts/monitor_trades.py
scripts/portfolio_report.py
```

Monitoring snapshots are saved to `data/trade_evolution.jsonl`.

Live portfolio monitoring with Telegram notifications:

```bash
scripts/portfolio_monitor.py --notify-changes --notify-actions --pnl
```

`--notify-actions` alerts when positions may need manual review, including no stop-loss, near SL/TP, or profitable positions that may be candidates for tighter protection. Alert state is stored under `data/portfolio_action_alert_state.json` to avoid repeated duplicate messages.

## Place orders with SL/TP or trailing SL

New orders can use fixed or trailing stop-loss settings:

```bash
scripts/place_order.py --real --yes-real --symbol AAPL --amount 100 \
  --stop-loss-rate 180 --take-profit-rate 230 --stop-loss-type trailing
```

Real orders require explicit `--real --yes-real`. Do not place real orders without user confirmation.

Current public API docs support trailing SL when opening a new order. They do not expose a current endpoint for enabling trailing SL on an already-open position; adjust manually in eToro UI or close/reopen only after explicit confirmation.

## Cron background monitor

Install monitors:

```bash
scripts/install_cron_monitor.sh
scripts/install_cron_portfolio_monitor.sh
scripts/install_cron_telegram_notifications.sh
```

Logs go to `logs/monitor.log`, `logs/portfolio_monitor.log`, and `logs/telegram_daily_pnl.log`.

## Telegram order approval chatbot

The approval chatbot uses a Telegram webhook (works well behind Cloudflare Tunnel). Add Telegram config to `.env`, copy `config/confirmed_order_queue.example.json` to `config/confirmed_order_queue.json`, and add queued orders with status `pending_approval` (or `pending`, `triggered`, `signal_triggered`, `awaiting_approval`). The bot sends Approve/Reject buttons and updates the queue status to `approved` or `rejected`; it never places trades by itself.

Run the local webhook server:

```bash
scripts/telegram_order_approval_bot.py --webhook-server --host 127.0.0.1 --port 8080
```

Expose it with Cloudflare Tunnel, then register Telegram's webhook with the public HTTPS URL plus the webhook path:

```bash
# Example if your tunnel hostname is https://bot.example.com
scripts/telegram_order_approval_bot.py --set-webhook https://bot.example.com/telegram-order-approval --drop-pending-updates
scripts/telegram_order_approval_bot.py --webhook-info
```

Optional webhook hardening: set `TELEGRAM_WEBHOOK_SECRET` in `.env`, pass the same value with `--webhook-secret` if not using `.env`, and re-run `--set-webhook`.

To only scan the local queue and send approval buttons for new pending orders:

```bash
scripts/telegram_order_approval_bot.py --notify-pending
```

Install that local queue scan via cron once per minute:

```bash
scripts/install_cron_order_approval_bot.sh
```

You can also use Telegram commands: `/orders`, `/pnl`, `/prices RKLB IONQ`, `/approve ORDER_ID`, `/reject ORDER_ID`.

## Telegram notifications

Send a daily P&L summary now:

```bash
scripts/telegram_daily_pnl.py
```

Install Telegram position open/close alerts every 5 minutes plus a daily P&L summary:

```bash
scripts/install_cron_telegram_notifications.sh
```

Current crontab may also run action-needed alerts every 5 minutes:

```bash
scripts/portfolio_monitor.py --notify-changes --notify-actions --pnl
```

Logs go to `logs/portfolio_monitor.log` and `logs/telegram_daily_pnl.log`.

View cron:

```bash
crontab -l
```
