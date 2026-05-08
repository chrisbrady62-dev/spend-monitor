"""Incremental Plaid transaction pull + liabilities refresh.

Idempotent. Designed to run on a 2-hour cron via Windows Task Scheduler.

For each linked Plaid Item:
  1. Loop /transactions/sync from the persisted cursor until has_more=False.
     - `added` and `modified` rows are upserted into transactions.
     - `removed` rows are deleted (this is how Plaid signals a pending
       transaction that has now posted under a new id).
  2. Refresh credit-card statement-cycle data via /liabilities/get into
     account_liabilities. Institutions that don't support liabilities are
     logged at WARN and skipped.

Run with:  uv run python pull_transactions.py
"""
from __future__ import annotations

import json
import logging
import sqlite3
from datetime import date, datetime, timezone
from typing import Any

from spend_monitor.config import settings
from spend_monitor.crypto import decrypt
from spend_monitor.db import connect, init_db
from spend_monitor.logging_setup import setup_logging
from spend_monitor.plaid_client import (
    PlaidApiException,
    liabilities_get,
    transactions_sync,
)

log = logging.getLogger("pull_transactions")


def _json_default(o: Any) -> str:
    if isinstance(o, (date, datetime)):
        return o.isoformat()
    return str(o)


def _upsert_txn(conn: sqlite3.Connection, item_id: str, t: dict) -> None:
    pfc = t.get("personal_finance_category") or {}
    loc = t.get("location") or {}
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        """
        INSERT INTO transactions (
            transaction_id, account_id, item_id, amount, iso_currency_code,
            merchant_name, name, date, authorized_date, pending,
            pfc_primary, pfc_detailed, pfc_confidence,
            payment_channel, location_city, location_region,
            raw_json, created_at, updated_at
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(transaction_id) DO UPDATE SET
            amount = excluded.amount,
            merchant_name = excluded.merchant_name,
            name = excluded.name,
            date = excluded.date,
            authorized_date = excluded.authorized_date,
            pending = excluded.pending,
            pfc_primary = excluded.pfc_primary,
            pfc_detailed = excluded.pfc_detailed,
            pfc_confidence = excluded.pfc_confidence,
            payment_channel = excluded.payment_channel,
            location_city = excluded.location_city,
            location_region = excluded.location_region,
            raw_json = excluded.raw_json,
            updated_at = excluded.updated_at
        """,
        (
            t["transaction_id"],
            t["account_id"],
            item_id,
            float(t["amount"]),
            t.get("iso_currency_code"),
            t.get("merchant_name"),
            t.get("name"),
            str(t["date"]),
            str(t["authorized_date"]) if t.get("authorized_date") else None,
            1 if t.get("pending") else 0,
            pfc.get("primary"),
            pfc.get("detailed"),
            pfc.get("confidence_level"),
            t.get("payment_channel"),
            loc.get("city"),
            loc.get("region"),
            json.dumps(t, default=_json_default),
            now,
            now,
        ),
    )


def sync_item(conn: sqlite3.Connection, item_row: sqlite3.Row) -> dict:
    access_token = decrypt(item_row["access_token_encrypted"])
    cursor: str | None = item_row["cursor"]
    item_id: str = item_row["item_id"]

    counts = {"added": 0, "modified": 0, "removed": 0, "pages": 0}

    while True:
        resp = transactions_sync(access_token, cursor)
        counts["pages"] += 1

        for t in resp.get("added") or []:
            _upsert_txn(conn, item_id, t)
            counts["added"] += 1
        for t in resp.get("modified") or []:
            _upsert_txn(conn, item_id, t)
            counts["modified"] += 1
        for r in resp.get("removed") or []:
            conn.execute(
                "DELETE FROM transactions WHERE transaction_id = ?",
                (r["transaction_id"],),
            )
            counts["removed"] += 1

        cursor = resp.get("next_cursor") or cursor
        if not resp.get("has_more"):
            break

    conn.execute(
        "UPDATE plaid_items SET cursor = ?, last_synced_at = ? WHERE item_id = ?",
        (cursor, datetime.now(timezone.utc).isoformat(), item_id),
    )
    return counts


def refresh_liabilities(conn: sqlite3.Connection, item_row: sqlite3.Row) -> int:
    access_token = decrypt(item_row["access_token_encrypted"])
    try:
        resp = liabilities_get(access_token)
    except PlaidApiException as e:
        log.warning(
            "liabilities_get failed for item=%s (institution likely unsupported): %s",
            item_row["item_id"],
            e.body if hasattr(e, "body") else e,
        )
        return 0

    creds = (resp.get("liabilities") or {}).get("credit") or []
    now = datetime.now(timezone.utc).isoformat()
    n = 0
    for c in creds:
        apr_purchase: float | None = None
        for apr in c.get("aprs") or []:
            if apr.get("apr_type") == "purchase_apr" and apr.get("apr_percentage") is not None:
                apr_purchase = float(apr["apr_percentage"])
                break

        conn.execute(
            """
            INSERT INTO account_liabilities (
                account_id, last_statement_issue_date, last_statement_balance,
                next_payment_due_date, minimum_payment_amount,
                last_payment_date, last_payment_amount,
                apr_purchase, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?)
            ON CONFLICT(account_id) DO UPDATE SET
                last_statement_issue_date = excluded.last_statement_issue_date,
                last_statement_balance = excluded.last_statement_balance,
                next_payment_due_date = excluded.next_payment_due_date,
                minimum_payment_amount = excluded.minimum_payment_amount,
                last_payment_date = excluded.last_payment_date,
                last_payment_amount = excluded.last_payment_amount,
                apr_purchase = excluded.apr_purchase,
                updated_at = excluded.updated_at
            """,
            (
                c["account_id"],
                str(c["last_statement_issue_date"]) if c.get("last_statement_issue_date") else None,
                float(c["last_statement_balance"]) if c.get("last_statement_balance") is not None else None,
                str(c["next_payment_due_date"]) if c.get("next_payment_due_date") else None,
                float(c["minimum_payment_amount"]) if c.get("minimum_payment_amount") is not None else None,
                str(c["last_payment_date"]) if c.get("last_payment_date") else None,
                float(c["last_payment_amount"]) if c.get("last_payment_amount") is not None else None,
                apr_purchase,
                now,
            ),
        )
        n += 1
    return n


def main() -> None:
    setup_logging()
    init_db()

    log.info("Starting pull (env=%s)", settings.plaid_env)

    with connect() as conn:
        items = list(conn.execute("SELECT * FROM plaid_items"))
        if not items:
            log.warning("No linked items in DB. Run setup_link.py first.")
            return

        for item in items:
            log.info(
                "Syncing item=%s institution=%s (cursor=%s)",
                item["item_id"],
                item["institution_id"],
                "set" if item["cursor"] else "none (first sync)",
            )
            try:
                c = sync_item(conn, item)
                log.info(
                    "  added=%d modified=%d removed=%d pages=%d",
                    c["added"], c["modified"], c["removed"], c["pages"],
                )
            except PlaidApiException as e:
                log.error(
                    "transactions_sync failed for item=%s: %s",
                    item["item_id"], e.body if hasattr(e, "body") else e,
                )
                continue

            n_liab = refresh_liabilities(conn, item)
            log.info("  liabilities refreshed: %d credit accounts", n_liab)

        total = conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
        pending = conn.execute("SELECT COUNT(*) FROM transactions WHERE pending = 1").fetchone()[0]
        log.info("Done. transactions=%d (pending=%d)", total, pending)


if __name__ == "__main__":
    main()
