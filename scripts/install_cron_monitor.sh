#!/usr/bin/env bash
set -euo pipefail

# Installs a cron job to monitor logged trades every 5 minutes during weekdays.
# Usage:
#   scripts/install_cron_monitor.sh
#
# The monitor script reads ETORO_USER_KEY from the project .env file.

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$(command -v python3)"
JOB="*/5 * * * 1-5 cd $ROOT && $PY scripts/monitor_trades.py >> logs/monitor.log 2>&1"

( crontab -l 2>/dev/null | grep -v "scripts/monitor_trades.py"; echo "$JOB" ) | crontab -
echo "Installed cron monitor job:"
echo "$JOB"
