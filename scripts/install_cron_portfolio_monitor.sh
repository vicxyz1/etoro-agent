#!/usr/bin/env bash
set -euo pipefail

# Installs a cron job to monitor live eToro positions and pending orders
# every 5 minutes during weekdays.
# Usage:
#   scripts/install_cron_portfolio_monitor.sh
#
# The monitor script reads ETORO_USER_KEY from the project .env file.

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$(command -v python3)"
JOB="*/5 * * * 1-5 cd $ROOT && $PY scripts/portfolio_monitor.py >> logs/portfolio_monitor.log 2>&1"

( crontab -l 2>/dev/null | grep -v "scripts/portfolio_monitor.py"; echo "$JOB" ) | crontab -
echo "Installed cron portfolio monitor job:"
echo "$JOB"
