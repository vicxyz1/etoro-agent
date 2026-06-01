# eToro Agent Local Scripts

Local utilities to reduce token usage while checking eToro prices and tracking executed trades.

## Setup

Do not commit or paste secrets into tracked files. Put the agent-portfolio key in `.env`:

```bash
ETORO_USER_KEY='your-agent-portfolio-user-token'
```

The default `x-api-key` is built in from the eToro skill. Add `ETORO_API_KEY` to `.env` only if needed.

## Check live/current eToro prices

```bash
scripts/check_prices.py RKLB GFS IONQ
scripts/check_prices.py --csv RKLB,NVTS,RGTI,APLD,GFS,IONQ,DELL,IRDM
```

This appends quote snapshots to `data/price_snapshots.jsonl` unless `--no-save` is used.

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

## Monitor trade evolution

```bash
scripts/monitor_trades.py
scripts/portfolio_report.py
```

Monitoring snapshots are saved to `data/trade_evolution.jsonl`.

## Check eToro live bid/ask rates

```bash
scripts/check_live_rates.py SMH AMD APLD RKLB IONQ
scripts/check_live_rates.py --strategy-id alpha-30d-2026-05-22
scripts/check_live_rates.py --strategy-id alpha-30d-2026-05-22 --no-save
```

Live bid/ask snapshots are saved to `data/live_rates.jsonl` unless `--no-save` is used.

## Cron background monitor

Install a weekday every-5-minutes monitor:

```bash
scripts/install_cron_monitor.sh
```

Logs go to `logs/monitor.log`.

View cron:

```bash
crontab -l
```
