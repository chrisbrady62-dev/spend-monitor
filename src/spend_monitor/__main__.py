"""Smoke check: confirms the package imports, .env loads, and logging works.

Run with:  uv run python -m spend_monitor
"""
import logging

from .config import settings
from .logging_setup import setup_logging


def main() -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    setup_logging()
    log = logging.getLogger("spend_monitor")
    log.info("skeleton OK")
    log.info("plaid_env=%s  timezone=%s", settings.plaid_env, settings.timezone)
    log.info("db_path=%s", settings.db_path)
    log.info("log_dir=%s", settings.log_dir)
    log.info(
        "secrets present: plaid=%s anthropic=%s resend=%s fernet=%s",
        bool(settings.plaid_client_id and settings.plaid_secret),
        bool(settings.anthropic_api_key),
        bool(settings.resend_api_key),
        bool(settings.fernet_key),
    )


if __name__ == "__main__":
    main()
