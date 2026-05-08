"""SQLite schema, connection, and migration runner.

The database lives at settings.db_path. Schema is managed by an in-process
migration runner — call init_db() at the top of any script that touches
the DB and it will create or upgrade the schema as needed.

Append new SQL to MIGRATIONS; never edit a migration that has shipped.
"""
from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from .config import settings

MIGRATIONS: list[str] = [
    # 1: initial schema
    """
    CREATE TABLE plaid_items (
        item_id TEXT PRIMARY KEY,
        institution_id TEXT NOT NULL,
        access_token_encrypted TEXT NOT NULL,
        cursor TEXT,
        linked_at TEXT NOT NULL,
        last_synced_at TEXT
    );

    CREATE TABLE accounts (
        account_id TEXT PRIMARY KEY,
        item_id TEXT NOT NULL REFERENCES plaid_items(item_id),
        name TEXT,
        official_name TEXT,
        type TEXT,
        subtype TEXT,
        mask TEXT,
        created_at TEXT NOT NULL
    );

    CREATE TABLE transactions (
        transaction_id TEXT PRIMARY KEY,
        account_id TEXT NOT NULL REFERENCES accounts(account_id),
        item_id TEXT NOT NULL,
        amount REAL NOT NULL,
        iso_currency_code TEXT,
        merchant_name TEXT,
        name TEXT,
        date TEXT NOT NULL,
        authorized_date TEXT,
        pending INTEGER NOT NULL DEFAULT 0,
        pfc_primary TEXT,
        pfc_detailed TEXT,
        pfc_confidence TEXT,
        payment_channel TEXT,
        location_city TEXT,
        location_region TEXT,
        raw_json TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE INDEX idx_txn_account_date ON transactions(account_id, date);
    CREATE INDEX idx_txn_date ON transactions(date);
    CREATE INDEX idx_txn_pending ON transactions(pending);

    CREATE TABLE account_liabilities (
        account_id TEXT PRIMARY KEY REFERENCES accounts(account_id),
        last_statement_issue_date TEXT,
        last_statement_balance REAL,
        next_payment_due_date TEXT,
        minimum_payment_amount REAL,
        last_payment_date TEXT,
        last_payment_amount REAL,
        apr_purchase REAL,
        updated_at TEXT NOT NULL
    );

    CREATE TABLE report_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sent_at TEXT NOT NULL,
        window_start TEXT NOT NULL,
        window_end TEXT NOT NULL,
        txn_count INTEGER NOT NULL,
        total_spend REAL NOT NULL,
        dry_run INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX idx_report_runs_sent_at ON report_runs(sent_at);
    """,
]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(settings.db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _current_version(conn: sqlite3.Connection) -> int:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    row = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
    return row[0] or 0


def init_db() -> int:
    """Create or upgrade the schema. Returns the resulting version."""
    with connect() as conn:
        version = _current_version(conn)
        for i, sql in enumerate(MIGRATIONS, start=1):
            if i <= version:
                continue
            conn.executescript(sql)
            conn.execute(
                "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                (i, _now_iso()),
            )
        return _current_version(conn)


def upsert_item_with_accounts(conn: sqlite3.Connection, item: dict) -> None:
    """Insert/update a Plaid Item and its accounts. `item` matches the dict
    shape produced by setup_link.py:link_sandbox()."""
    conn.execute(
        """
        INSERT INTO plaid_items
          (item_id, institution_id, access_token_encrypted, linked_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(item_id) DO UPDATE SET
          institution_id = excluded.institution_id,
          access_token_encrypted = excluded.access_token_encrypted
        """,
        (
            item["item_id"],
            item["institution_id"],
            item["access_token_encrypted"],
            item["linked_at"],
        ),
    )
    now = _now_iso()
    for acc in item.get("accounts", []):
        conn.execute(
            """
            INSERT INTO accounts
              (account_id, item_id, name, official_name, type, subtype, mask, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(account_id) DO UPDATE SET
              name = excluded.name,
              official_name = excluded.official_name,
              type = excluded.type,
              subtype = excluded.subtype,
              mask = excluded.mask
            """,
            (
                acc["account_id"],
                item["item_id"],
                acc.get("name"),
                acc.get("official_name"),
                acc.get("type"),
                acc.get("subtype"),
                acc.get("mask"),
                now,
            ),
        )


def import_tokens_file(path: Path) -> tuple[int, int]:
    """One-time bootstrap: import data/access_tokens.json (Step 2 storage)
    into the DB. Idempotent — safe to re-run."""
    if not path.exists():
        return 0, 0
    items = json.loads(path.read_text(encoding="utf-8"))
    n_items = 0
    n_accounts = 0
    with connect() as conn:
        for item in items:
            upsert_item_with_accounts(conn, item)
            n_items += 1
            n_accounts += len(item.get("accounts", []))
    return n_items, n_accounts


def _cli() -> None:
    from .logging_setup import setup_logging

    setup_logging()
    log = logging.getLogger("db")

    version = init_db()
    log.info("Schema version: %d", version)

    legacy = settings.data_dir / "access_tokens.json"
    n_items, n_accounts = import_tokens_file(legacy)
    if n_items or legacy.exists():
        log.info("Imported %d items, %d accounts from %s", n_items, n_accounts, legacy)

    with connect() as conn:
        items = conn.execute("SELECT COUNT(*) FROM plaid_items").fetchone()[0]
        accounts = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
        txns = conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
    log.info("DB totals - items=%d accounts=%d transactions=%d", items, accounts, txns)
    log.info("DB path: %s", settings.db_path)


if __name__ == "__main__":
    _cli()
