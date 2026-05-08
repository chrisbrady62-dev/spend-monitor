"""One-time account linking script.

- Sandbox (PLAID_ENV=sandbox): uses /sandbox/public_token/create shortcut
  (no browser). Pass --institution to pick a sandbox institution_id.
- Production (PLAID_ENV=production): spins up a localhost server and
  opens Plaid Link in your default browser. Log in, the script captures
  the access token, encrypts it, and stores it in SQLite.

Re-running for a new institution: append-only — each run links one Item.
Re-linking the same Item replaces the access token in place.

Run with:
  uv run python setup_link.py
  uv run python setup_link.py --institution ins_109508    # sandbox only
  uv run python setup_link.py --port 5174                 # override Link port
"""
from __future__ import annotations

import argparse
import logging
from datetime import datetime, timezone

from spend_monitor.config import settings
from spend_monitor.crypto import encrypt
from spend_monitor.db import connect, init_db, upsert_item_with_accounts
from spend_monitor.link_browser import link_via_browser
from spend_monitor.logging_setup import setup_logging
from spend_monitor.plaid_client import (
    create_link_token,
    exchange_public_token,
    list_accounts,
    sandbox_create_public_token,
)

log = logging.getLogger("setup_link")


def _build_item(institution_id: str, public_token: str) -> dict:
    log.info("Exchanging public token for access token...")
    access_token, item_id = exchange_public_token(public_token)

    log.info("Listing accounts on the new Item...")
    accounts = list_accounts(access_token)

    return {
        "item_id": item_id,
        "institution_id": institution_id,
        "linked_at": datetime.now(timezone.utc).isoformat(),
        "access_token_encrypted": encrypt(access_token),
        "accounts": [
            {
                "account_id": a["account_id"],
                "name": a.get("name"),
                "official_name": a.get("official_name"),
                "type": str(a.get("type")),
                "subtype": str(a.get("subtype")) if a.get("subtype") else None,
                "mask": a.get("mask"),
            }
            for a in accounts
        ],
    }


def link_sandbox(institution_id: str) -> dict:
    log.info("Sandbox link, institution_id=%s", institution_id)
    public_token = sandbox_create_public_token(institution_id)
    return _build_item(institution_id, public_token)


def link_production(port: int) -> dict:
    log.info("Production link via browser flow")
    log.info("Creating Plaid link_token...")
    link_token = create_link_token()
    public_token, metadata = link_via_browser(link_token, port=port)
    institution = metadata.get("institution") or {}
    institution_id = institution.get("institution_id") or "unknown"
    institution_name = institution.get("name") or institution_id
    log.info("Link succeeded for institution: %s (%s)", institution_name, institution_id)
    return _build_item(institution_id, public_token)


def main() -> None:
    parser = argparse.ArgumentParser(description="Link a Plaid Item.")
    parser.add_argument(
        "--institution",
        default="ins_109508",
        help="Sandbox institution_id (default: ins_109508). Ignored in production.",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=5174,
        help="Localhost port for the production Plaid Link flow (default: 5174).",
    )
    args = parser.parse_args()

    setup_logging()
    init_db()

    log.info("Plaid env=%s", settings.plaid_env)
    if settings.plaid_env == "sandbox":
        item = link_sandbox(args.institution)
    elif settings.plaid_env == "production":
        item = link_production(args.port)
    else:
        raise RuntimeError(f"Unsupported PLAID_ENV: {settings.plaid_env}")

    with connect() as conn:
        upsert_item_with_accounts(conn, item)

    log.info("Stored encrypted access token for item_id=%s", item["item_id"])
    log.info("Accounts linked (%d):", len(item["accounts"]))
    for a in item["accounts"]:
        log.info("  - %s (%s/%s) mask=%s", a["name"], a["type"], a["subtype"], a["mask"])
    log.info("Saved to %s", settings.db_path)


if __name__ == "__main__":
    main()
