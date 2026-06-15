#!/usr/bin/env bash
set -euo pipefail

# Installs Telegram order approval queue notification scan.
# Requires .env:
#   TELEGRAM_BOT_TOKEN='...'
#   TELEGRAM_CHAT_ID='...'
#
# Override schedule if needed:
#   TELEGRAM_ORDER_BOT_CRON='* * * * *'

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$(command -v python3)"
ORDER_BOT_CRON="${TELEGRAM_ORDER_BOT_CRON:-* * * * *}"
JOB="$ORDER_BOT_CRON cd $ROOT && $PY scripts/telegram_order_approval_bot.py --notify-pending >> logs/telegram_order_approval_bot.log 2>&1"

(
  crontab -l 2>/dev/null | grep -v "scripts/telegram_order_approval_bot.py"
  echo "$JOB"
) | crontab -

echo "Installed Telegram order approval queue notification cron job:"
echo "$JOB"
