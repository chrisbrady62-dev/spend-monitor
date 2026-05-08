<p align="center"><img src="logo.png" alt="spend-monitor logo" width="160"/></p>

# spend-monitor

A personal-use script that pulls my own credit card and bank transactions twice a day via Plaid, stores them encrypted in a local SQLite database, and emails me a summary digest at 8am and 6pm Arizona time.

**This project is for my own personal use only.** It runs on my own laptop on Windows Task Scheduler. There are no customers, no third parties, no commercial purpose, no public deployment. Transaction data lives in a local SQLite file and never leaves my machine except for the LLM-generated digest summary that gets emailed to me.

## What it does

1. Plaid sync (`pull_transactions.py`, every 2 hours) — incremental `/transactions/sync` against my linked Items, dedupes against SQLite, refreshes credit-card statement-cycle data via `/liabilities/get`.
2. Digest builder (`send_report.py`, 8am + 6pm Arizona) — pulls transactions since the last successful report, computes today's total + per-card cycle-to-date + checking month-to-date, runs anomaly detection (large amount, new merchant, possible duplicate charges), sends the structured payload to Anthropic's Claude for narrative generation, and emails the resulting HTML via Resend.
3. Setup (`setup_link.py`) — one-time Plaid Link connection per institution. Sandbox mode uses Plaid's `/sandbox/public_token/create` shortcut. Production mode opens the real Plaid Link UI in a browser via a tiny localhost HTTP server (`link_browser.py`).

## Stack

- Python 3.11+, dependencies via [`uv`](https://github.com/astral-sh/uv)
- Plaid (Transactions + Liabilities products)
- SQLite (local file, encrypted access tokens via Fernet)
- Anthropic API for the daily-summary narrative
- Resend for email delivery
- Windows Task Scheduler for cron

## Architecture

```
spend-monitor/
  src/spend_monitor/
    config.py            # pydantic-settings, loads .env
    db.py                # SQLite schema + migrations
    crypto.py            # Fernet encrypt/decrypt for access tokens
    plaid_client.py      # Plaid SDK wrapper
    anomaly.py           # pre-computed unusual-purchase flags
    summarize.py         # Claude call -> HTML digest body
    email_send.py        # Resend wrapper
    logging_setup.py     # rotating file + stdout
  setup_link.py          # one-time Plaid Link
  pull_transactions.py   # 2-hour cron
  send_report.py         # 8am + 6pm cron
  scripts/
    register_tasks.ps1   # Task Scheduler registration
```

See `CLAUDE.md` for additional architecture notes and conventions.

## Privacy and data handling

- **Access tokens** are encrypted at rest via Fernet (key in `.env`, never committed).
- **Transaction data** lives only in `data/spend_monitor.db` on my local machine.
- **Outbound calls**: Plaid API (transactions/liabilities), Anthropic API (digest summaries — only the categorized totals + flagged transactions, no raw data), Resend (the rendered HTML email to my own inbox).
- **No analytics, no telemetry, no third-party data sharing.**

## Running locally

Prereqs: Python 3.11+, [`uv`](https://github.com/astral-sh/uv), and Windows for the scheduler integration (the scripts themselves are cross-platform; only Task Scheduler registration is Windows-specific).

```powershell
uv sync
Copy-Item .env.example .env
# fill in the keys (see .env.example for instructions)
uv run python -m spend_monitor.db        # initialize SQLite
uv run python setup_link.py              # link a sandbox Plaid Item
uv run python pull_transactions.py       # first pull
uv run python send_report.py --dry-run   # preview the digest
```

To register the scheduled jobs:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\register_tasks.ps1
```

## Production migration

When moving from Plaid sandbox to production:

1. Apply for production access in the Plaid dashboard.
2. Update `.env`: `PLAID_ENV=production` + the production secret.
3. Run `setup_link.py` for each institution. With `PLAID_ENV=production`, it spins up a localhost HTTP server, opens Plaid Link in the default browser, captures the public token via the JS `onSuccess` callback, and exchanges it for an access token.
4. Verify a domain in Resend so digests don't come from `onboarding@resend.dev`.
