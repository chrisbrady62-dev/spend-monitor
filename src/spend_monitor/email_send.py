"""Thin Resend wrapper. One function: send_html_email().

CLI: `uv run python -m spend_monitor.email_send` sends a hardcoded test
email to settings.digest_to. Use this to confirm Resend creds work
before wiring it into send_report.py.
"""
from __future__ import annotations

import logging

import resend

from .config import settings
from .logging_setup import setup_logging

log = logging.getLogger("email_send")


def send_html_email(
    subject: str,
    html: str,
    *,
    to: str | None = None,
    from_addr: str | None = None,
) -> str:
    """Send one HTML email. Returns the Resend message id."""
    if not settings.resend_api_key:
        raise RuntimeError("RESEND_API_KEY missing in .env")

    resend.api_key = settings.resend_api_key
    params = {
        "from": from_addr or settings.resend_from,
        "to": [to or settings.digest_to],
        "subject": subject,
        "html": html,
    }
    resp = resend.Emails.send(params)
    msg_id = resp.get("id") if isinstance(resp, dict) else getattr(resp, "id", None)
    log.info("Sent: id=%s from=%s to=%s subject=%r", msg_id, params["from"], params["to"], subject)
    return msg_id


def _cli() -> None:
    setup_logging()
    html = """
    <div style="font-family:-apple-system,Segoe UI,sans-serif;max-width:600px;padding:20px;">
      <h2 style="margin-top:0;">spend-monitor email test</h2>
      <p>If you're reading this in your inbox, Resend is wired up correctly and Step 6 is verified.</p>
      <p style="color:#666;font-size:12px;margin-top:20px;">
        Sent from <code>spend_monitor.email_send</code> CLI test.
      </p>
    </div>
    """
    msg_id = send_html_email("spend-monitor email test", html)
    log.info("Done. Message id: %s", msg_id)


if __name__ == "__main__":
    _cli()
