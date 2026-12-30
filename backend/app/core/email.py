"""Pluggable async email delivery transport (Resend HTTPS API, SMTP fallback, console/disabled)
and safe responsive HTML + plain-text email templates for ScholarPal.
"""

from __future__ import annotations

import asyncio
import logging
import smtplib
import ssl
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr
from typing import Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx

from app.core.config import settings
from app.core.email_templates import (
    EMAIL_THEME,
    EmailCallout,
    EmailSection,
    build_safe_app_url,
    format_first_name_greeting,
    render_email_template,
    sanitize_email_url,
)

__all__ = [
    "EMAIL_THEME",
    "EmailCallout",
    "EmailDeliveryError",
    "EmailMessagePayload",
    "EmailSection",
    "EmailSendResult",
    "build_safe_app_url",
    "format_first_name_greeting",
    "format_myt_datetime",
    "render_email_template",
    "sanitize_email_url",
    "send_email",
    "send_password_reset_email",
]

logger = logging.getLogger("scholarpal.email")

MYT_ZONE = ZoneInfo("Asia/Kuala_Lumpur")


class EmailDeliveryError(RuntimeError):
    """Raised when an email provider fails to deliver a message."""


@dataclass(slots=True)
class EmailMessagePayload:
    to_email: str
    subject: str
    text_body: str
    html_body: str
    idempotency_key: str | None = None
    headers: dict[str, str] | None = None
    reply_to: str | None = None
    tags: list[dict[str, str]] | None = None


@dataclass(slots=True)
class EmailSendResult:
    provider: str
    status: Literal["sent", "skipped"]
    message_id: str | None = None


def format_myt_datetime(value: datetime | str | None, *, fallback: str = "TBD") -> str:
    """Format a datetime or ISO string cleanly in Malaysia Time (Asia/Kuala_Lumpur)."""
    if value is None:
        return fallback
    dt: datetime
    if isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            return fallback
        try:
            dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
        except ValueError:
            return fallback
    else:
        dt = value
    aware = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    return aware.astimezone(MYT_ZONE).strftime("%d %b %Y, %I:%M %p MYT")


def _format_from_header() -> str:
    addr = settings.resolved_email_from
    if "<" in addr and ">" in addr:
        return addr
    name = (settings.EMAIL_FROM_NAME or "").strip().replace("\r", "").replace("\n", "")
    return f"{name} <{addr}>" if name else addr


def _extract_sender_domain(from_header: str) -> str:
    _, email_addr = parseaddr(from_header)
    if "@" in email_addr:
        domain = email_addr.rsplit("@", 1)[1].strip()
        if domain:
            return domain
    host = (settings.SMTP_HOST or "").strip()
    return host or "scholarpal.local"


async def _send_via_resend(
    payload: EmailMessagePayload,
    *,
    timeout: float,
) -> EmailSendResult:
    api_key = settings.resolved_resend_api_key
    if not api_key:
        raise EmailDeliveryError("RESEND_API_KEY is not configured.")

    base_url = (settings.RESEND_API_BASE_URL or "").strip()
    parsed_base = urlsplit(base_url)
    if parsed_base.scheme.lower() != "https" or not parsed_base.netloc:
        raise EmailDeliveryError("RESEND_API_BASE_URL must use https:// with a valid host.")

    endpoint = f"{base_url.rstrip('/')}/emails"
    req_headers: dict[str, str] = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    if payload.idempotency_key:
        req_headers["Idempotency-Key"] = payload.idempotency_key[:256]

    body: dict[str, object] = {
        "from": _format_from_header(),
        "to": [payload.to_email],
        "subject": payload.subject,
        "html": payload.html_body,
        "text": payload.text_body,
    }
    reply_to = (payload.reply_to or settings.EMAIL_REPLY_TO or "").strip()
    if reply_to:
        body["reply_to"] = reply_to
    merged_headers = dict(payload.headers or {})
    if not any(k.lower() == "auto-submitted" for k in merged_headers):
        merged_headers["Auto-Submitted"] = "auto-generated"
    body["headers"] = merged_headers
    if payload.tags:
        body["tags"] = payload.tags

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(endpoint, json=body, headers=req_headers)
    except httpx.HTTPError as err:
        raise EmailDeliveryError(f"Resend network error: {type(err).__name__}") from err

    if resp.status_code not in (200, 201):
        detail = ""
        try:
            err_json = resp.json()
            if isinstance(err_json, dict):
                detail = str(err_json.get("message") or err_json.get("name") or "")[:200]
        except ValueError:
            detail = resp.text[:200]
        raise EmailDeliveryError(f"Resend API returned HTTP {resp.status_code}: {detail}".strip())

    message_id: str | None = None
    try:
        data = resp.json()
        if isinstance(data, dict) and data.get("id"):
            message_id = str(data["id"])
    except ValueError:
        pass
    return EmailSendResult(provider="resend", status="sent", message_id=message_id)


def _send_smtp_sync(payload: EmailMessagePayload, *, timeout: float) -> EmailSendResult:
    host = (settings.SMTP_HOST or "").strip()
    if not host:
        raise EmailDeliveryError("SMTP_HOST is not configured.")
    port = int(settings.SMTP_PORT)
    if port == 25:
        raise EmailDeliveryError(
            "SMTP port 25 is disallowed; configure port 587 (STARTTLS) or 465 (SMTPS)."
        )

    from_header = _format_from_header()
    msg = EmailMessage()
    msg["From"] = from_header
    msg["To"] = payload.to_email
    msg["Subject"] = payload.subject
    reply_to = (payload.reply_to or settings.EMAIL_REPLY_TO or "").strip()
    if reply_to:
        msg["Reply-To"] = reply_to

    seen_headers: set[str] = set()
    for key, value in (payload.headers or {}).items():
        clean_key = key.replace("\r", "").replace("\n", "").strip()
        clean_val = str(value).replace("\r", "").replace("\n", "").strip()
        if clean_key and clean_val:
            msg[clean_key] = clean_val
            seen_headers.add(clean_key.lower())

    if "date" not in seen_headers:
        msg["Date"] = formatdate(localtime=False)
    if "message-id" not in seen_headers:
        msg["Message-ID"] = make_msgid(domain=_extract_sender_domain(from_header))
    if "auto-submitted" not in seen_headers:
        msg["Auto-Submitted"] = "auto-generated"

    msg.set_content(payload.text_body)
    msg.add_alternative(payload.html_body, subtype="html")

    ssl_context = ssl.create_default_context()
    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=timeout, context=ssl_context) as server:
                if settings.SMTP_USER and settings.SMTP_PASSWORD:
                    server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
                server.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=timeout) as server:
                if settings.SMTP_USE_TLS:
                    server.ehlo()
                    server.starttls(context=ssl_context)
                    server.ehlo()
                if settings.SMTP_USER and settings.SMTP_PASSWORD:
                    server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
                server.send_message(msg)
    except Exception as err:
        raise EmailDeliveryError(f"SMTP send failed ({type(err).__name__}): {err}") from err

    return EmailSendResult(
        provider="smtp",
        status="sent",
        message_id=f"smtp-{uuid.uuid4().hex[:12]}",
    )


async def send_email(
    payload: EmailMessagePayload,
    *,
    timeout: float | None = None,
) -> EmailSendResult:
    """Send an email via the configured transport (`resend`, `smtp`, `console`, `disabled`)."""
    provider = settings.resolved_email_provider
    effective_timeout = float(timeout if timeout is not None else settings.EMAIL_TIMEOUT_SECONDS)

    if provider == "disabled":
        logger.warning(
            "Email delivery disabled (no Resend/SMTP configured); skipping subject=%r",
            payload.subject,
        )
        return EmailSendResult(provider="disabled", status="skipped", message_id=None)

    if provider == "console":
        msg_id = f"console-{uuid.uuid4().hex[:12]}"
        logger.info(
            "Email [console] id=%s to=%s subject=%r idempotency_key=%s",
            msg_id,
            payload.to_email,
            payload.subject,
            payload.idempotency_key or "-",
        )
        return EmailSendResult(provider="console", status="sent", message_id=msg_id)

    if provider == "resend":
        return await _send_via_resend(payload, timeout=effective_timeout)

    if provider == "smtp":
        return await asyncio.wait_for(
            asyncio.to_thread(_send_smtp_sync, payload, timeout=effective_timeout),
            timeout=effective_timeout + 2.0,
        )

    raise EmailDeliveryError(f"Unsupported EMAIL_PROVIDER '{provider}'.")


async def send_password_reset_email(
    to_email: str,
    reset_url: str,
    *,
    recipient_name: str | None = None,
) -> EmailSendResult:
    """
    Send a password reset email through the configured pluggable provider.
    Never logs the reset token or raw URL.
    """
    expire_minutes = settings.PASSWORD_RESET_EXPIRE_MINUTES
    subject = "Reset your ScholarPal password"
    html_body, text_body = render_email_template(
        eyebrow="Account Security",
        title="Reset your password",
        preheader=(
            "Choose a new password for your ScholarPal account. "
            f"This secure link expires in {expire_minutes} minutes."
        ),
        greeting=format_first_name_greeting(recipient_name),
        intro=(
            "We received a request to reset the password associated with your ScholarPal "
            "account. If you made this request, use the button below to choose a new password."
        ),
        callout=EmailCallout(
            label="Link expiration",
            value=f"{expire_minutes} minutes",
            detail=(
                "This secure link can only be used once. For your protection, please "
                "complete the reset process before it expires."
            ),
            tone="gold",
            icon="clock",
        ),
        cta_label="Reset my password",
        cta_url=reset_url,
        show_cta_fallback_url=True,
        security_note_title="Didn't request a password reset?",
        security_note_body=(
            "You can safely ignore this email. Your password will remain unchanged "
            "unless you complete the password reset process."
        ),
    )
    return await send_email(
        EmailMessagePayload(
            to_email=to_email,
            subject=subject,
            text_body=text_body,
            html_body=html_body,
        ),
        timeout=settings.EMAIL_INLINE_TIMEOUT_SECONDS,
    )
