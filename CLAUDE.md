# spend-monitor

Personal spending monitor. Pulls transactions from linked Amex + bank accounts twice a day via Plaid, dedupes and stores them in SQLite, and emails an LLM-generated digest at 8am and 6pm Arizona time.

## Stack

- **Python** 3.11+, dependencies via `uv` (lockfile-based)
- **Plaid** API — Transactions + Liabilities products. Starts in `sandbox`, flips to `production` via env var.
- **SQLite** — single file at `data/spend_monitor.db`
- **Anthropic** API for the digest narrative — model `claude-sonnet-4-6`
- **Resend** for email — sender `onboarding@resend.dev` until a domain is verified
- **Windows Task Scheduler** for cron (deploying on Windows 11)

## Configuration

| Setting | Value |
|---|---|
| Timezone | `America/Phoenix` (no DST) |
| Pull job cadence | every 2 hours |
| Digest schedule | 08:00 and 18:00 local |
| Recipient | `chrisbrady62@gmail.com` |
| "Large purchase" threshold | $200 |
| Token at-rest encryption | Fernet (key in `.env`, not committed) |

All secrets live in `.env`. `.env` is git-ignored from the first commit. `.env.example` is committed and documents every key.

## Layout

```
spend-monitor/
  src/spend_monitor/
    __init__.py
    config.py          # loads .env, exposes typed Settings
    db.py              # SQLite schema + connection helpers
    crypto.py          # Fernet encrypt/decrypt for Plaid access tokens
    plaid_client.py    # Plaid SDK wrapper (Link, transactions/sync)
    anomaly.py         # pre-computes "unusual purchase" flags
    summarize.py       # Anthropic call → HTML body
    email_send.py      # Resend wrapper
    logging_setup.py   # rotating file handler
  setup_link.py        # one-time: Plaid Link → encrypted token in DB
  pull_transactions.py # job: pulls new txns since cursor, dedupes
  send_report.py       # job: builds + sends digest (--dry-run flag)
  scripts/
    register_tasks.ps1 # Task Scheduler registration
  tests/
  data/                # gitignored
  logs/                # gitignored
  .env                 # gitignored
  .env.example
  .gitignore
  pyproject.toml
  README.md
  CLAUDE.md
```

## Conventions

- **Entry scripts are standalone.** `setup_link.py`, `pull_transactions.py`, `send_report.py` each runnable directly for testing — no orchestrator needed.
- **`send_report.py --dry-run`** prints the rendered HTML to stdout and skips Resend.
- **Sync cursor.** Plaid `transactions/sync` cursor is persisted per Item in `plaid_items.cursor`. Pulls are incremental.
- **Dedup key.** Plaid `transaction_id`. Pending transactions are **stored and included in totals** so the digest reflects same-day spending. When a pending transaction posts, Plaid swaps the id — we reconcile by removing the pending row before inserting the posted one to avoid double-counting. Each transaction row carries a `pending` boolean so the digest can call out "(includes $X pending)" if useful.
- **Report window.** "Since the last successful report," timestamp persisted in `report_runs`. A missed 8am run is caught up at 6pm — nothing is lost.
- **Anomaly flagging is pre-computed in Python**, not delegated to Claude. Flags are passed into the prompt and Claude narrates them. Flags: `large_amount` (> $200), `new_merchant` (first-seen), `possible_duplicate` (same merchant + same amount within 24h).
- **Digest totals.** Computed in Python and passed to Claude (so totals are exact, not LLM-arithmetic). All totals **include pending**. Structure:
  - **Today** — spend since 00:00 Arizona, all accounts.
  - **Per credit card, cycle-to-date** — one line per credit card account, covering `last_statement_issue_date + 1 day` through `now`. Cycle close date shown alongside.
  - **Checking/debit, month-to-date** — aggregate spend since the 1st of the current month (Arizona).
- **Statement cycle source.** Pulled from Plaid Liabilities (`/liabilities/get`) — `last_statement_issue_date` per credit card. Refreshed each pull. Liabilities data is cached in the `account_liabilities` table.
- **Logging.** Rotating file at `logs/spend_monitor.log` (10 MB × 5). Also stdout when run interactively.
- **DB is source of truth.** Don't hand-edit. Schema changes go through a migration in `db.py`.

## Build order

Each step ends with a verification command. Do not start step N+1 until step N is verified working.

1. Project skeleton — `pyproject.toml`, `.gitignore`, `.env.example`, `src/` package, logging setup
2. Plaid sandbox connection — `setup_link.py` end-to-end with sandbox credentials
3. SQLite schema — tables + migration runner
4. Transaction pull — `pull_transactions.py` against sandbox
5. Claude summary — `summarize.py` with stored sandbox transactions
6. Email send — `email_send.py` standalone test
7. Report wiring — `send_report.py --dry-run` then live
8. Task Scheduler registration — `scripts/register_tasks.ps1`

## Plaid sandbox notes

Sandbox accepts canned credentials (`user_good` / `pass_good`) and returns deterministic synthetic transactions. No real bank link or real money is involved. Full flow is documented in `README.md` so I can self-serve when re-running setup.
