from __future__ import annotations

import asyncio
import logging
import smtplib
from email.message import EmailMessage

from app.core.config import settings

logger = logging.getLogger("scholarpal.email")


def _send_smtp_sync(to_email: str, subject: str, body: str) -> None:
    msg = EmailMessage()
    msg["From"] = settings.SMTP_FROM_EMAIL
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content(body)

    with smtplib.SMTP(settings.SMTP_HOST or "", settings.SMTP_PORT, timeout=10) as server:
        if settings.SMTP_USE_TLS:
            server.starttls()
        if settings.SMTP_USER and settings.SMTP_PASSWORD:
            server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
        server.send_message(msg)


async def send_password_reset_email(to_email: str, reset_url: str) -> None:
    """
    Send a password reset email via SMTP when configured.
    When SMTP_HOST is unset, password recovery delivery is disabled and no token
    or reset URL is logged.
    """
    if not settings.SMTP_HOST:
        logger.warning("SMTP_HOST is not configured; password reset delivery is disabled.")
        return

    subject = "Reset your ScholarPal password"
    body = (
        "We received a request to reset your ScholarPal password.\n\n"
        "Reset your password using this link "
        f"(valid for {settings.PASSWORD_RESET_EXPIRE_MINUTES} minutes):\n"
        f"{reset_url}\n\n"
        "If you did not request a password reset, you can safely ignore this email."
    )
    try:
        await asyncio.to_thread(_send_smtp_sync, to_email, subject, body)
    except Exception:
        logger.exception("Failed to send password reset email via SMTP.")
