"""Reusable ScholarPal transactional email design system ("Refined Academic SaaS").

Provides centralized visual tokens, table-based responsive HTML email layout
components, and matching plain-text rendering designed for Gmail, Outlook,
and Apple Mail without external CSS or JavaScript dependencies.
"""

from __future__ import annotations

import html
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import urlsplit

from app.core.config import settings
from app.core.url_safety import is_safe_public_http_url

EMAIL_THEME: dict[str, str] = {
    "bg_outer": "#F5F5F2",
    "surface": "#FFFFFF",
    "surface_subtle": "#FAFAF7",
    "text_primary": "#20252C",
    "text_body": "#374151",
    "text_secondary": "#5A626C",
    "brand_gold": "#DDBB42",
    "brand_gold_text": "#8C6200",
    "gold_bg": "#F8F4E7",
    "gold_border": "#E6D7A3",
    "border": "#E9E8E3",
    "cta_bg": "#20252C",
    "cta_text": "#FFFFFF",
    "success_bg": "#EDF7F1",
    "success_border": "#C3E5D1",
    "success_text": "#256040",
    "warning_bg": "#FEF6E7",
    "warning_border": "#F2D59B",
    "warning_text": "#8A580F",
    "neutral_badge_bg": "#F1F0EC",
    "neutral_badge_text": "#4B525C",
    "font_stack": "Arial, Helvetica, sans-serif",
}

BadgeTone = Literal["gold", "success", "warning", "neutral"]
CalloutTone = Literal["gold", "warning", "success", "neutral"]
CalloutIcon = Literal["clock", "shield", "check", "alert"]

EMAIL_ICON_PATHS: dict[CalloutIcon, str] = {
    "clock": "/images/email/icon-clock.png",
    "shield": "/images/email/icon-shield.png",
    "check": "/images/email/icon-check.png",
    "alert": "/images/email/icon-alert.png",
}


@dataclass(slots=True)
class EmailSection:
    heading: str | None = None
    lines: list[str] = field(default_factory=list)
    badge: str | None = None
    badge_tone: BadgeTone = "gold"
    link_label: str | None = None
    link_url: str | None = None


@dataclass(slots=True)
class EmailCallout:
    label: str
    value: str | None = None
    detail: str | None = None
    tone: CalloutTone = "gold"
    icon: CalloutIcon | None = None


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


def format_first_name_greeting(recipient_name: str | None) -> str:
    """Build a friendly greeting from a recipient name, or a clean neutral fallback."""
    cleaned = " ".join(str(recipient_name or "").split()).strip()
    if not cleaned:
        return "Hello,"
    return f"Hello {cleaned},"


def _resolve_verified_support_email(explicit: str | None = None) -> str | None:
    """Return a configured non-local support address, or None if none is configured."""
    for candidate in (explicit, settings.EMAIL_REPLY_TO, settings.resolved_email_from):
        addr = (candidate or "").strip()
        if not addr or "@" not in addr:
            continue
        if "<" in addr and ">" in addr:
            addr = addr.split("<", 1)[1].split(">", 1)[0].strip()
        domain = addr.rsplit("@", 1)[-1].lower()
        if domain and not domain.endswith(".local") and "." in domain:
            return addr
    return None


def _resolve_brand_logo_url() -> str | None:
    """Return the hosted official ScholarPal wordmark PNG URL."""
    logo_url = build_safe_app_url("/images/email/scholarpal-wordmark.png")
    return sanitize_email_url(logo_url, allow_app_origin=True)


def _resolve_email_icon_url(icon: CalloutIcon | None) -> str | None:
    """Return a hosted email-safe PNG icon URL for callouts and notices."""
    if not icon:
        return None
    rel_path = EMAIL_ICON_PATHS.get(icon)
    if not rel_path:
        return None
    return sanitize_email_url(build_safe_app_url(rel_path), allow_app_origin=True)


def _badge_colors(tone: BadgeTone) -> tuple[str, str]:
    if tone == "success":
        return EMAIL_THEME["success_bg"], EMAIL_THEME["success_text"]
    if tone == "warning":
        return EMAIL_THEME["warning_bg"], EMAIL_THEME["warning_text"]
    if tone == "neutral":
        return EMAIL_THEME["neutral_badge_bg"], EMAIL_THEME["neutral_badge_text"]
    return EMAIL_THEME["gold_bg"], EMAIL_THEME["brand_gold_text"]


def _callout_colors(tone: CalloutTone) -> tuple[str, str, str]:
    if tone == "success":
        return (
            EMAIL_THEME["success_bg"],
            EMAIL_THEME["success_border"],
            EMAIL_THEME["success_text"],
        )
    if tone == "warning":
        return (
            EMAIL_THEME["warning_bg"],
            EMAIL_THEME["warning_border"],
            EMAIL_THEME["warning_text"],
        )
    if tone == "neutral":
        return (
            EMAIL_THEME["surface_subtle"],
            EMAIL_THEME["border"],
            EMAIL_THEME["text_secondary"],
        )
    return (
        EMAIL_THEME["gold_bg"],
        EMAIL_THEME["gold_border"],
        EMAIL_THEME["warning_text"],
    )


def render_email_template(
    *,
    title: str,
    intro: str,
    eyebrow: str | None = None,
    greeting: str | None = None,
    preheader: str | None = None,
    callout: EmailCallout | None = None,
    sections: list[EmailSection] | None = None,
    cta_label: str | None = None,
    cta_url: str | None = None,
    show_cta_fallback_url: bool = False,
    security_note_title: str | None = None,
    security_note_body: str | None = None,
    footer_note: str | None = None,
    portal_disclaimer: bool = False,
    unsubscribe_url: str | None = None,
    preferences_url: str | None = None,
    support_email: str | None = None,
    rendered_at: datetime | None = None,
) -> tuple[str, str]:
    """
    Render an HTML-escaped, responsive table-based multipart email (HTML + plain text)
    following the ScholarPal Refined Academic SaaS design system.
    """
    t = EMAIL_THEME
    esc = lambda value: html.escape(str(value), quote=True)  # noqa: E731

    safe_cta_url = sanitize_email_url(cta_url)
    safe_unsub_url = sanitize_email_url(unsubscribe_url)
    safe_prefs_url = sanitize_email_url(preferences_url)
    logo_url = _resolve_brand_logo_url()
    verified_support = _resolve_verified_support_email(support_email)
    if rendered_at is not None:
        ref_dt = rendered_at.astimezone(UTC) if rendered_at.tzinfo is not None else rendered_at
        current_year = ref_dt.year
    else:
        current_year = datetime.now(UTC).year

    # ------------------------------------------------------------------
    # Plain-text version (WCAG + low-CSS reliability)
    # ------------------------------------------------------------------
    text_parts: list[str] = [
        "ScholarPal — Scholarship Discovery & Application Workspace",
        "=" * 58,
        "",
    ]
    if eyebrow:
        text_parts.append(eyebrow.upper())
    text_parts.append(title)
    text_parts.append("")
    if greeting:
        text_parts.append(greeting)
        text_parts.append("")
    text_parts.append(intro)
    text_parts.append("")

    if callout is not None:
        header_line = f"{callout.label}: {callout.value}" if callout.value else callout.label
        text_parts.append(header_line)
        if callout.detail:
            text_parts.append(callout.detail)
        text_parts.append("")

    for sec in sections or []:
        if sec.heading:
            badge_str = f" [{sec.badge}]" if sec.badge else ""
            text_parts.append(f"* {sec.heading}{badge_str}")
        for line in sec.lines:
            text_parts.append(f"  - {line}")
        sec_url = sanitize_email_url(sec.link_url)
        if sec.link_label and sec_url:
            text_parts.append(f"  {sec.link_label}: {sec_url}")
        text_parts.append("")

    if cta_label and safe_cta_url:
        text_parts.append(f"{cta_label}: {safe_cta_url}")
        if show_cta_fallback_url:
            text_parts.append("")
            text_parts.append("Having trouble with the link above? Copy and paste this URL:")
            text_parts.append(safe_cta_url)
        text_parts.append("")

    if portal_disclaimer:
        text_parts.append(
            "Official Portal Reminder: Submit your application directly on the official "
            "scholarship provider's portal. ScholarPal never submits applications on your behalf."
        )
        text_parts.append("")

    if security_note_title or security_note_body:
        if security_note_title:
            text_parts.append(security_note_title)
        if security_note_body:
            text_parts.append(security_note_body)
        text_parts.append("")

    if footer_note:
        text_parts.append(footer_note)
        text_parts.append("")

    text_parts.append("-" * 58)
    if verified_support:
        text_parts.append(f"Need assistance? Contact ScholarPal support at {verified_support}")
    else:
        text_parts.append(
            "Need assistance? Contact the ScholarPal support team if you need help "
            "accessing your account."
        )
    if safe_prefs_url:
        text_parts.append(f"Manage email preferences: {safe_prefs_url}")
    if safe_unsub_url:
        text_parts.append(f"Unsubscribe from these emails: {safe_unsub_url}")
    text_parts.append(f"© {current_year} ScholarPal. All rights reserved.")

    text_body = "\n".join(text_parts).strip() + "\n"

    # ------------------------------------------------------------------
    # HTML blocks (table-based, inline CSS, email-safe typography)
    # ------------------------------------------------------------------
    preheader_html = ""
    if preheader:
        # Pad preheader so inbox previews don't bleed header/logo text into snippet
        spacer = "&#847;&zwnj;&nbsp;" * 24
        preheader_html = (
            '<div style="display:none;max-height:0;max-width:0;overflow:hidden;'
            'font-size:1px;line-height:1px;opacity:0;color:transparent;mso-hide:all;">'
            f"{esc(preheader)}{spacer}</div>"
        )

    brand_header_html = (
        f'<div style="display:inline-block;background-color:{t["surface"]};border-radius:6px;'
        'padding:0;line-height:0;">'
        f'<img src="{esc(logo_url)}" alt="ScholarPal" width="172" height="37" '
        'style="display:block;width:172px;max-width:100%;height:auto;border:0;'
        f'background-color:{t["surface"]};border-radius:6px;" />'
        "</div>"
        if logo_url
        else (
            f'<div style="font-family:{t["font_stack"]};font-size:20px;font-weight:700;'
            f'color:{t["text_primary"]};line-height:1.2;letter-spacing:-0.01em;">ScholarPal</div>'
        )
    )

    eyebrow_html = (
        f'<div style="font-family:{t["font_stack"]};font-size:11px;font-weight:700;'
        f"letter-spacing:0.09em;text-transform:uppercase;color:{t['brand_gold_text']};"
        f'line-height:1.4;margin:0 0 8px 0;">{esc(eyebrow)}</div>'
        if eyebrow
        else ""
    )

    greeting_html = (
        f'<p style="margin:0 0 12px 0;font-family:{t["font_stack"]};font-size:15px;'
        f'font-weight:600;color:{t["text_primary"]};line-height:1.6;">{esc(greeting)}</p>'
        if greeting
        else ""
    )

    callout_html = ""
    if callout is not None:
        c_bg, c_border, c_accent = _callout_colors(callout.tone)
        callout_icon_url = _resolve_email_icon_url(callout.icon)
        callout_icon_cell = (
            '<td width="38" valign="top" style="width:38px;padding:2px 12px 0 0;">'
            f'<img src="{esc(callout_icon_url)}" alt="" width="28" height="28" '
            'style="display:block;width:28px;height:28px;border:0;" />'
            "</td>"
            if callout_icon_url
            else ""
        )
        value_html = (
            f'<div style="font-family:{t["font_stack"]};font-size:18px;font-weight:700;'
            f'color:{t["text_primary"]};line-height:1.35;margin:4px 0 0 0;">'
            f"{esc(callout.value)}</div>"
            if callout.value
            else ""
        )
        detail_html = (
            f'<p style="margin:6px 0 0 0;font-family:{t["font_stack"]};font-size:13px;'
            f'color:{t["text_secondary"]};line-height:1.55;">{esc(callout.detail)}</p>'
            if callout.detail
            else ""
        )
        callout_html = (
            '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" '
            'style="margin:20px 0 22px 0;width:100%;border-collapse:separate;">'
            f'<tr><td style="background-color:{c_bg};border:1px solid {c_border};'
            'border-radius:10px;padding:15px 18px;">'
            '<table role="presentation" width="100%" cellspacing="0" cellpadding="0">'
            "<tr>"
            f"{callout_icon_cell}"
            '<td valign="top">'
            f'<div style="font-family:{t["font_stack"]};font-size:11px;font-weight:700;'
            f'letter-spacing:0.07em;text-transform:uppercase;color:{c_accent};line-height:1.4;">'
            f"{esc(callout.label)}</div>"
            f"{value_html}"
            f"{detail_html}"
            "</td></tr></table>"
            "</td></tr></table>"
        )

    section_blocks: list[str] = []
    for sec in sections or []:
        parts: list[str] = []
        if sec.heading:
            badge_html = ""
            if sec.badge:
                b_bg, b_text = _badge_colors(sec.badge_tone)
                badge_html = (
                    f' <span style="display:inline-block;margin-left:6px;padding:2px 8px;'
                    f"border-radius:999px;background-color:{b_bg};color:{b_text};"
                    f"font-family:{t['font_stack']};font-size:11px;font-weight:700;"
                    f'vertical-align:middle;">{esc(sec.badge)}</span>'
                )
            parts.append(
                f'<div style="font-family:{t["font_stack"]};font-size:15px;font-weight:700;'
                f'color:{t["text_primary"]};line-height:1.4;margin:0 0 6px 0;">'
                f"{esc(sec.heading)}{badge_html}</div>"
            )
        if sec.lines:
            items_html = "".join(
                f'<li style="margin:0 0 5px 0;font-family:{t["font_stack"]};'
                f'color:{t["text_body"]};font-size:14px;line-height:1.55;">{esc(line)}</li>'
                for line in sec.lines
            )
            parts.append(f'<ul style="margin:4px 0 0 18px;padding:0;">{items_html}</ul>')
        sec_url = sanitize_email_url(sec.link_url)
        if sec.link_label and sec_url:
            parts.append(
                '<div style="margin-top:10px;">'
                f'<a href="{esc(sec_url)}" style="font-family:{t["font_stack"]};'
                f"color:{t['brand_gold_text']};font-size:13px;font-weight:700;"
                f'text-decoration:underline;">{esc(sec.link_label)} &rarr;</a>'
                "</div>"
            )
        section_blocks.append(
            '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" '
            'style="margin:0 0 14px 0;border-collapse:separate;">'
            f'<tr><td style="background-color:{t["surface_subtle"]};'
            f'border:1px solid {t["border"]};border-radius:10px;padding:15px 18px;">'
            + "".join(parts)
            + "</td></tr></table>"
        )

    cta_html = ""
    if cta_label and safe_cta_url:
        cta_html = (
            '<table role="presentation" class="sp-cta-table" cellspacing="0" cellpadding="0" '
            'style="margin:24px 0 0 0;border-collapse:separate;">'
            "<tr>"
            f'<td align="center" bgcolor="{t["cta_bg"]}" '
            f'style="background-color:{t["cta_bg"]};border-radius:8px;">'
            f'<a href="{esc(safe_cta_url)}" class="sp-cta-btn" '
            f'style="display:inline-block;min-height:48px;line-height:48px;'
            f"padding:0 28px;font-family:{t['font_stack']};font-size:15px;"
            f"font-weight:700;color:{t['cta_text']};text-decoration:none;"
            f'border-radius:8px;text-align:center;">{esc(cta_label)}</a>'
            "</td>"
            "</tr>"
            "</table>"
        )
        if show_cta_fallback_url:
            cta_html += (
                '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" '
                'style="margin:20px 0 0 0;width:100%;table-layout:fixed;border-collapse:separate;">'
                f'<tr><td style="background-color:{t["surface_subtle"]};'
                f"border:1px solid {t['border']};border-radius:8px;padding:14px 16px;"
                'word-break:break-word;overflow-wrap:anywhere;">'
                f'<div style="font-family:{t["font_stack"]};font-size:13px;font-weight:700;'
                f'color:{t["text_primary"]};line-height:1.4;margin:0 0 4px 0;">'
                "Having trouble with the button?</div>"
                f'<div style="font-family:{t["font_stack"]};font-size:13px;'
                f'color:{t["text_secondary"]};line-height:1.5;margin:0 0 8px 0;">'
                "Copy and paste the secure link below into your browser:</div>"
                f'<div style="font-family:{t["font_stack"]};font-size:12px;line-height:1.5;'
                'word-break:break-all;overflow-wrap:anywhere;">'
                f'<a href="{esc(safe_cta_url)}" style="color:{t["brand_gold_text"]};'
                'text-decoration:underline;word-break:break-all;overflow-wrap:anywhere;">'
                f"{esc(safe_cta_url)}</a>"
                "</div>"
                "</td></tr></table>"
            )

    disclaimer_html = ""
    if portal_disclaimer:
        disclaimer_html = (
            '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" '
            'style="margin:20px 0 0 0;border-collapse:separate;">'
            f'<tr><td style="background-color:{t["gold_bg"]};'
            f"border:1px solid {t['gold_border']};border-radius:8px;padding:13px 16px;"
            f"font-family:{t['font_stack']};font-size:13px;color:{t['warning_text']};"
            'line-height:1.55;">'
            f'<strong style="color:{t["text_primary"]};">Official Portal Reminder:</strong> '
            "Submit your application directly on the scholarship provider&#39;s official "
            "portal. ScholarPal never submits applications on your behalf."
            "</td></tr></table>"
        )

    security_note_html = ""
    if security_note_title or security_note_body:
        shield_icon_url = _resolve_email_icon_url("shield")
        shield_cell = (
            '<td width="34" valign="top" style="width:34px;padding:1px 10px 0 0;">'
            f'<img src="{esc(shield_icon_url)}" alt="" width="24" height="24" '
            'style="display:block;width:24px;height:24px;border:0;" />'
            "</td>"
            if shield_icon_url
            else ""
        )
        sec_title_html = (
            f'<div style="font-family:{t["font_stack"]};font-size:13px;font-weight:700;'
            f'color:{t["text_primary"]};line-height:1.45;margin:0 0 4px 0;">'
            f"{esc(security_note_title)}</div>"
            if security_note_title
            else ""
        )
        sec_body_html = (
            f'<p style="margin:0;font-family:{t["font_stack"]};font-size:13px;'
            f'color:{t["text_secondary"]};line-height:1.55;">{esc(security_note_body)}</p>'
            if security_note_body
            else ""
        )
        security_note_html = (
            '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" '
            'style="margin:24px 0 0 0;">'
            f'<tr><td style="border-top:1px solid {t["border"]};padding:18px 0 0 0;">'
            '<table role="presentation" width="100%" cellspacing="0" cellpadding="0">'
            "<tr>"
            f"{shield_cell}"
            '<td valign="top">'
            f"{sec_title_html}"
            f"{sec_body_html}"
            "</td></tr></table>"
            "</td></tr></table>"
        )

    footer_note_html = (
        f'<p style="margin:18px 0 0 0;font-family:{t["font_stack"]};font-size:13px;'
        f'color:{t["text_secondary"]};line-height:1.55;">{esc(footer_note)}</p>'
        if footer_note
        else ""
    )

    if verified_support:
        support_line_html = (
            f"If you experience difficulties accessing your account, contact the "
            f'<a href="mailto:{esc(verified_support)}" style="color:{t["text_primary"]};'
            f'font-weight:600;text-decoration:underline;">ScholarPal support team</a> '
            f"({esc(verified_support)})."
        )
    else:
        support_line_html = (
            "If you experience difficulties accessing your account, contact the "
            "ScholarPal support team."
        )

    footer_links: list[str] = []
    if safe_prefs_url:
        footer_links.append(
            f'<a href="{esc(safe_prefs_url)}" style="color:{t["text_secondary"]};'
            'text-decoration:underline;">Email preferences</a>'
        )
    if safe_unsub_url:
        footer_links.append(
            f'<a href="{esc(safe_unsub_url)}" style="color:{t["text_secondary"]};'
            'text-decoration:underline;">Unsubscribe</a>'
        )
    footer_links_html = (
        '<div style="margin:12px 0 0 0;">' + " &middot; ".join(footer_links) + "</div>"
        if footer_links
        else ""
    )

    html_body = (
        "<!doctype html>"
        '<html lang="en" xmlns="http://www.w3.org/1999/xhtml">'
        "<head>"
        '<meta charset="utf-8" />'
        '<meta name="viewport" content="width=device-width,initial-scale=1" />'
        '<meta http-equiv="x-ua-compatible" content="ie=edge" />'
        '<meta name="color-scheme" content="light dark" />'
        '<meta name="supported-color-schemes" content="light dark" />'
        f"<title>{esc(title)}</title>"
        "<style>"
        "body,table,td,p,a{-webkit-text-size-adjust:100%;-ms-text-size-adjust:100%;}"
        "table,td{mso-table-lspace:0pt;mso-table-rspace:0pt;}"
        "img{-ms-interpolation-mode:bicubic;border:0;outline:none;text-decoration:none;}"
        "@media only screen and (max-width:600px){"
        ".sp-outer{padding:14px 10px !important;}"
        ".sp-pad{padding-left:20px !important;padding-right:20px !important;}"
        ".sp-h1{font-size:22px !important;line-height:1.3 !important;}"
        ".sp-cta-table{width:100% !important;}"
        ".sp-cta-btn{display:block !important;width:100% !important;"
        "box-sizing:border-box !important;padding:0 18px !important;}"
        "}"
        "</style>"
        "</head>"
        f'<body style="margin:0;padding:0;background-color:{t["bg_outer"]};'
        f'font-family:{t["font_stack"]};color:{t["text_primary"]};">'
        f"{preheader_html}"
        '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" '
        f'bgcolor="{t["bg_outer"]}" style="background-color:{t["bg_outer"]};width:100%;'
        'table-layout:fixed;">'
        "<tr>"
        '<td align="center" class="sp-outer" style="padding:28px 16px;">'
        '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" '
        f'bgcolor="{t["surface"]}" style="max-width:600px;width:100%;table-layout:fixed;'
        f"background-color:{t['surface']};border:1px solid {t['border']};"
        'border-radius:12px;overflow:hidden;border-collapse:separate;">'
        # Subtle gold brand accent bar
        "<tr>"
        f'<td bgcolor="{t["brand_gold"]}" style="background-color:{t["brand_gold"]};'
        'height:3px;font-size:0;line-height:0;">&nbsp;</td>'
        "</tr>"
        # Brand header
        "<tr>"
        f'<td class="sp-pad" style="padding:22px 36px 18px 36px;'
        f'border-bottom:1px solid {t["border"]};">'
        f"{brand_header_html}"
        f'<div style="font-family:{t["font_stack"]};font-size:10px;font-weight:700;'
        f"letter-spacing:0.08em;text-transform:uppercase;color:{t['text_secondary']};"
        'line-height:1.4;margin-top:6px;">Scholarship Discovery &amp; Application Workspace</div>'
        "</td>"
        "</tr>"
        # Main body content
        "<tr>"
        '<td class="sp-pad" style="padding:28px 36px 32px 36px;">'
        f"{eyebrow_html}"
        f'<h1 class="sp-h1" style="margin:0 0 18px 0;font-family:{t["font_stack"]};'
        f'font-size:26px;font-weight:700;line-height:1.28;color:{t["text_primary"]};">'
        f"{esc(title)}</h1>"
        f"{greeting_html}"
        f'<p style="margin:0 0 18px 0;font-family:{t["font_stack"]};font-size:15px;'
        f'color:{t["text_body"]};line-height:1.6;">{esc(intro)}</p>'
        f"{callout_html}"
        f"{''.join(section_blocks)}"
        f"{cta_html}"
        f"{disclaimer_html}"
        f"{security_note_html}"
        f"{footer_note_html}"
        "</td>"
        "</tr>"
        # Branded footer
        "<tr>"
        f'<td class="sp-pad" bgcolor="{t["surface_subtle"]}" '
        f'style="background-color:{t["surface_subtle"]};border-top:1px solid {t["border"]};'
        f"padding:22px 36px;font-family:{t['font_stack']};font-size:12px;"
        f'color:{t["text_secondary"]};line-height:1.6;">'
        f'<div style="font-weight:700;color:{t["text_primary"]};margin:0 0 3px 0;">'
        "Need assistance?</div>"
        f'<div style="margin:0 0 14px 0;">{support_line_html}</div>'
        f'<div style="font-weight:700;color:{t["text_primary"]};">ScholarPal</div>'
        "<div>Scholarship Discovery &amp; Application Workspace</div>"
        f'<div style="margin-top:4px;">&copy; {current_year} ScholarPal. All rights reserved.</div>'
        f"{footer_links_html}"
        "</td>"
        "</tr>"
        "</table>"
        "</td>"
        "</tr>"
        "</table>"
        "</body>"
        "</html>"
    )
    return html_body, text_body
