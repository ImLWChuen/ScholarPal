"""Centralized transactional & digest email notification service and durable outbox processor.

Enforces ScholarPal's 8 non-negotiable rules:
- Rule 1: Student scholarship digest matching uses the deterministic eligibility engine only.
- Rule 3: Never emails unapproved, draft, rejected, or demo scholarships to students.
- Rule 4: Source health failure alerts explicitly confirm existing records are preserved.
- Rule 5: Unknown profile/scholarship values stay None.
- Rule 6: Ephemeral what-if simulations never trigger emails.
- Rule 7: Deadline/scholarship emails direct students to submit on the official portal URL.
- Rule 8: Preferences are strictly scoped to the authenticated user; zero sensitive PII in payloads.
"""

from __future__ import annotations

import logging
import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import jwt
from sqlalchemy import and_, func, or_, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import settings
from app.core.db import AsyncSessionLocal
from app.core.email import (
    EmailCallout,
    EmailDeliveryError,
    EmailMessagePayload,
    EmailSection,
    build_safe_app_url,
    format_first_name_greeting,
    format_myt_datetime,
    render_email_template,
    sanitize_email_url,
    send_email,
)
from app.domain.audit_notifications.models import (
    EmailDelivery,
    EmailPreference,
    Reminder,
    SupportReport,
)
from app.domain.audit_notifications.schemas import (
    EMAIL_PREFERENCE_FIELDS,
    EmailPreferencesRead,
)
from app.domain.eligibility_impact.engine import evaluate_requirements
from app.domain.eligibility_impact.models import Requirement
from app.domain.eligibility_impact.registry import ProfileView, RequirementView
from app.domain.extraction_review.models import EvidenceCheck, ExtractionReview
from app.domain.profile_preparation.models import StudentProfile, User
from app.domain.scholarship_discovery.models import (
    Scholarship,
    ScholarshipVersion,
    Source,
    VersionStatus,
)
from app.domain.shared_enums import (
    CrawlOutcome,
    EvidenceLabel,
    OverallEligibility,
    UserRole,
)
from app.repositories.retrieval_repository import FAILURE_OUTCOMES

logger = logging.getLogger("scholarpal.email_notifications")

MYT_ZONE = ZoneInfo("Asia/Kuala_Lumpur")

# Canonical email categories
CAT_SECURITY = "security"
CAT_ADMIN_CRAWL_DIGEST = "admin_crawl_digest"
CAT_ADMIN_SOURCE_ALERT = "admin_source_alert"
CAT_ADMIN_SUPPORT_REPORT = "admin_support_report"
CAT_NEW_SCHOLARSHIP_DIGEST = "new_scholarship_digest"
CAT_SCHOLARSHIP_UPDATE = "scholarship_update"
CAT_INTERVIEW = "interview"
CAT_DEADLINE_REMINDER = "deadline_reminder"
CAT_OFFER = "offer"
CAT_SUPPORT_REPORT_UPDATE = "support_report_update"

SECURITY_CATEGORIES: frozenset[str] = frozenset({CAT_SECURITY})

CATEGORY_TO_PREF_FIELD: dict[str, str] = {
    CAT_ADMIN_CRAWL_DIGEST: "admin_crawler_digest",
    CAT_ADMIN_SOURCE_ALERT: "admin_source_alerts",
    CAT_ADMIN_SUPPORT_REPORT: "admin_support_reports",
    CAT_NEW_SCHOLARSHIP_DIGEST: "new_scholarships_digest",
    CAT_SCHOLARSHIP_UPDATE: "scholarship_updates",
    CAT_INTERVIEW: "interview_alerts",
    CAT_DEADLINE_REMINDER: "deadline_reminders",
    CAT_OFFER: "offer_alerts",
    CAT_SUPPORT_REPORT_UPDATE: "support_report_updates",
}

CATEGORY_LABELS: dict[str, str] = {
    CAT_ADMIN_CRAWL_DIGEST: "admin crawler digest",
    CAT_ADMIN_SOURCE_ALERT: "portal health alert",
    CAT_ADMIN_SUPPORT_REPORT: "student support report alert",
    CAT_NEW_SCHOLARSHIP_DIGEST: "new scholarships digest",
    CAT_SCHOLARSHIP_UPDATE: "tracked scholarship update",
    CAT_INTERVIEW: "interview alert",
    CAT_DEADLINE_REMINDER: "deadline reminder",
    CAT_OFFER: "award offer alert",
    CAT_SUPPORT_REPORT_UPDATE: "support report update",
}

_FORBIDDEN_PAYLOAD_KEY_TOKENS: tuple[str, ...] = (
    "password",
    "secret",
    "private_key",
    "access_token",
    "refresh_token",
    "reset_token",
    "household_income",
    "cgpa",
    "academic_results",
    "subject_grades",
    "spm_results",
    "grades",
)


def _as_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _myt_date_str(now: datetime | None = None) -> str:
    return _as_utc(now or datetime.now(UTC)).astimezone(MYT_ZONE).date().isoformat()


def _myt_day_start_utc(now: datetime | None = None) -> datetime:
    now_myt = _as_utc(now or datetime.now(UTC)).astimezone(MYT_ZONE)
    start_myt = now_myt.replace(hour=0, minute=0, second=0, microsecond=0)
    return start_myt.astimezone(UTC)


def sanitize_email_payload(data: Any) -> Any:
    """Recursively strip any sensitive PII or secret fields before persisting outbox payloads."""
    if isinstance(data, dict):
        cleaned: dict[str, Any] = {}
        for k, v in data.items():
            key_lower = str(k).strip().lower()
            if any(tok in key_lower for tok in _FORBIDDEN_PAYLOAD_KEY_TOKENS):
                continue
            cleaned[str(k)] = sanitize_email_payload(v)
        return cleaned
    if isinstance(data, list):
        return [sanitize_email_payload(item) for item in data]
    if isinstance(data, (str, int, float, bool)) or data is None:
        return data
    return str(data)


# ---------------------------------------------------------------------------
# Preferences & Signed One-Click Unsubscribe
# ---------------------------------------------------------------------------
def is_category_enabled_for_pref(pref: EmailPreference | None, category: str) -> bool:
    """Security notifications always ignore opt-outs; other categories respect user prefs."""
    if category in SECURITY_CATEGORIES:
        return True
    if pref is None:
        return True
    if not pref.email_enabled:
        return False
    pref_field = CATEGORY_TO_PREF_FIELD.get(category)
    if not pref_field:
        return True
    return bool(getattr(pref, pref_field, True))


async def get_user_email_preferences(db: AsyncSession, user_id: str) -> EmailPreferencesRead:
    pref = await db.scalar(select(EmailPreference).where(EmailPreference.user_id == user_id))
    if pref is None:
        return EmailPreferencesRead()
    return EmailPreferencesRead.model_validate(pref)


async def _get_or_create_email_preferences(db: AsyncSession, user_id: str) -> EmailPreference:
    """Atomically fetch or create a user's EmailPreference row (safe under concurrent writes)."""
    pref = await db.scalar(select(EmailPreference).where(EmailPreference.user_id == user_id))
    if pref is not None:
        return pref
    candidate = EmailPreference(id=f"epref_{uuid.uuid4().hex[:16]}", user_id=user_id)
    try:
        async with db.begin_nested():
            db.add(candidate)
            await db.flush()
        return candidate
    except IntegrityError:
        existing = await db.scalar(
            select(EmailPreference).where(EmailPreference.user_id == user_id)
        )
        if existing is not None:
            return existing
        raise


async def update_user_email_preferences(
    db: AsyncSession,
    user_id: str,
    updates: dict[str, bool],
) -> EmailPreferencesRead:
    pref = await _get_or_create_email_preferences(db, user_id)
    for field_name, val in updates.items():
        if field_name in EMAIL_PREFERENCE_FIELDS and isinstance(val, bool):
            setattr(pref, field_name, val)
    pref.updated_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(pref)
    return EmailPreferencesRead.model_validate(pref)


def create_unsubscribe_token(
    user_id: str,
    category: str = "all",
    *,
    issued_at: datetime | None = None,
) -> str:
    """Create a signed stateless JWT token for one-click email unsubscribe (RFC 8058).

    Passing a stable `issued_at` (e.g., `EmailDelivery.created_at`) guarantees deterministic
    token bytes across delivery retries so Resend idempotency keys never hit body conflicts.
    """
    now = _as_utc(issued_at or datetime.now(UTC))
    payload = {
        "type": "email_unsubscribe",
        "sub": str(user_id),
        "cat": category,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(days=90)).timestamp()),
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def decode_unsubscribe_token(token: str) -> tuple[str, str]:
    """Verify and decode an unsubscribe token into `(user_id, category)`."""
    try:
        payload = jwt.decode(
            token,
            settings.SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
            options={"require": ["exp", "type", "sub"]},
        )
    except jwt.PyJWTError as err:
        raise ValueError("Invalid or expired unsubscribe link.") from err

    if payload.get("type") != "email_unsubscribe":
        raise ValueError("Invalid unsubscribe link.")
    user_id = str(payload.get("sub") or "").strip()
    category = str(payload.get("cat") or "all").strip()
    if not user_id:
        raise ValueError("Invalid unsubscribe link.")
    return user_id, category


async def preview_unsubscribe_token(db: AsyncSession, token: str) -> tuple[str, str]:
    """Read-only validation for GET `/unsubscribe` (RFC 8058 §1 safe against link scanners)."""
    user_id, category = decode_unsubscribe_token(token)
    if category in SECURITY_CATEGORIES:
        raise ValueError("Account security emails cannot be unsubscribed.")

    user = await db.get(User, user_id)
    if user is None:
        raise ValueError("Invalid or expired unsubscribe link.")

    if category in CATEGORY_TO_PREF_FIELD:
        label = CATEGORY_LABELS.get(category, category.replace("_", " "))
        return category, f"Confirm to unsubscribe from {label} emails."
    return "all", "Confirm to unsubscribe from non-security ScholarPal emails."


async def apply_unsubscribe_token(db: AsyncSession, token: str) -> tuple[str, str]:
    """Apply a signed one-click unsubscribe token to the user's EmailPreference row."""
    user_id, category = decode_unsubscribe_token(token)
    if category in SECURITY_CATEGORIES:
        raise ValueError("Account security emails cannot be unsubscribed.")

    user = await db.get(User, user_id)
    if user is None:
        raise ValueError("Invalid or expired unsubscribe link.")

    pref = await _get_or_create_email_preferences(db, user_id)

    if category in CATEGORY_TO_PREF_FIELD:
        setattr(pref, CATEGORY_TO_PREF_FIELD[category], False)
        label = CATEGORY_LABELS.get(category, category.replace("_", " "))
        message = f"You have been unsubscribed from {label} emails."
        applied_cat = category
    else:
        pref.email_enabled = False
        message = "You have been unsubscribed from non-security ScholarPal emails."
        applied_cat = "all"

    pref.updated_at = datetime.now(UTC)
    await db.commit()
    return applied_cat, message


# ---------------------------------------------------------------------------
# Template Rendering per Category
# ---------------------------------------------------------------------------
def _build_unsubscribe_urls(
    user_id: str | None,
    category: str,
    *,
    issued_at: datetime | None = None,
) -> tuple[str | None, dict[str, str] | None, str | None]:
    if not user_id or category in SECURITY_CATEGORIES:
        return None, None, None
    token = create_unsubscribe_token(user_id, category, issued_at=issued_at)
    qs = urlencode({"token": token})
    api_unsub_url = build_safe_app_url(f"/api/v1/notifications/unsubscribe?{qs}")
    web_unsub_url = build_safe_app_url(f"/unsubscribe?{qs}")
    prefs_path = "/admin" if category.startswith("admin_") else "/profile"
    prefs_url = build_safe_app_url(prefs_path)
    headers = {
        "List-Unsubscribe": f"<{api_unsub_url}>",
        "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
    }
    return web_unsub_url, headers, prefs_url


def render_delivery_message(
    delivery: EmailDelivery,
    *,
    payload_override: dict[str, Any] | None = None,
    subject_override: str | None = None,
) -> EmailMessagePayload:
    """Render an EmailDelivery outbox row into a safe multipart HTML + plain-text email."""
    payload = (
        payload_override
        if isinstance(payload_override, dict)
        else (delivery.payload if isinstance(delivery.payload, dict) else {})
    )
    category = delivery.category
    recipient_name = str(payload.get("recipient_name") or "").strip()
    greeting = format_first_name_greeting(recipient_name) if recipient_name else None
    unsub_url, extra_headers, prefs_url = _build_unsubscribe_urls(
        delivery.user_id,
        category,
        issued_at=delivery.created_at,
    )

    sections: list[EmailSection] = []
    effective_subject = subject_override or delivery.subject
    eyebrow: str | None = None
    title = effective_subject
    intro = ""
    callout: EmailCallout | None = None
    cta_label: str | None = None
    cta_url: str | None = None
    security_note_title: str | None = None
    security_note_body: str | None = None
    footer_note: str | None = None
    portal_disclaimer = False

    if category == CAT_SECURITY:
        eyebrow = "Account Security"
        event_type = str(payload.get("event_type") or "security_update")
        occurred_at = format_myt_datetime(payload.get("occurred_at"), fallback="just now")
        if event_type == "oauth_linked":
            provider = str(payload.get("provider") or "external provider").title()
            title = f"{provider} sign-in linked to your account"
            intro = (
                f"Your ScholarPal account was linked to {provider} sign-in on {occurred_at}. "
                "You can now sign in with this provider."
            )
            callout = EmailCallout(
                label="Connected sign-in provider",
                value=provider,
                detail=f"Linked on {occurred_at}.",
                tone="success",
                icon="check",
            )
        elif event_type == "password_reset":
            title = "Your password has been reset"
            intro = (
                f"Your ScholarPal password was successfully reset on {occurred_at}. "
                "You can now sign in using your new password."
            )
            callout = EmailCallout(
                label="Active sessions revoked",
                value=f"Completed {occurred_at}",
                detail=(
                    "All saved sign-in sessions (refresh tokens) were revoked. Any previously "
                    f"issued access tokens expire automatically within "
                    f"{settings.ACCESS_TOKEN_EXPIRE_MINUTES} minute(s)."
                ),
                tone="gold",
                icon="shield",
            )
        else:
            title = "Your password has been changed"
            intro = (
                f"Your ScholarPal password was updated on {occurred_at}. "
                "You can now sign in using your new password."
            )
            callout = EmailCallout(
                label="Active sessions revoked",
                value=f"Completed {occurred_at}",
                detail=(
                    "All saved sign-in sessions (refresh tokens) were revoked. Any previously "
                    f"issued access tokens expire automatically within "
                    f"{settings.ACCESS_TOKEN_EXPIRE_MINUTES} minute(s)."
                ),
                tone="gold",
                icon="shield",
            )
        cta_label = "Sign in to ScholarPal"
        cta_url = build_safe_app_url("/login")
        security_note_title = "Didn't make this change?"
        security_note_body = (
            "Reset your password immediately or contact ScholarPal support. "
            "Security alerts are always sent regardless of email preferences."
        )

    elif category == CAT_ADMIN_CRAWL_DIGEST:
        eyebrow = "Admin Review Queue"
        portals = payload.get("portals_crawled") or []
        draft_titles = payload.get("draft_titles") or []
        draft_count = int(payload.get("new_drafts_count") or 0)
        clar_count = int(payload.get("new_clarifications_count") or 0)
        conflict_count = int(payload.get("conflict_count") or 0)
        ai_pending_count = int(payload.get("ai_pending_count") or 0)
        trigger_label = str(payload.get("trigger_label") or "Crawler sync")
        title = delivery.subject
        intro = (
            f"{trigger_label} finished with updates waiting in the Admin Review Queue. "
            "No changes are visible to students until an administrator explicitly approves them."
        )
        summary_lines = [
            f"Portals checked: {', '.join(portals) if portals else 'Manual / Re-extraction'}",
            f"New or updated draft versions awaiting review: {draft_count}",
            f"Versionless clarifications needing attention: {clar_count}",
            f"AI evidence conflicts (contradicted / cross-source): {conflict_count}",
            f"Items awaiting AI verification: {ai_pending_count}",
        ]
        sections.append(EmailSection(heading="Review Queue Summary", lines=summary_lines))
        if draft_titles:
            sections.append(
                EmailSection(
                    heading="Drafts awaiting review",
                    lines=[str(t) for t in draft_titles[:10]],
                )
            )
        cta_label = "Open Admin Review Queue"
        cta_url = build_safe_app_url("/admin")

    elif category == CAT_ADMIN_SOURCE_ALERT:
        eyebrow = "Portal Health"
        source_name = str(payload.get("source_name") or "Scholarship Portal")
        outcome = str(payload.get("outcome") or "unknown")
        is_recovery = bool(payload.get("is_recovery"))
        consecutive = int(payload.get("consecutive_failures") or 0)
        error_summary = str(payload.get("error_summary") or "").strip()
        if is_recovery:
            title = f"Portal recovered: {source_name}"
            intro = f"Automated retrieval for {source_name} has recovered with outcome '{outcome}'."
            sections.append(
                EmailSection(
                    heading=source_name,
                    badge="Recovered",
                    badge_tone="success",
                    lines=[
                        f"Latest outcome: {outcome}",
                        f"Checked at: {format_myt_datetime(payload.get('checked_at'))}",
                    ],
                )
            )
        else:
            title = f"Portal health alert: {source_name}"
            intro = (
                f"Retrieval for {source_name} reported '{outcome}' "
                f"({consecutive} consecutive failure(s))."
            )
            lines = [
                f"Outcome: {outcome}",
                f"Consecutive failures: {consecutive}",
                f"Checked at: {format_myt_datetime(payload.get('checked_at'))}",
            ]
            if error_summary:
                lines.append(f"Error summary: {error_summary[:240]}")
            sections.append(
                EmailSection(
                    heading=source_name,
                    badge="Needs Check",
                    badge_tone="warning",
                    lines=lines,
                )
            )
            callout = EmailCallout(
                label="Rule 4 safeguard active",
                detail=(
                    "Existing published scholarships from this portal remain preserved and "
                    "are flagged with uncertain freshness. They are never automatically closed."
                ),
                tone="warning",
                icon="alert",
            )
        cta_label = "Inspect Portals in Admin Console"
        cta_url = build_safe_app_url("/admin")

    elif category == CAT_ADMIN_SUPPORT_REPORT:
        eyebrow = "Support Triage"
        rep_cat = str(payload.get("category") or "general")
        rep_subj = str(payload.get("subject") or "Support report")
        sch_title = str(payload.get("scholarship_title") or "").strip()
        title = "New student support report submitted"
        intro = "A new support report or scholarship correction ticket needs admin triage."
        lines = [
            f"Category: {rep_cat}",
            f"Subject: {rep_subj}",
        ]
        if sch_title:
            lines.append(f"Scholarship: {sch_title}")
        sections.append(EmailSection(heading="Ticket Overview", lines=lines))
        cta_label = "Review in Admin Console"
        cta_url = build_safe_app_url("/admin")

    elif category == CAT_NEW_SCHOLARSHIP_DIGEST:
        eyebrow = "Scholarship Digest"
        items = payload.get("items") or []
        title = delivery.subject
        intro = (
            f"{len(items)} newly approved scholarship(s) are now available in the ScholarPal "
            "catalogue. Eligibility badges below are calculated strictly from recorded rules."
        )
        for item in items[:12]:
            if not isinstance(item, dict):
                continue
            item_lines: list[str] = []
            if item.get("provider"):
                item_lines.append(f"Provider: {item['provider']}")
            if item.get("application_cycle"):
                item_lines.append(f"Cycle: {item['application_cycle']}")
            if item.get("deadline_myt"):
                item_lines.append(f"Deadline: {item['deadline_myt']}")
            portal_url = sanitize_email_url(item.get("official_portal_url"))
            if portal_url:
                item_lines.append(f"Official portal: {portal_url}")
            sections.append(
                EmailSection(
                    heading=str(item.get("title") or "Approved Scholarship"),
                    badge=str(item.get("match_badge")) if item.get("match_badge") else None,
                    lines=item_lines,
                    link_label="View details in ScholarPal",
                    link_url=build_safe_app_url(str(item.get("path") or "/scholarships")),
                )
            )
        cta_label = "Browse Approved Scholarships"
        cta_url = build_safe_app_url("/scholarships")
        portal_disclaimer = True

    elif category == CAT_SCHOLARSHIP_UPDATE:
        eyebrow = "Scholarship Update"
        sch_title = str(payload.get("scholarship_title") or "Tracked scholarship")
        provider = str(payload.get("provider") or "").strip()
        changes = [str(c) for c in (payload.get("changes") or []) if c]
        portal_url = sanitize_email_url(payload.get("official_portal_url"))
        title = f"Update to tracked scholarship: {sch_title}"
        intro = (
            f"An administrator published a verified update to {sch_title}"
            + (f" ({provider})" if provider else "")
            + ", which you are tracking in your applications."
        )
        sections.append(
            EmailSection(
                heading="What changed",
                lines=changes or ["Scholarship requirements or deadline details were updated."],
                link_label="Official provider portal" if portal_url else None,
                link_url=portal_url,
            )
        )
        cta_label = "Review Updated Scholarship"
        cta_url = build_safe_app_url(str(payload.get("path") or "/applications"))
        portal_disclaimer = True

    elif category == CAT_INTERVIEW:
        eyebrow = "Interview Schedule"
        ev = str(payload.get("event_type") or "created")
        sch_title = str(payload.get("scholarship_title") or "Tracked scholarship")
        round_name = str(payload.get("round_name") or "Interview")
        when_myt = format_myt_datetime(payload.get("scheduled_at"))
        duration = payload.get("duration_minutes")
        fmt = str(payload.get("format") or "").strip()
        location = str(payload.get("location_or_link") or "").strip()
        status_label = str(payload.get("status") or "scheduled").strip()
        if ev == "conflict":
            title = f"Interview scheduling conflict: {sch_title}"
            intro = (
                f"Your {round_name} interview for {sch_title} overlaps with another active "
                "interview on your schedule."
            )
        elif ev == "rescheduled":
            title = f"Interview rescheduled: {sch_title}"
            intro = f"Your {round_name} interview for {sch_title} has a new scheduled time."
        elif ev == "status_changed":
            title = f"Interview status updated ({status_label}): {sch_title}"
            intro = (
                f"Your {round_name} interview for {sch_title} is now marked as '{status_label}'."
            )
        elif ev == "reminder":
            title = f"Upcoming interview reminder: {sch_title}"
            intro = str(payload.get("message") or f"Your {round_name} interview is coming up soon.")
        else:
            title = f"Interview scheduled: {sch_title}"
            intro = f"Your {round_name} interview for {sch_title} has been added to your schedule."
        lines = [
            f"Round: {round_name}",
            f"Time (MYT): {when_myt}",
        ]
        if duration:
            lines.append(f"Duration: {duration} minutes")
        if fmt:
            lines.append(f"Format: {fmt}")
        if status_label:
            lines.append(f"Status: {status_label}")
        safe_loc_url = (
            sanitize_email_url(location) if location.startswith(("http://", "https://")) else None
        )
        if location and not safe_loc_url:
            lines.append(f"Location / details: {location[:240]}")
        sections.append(
            EmailSection(
                heading=sch_title,
                badge="Conflict" if ev == "conflict" else status_label.title(),
                badge_tone="warning" if ev == "conflict" else "gold",
                lines=lines,
                link_label="Open interview link" if safe_loc_url else None,
                link_url=safe_loc_url,
            )
        )
        cta_label = "View Interviews"
        cta_url = build_safe_app_url(str(payload.get("path") or "/interviews"))

    elif category == CAT_DEADLINE_REMINDER:
        eyebrow = "Deadline Reminder"
        msg = str(payload.get("message") or "You have an upcoming scholarship deadline.")
        sch_title = str(payload.get("scholarship_title") or "Scholarship Application")
        portal_url = sanitize_email_url(payload.get("official_portal_url"))
        title = delivery.subject
        intro = msg
        lines = []
        if portal_url:
            lines.append(f"Official submission portal: {portal_url}")
        sections.append(
            EmailSection(
                heading=sch_title,
                lines=lines or ["Check your checklist and submit before the closing time in MYT."],
                link_label="Open Official Portal" if portal_url else None,
                link_url=portal_url,
            )
        )
        cta_label = "Open Application Tracker"
        cta_url = build_safe_app_url(str(payload.get("path") or "/applications"))
        portal_disclaimer = True

    elif category == CAT_OFFER:
        eyebrow = "Award Offer"
        sch_title = str(payload.get("scholarship_title") or "Scholarship Offer")
        provider = str(payload.get("provider") or "").strip()
        ev = str(payload.get("event_type") or "created")
        if ev == "deadline_reminder":
            title = delivery.subject
            intro = str(
                payload.get("message") or f"Your response deadline for {sch_title} is approaching."
            )
        else:
            title = f"Award offer recorded: {sch_title}"
            intro = (
                f"Your award offer details for {sch_title}"
                + (f" ({provider})" if provider else "")
                + " have been saved in ScholarPal."
            )
        lines = []
        if payload.get("offer_amount") is not None:
            curr = str(payload.get("currency") or "MYR")
            lines.append(f"Award amount: {curr} {payload['offer_amount']:,.2f}")
        if payload.get("bond_duration_years") is not None:
            lines.append(f"Service bond: {payload['bond_duration_years']} year(s)")
        if payload.get("decision"):
            lines.append(f"Decision status: {str(payload['decision']).title()}")
        if payload.get("response_deadline"):
            lines.append(
                f"Response deadline: {format_myt_datetime(payload.get('response_deadline'))}"
            )
        sections.append(
            EmailSection(
                heading=sch_title,
                badge=str(payload.get("decision") or "pending").title(),
                lines=lines or ["Review and compare your offer terms before deciding."],
            )
        )
        cta_label = "Compare Offers"
        cta_url = build_safe_app_url(str(payload.get("path") or "/comparison"))

    elif category == CAT_SUPPORT_REPORT_UPDATE:
        eyebrow = "Support Update"
        rep_subj = str(payload.get("subject") or "Your support report")
        status_label = str(payload.get("status_label") or "Updated")
        admin_notes = str(payload.get("admin_notes") or "").strip()
        title = f"Support report {status_label.lower()}: {rep_subj}"
        intro = f'Your support report "{rep_subj}" has been marked as {status_label}.'
        lines = [f"Status: {status_label}"]
        if admin_notes:
            lines.append(f"Administrator notes: {admin_notes[:1000]}")
        sections.append(EmailSection(heading="Update Details", lines=lines))
        cta_label = "View Support Reports"
        cta_url = build_safe_app_url("/report")

    else:
        intro = str(payload.get("message") or "You have a new notification from ScholarPal.")
        cta_label = "Open ScholarPal"
        cta_url = build_safe_app_url(str(payload.get("path") or "/dashboard"))

    html_body, text_body = render_email_template(
        eyebrow=eyebrow,
        title=title,
        preheader=intro[:120],
        greeting=greeting,
        intro=intro,
        callout=callout,
        sections=sections,
        cta_label=cta_label,
        cta_url=cta_url,
        security_note_title=security_note_title,
        security_note_body=security_note_body,
        footer_note=footer_note,
        portal_disclaimer=portal_disclaimer,
        unsubscribe_url=unsub_url,
        preferences_url=prefs_url,
        rendered_at=delivery.created_at,
    )
    return EmailMessagePayload(
        to_email=delivery.recipient_email,
        subject=effective_subject,
        text_body=text_body,
        html_body=html_body,
        idempotency_key=delivery.idempotency_key,
        headers=extra_headers,
        tags=[{"name": "category", "value": category}],
    )


# ---------------------------------------------------------------------------
# Outbox Enqueue, Single Immediate Flush, and Bounded Batch Processor
# ---------------------------------------------------------------------------
async def enqueue_email(
    db: AsyncSession,
    *,
    user_id: str | None,
    recipient_email: str,
    category: str,
    idempotency_key: str,
    subject: str,
    payload: dict[str, Any],
    scheduled_for: datetime | None = None,
    commit: bool = False,
) -> EmailDelivery | None:
    """Idempotently enqueue an email in `email_deliveries`, honoring user preferences."""
    email_clean = (recipient_email or "").strip().lower()
    if not email_clean or "@" not in email_clean:
        return None

    if user_id and category not in SECURITY_CATEGORIES:
        pref = await db.scalar(select(EmailPreference).where(EmailPreference.user_id == user_id))
        if not is_category_enabled_for_pref(pref, category):
            return None

    existing = await db.scalar(
        select(EmailDelivery).where(EmailDelivery.idempotency_key == idempotency_key)
    )
    if existing is not None:
        return None

    now_utc = datetime.now(UTC)
    safe_payload = sanitize_email_payload(payload)
    row = EmailDelivery(
        id=f"eml_{uuid.uuid4().hex[:16]}",
        user_id=user_id,
        recipient_email=email_clean,
        category=category,
        idempotency_key=idempotency_key[:255],
        subject=subject[:255],
        payload=safe_payload,
        status="pending",
        attempts=0,
        scheduled_for=_as_utc(scheduled_for or now_utc),
        created_at=now_utc,
        updated_at=now_utc,
    )
    try:
        async with db.begin_nested():
            db.add(row)
            await db.flush()
    except IntegrityError:
        return None

    if commit:
        await db.commit()
    return row


async def _acquire_daily_quota_lock(db: AsyncSession, myt_date: str) -> None:
    """Serialize non-security daily quota reservation on PostgreSQL via xact advisory lock."""
    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        await db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
            {"lock_key": f"scholarpal_email_quota:{myt_date}"},
        )


async def _count_reserved_non_security_today(db: AsyncSession, day_start_utc: datetime) -> int:
    """Count non-security emails already sent or currently processing in the current MYT day."""
    return int(
        (
            await db.scalar(
                select(func.count(EmailDelivery.id)).where(
                    EmailDelivery.category.notin_(SECURITY_CATEGORIES),
                    or_(
                        and_(
                            EmailDelivery.status == "sent",
                            EmailDelivery.sent_at >= day_start_utc,
                        ),
                        and_(
                            EmailDelivery.status == "processing",
                            EmailDelivery.updated_at >= day_start_utc,
                        ),
                    ),
                )
            )
        )
        or 0
    )


async def _student_digest_already_claimed_today(
    db: AsyncSession,
    *,
    user_id: str,
    exclude_delivery_id: str,
    day_start_utc: datetime,
) -> bool:
    """Return True if a student digest was already sent or claimed today (MYT) for this user."""
    existing_id = await db.scalar(
        select(EmailDelivery.id)
        .where(
            EmailDelivery.user_id == user_id,
            EmailDelivery.category == CAT_NEW_SCHOLARSHIP_DIGEST,
            EmailDelivery.id != exclude_delivery_id,
            or_(
                and_(
                    EmailDelivery.status == "sent",
                    EmailDelivery.sent_at >= day_start_utc,
                ),
                and_(
                    EmailDelivery.status == "processing",
                    EmailDelivery.updated_at >= day_start_utc,
                ),
            ),
        )
        .limit(1)
    )
    return existing_id is not None


async def _revalidate_student_digest_payload(
    db: AsyncSession,
    delivery: EmailDelivery,
) -> tuple[dict[str, Any] | None, str | None]:
    """Revalidate pending student digest items against current approved, non-demo DB state.

    Returns `(filtered_payload, effective_subject)` or `(None, None)` if no valid items remain.
    """
    raw_payload = delivery.payload if isinstance(delivery.payload, dict) else {}
    raw_items = [item for item in (raw_payload.get("items") or []) if isinstance(item, dict)]
    raw_version_ids = [str(v) for v in (raw_payload.get("version_ids") or []) if v]
    if not raw_items:
        return None, None

    # Pair each digest item with its ScholarshipVersion ID (explicit field or positional match)
    item_version_pairs: list[tuple[dict[str, Any], str | None]] = []
    for idx, item in enumerate(raw_items):
        vid = str(item.get("version_id") or "").strip() or (
            raw_version_ids[idx] if idx < len(raw_version_ids) else None
        )
        item_version_pairs.append((item, vid))

    lookup_vids = [vid for _, vid in item_version_pairs if vid]
    valid_vids: set[str] = set()
    if lookup_vids:
        rows = (
            await db.execute(
                select(ScholarshipVersion.id)
                .join(Scholarship, Scholarship.id == ScholarshipVersion.scholarship_id)
                .where(
                    ScholarshipVersion.id.in_(lookup_vids),
                    ScholarshipVersion.status == VersionStatus.APPROVED.value,
                    Scholarship.is_demo.is_(False),
                    Scholarship.status != "demo",
                    Scholarship.status != "closed",
                    Scholarship.application_status != "closed",
                )
            )
        ).scalars()
        valid_vids = set(rows.all())

    kept_items: list[dict[str, Any]] = []
    kept_vids: list[str] = []
    for item, vid in item_version_pairs:
        if vid and vid in valid_vids:
            kept_items.append(item)
            kept_vids.append(vid)

    if not kept_items:
        return None, None

    updated_payload = dict(raw_payload)
    updated_payload["items"] = kept_items
    updated_payload["version_ids"] = kept_vids
    effective_subject = (
        delivery.subject
        if len(kept_items) == len(raw_items)
        else (
            f"ScholarPal Digest: {len(kept_items)} new approved "
            f"scholarship{'s' if len(kept_items) != 1 else ''}"
        )
    )
    return updated_payload, effective_subject


async def _deliver_outbox_row(
    db: AsyncSession,
    delivery_id: str,
    *,
    timeout: float | None = None,
    now: datetime | None = None,
) -> Literal["sent", "skipped", "failed", "pending", "not_claimed", "quota_limited", "deferred"]:
    now_utc = _as_utc(now or datetime.now(UTC))
    row = await db.get(EmailDelivery, delivery_id)
    if row is None or row.status != "pending":
        return "not_claimed"

    is_security = row.category in SECURITY_CATEGORIES

    # Re-check user preferences right before claiming/sending
    if row.user_id and not is_security:
        pref = await db.scalar(
            select(EmailPreference).where(EmailPreference.user_id == row.user_id)
        )
        if not is_category_enabled_for_pref(pref, row.category):
            claim_skip = await db.execute(
                update(EmailDelivery)
                .where(EmailDelivery.id == row.id, EmailDelivery.status == "pending")
                .values(
                    status="skipped",
                    last_error="Skipped due to user email preferences.",
                    updated_at=now_utc,
                )
            )
            await db.commit()
            return "skipped" if claim_skip.rowcount == 1 else "not_claimed"

    # Atomically enforce non-security daily quota & max-1 student digest per MYT delivery day
    # across ALL send paths (both scheduled sweeps and inline transactional flushes).
    day_start_utc = _myt_day_start_utc(now_utc)
    if not is_security:
        await _acquire_daily_quota_lock(db, _myt_date_str(now_utc))
        reserved_today = await _count_reserved_non_security_today(db, day_start_utc)
        if reserved_today >= settings.EMAIL_DAILY_LIMIT:
            await db.rollback()
            return "quota_limited"

        if row.category == CAT_NEW_SCHOLARSHIP_DIGEST and row.user_id:
            already_sent_today = await _student_digest_already_claimed_today(
                db,
                user_id=row.user_id,
                exclude_delivery_id=row.id,
                day_start_utc=day_start_utc,
            )
            if already_sent_today:
                next_day_utc = day_start_utc + timedelta(days=1)
                await db.execute(
                    update(EmailDelivery)
                    .where(EmailDelivery.id == row.id, EmailDelivery.status == "pending")
                    .values(scheduled_for=next_day_utc, updated_at=now_utc)
                )
                await db.commit()
                return "deferred"

    next_attempt = int(row.attempts or 0) + 1
    claim = await db.execute(
        update(EmailDelivery)
        .where(
            EmailDelivery.id == row.id,
            EmailDelivery.status == "pending",
            EmailDelivery.attempts == row.attempts,
        )
        .values(
            status="processing",
            attempts=next_attempt,
            updated_at=now_utc,
        )
    )
    await db.commit()
    if claim.rowcount != 1:
        return "not_claimed"

    # Refresh state after atomic claim commit
    claimed_row = await db.get(EmailDelivery, delivery_id)
    if claimed_row is None:
        return "not_claimed"

    payload_override: dict[str, Any] | None = None
    subject_override: str | None = None
    if claimed_row.category == CAT_NEW_SCHOLARSHIP_DIGEST:
        payload_override, subject_override = await _revalidate_student_digest_payload(
            db, claimed_row
        )
        if payload_override is None:
            await db.execute(
                update(EmailDelivery)
                .where(EmailDelivery.id == delivery_id)
                .values(
                    status="skipped",
                    last_error=(
                        "Skipped: digest scholarships are no longer approved, open, or non-demo."
                    ),
                    updated_at=datetime.now(UTC),
                )
            )
            await db.commit()
            return "skipped"

    try:
        message = render_delivery_message(
            claimed_row,
            payload_override=payload_override,
            subject_override=subject_override,
        )
        result = await send_email(message, timeout=timeout)
    except (EmailDeliveryError, Exception) as exc:
        err_msg = f"{type(exc).__name__}: {exc}"[:500]
        logger.warning(
            "Email delivery %s failed (attempt %d/%d): %s",
            delivery_id,
            next_attempt,
            settings.EMAIL_MAX_ATTEMPTS,
            err_msg,
        )
        if next_attempt >= settings.EMAIL_MAX_ATTEMPTS:
            new_status: Literal["failed", "pending"] = "failed"
            next_scheduled = claimed_row.scheduled_for
        else:
            new_status = "pending"
            backoff_minutes = 5 * (2 ** (next_attempt - 1))
            next_scheduled = now_utc + timedelta(minutes=backoff_minutes)

        await db.execute(
            update(EmailDelivery)
            .where(EmailDelivery.id == delivery_id)
            .values(
                status=new_status,
                last_error=err_msg,
                scheduled_for=next_scheduled,
                updated_at=datetime.now(UTC),
            )
        )
        await db.commit()
        return new_status

    if result.status == "skipped":
        await db.execute(
            update(EmailDelivery)
            .where(EmailDelivery.id == delivery_id)
            .values(
                status="skipped",
                last_error="Email delivery disabled (provider=disabled).",
                updated_at=datetime.now(UTC),
            )
        )
        await db.commit()
        return "skipped"

    await db.execute(
        update(EmailDelivery)
        .where(EmailDelivery.id == delivery_id)
        .values(
            status="sent",
            sent_at=now_utc,
            provider_message_id=result.message_id,
            last_error=None,
            updated_at=datetime.now(UTC),
        )
    )
    await db.commit()
    return "sent"


async def flush_email_delivery_now(db: AsyncSession, delivery_id: str) -> str:
    """Attempt one short-timeout immediate send in an isolated DB session.

    Using a separate session bound to the same engine guarantees that any rollback or
    transient error during inline delivery never expires ORM objects in the caller's session.
    """
    bind = db.get_bind()
    if bind is not None:
        async_bind = bind if isinstance(bind, AsyncEngine) else AsyncEngine(bind)
        session_factory = async_sessionmaker(
            bind=async_bind,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )
    else:
        session_factory = AsyncSessionLocal
    try:
        async with session_factory() as isolated_db:
            return await _deliver_outbox_row(
                isolated_db,
                delivery_id,
                timeout=settings.EMAIL_INLINE_TIMEOUT_SECONDS,
            )
    except Exception:
        logger.exception("Immediate email flush failed for %s; scheduler will retry", delivery_id)
        return "pending"


async def process_email_outbox(
    db: AsyncSession,
    *,
    max_batch: int | None = None,
    now: datetime | None = None,
    deadline: datetime | None = None,
) -> dict[str, int]:
    """Process due pending email_deliveries rows within batch, quota, and runtime budgets."""
    now_utc = _as_utc(now or datetime.now(UTC))
    deadline_utc = _as_utc(deadline) if deadline is not None else None
    batch_limit = min(max_batch or settings.EMAIL_BATCH_LIMIT, settings.EMAIL_BATCH_LIMIT)

    # 1. Reclaim any orphaned `processing` rows older than 10 minutes (serverless crash safety)
    stale_cutoff = now_utc - timedelta(minutes=10)
    await db.execute(
        update(EmailDelivery)
        .where(
            EmailDelivery.status == "processing",
            EmailDelivery.updated_at <= stale_cutoff,
            EmailDelivery.attempts < settings.EMAIL_MAX_ATTEMPTS,
        )
        .values(status="pending", updated_at=now_utc)
    )
    await db.execute(
        update(EmailDelivery)
        .where(
            EmailDelivery.status == "processing",
            EmailDelivery.updated_at <= stale_cutoff,
            EmailDelivery.attempts >= settings.EMAIL_MAX_ATTEMPTS,
        )
        .values(status="failed", last_error="Delivery worker timed out.", updated_at=now_utc)
    )
    await db.commit()

    due_rows = list(
        (
            await db.scalars(
                select(EmailDelivery)
                .where(
                    EmailDelivery.status == "pending",
                    EmailDelivery.scheduled_for <= now_utc,
                    EmailDelivery.attempts < settings.EMAIL_MAX_ATTEMPTS,
                )
                .order_by(
                    (EmailDelivery.category == CAT_SECURITY).desc(),
                    EmailDelivery.scheduled_for.asc(),
                    EmailDelivery.created_at.asc(),
                )
                .limit(batch_limit)
            )
        ).all()
    )

    sent_count = 0
    failed_count = 0
    skipped_count = 0
    quota_exhausted = False

    for row in due_rows:
        if deadline_utc is not None and datetime.now(UTC) >= deadline_utc:
            logger.info("Email outbox sweep paused at shared runtime deadline.")
            break
        is_security = row.category in SECURITY_CATEGORIES
        if quota_exhausted and not is_security:
            continue

        remaining_timeout: float | None = None
        if deadline_utc is not None:
            remaining_s = (deadline_utc - datetime.now(UTC)).total_seconds()
            if remaining_s <= 0.5:
                break
            remaining_timeout = min(float(settings.EMAIL_TIMEOUT_SECONDS), remaining_s)

        outcome = await _deliver_outbox_row(db, row.id, timeout=remaining_timeout, now=now_utc)
        if outcome == "sent":
            sent_count += 1
        elif outcome == "failed":
            failed_count += 1
        elif outcome == "skipped":
            skipped_count += 1
        elif outcome == "quota_limited" and not is_security:
            quota_exhausted = True

    outbox_pending = int(
        (
            await db.scalar(
                select(func.count(EmailDelivery.id)).where(EmailDelivery.status == "pending")
            )
        )
        or 0
    )
    return {
        "emails_sent": sent_count,
        "emails_failed": failed_count,
        "emails_skipped": skipped_count,
        "outbox_pending": outbox_pending,
    }


async def process_email_outbox_job(
    *,
    session_factory: async_sessionmaker[AsyncSession] = AsyncSessionLocal,
    max_batch: int | None = None,
    now: datetime | None = None,
    deadline: datetime | None = None,
) -> dict[str, int]:
    """Scheduled background job entry point for digest generation + outbox delivery."""
    async with session_factory() as db:
        try:
            await enqueue_new_scholarship_digests(db, now=now)
        except Exception:
            logger.exception("Failed building new-scholarship student digests")
            await db.rollback()
        summary = await process_email_outbox(db, max_batch=max_batch, now=now, deadline=deadline)
    if any(summary.values()):
        logger.info("Email outbox tick completed: %s", summary)
    return summary


# ---------------------------------------------------------------------------
# Event Matrix Enqueue Helpers
# ---------------------------------------------------------------------------
async def _list_active_admins(db: AsyncSession) -> list[User]:
    return list(
        (
            await db.scalars(
                select(User).where(
                    User.role == UserRole.ADMINISTRATOR.value,
                    User.is_active.is_(True),
                )
            )
        ).all()
    )


async def enqueue_security_email(
    db: AsyncSession,
    *,
    user: User,
    event_type: Literal["password_changed", "password_reset", "oauth_linked"],
    idempotency_key: str,
    provider: str | None = None,
    commit: bool = True,
    flush_now: bool = True,
) -> EmailDelivery | None:
    if event_type == "oauth_linked":
        prov_label = (provider or "External").title()
        subject = f"{prov_label} sign-in linked to your ScholarPal account"
    elif event_type == "password_reset":
        subject = "Your ScholarPal password was reset"
    else:
        subject = "Your ScholarPal password was changed"

    row = await enqueue_email(
        db,
        user_id=user.id,
        recipient_email=user.email,
        category=CAT_SECURITY,
        idempotency_key=idempotency_key,
        subject=subject,
        payload={
            "event_type": event_type,
            "provider": provider,
            "recipient_name": user.full_name,
            "occurred_at": datetime.now(UTC).isoformat(),
        },
        commit=commit,
    )
    if row is not None and flush_now and commit:
        await flush_email_delivery_now(db, row.id)
    return row


def _outcome_group(outcome: str) -> str:
    if outcome == CrawlOutcome.BLOCKED_403.value:
        return "blocked"
    if outcome == CrawlOutcome.TIMEOUT.value:
        return "timeout"
    if outcome in {CrawlOutcome.PARSE_ERROR.value, CrawlOutcome.EMPTY_UNEXPECTED.value}:
        return "parse_or_empty"
    if outcome == CrawlOutcome.NETWORK_ERROR.value:
        return "network"
    return "recovered"


async def enqueue_admin_source_alert(
    db: AsyncSession,
    *,
    source: Source,
    outcome: str,
    consecutive_failures: int,
    prev_consecutive_failures: int,
    error_summary: str | None = None,
    now: datetime | None = None,
) -> int:
    """Enqueue deduplicated portal failure/recovery alerts to administrators (Rule 4 safe)."""
    is_failure = outcome in FAILURE_OUTCOMES
    is_recovery = (not is_failure) and prev_consecutive_failures >= 2

    if is_failure and consecutive_failures < 2:
        return 0
    if not is_failure and not is_recovery:
        return 0

    now_utc = _as_utc(now or datetime.now(UTC))
    myt_date = _myt_date_str(now_utc)
    group = "recovered" if is_recovery else _outcome_group(outcome)
    subject = (
        f"[ScholarPal] Portal recovered: {source.name}"
        if is_recovery
        else f"[ScholarPal] Portal crawl alert: {source.name} ({outcome})"
    )

    admins = await _list_active_admins(db)
    enqueued = 0
    for admin in admins:
        row = await enqueue_email(
            db,
            user_id=admin.id,
            recipient_email=admin.email,
            category=CAT_ADMIN_SOURCE_ALERT,
            idempotency_key=f"source_alert:{admin.id}:{source.id}:{group}:{myt_date}",
            subject=subject,
            payload={
                "recipient_name": admin.full_name,
                "source_id": source.id,
                "source_name": source.name,
                "outcome": outcome,
                "consecutive_failures": consecutive_failures,
                "is_recovery": is_recovery,
                "error_summary": (error_summary or "")[:300] or None,
                "checked_at": now_utc.isoformat(),
            },
            commit=False,
        )
        if row is not None:
            enqueued += 1
    if enqueued:
        await db.commit()
    return enqueued


async def enqueue_admin_crawl_digest(
    db: AsyncSession,
    *,
    run_batch_id: str,
    crawled_source_ids: list[str] | None = None,
    created_version_ids: list[str] | None = None,
    created_clarification_ids: list[str] | None = None,
    since: datetime | None = None,
    trigger_label: str = "Scheduled crawler sync",
    now: datetime | None = None,
) -> int:
    """Enqueue one batched crawl/import review digest per admin per run (never per item)."""
    now_utc = _as_utc(now or datetime.now(UTC))
    myt_date = _myt_date_str(now_utc)

    source_names: list[str] = []
    if crawled_source_ids:
        src_rows = list(
            (await db.scalars(select(Source).where(Source.id.in_(crawled_source_ids)))).all()
        )
        source_names = [s.name for s in src_rows]

    # Collect reviewable drafts created in this run
    if created_version_ids is not None:
        draft_rows = (
            list(
                (
                    await db.scalars(
                        select(ScholarshipVersion).where(
                            ScholarshipVersion.id.in_(created_version_ids),
                            ScholarshipVersion.status.in_(
                                [VersionStatus.DRAFT.value, VersionStatus.PENDING.value]
                            ),
                        )
                    )
                ).all()
            )
            if created_version_ids
            else []
        )
    else:
        cutoff = _as_utc(since) if since is not None else now_utc - timedelta(hours=1)
        draft_rows = list(
            (
                await db.scalars(
                    select(ScholarshipVersion)
                    .where(
                        ScholarshipVersion.status.in_(
                            [VersionStatus.DRAFT.value, VersionStatus.PENDING.value]
                        ),
                        ScholarshipVersion.created_at >= cutoff,
                    )
                    .order_by(ScholarshipVersion.created_at.desc())
                    .limit(50)
                )
            ).all()
        )

    if created_clarification_ids is not None:
        clar_count = len(created_clarification_ids)
    else:
        clar_stmt = select(func.count(ExtractionReview.id)).where(
            ExtractionReview.review_status == "needs_clarification",
        )
        if crawled_source_ids:
            clar_stmt = clar_stmt.join(
                Scholarship, Scholarship.id == ExtractionReview.scholarship_id
            ).where(Scholarship.source_id.in_(crawled_source_ids))
        clar_count = int((await db.scalar(clar_stmt)) or 0)

    draft_ids = [v.id for v in draft_rows]
    conflict_count = 0
    ai_pending_count = sum(
        1 for v in draft_rows if getattr(v, "ai_verification_status", None) == "ai_pending"
    )
    for v in draft_rows:
        for warn in v.extraction_warnings or []:
            if isinstance(warn, dict) and warn.get("code") in {
                "CROSS_SOURCE_CONFLICT",
                "CROSS_PORTAL_DUPLICATE",
            }:
                conflict_count += 1
    if draft_ids:
        contradicted_count = int(
            (
                await db.scalar(
                    select(func.count(EvidenceCheck.id)).where(
                        EvidenceCheck.scholarship_version_id.in_(draft_ids),
                        or_(
                            EvidenceCheck.jev_label == EvidenceLabel.CONTRADICTED.value,
                            EvidenceCheck.jev_label == "CONTRADICTED",
                        ),
                    )
                )
            )
            or 0
        )
        conflict_count += contradicted_count

    if not draft_rows and clar_count == 0 and conflict_count == 0:
        return 0

    subject = (
        f"[ScholarPal Admin] {len(draft_rows)} draft(s) & {clar_count} clarification(s) "
        "awaiting review"
    )
    admins = await _list_active_admins(db)
    enqueued = 0
    for admin in admins:
        row = await enqueue_email(
            db,
            user_id=admin.id,
            recipient_email=admin.email,
            category=CAT_ADMIN_CRAWL_DIGEST,
            idempotency_key=f"crawl_digest:{admin.id}:{myt_date}:{run_batch_id}",
            subject=subject,
            payload={
                "recipient_name": admin.full_name,
                "trigger_label": trigger_label,
                "portals_crawled": source_names,
                "new_drafts_count": len(draft_rows),
                "new_clarifications_count": clar_count,
                "conflict_count": conflict_count,
                "ai_pending_count": ai_pending_count,
                "draft_titles": [v.title for v in draft_rows[:10]],
            },
            commit=False,
        )
        if row is not None:
            enqueued += 1
    if enqueued:
        await db.commit()
    return enqueued


async def enqueue_admin_support_report_alert(
    db: AsyncSession,
    *,
    report: SupportReport,
    scholarship_title: str | None = None,
    flush_now: bool = True,
) -> int:
    admins = await _list_active_admins(db)
    created_ids: list[str] = []
    for admin in admins:
        if admin.id == report.user_id:
            continue
        row = await enqueue_email(
            db,
            user_id=admin.id,
            recipient_email=admin.email,
            category=CAT_ADMIN_SUPPORT_REPORT,
            idempotency_key=f"admin_support_report:{admin.id}:{report.id}",
            subject=f"[ScholarPal Support] {report.category}: {report.subject}"[:255],
            payload={
                "recipient_name": admin.full_name,
                "report_id": report.id,
                "category": report.category,
                "subject": report.subject,
                "scholarship_title": scholarship_title,
            },
            commit=False,
        )
        if row is not None:
            created_ids.append(row.id)
    if created_ids:
        await db.commit()
        if flush_now:
            for delivery_id in created_ids:
                await flush_email_delivery_now(db, delivery_id)
    return len(created_ids)


async def enqueue_support_report_update_email(
    db: AsyncSession,
    *,
    report: SupportReport,
    flush_now: bool = True,
) -> EmailDelivery | None:
    user = await db.get(User, report.user_id)
    if user is None or not user.is_active:
        return None
    status_label = "Resolved" if report.status == "resolved" else "Dismissed"
    row = await enqueue_email(
        db,
        user_id=user.id,
        recipient_email=user.email,
        category=CAT_SUPPORT_REPORT_UPDATE,
        idempotency_key=(
            f"support_report_update:{report.id}:{report.status}:"
            f"{report.resolved_at.isoformat() if report.resolved_at else 'none'}"
        ),
        subject=f"Your ScholarPal support report was {status_label.lower()}",
        payload={
            "recipient_name": user.full_name,
            "report_id": report.id,
            "subject": report.subject,
            "status_label": status_label,
            "admin_notes": report.admin_notes,
        },
        commit=True,
    )
    if row is not None and flush_now:
        await flush_email_delivery_now(db, row.id)
    return row


async def enqueue_interview_email(
    db: AsyncSession,
    *,
    user: User,
    event_type: Literal["created", "rescheduled", "status_changed", "conflict"],
    interview_id: str,
    scholarship_title: str | None,
    round_name: str,
    scheduled_at: datetime,
    duration_minutes: int,
    interview_format: str,
    location_or_link: str | None,
    status_label: str,
    idempotency_key: str,
    flush_now: bool = True,
) -> EmailDelivery | None:
    title_text = scholarship_title or "your scholarship application"
    if event_type == "conflict":
        subject = f"Interview conflict detected: {title_text}"
    elif event_type == "rescheduled":
        subject = f"Interview rescheduled: {title_text}"
    elif event_type == "status_changed":
        subject = f"Interview {status_label}: {title_text}"
    else:
        subject = f"Interview scheduled: {title_text}"

    row = await enqueue_email(
        db,
        user_id=user.id,
        recipient_email=user.email,
        category=CAT_INTERVIEW,
        idempotency_key=idempotency_key,
        subject=subject[:255],
        payload={
            "recipient_name": user.full_name,
            "event_type": event_type,
            "interview_id": interview_id,
            "scholarship_title": scholarship_title,
            "round_name": round_name,
            "scheduled_at": _as_utc(scheduled_at).isoformat(),
            "duration_minutes": duration_minutes,
            "format": interview_format,
            "location_or_link": location_or_link,
            "status": status_label,
            "path": f"/interviews#interview-{interview_id}",
        },
        commit=True,
    )
    if row is not None and flush_now:
        await flush_email_delivery_now(db, row.id)
    return row


async def enqueue_offer_email(
    db: AsyncSession,
    *,
    user: User,
    offer_id: str,
    scholarship_title: str | None,
    provider: str | None,
    offer_amount: float | None,
    currency: str,
    bond_duration_years: int | None,
    decision: str,
    response_deadline: datetime | None,
    flush_now: bool = True,
) -> EmailDelivery | None:
    title_text = scholarship_title or "your scholarship"
    row = await enqueue_email(
        db,
        user_id=user.id,
        recipient_email=user.email,
        category=CAT_OFFER,
        idempotency_key=f"offer_created:{offer_id}",
        subject=f"Award offer recorded: {title_text}"[:255],
        payload={
            "recipient_name": user.full_name,
            "event_type": "created",
            "offer_id": offer_id,
            "scholarship_title": scholarship_title,
            "provider": provider,
            "offer_amount": offer_amount,
            "currency": currency,
            "bond_duration_years": bond_duration_years,
            "decision": decision,
            "response_deadline": (
                _as_utc(response_deadline).isoformat() if response_deadline else None
            ),
            "path": "/comparison",
        },
        commit=True,
    )
    if row is not None and flush_now:
        await flush_email_delivery_now(db, row.id)
    return row


async def enqueue_reminder_email(
    db: AsyncSession,
    *,
    reminder: Reminder,
    scholarship_title: str | None = None,
    official_portal_url: str | None = None,
    scheduled_at: datetime | None = None,
    round_name: str | None = None,
    response_deadline: datetime | None = None,
) -> EmailDelivery | None:
    """Enqueue an email mirroring a due dispatched Reminder (deduped by reminder.id)."""
    user = await db.get(User, reminder.user_id)
    if user is None or not user.is_active:
        return None

    rem_type = (reminder.reminder_type or "custom").strip().lower()
    if rem_type == "interview":
        category = CAT_INTERVIEW
        subject = f"Upcoming interview reminder: {scholarship_title or 'ScholarPal'}"
        payload: dict[str, Any] = {
            "recipient_name": user.full_name,
            "event_type": "reminder",
            "interview_id": reminder.interview_id,
            "scholarship_title": scholarship_title,
            "round_name": round_name or "Interview",
            "scheduled_at": _as_utc(scheduled_at).isoformat() if scheduled_at else None,
            "message": reminder.message,
            "path": (
                f"/interviews#interview-{reminder.interview_id}"
                if reminder.interview_id
                else "/interviews"
            ),
        }
    elif rem_type == "offer_deadline":
        category = CAT_OFFER
        subject = f"Offer response deadline approaching: {scholarship_title or 'Award Offer'}"
        payload = {
            "recipient_name": user.full_name,
            "event_type": "deadline_reminder",
            "scholarship_title": scholarship_title,
            "message": reminder.message,
            "decision": "pending",
            "response_deadline": (
                _as_utc(response_deadline).isoformat() if response_deadline else None
            ),
            "path": "/comparison",
        }
    else:
        category = CAT_DEADLINE_REMINDER
        subject = f"Application deadline reminder: {scholarship_title or 'Tracked Scholarship'}"
        payload = {
            "recipient_name": user.full_name,
            "scholarship_title": scholarship_title,
            "message": reminder.message,
            "official_portal_url": official_portal_url,
            "path": (
                f"/applications#application-{reminder.application_id}"
                if reminder.application_id
                else "/applications"
            ),
        }

    return await enqueue_email(
        db,
        user_id=user.id,
        recipient_email=user.email,
        category=category,
        idempotency_key=f"reminder:{reminder.id}",
        subject=subject[:255],
        payload=payload,
        commit=False,
    )


async def enqueue_scholarship_update_email(
    db: AsyncSession,
    *,
    user_id: str,
    scholarship_id: str,
    scholarship_title: str,
    provider: str | None,
    official_portal_url: str | None,
    new_version_id: str,
    changes: list[str],
) -> EmailDelivery | None:
    """Enqueue an email for a student tracking an approved scholarship that was updated."""
    user = await db.get(User, user_id)
    if user is None or not user.is_active:
        return None
    return await enqueue_email(
        db,
        user_id=user.id,
        recipient_email=user.email,
        category=CAT_SCHOLARSHIP_UPDATE,
        idempotency_key=f"scholarship_update:{user_id}:{scholarship_id}:{new_version_id}",
        subject=f"Scholarship updated: {scholarship_title}"[:255],
        payload={
            "recipient_name": user.full_name,
            "scholarship_id": scholarship_id,
            "scholarship_title": scholarship_title,
            "provider": provider,
            "official_portal_url": official_portal_url,
            "version_id": new_version_id,
            "changes": changes[:10],
            "path": f"/scholarships/{scholarship_id}?version={new_version_id}",
        },
        commit=False,
    )


async def enqueue_new_scholarship_digests(
    db: AsyncSession,
    *,
    now: datetime | None = None,
    lookback_hours: int = 26,
) -> int:
    """
    Batch newly human-approved non-demo scholarships into at most 1 digest per student
    per MYT day (`new_sch_digest:{user_id}:{myt_date}`).
    - Rule 1: Uses strictly deterministic `evaluate_requirements` (never LLM).
    - Rule 3: Strictly filters `VersionStatus.APPROVED`, `is_demo=False`, `status != 'demo'`.
    """
    now_utc = _as_utc(now or datetime.now(UTC))
    myt_date = _myt_date_str(now_utc)
    cutoff = now_utc - timedelta(hours=lookback_hours)

    approved_rows = (
        await db.execute(
            select(ScholarshipVersion, Scholarship)
            .join(Scholarship, Scholarship.id == ScholarshipVersion.scholarship_id)
            .where(
                ScholarshipVersion.status == VersionStatus.APPROVED.value,
                ScholarshipVersion.approved_at.is_not(None),
                ScholarshipVersion.approved_at >= cutoff,
                Scholarship.is_demo.is_(False),
                Scholarship.status != "demo",
                Scholarship.status != "closed",
                Scholarship.application_status != "closed",
            )
            .order_by(ScholarshipVersion.approved_at.desc())
            .limit(50)
        )
    ).all()

    if not approved_rows:
        return 0

    version_ids = [ver.id for ver, _ in approved_rows]
    reqs_by_version: dict[str, list[RequirementView]] = defaultdict(list)
    req_rows = (
        await db.scalars(
            select(Requirement).where(Requirement.scholarship_version_id.in_(version_ids))
        )
    ).all()
    for req in req_rows:
        reqs_by_version[req.scholarship_version_id].append(RequirementView.model_validate(req))

    students = list(
        (
            await db.scalars(
                select(User).where(
                    User.role == UserRole.STUDENT.value,
                    User.is_active.is_(True),
                )
            )
        ).all()
    )
    if not students:
        return 0

    student_ids = [s.id for s in students]
    prefs_by_user = {
        p.user_id: p
        for p in (
            await db.scalars(
                select(EmailPreference).where(EmailPreference.user_id.in_(student_ids))
            )
        ).all()
    }
    profiles_by_user = {
        p.user_id: p
        for p in (
            await db.scalars(select(StudentProfile).where(StudentProfile.user_id.in_(student_ids)))
        ).all()
    }

    # Avoid re-announcing versions already included in a student's recent digests
    recent_digests = (
        await db.scalars(
            select(EmailDelivery).where(
                EmailDelivery.user_id.in_(student_ids),
                EmailDelivery.category == CAT_NEW_SCHOLARSHIP_DIGEST,
                EmailDelivery.created_at >= now_utc - timedelta(days=3),
            )
        )
    ).all()
    announced_by_user: dict[str, set[str]] = defaultdict(set)
    existing_today_users: set[str] = set()
    for d in recent_digests:
        if d.user_id:
            if d.idempotency_key == f"new_sch_digest:{d.user_id}:{myt_date}":
                existing_today_users.add(d.user_id)
            if isinstance(d.payload, dict):
                for vid in d.payload.get("version_ids") or []:
                    announced_by_user[d.user_id].add(str(vid))

    enqueued = 0
    for student in students:
        if student.id in existing_today_users:
            continue
        pref = prefs_by_user.get(student.id)
        if not is_category_enabled_for_pref(pref, CAT_NEW_SCHOLARSHIP_DIGEST):
            continue

        already_sent = announced_by_user.get(student.id, set())
        profile = profiles_by_user.get(student.id)
        profile_view = ProfileView.from_profile(profile) if profile is not None else None

        matched_items: list[tuple[int, dict[str, Any], str]] = []
        for ver, sch in approved_rows:
            if ver.id in already_sent:
                continue
            # Belt-and-suspenders Rule 3 check
            if ver.status != VersionStatus.APPROVED.value or sch.is_demo or sch.status == "demo":
                continue

            rank = 1
            badge = "New Approved"
            if profile_view is not None:
                overall, _evals, _msg, _reason = evaluate_requirements(
                    profile_view,
                    reqs_by_version.get(ver.id, []),
                    field_restrictions=ver.field_restrictions,
                )
                if overall == OverallEligibility.DOES_NOT_MEET:
                    continue
                if overall == OverallEligibility.MEETS_REQUIREMENTS:
                    rank = 0
                    badge = "Meets recorded requirements"
                else:
                    rank = 1
                    badge = "Needs clarification"

            deadline_val = ver.deadline or sch.deadline
            matched_items.append(
                (
                    rank,
                    {
                        "scholarship_id": sch.id,
                        "version_id": ver.id,
                        "title": ver.title or sch.title,
                        "provider": sch.provider,
                        "application_cycle": ver.application_cycle,
                        "deadline_myt": (
                            format_myt_datetime(deadline_val) if deadline_val else None
                        ),
                        "match_badge": badge,
                        "official_portal_url": sch.official_portal_url,
                        "path": f"/scholarships/{sch.id}",
                    },
                    ver.id,
                )
            )

        if not matched_items:
            continue

        matched_items.sort(key=lambda item: item[0])
        selected = matched_items[:12]
        items_payload = [item for _, item, _ in selected]
        included_version_ids = [vid for _, _, vid in selected]

        row = await enqueue_email(
            db,
            user_id=student.id,
            recipient_email=student.email,
            category=CAT_NEW_SCHOLARSHIP_DIGEST,
            idempotency_key=f"new_sch_digest:{student.id}:{myt_date}",
            subject=(
                f"ScholarPal Digest: {len(items_payload)} new approved "
                f"scholarship{'s' if len(items_payload) != 1 else ''}"
            ),
            payload={
                "recipient_name": student.full_name,
                "version_ids": included_version_ids,
                "items": items_payload,
            },
            commit=False,
        )
        if row is not None:
            enqueued += 1

    if enqueued:
        await db.commit()
    return enqueued
