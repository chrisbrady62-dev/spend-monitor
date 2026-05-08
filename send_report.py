"""Build and send the twice-daily spending digest.

Determines the report window (since the last successful report, or
last 12h on first run), builds the payload via summarize.build_payload,
calls Claude to render HTML, and emails the result via Resend. Records
each run in report_runs.

Use --dry-run to print the HTML to stdout instead of emailing. Dry runs
do NOT advance the window — the next real run will still pick up the
same transactions.
"""
from __future__ import annotations

import argparse
import logging
import sqlite3
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from spend_monitor.config import settings
from spend_monitor.db import connect, init_db
from spend_monitor.email_send import send_html_email
from spend_monitor.logging_setup import setup_logging
from spend_monitor.summarize import build_payload, summarize

log = logging.getLogger("send_report")

DEFAULT_BOOTSTRAP_HOURS = 12


def _resolve_window(conn: sqlite3.Connection) -> tuple[datetime, datetime]:
    """Window: from last successful report's window_end to now (Arizona)."""
    end = datetime.now(ZoneInfo(settings.timezone))
    row = conn.execute(
        "SELECT window_end FROM report_runs WHERE dry_run = 0 ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if row:
        start = datetime.fromisoformat(row["window_end"])
        if start.tzinfo is None:
            start = start.replace(tzinfo=ZoneInfo(settings.timezone))
    else:
        start = end - timedelta(hours=DEFAULT_BOOTSTRAP_HOURS)
        log.info("No prior report found - bootstrapping window to last %dh", DEFAULT_BOOTSTRAP_HOURS)
    return start, end


def _subject(window_end: datetime, today_total: float) -> str:
    h = window_end.hour
    h12 = ((h - 1) % 12) + 1
    ampm = "am" if h < 12 else "pm"
    label = window_end.strftime("%a %b %d, ") + f"{h12}{ampm}"
    return f"Spending digest - {label} (today ${today_total:,.2f})"


def main() -> None:
    parser = argparse.ArgumentParser(description="Build and send the spending digest.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print HTML to stdout instead of emailing. Does not advance the report window.",
    )
    args = parser.parse_args()

    setup_logging()
    init_db()

    with connect() as conn:
        start, end = _resolve_window(conn)
        log.info("Window: %s -> %s (dry_run=%s)", start.isoformat(), end.isoformat(), args.dry_run)

        payload = build_payload(conn, start, end)
        log.info(
            "Payload: txns_in_window=%d flagged=%d categories=%d credit_cards=%d",
            payload["transaction_count_in_window"],
            len(payload["flagged_transactions"]),
            len(payload["categories"]),
            len(payload["totals"]["credit_cards"]),
        )

        log.info("Calling Claude (model=%s)...", settings.anthropic_model)
        html = summarize(payload)
        log.info("Rendered HTML: %d chars", len(html))

        today_total = payload["totals"]["today"]["spend_usd"]
        subject = _subject(end, today_total)

        if args.dry_run:
            print()
            print("=" * 70)
            print(f"SUBJECT: {subject}")
            print(f"TO:      {settings.digest_to}")
            print(f"FROM:    {settings.resend_from}")
            print("=" * 70)
            print(html)
            log.info("DRY RUN - email not sent, window not advanced")
            return

        msg_id = send_html_email(subject, html)
        log.info("Sent. message_id=%s", msg_id)

        conn.execute(
            """
            INSERT INTO report_runs
              (sent_at, window_start, window_end, txn_count, total_spend, dry_run)
            VALUES (?, ?, ?, ?, ?, 0)
            """,
            (
                datetime.now(timezone.utc).isoformat(),
                start.isoformat(),
                end.isoformat(),
                payload["transaction_count_in_window"],
                today_total,
            ),
        )
        log.info("Recorded report_runs row")


if __name__ == "__main__":
    main()
