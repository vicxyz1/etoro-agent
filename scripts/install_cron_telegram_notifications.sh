#!/usr/bin/env bash
set -euo pipefail

# Installs Telegram notifications:
# - position open/close alerts every 5 minutes
# - daily P&L summary once per day
#
# Requires .env:
#   ETORO_USER_KEY='...'
#   TELEGRAM_BOT_TOKEN='...'
#   TELEGRAM_CHAT_ID='...'
#
# Override schedules if needed:
#   TELEGRAM_ALERTS_CRON='*/5 * * * *'
#   TELEGRAM_DAILY_PNL_CRON='5 21 * * *'

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$(command -v python3)"
ALERTS_CRON="${TELEGRAM_ALERTS_CRON:-*/5 * * * *}"
DAILY_PNL_CRON="${TELEGRAM_DAILY_PNL_CRON:-5 21 * * *}"
ALERT_JOB="$ALERTS_CRON cd $ROOT && $PY scripts/portfolio_monitor.py --notify-changes --pnl >> logs/portfolio_monitor.log 2>&1"
PNL_JOB="$DAILY_PNL_CRON cd $ROOT && $PY scripts/telegram_daily_pnl.py >> logs/telegram_daily_pnl.log 2>&1"

(
  crontab -l 2>/dev/null | grep -v "scripts/portfolio_monitor.py --notify-changes" | grep -v "scripts/telegram_daily_pnl.py"
  echo "$ALERT_JOB"
  echo "$PNL_JOB"
) | crontab -

echo "Installed Telegram notification cron jobs:"
echo "$ALERT_JOB"
echo "$PNL_JOB"
