# AGENTS.md

## 1. Project name and purpose

**Project:** eToro Agent Local Scripts

**Purpose:** Local Python utilities for interacting with an eToro agent portfolio while minimizing token usage. The scripts fetch current market prices, append quote snapshots, log executed trades, monitor open trades against stop-loss/take-profit thresholds, generate portfolio reports, send Telegram alerts, and optionally install cron-based monitors.

## 2. Tech stack detected

- **Language:** Python 3
- **Shell:** Bash for cron installation
- **HTTP/API:** `requests` against the eToro public API
- **Data storage:** Local JSON Lines files under `data/`
- **Configuration/secrets:** `.env` file loaded by `scripts/etoro_common.py`
- **Scheduling:** `cron` via `scripts/install_cron_monitor.sh`, `scripts/install_cron_portfolio_monitor.sh`, and `scripts/install_cron_telegram_notifications.sh`

## 3. Key dev commands

No package manager, test framework, build system, or linter config was detected.

### Install dependencies

```bash
python3 -m pip install requests
```

### Configure secrets

Create/update `.env` locally:

```bash
ETORO_USER_KEY='your-agent-portfolio-user-token'
# Optional override only if needed:
# ETORO_API_KEY='your-api-key'
```

### Run scripts

```bash
scripts/check_prices.py RKLB GFS IONQ
scripts/check_prices.py --csv RKLB,NVTS,RGTI,APLD,GFS,IONQ,DELL,IRDM
scripts/log_trade.py --symbol GFS --side BUY --allocation-pct 15 --entry-price 85.52 --stop-loss 74 --take-profit 118 --instrument-id 8593 --notes 'semi momentum'
scripts/log_trade.py --close TRADE_ID --exit-price 92.10 --notes 'manual/take-profit/stop-loss'
scripts/monitor_trades.py
scripts/portfolio_monitor.py --notify-changes --notify-actions --pnl
scripts/portfolio_report.py
```

### Cron monitor

```bash
scripts/install_cron_monitor.sh
scripts/install_cron_portfolio_monitor.sh
scripts/install_cron_telegram_notifications.sh
crontab -l
```

Current portfolio monitoring can be run every 5 minutes with Telegram alerts for position open/close events and manual-action signals:

```bash
scripts/portfolio_monitor.py --notify-changes --notify-actions --pnl
```

### Test

No automated tests were found. If validating manually, prefer non-destructive commands such as:

```bash
python3 -m py_compile scripts/*.py
scripts/check_prices.py --no-save --json RKLB
```

### Build

Not applicable; this is a script-based project.

### Save command

When the user says **"save"**, commit the current relevant changes and push them to the configured Git repository.

### Telegram bot restart rule

After modifying `scripts/telegram_order_approval_bot.py` or shared code used by it, restart the running Telegram approval webhook bot so changes take effect. Verify the new process is listening/running before reporting completion.

### Lint

No linter configuration was found. If needed, run external tools manually without committing unrelated formatting changes.

## 4. eToro API documentation

Use the local eToro API documentation mirror before implementing, modifying, or calling any eToro API endpoint:

- Documentation index: `docs/etoro-api/llms.txt`
- Full LLM bundle: `docs/etoro-api/llms-full.txt`
- Current OpenAPI schema: `docs/etoro-api/api-reference/openapi.json`
- Deprecated OpenAPI schema: `docs/etoro-api/api-reference/deprecated-openapi.json`
- Fetch manifest: `docs/etoro-api/manifest.json`

When working on eToro API code, read the relevant local Markdown page or OpenAPI path first. Prefer current endpoints from `openapi.json`; only use deprecated endpoints with explicit justification. Do not rely on memory if the local docs contain endpoint details.

Before making any portfolio/trade recommendation, risk alert assessment, rebalance suggestion, or statement about current positions/prices, always check live eToro data first. Use read-only commands/endpoints such as `scripts/check_prices.py --no-save`, `scripts/check_live_rates.py --no-save`, `scripts/check_etoro_portfolio.py --pnl`, or `scripts/portfolio_monitor.py --no-save --pnl` as appropriate. Do not rely only on stale JSONL snapshots, previous chat context, or memory for current market/portfolio state.

## 5. Coding conventions

- Use executable Python scripts with `#!/usr/bin/env python3`.
- Keep shared eToro/API/file helpers in `scripts/etoro_common.py`.
- Use `argparse` for command-line interfaces.
- Use JSON Lines (`.jsonl`) for append-only local records.
- Store timestamps as UTC ISO strings via `now_iso()`.
- Keep functions small and task-focused.
- Use snake_case for Python variables, functions, and file names.
- Prefer `pathlib.Path` for filesystem paths.
- Do not hardcode user secrets; load them from `.env`.
- Preserve the existing pattern of appending snapshots/trades with `append_jsonl()` and rewriting only when closing/updating records.

## 6. Folders/files that should NOT be modified

Do not modify these without explicit user confirmation:

- `.env` — contains local secrets/user tokens.
- `data/*.jsonl` — local quote, trade, and monitoring history.
- `logs/*.log` — runtime/cron logs.
- Cron entries installed by `scripts/install_cron_monitor.sh`.

Be especially careful with:

- `scripts/etoro_common.py` — shared API configuration and data paths.
- `.gitignore` — protects secrets and generated files from being committed.

## 7. Safety rules

- Never delete files, data rows, trade history, logs, or cron jobs without explicit confirmation.
- Never print, commit, paste, or expose `.env` values or API/user keys.
- Never hardcode `ETORO_USER_KEY` or other private credentials in tracked files.
- Do not execute real trades unless the user explicitly asks and confirms the action.
- Before modifying scripts that touch the eToro API, understand whether the endpoint is read-only or can change portfolio state.
- Always verify current eToro live data before giving trading/portfolio guidance or assessing whether action is needed.
- Prefer dry-run/non-saving options such as `--no-save` when testing price lookups.
- Back up or inspect JSONL data before writing code that rewrites it.
- Avoid broad formatting rewrites; keep edits focused and minimal.
- Confirm before changing cron schedules or installing/removing background jobs.
