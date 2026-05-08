"""Build the digest payload from the DB and ask Claude to render it as HTML.

Two responsibilities:
  1. compute_totals / categories_breakdown / build_payload — pure DB work,
     produces a structured JSON payload with exact numbers.
  2. summarize() — passes that payload to Claude (claude-sonnet-4-6) and
     returns an HTML email body. Claude does NOT do arithmetic; it
     formats and narrates.

CLI: `uv run python -m spend_monitor.summarize` runs against the last 24h
in the DB and prints the resulting HTML to stdout.
"""
from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from anthropic import Anthropic

from .anomaly import flag_anomalies
from .config import settings
from .db import connect, init_db
from .logging_setup import setup_logging

log = logging.getLogger("summarize")

SYSTEM_PROMPT = """You are a personal-finance digest writer. The user receives this digest twice a day. Write a concise, professional HTML email body summarizing recent spending.

You will receive a JSON payload with pre-computed totals, anomaly flags, category breakdown, and recent transactions. Trust the numbers — DO NOT recompute totals or add up amounts yourself.

Output requirements:
- Output ONLY the HTML body content. No <html>, <head>, or <body> tags. Start with a wrapper <div>.
- Inline styles only (no <style> tags or external CSS). Email clients strip them.
- Max width 600px container, system font stack, modest typography.
- Include these sections in order:
  1. **Sandbox banner** (only if `environment == "sandbox"`): a prominent yellow/orange banner at the very top reading "SANDBOX TEST DATA — numbers below are synthetic and not from your real accounts." Skip entirely in production.
  2. Header: report window (e.g., "Spending digest — Apr 28, 6:00pm Arizona").
  3. Today: today's total spend + transaction count.
  4. Per credit card, cycle to date: one row per card, showing spend this cycle. For each card:
     - If `cycle_status == "fresh"`, show the cycle spend and the next-payment due date (`due_date` field). Also show last statement balance and min payment if present.
     - If `cycle_status == "fallback_30d"`, label the row "(last 30 days — statement cycle data unavailable)" in italics under the card name. Do NOT show due date, last statement balance, or min payment for these rows even if those fields are non-null in the JSON.
  5. Checking, month to date: one figure.
  6. By category: small table of categories sorted by spend desc.
  7. Flagged: any anomaly flags, with merchant/amount/date and reason. Skip the section entirely if empty.
  8. Narrative: one short paragraph (2-3 sentences) summarizing the period in plain English. Mention notable trends or flags. No fluff. If `environment == "sandbox"`, the narrative should briefly acknowledge that this is test data.

Tone: professional, factual, no emoji. Currency: USD with $ prefix and 2 decimal places.
"""


def _az_now() -> datetime:
    return datetime.now(ZoneInfo(settings.timezone))


def _start_of_today_az() -> datetime:
    return datetime.combine(_az_now().date(), time.min, tzinfo=ZoneInfo(settings.timezone))


def _start_of_month_az() -> datetime:
    today = _az_now().date()
    return datetime.combine(today.replace(day=1), time.min, tzinfo=ZoneInfo(settings.timezone))


CYCLE_STALE_THRESHOLD_DAYS = 45
CYCLE_FALLBACK_DAYS = 30


def compute_totals(conn: sqlite3.Connection) -> dict:
    """Today, per-card cycle-to-date, and checking month-to-date. Includes pending.

    For credit cards, if last_statement_issue_date is missing or older than
    CYCLE_STALE_THRESHOLD_DAYS, the cycle is reported as a CYCLE_FALLBACK_DAYS
    rolling window with cycle_status='fallback_30d'.
    """
    today = _az_now().date()
    today_iso = today.isoformat()
    month_iso = _start_of_month_az().date().isoformat()

    row = conn.execute(
        "SELECT COUNT(*) AS n, COALESCE(SUM(amount), 0) AS s FROM transactions "
        "WHERE date >= ? AND amount > 0",
        (today_iso,),
    ).fetchone()
    today_total = {"txn_count": row["n"], "spend_usd": round(row["s"], 2)}

    credit_cards = []
    for card in conn.execute(
        """
        SELECT a.account_id, a.name,
               l.last_statement_issue_date, l.last_statement_balance,
               l.minimum_payment_amount, l.next_payment_due_date
          FROM accounts a
          JOIN account_liabilities l ON l.account_id = a.account_id
         WHERE a.type = 'credit'
        """
    ).fetchall():
        issue_str = card["last_statement_issue_date"]
        issue_date = datetime.fromisoformat(issue_str).date() if issue_str else None
        days_old = (today - issue_date).days if issue_date else None

        if days_old is None or days_old > CYCLE_STALE_THRESHOLD_DAYS:
            cycle_start_date = today - timedelta(days=CYCLE_FALLBACK_DAYS)
            cycle_status = "fallback_30d"
        else:
            cycle_start_date = issue_date + timedelta(days=1)
            cycle_status = "fresh"
        cycle_start_iso = cycle_start_date.isoformat()

        cyc = conn.execute(
            "SELECT COUNT(*) AS n, COALESCE(SUM(amount), 0) AS s FROM transactions "
            "WHERE account_id = ? AND date >= ? AND amount > 0",
            (card["account_id"], cycle_start_iso),
        ).fetchone()

        is_fresh = cycle_status == "fresh"
        credit_cards.append({
            "name": card["name"],
            "cycle_start": cycle_start_iso,
            "cycle_status": cycle_status,
            "txn_count": cyc["n"],
            "spend_usd": round(cyc["s"], 2),
            "last_statement_balance": card["last_statement_balance"] if is_fresh else None,
            "min_payment": card["minimum_payment_amount"] if is_fresh else None,
            "due_date": card["next_payment_due_date"] if is_fresh else None,
        })

    row = conn.execute(
        """
        SELECT COUNT(*) AS n, COALESCE(SUM(t.amount), 0) AS s
          FROM transactions t
          JOIN accounts a ON a.account_id = t.account_id
         WHERE a.type = 'depository' AND t.date >= ? AND t.amount > 0
        """,
        (month_iso,),
    ).fetchone()
    checking_mtd = {"txn_count": row["n"], "spend_usd": round(row["s"], 2)}

    return {
        "today": today_total,
        "credit_cards": credit_cards,
        "checking_mtd": checking_mtd,
    }


def categories_breakdown(conn: sqlite3.Connection, window_start_date: str) -> list[dict]:
    rows = conn.execute(
        """
        SELECT pfc_primary, COUNT(*) AS n, ROUND(SUM(amount), 2) AS s
          FROM transactions
         WHERE date >= ? AND amount > 0 AND pfc_primary IS NOT NULL
         GROUP BY pfc_primary
         ORDER BY s DESC
        """,
        (window_start_date,),
    ).fetchall()
    return [
        {"category": r["pfc_primary"], "txn_count": r["n"], "spend_usd": r["s"]}
        for r in rows
    ]


def fetch_window_transactions(conn: sqlite3.Connection, window_start_date: str) -> list[dict]:
    rows = conn.execute(
        """
        SELECT transaction_id, account_id, date, amount, merchant_name, name,
               pfc_primary, pfc_detailed, pending
          FROM transactions
         WHERE date >= ? AND amount > 0
         ORDER BY date DESC
        """,
        (window_start_date,),
    ).fetchall()
    return [dict(r) for r in rows]


def build_payload(
    conn: sqlite3.Connection,
    window_start: datetime,
    window_end: datetime,
) -> dict:
    win_date = window_start.date().isoformat()
    txns = fetch_window_transactions(conn, win_date)
    flagged = flag_anomalies(conn, txns, window_start_iso=window_start.isoformat())

    return {
        "environment": settings.plaid_env,
        "report_window": {
            "start": window_start.isoformat(),
            "end": window_end.isoformat(),
            "timezone": settings.timezone,
        },
        "totals": compute_totals(conn),
        "categories": categories_breakdown(conn, win_date),
        "flagged_transactions": flagged[:20],
        "recent_transactions": [
            {
                "date": t["date"],
                "merchant": t["merchant_name"] or t["name"],
                "amount": round(t["amount"], 2),
                "category": t["pfc_detailed"] or t["pfc_primary"],
                "pending": bool(t["pending"]),
            }
            for t in txns[:50]
        ],
        "transaction_count_in_window": len(txns),
    }


def summarize(payload: dict) -> str:
    """Send payload to Claude, return HTML body."""
    if not settings.anthropic_api_key:
        raise RuntimeError("ANTHROPIC_API_KEY missing in .env")

    client = Anthropic(api_key=settings.anthropic_api_key)
    user_msg = (
        "Here is the digest data as JSON:\n\n```json\n"
        + json.dumps(payload, indent=2)
        + "\n```\n\nWrite the HTML body now."
    )

    resp = client.messages.create(
        model=settings.anthropic_model,
        max_tokens=3000,
        system=[
            {
                "type": "text",
                "text": SYSTEM_PROMPT,
                "cache_control": {"type": "ephemeral"},
            }
        ],
        messages=[{"role": "user", "content": user_msg}],
    )

    log.info(
        "Claude usage: input=%d cache_read=%d cache_write=%d output=%d stop=%s",
        resp.usage.input_tokens,
        getattr(resp.usage, "cache_read_input_tokens", 0) or 0,
        getattr(resp.usage, "cache_creation_input_tokens", 0) or 0,
        resp.usage.output_tokens,
        resp.stop_reason,
    )

    return "".join(b.text for b in resp.content if hasattr(b, "text"))


def _cli() -> None:
    setup_logging()
    init_db()

    end = _az_now()
    start = end - timedelta(hours=24)
    log.info("Window: %s -> %s", start.isoformat(), end.isoformat())

    with connect() as conn:
        payload = build_payload(conn, start, end)

    log.info("Payload — today=%s ccs=%d checking_mtd=%s categories=%d flagged=%d txns=%d",
             payload["totals"]["today"],
             len(payload["totals"]["credit_cards"]),
             payload["totals"]["checking_mtd"],
             len(payload["categories"]),
             len(payload["flagged_transactions"]),
             payload["transaction_count_in_window"])

    log.info("Calling Claude (model=%s)...", settings.anthropic_model)
    html = summarize(payload)
    log.info("HTML body: %d chars", len(html))

    print()
    print("=" * 70)
    print("HTML OUTPUT")
    print("=" * 70)
    print(html)


if __name__ == "__main__":
    _cli()
