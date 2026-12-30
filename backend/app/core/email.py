"""Pluggable async email delivery transport (Resend HTTPS API, SMTP fallback, console/disabled)
and safe responsive HTML + plain-text email templates for ScholarPal.
"""

from __future__ import annotations

import asyncio
import html
import logging
import smtplib
import ssl
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr
from typing import Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx

from app.core.config import settings
from app.core.url_safety import is_safe_public_http_url

logger = logging.getLogger("scholarpal.email")

MYT_ZONE = ZoneInfo("Asia/Kuala_Lumpur")


class EmailDeliveryError(RuntimeError):
    """Raised when an email provider fails to deliver a message."""


@dataclass(slots=True)
class EmailSection:
    heading: str | None = None
    lines: list[str] = field(default_factory=list)
    badge: str | None = None
    link_label: str | None = None
    link_url: str | None = None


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


def build_safe_app_url(path: str) -> str:
    """Build an absolute URL anchored strictly to `FRONTEND_BASE_URL` (blocks open redirects)."""
    base = (settings.FRONTEND_BASE_URL or "http://localhost:5173").strip().rstrip("/")
    cleaned = (path or "/").strip()
    if not cleaned.startswith("/") or cleaned.startswith("//"):
        cleaned = "/"
    return f"{base}{cleaned}"


def sanitize_email_url(url: str | None, *, allow_app_origin: bool = True) -> str | None:
    """Validate that an email link is either a safe relative app URL or public HTTP(S) URL."""
    if not url or not isinstance(url, str):
        return None
    cleaned = url.strip()
    if not cleaned:
        return None
    if cleaned.startswith("/") and not cleaned.startswith("//"):
        return build_safe_app_url(cleaned)
    try:
        parsed = urlsplit(cleaned)
    except ValueError:
        return None
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return None
    if allow_app_origin:
        base_parsed = urlsplit((settings.FRONTEND_BASE_URL or "").strip())
        if (
            base_parsed.scheme.lower() == parsed.scheme.lower()
            and base_parsed.netloc.lower() == parsed.netloc.lower()
        ):
            return cleaned
    if is_safe_public_http_url(cleaned, resolve_dns=False):
        return cleaned
    return None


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


def render_email_template(
    *,
    title: str,
    intro: str,
    greeting: str | None = None,
    preheader: str | None = None,
    sections: list[EmailSection] | None = None,
    cta_label: str | None = None,
    cta_url: str | None = None,
    show_cta_fallback_url: bool = False,
    footer_note: str | None = None,
    portal_disclaimer: bool = False,
    unsubscribe_url: str | None = None,
    preferences_url: str | None = None,
) -> tuple[str, str]:
    """
    Render an HTML-escaped, responsive multipart email (HTML + plain text)
    matching ScholarPal's clean light aesthetic.
    """
    esc = lambda value: html.escape(str(value), quote=True)  # noqa: E731
    safe_cta_url = sanitize_email_url(cta_url)
    safe_unsub_url = sanitize_email_url(unsubscribe_url)
    safe_prefs_url = sanitize_email_url(preferences_url)

    # Plain-text body
    text_parts: list[str] = ["ScholarPal", "=" * 40, "", title, ""]
    if greeting:
        text_parts.append(greeting)
        text_parts.append("")
    text_parts.append(intro)
    text_parts.append("")

    for sec in sections or []:
        if sec.heading:
            badge_str = f" [{sec.badge}]" if sec.badge else ""
            text_parts.append(f"• {sec.heading}{badge_str}")
        for line in sec.lines:
            text_parts.append(f"  - {line}")
        sec_url = sanitize_email_url(sec.link_url)
        if sec.link_label and sec_url:
            text_parts.append(f"  {sec.link_label}: {sec_url}")
        text_parts.append("")

    if cta_label and safe_cta_url:
        text_parts.append(f"{cta_label}: {safe_cta_url}")
        text_parts.append("")

    if portal_disclaimer:
        text_parts.append(
            "Reminder: Submit your application directly on the official scholarship provider's "
            "portal. ScholarPal never submits applications on your behalf."
        )
        text_parts.append("")

    if footer_note:
        text_parts.append(footer_note)
        text_parts.append("")

    if safe_prefs_url:
        text_parts.append(f"Manage email preferences: {safe_prefs_url}")
    if safe_unsub_url:
        text_parts.append(f"Unsubscribe from these emails: {safe_unsub_url}")

    text_body = "\n".join(text_parts).strip() + "\n"

    # HTML body
    section_blocks: list[str] = []
    for sec in sections or []:
        parts: list[str] = []
        if sec.heading:
            badge_html = (
                f' <span style="display:inline-block;margin-left:6px;padding:2px 8px;'
                f"border-radius:999px;background:#fef3c7;color:#92400e;font-size:11px;"
                f'font-weight:600;">{esc(sec.badge)}</span>'
                if sec.badge
                else ""
            )
            parts.append(
                f'<div style="font-size:15px;font-weight:600;color:#1c1917;'
                f'margin:0 0 6px 0;">{esc(sec.heading)}{badge_html}</div>'
            )
        if sec.lines:
            items_html = "".join(
                f'<li style="margin:0 0 4px 0;color:#44403c;font-size:14px;line-height:1.5;">'
                f"{esc(line)}</li>"
                for line in sec.lines
            )
            parts.append(f'<ul style="margin:4px 0 0 18px;padding:0;">{items_html}</ul>')
        sec_url = sanitize_email_url(sec.link_url)
        if sec.link_label and sec_url:
            parts.append(
                f'<div style="margin-top:8px;">'
                f'<a href="{esc(sec_url)}" style="color:#b45309;font-size:13px;'
                f'font-weight:600;text-decoration:underline;">{esc(sec.link_label)} &rarr;</a>'
                f"</div>"
            )
        section_blocks.append(
            '<div style="background:#faf9f6;border:1px solid #e7e2d8;border-radius:10px;'
            'padding:14px 16px;margin:0 0 12px 0;">' + "".join(parts) + "</div>"
        )

    cta_html = ""
    if cta_label and safe_cta_url:
        fallback_url_html = (
            '<p style="margin:10px 0 0 0;font-size:12px;color:#57534e;line-height:1.5;'
            'word-break:break-all;">'
            "Or copy and paste this link into your browser:<br />"
            f'<a href="{esc(safe_cta_url)}" style="color:#b45309;text-decoration:underline;">'
            f"{esc(safe_cta_url)}</a></p>"
            if show_cta_fallback_url
            else ""
        )
        cta_html = (
            '<div style="margin:22px 0 18px 0;">'
            f'<a href="{esc(safe_cta_url)}" style="display:inline-block;background:#1c1917;'
            "color:#ffffff;text-decoration:none;font-weight:600;font-size:14px;"
            'padding:11px 20px;border-radius:8px;">'
            f"{esc(cta_label)}</a>{fallback_url_html}</div>"
        )

    disclaimer_html = ""
    if portal_disclaimer:
        disclaimer_html = (
            '<div style="background:#fffbeb;border:1px solid #fde68a;border-radius:8px;'
            'padding:12px 14px;margin:16px 0;font-size:13px;color:#78350f;line-height:1.5;">'
            "<strong>Official Portal Reminder:</strong> Submit your application directly on "
            "the scholarship provider&#39;s official portal. ScholarPal never submits "
            "applications on your behalf."
            "</div>"
        )

    greeting_html = (
        f'<p style="margin:0 0 12px 0;font-size:15px;color:#1c1917;line-height:1.6;">'
        f"{esc(greeting)}</p>"
        if greeting
        else ""
    )
    footer_note_html = (
        f'<p style="margin:12px 0 0 0;font-size:13px;color:#57534e;line-height:1.5;">'
        f"{esc(footer_note)}</p>"
        if footer_note
        else ""
    )

    footer_links: list[str] = []
    if safe_prefs_url:
        footer_links.append(
            f'<a href="{esc(safe_prefs_url)}" style="color:#78716c;text-decoration:underline;">'
            "Email preferences</a>"
        )
    if safe_unsub_url:
        footer_links.append(
            f'<a href="{esc(safe_unsub_url)}" style="color:#78716c;text-decoration:underline;">'
            "Unsubscribe</a>"
        )
    footer_links_html = (
        f'<div style="margin-top:8px;">{" &middot; ".join(footer_links)}</div>'
        if footer_links
        else ""
    )

    preheader_html = (
        f'<div style="display:none;max-height:0;overflow:hidden;opacity:0;mso-hide:all;">'
        f"{esc(preheader)}</div>"
        if preheader
        else ""
    )

    html_body = (
        "<!doctype html>"
        '<html lang="en"><head><meta charset="utf-8" />'
        '<meta name="viewport" content="width=device-width,initial-scale=1" />'
        f"<title>{esc(title)}</title></head>"
        '<body style="margin:0;padding:0;background:#f8f6f1;'
        "font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;"
        'color:#1c1917;">'
        f"{preheader_html}"
        '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" '
        'style="background:#f8f6f1;padding:24px 12px;">'
        '<tr><td align="center">'
        '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" '
        'style="max-width:600px;background:#ffffff;border:1px solid #e7e2d8;'
        'border-radius:14px;overflow:hidden;">'
        '<tr><td style="background:#f5b800;height:4px;font-size:0;line-height:0;">&nbsp;</td></tr>'
        '<tr><td style="padding:22px 26px 8px 26px;">'
        '<div style="font-size:13px;font-weight:700;letter-spacing:0.04em;'
        'text-transform:uppercase;color:#b45309;margin-bottom:6px;">ScholarPal</div>'
        f'<h1 style="margin:0;font-size:20px;line-height:1.35;color:#1c1917;">{esc(title)}</h1>'
        "</td></tr>"
        '<tr><td style="padding:10px 26px 24px 26px;">'
        f"{greeting_html}"
        f'<p style="margin:0 0 16px 0;font-size:15px;color:#44403c;line-height:1.6;">'
        f"{esc(intro)}</p>"
        f"{''.join(section_blocks)}"
        f"{cta_html}"
        f"{disclaimer_html}"
        f"{footer_note_html}"
        "</td></tr>"
        '<tr><td style="background:#faf9f6;border-top:1px solid #e7e2d8;'
        'padding:16px 26px;font-size:12px;color:#78716c;line-height:1.5;">'
        "ScholarPal &middot; Scholarship Discovery &amp; Application Workspace"
        f"{footer_links_html}"
        "</td></tr>"
        "</table></td></tr></table></body></html>"
    )
    return html_body, text_body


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


async def send_password_reset_email(to_email: str, reset_url: str) -> EmailSendResult:
    """
    Send a password reset email through the configured pluggable provider.
    Never logs the reset token or raw URL.
    """
    subject = "Reset your ScholarPal password"
    html_body, text_body = render_email_template(
        title="Reset your ScholarPal password",
        preheader="Use this link to set a new password for your ScholarPal account.",
        intro=(
            "We received a request to reset your ScholarPal password. "
            f"This link is valid for {settings.PASSWORD_RESET_EXPIRE_MINUTES} minutes "
            "and can only be used once."
        ),
        cta_label="Reset Password",
        cta_url=reset_url,
        show_cta_fallback_url=True,
        footer_note=(
            "If you did not request a password reset, you can safely ignore this email. "
            "Your current password will remain unchanged."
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
