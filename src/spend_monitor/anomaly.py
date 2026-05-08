"""Pre-computed anomaly flags for the digest.

Three flag types:
  - large_amount: amount > LARGE_PURCHASE_THRESHOLD_USD
  - new_merchant: this merchant has no transactions ingested before window_start
  - possible_duplicate: another txn for same merchant + same amount within +/- 1 day
"""
from __future__ import annotations

import sqlite3

from .config import settings


def flag_anomalies(
    conn: sqlite3.Connection,
    transactions: list[dict],
    window_start_iso: str,
) -> list[dict]:
    """Returns flagged transactions only (one entry per txn that has >=1 flag)."""
    threshold = settings.large_purchase_threshold_usd
    out: list[dict] = []

    for t in transactions:
        merchant = t.get("merchant_name") or t.get("name") or "(unknown)"
        amount = float(t["amount"])
        flags: list[dict] = []

        if amount > threshold:
            flags.append({
                "type": "large_amount",
                "detail": f"${amount:.2f} exceeds ${threshold:.0f} threshold",
            })

        prior = conn.execute(
            "SELECT COUNT(*) FROM transactions "
            "WHERE COALESCE(merchant_name, name) = ? AND created_at < ?",
            (merchant, window_start_iso),
        ).fetchone()[0]
        if prior == 0:
            flags.append({
                "type": "new_merchant",
                "detail": f"first transaction with '{merchant}'",
            })

        dup = conn.execute(
            """
            SELECT COUNT(*) FROM transactions
             WHERE transaction_id != ?
               AND COALESCE(merchant_name, name) = ?
               AND ABS(amount - ?) < 0.01
               AND date BETWEEN date(?, '-1 day') AND date(?, '+1 day')
            """,
            (t["transaction_id"], merchant, amount, t["date"], t["date"]),
        ).fetchone()[0]
        if dup > 0:
            flags.append({
                "type": "possible_duplicate",
                "detail": f"another '{merchant}' charge for ${amount:.2f} within 24h",
            })

        if flags:
            out.append({
                "transaction_id": t["transaction_id"],
                "merchant": merchant,
                "amount": round(amount, 2),
                "date": t["date"],
                "flags": flags,
            })

    out.sort(key=lambda x: x["amount"], reverse=True)
    return out
