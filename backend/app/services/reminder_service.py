"""
Idempotent reminder generation and in-app notification delivery service.
Reuses the existing SchedulerRunner daemon (`backend/app/jobs/runner.py`).
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.db import AsyncSessionLocal
from app.domain.applications_interviews.models import (
    Application,
    ApplicationStage,
    AwardOffer,
    Interview,
)
from app.domain.audit_notifications.models import AuditLog, Notification, Reminder
from app.domain.scholarship_discovery.models import Scholarship
from app.domain.shared_enums import ApplicationStatus, DeadlineType
from app.repositories.base import with_row_lock
from app.services.deadline_status import compute_effective_deadline_status
from app.services.email_notification_service import enqueue_reminder_email
from app.services.scholarship_catalogue import (
    load_latest_approved_versions,
    resolve_effective_title,
)

logger = logging.getLogger(__name__)

MYT_ZONE = ZoneInfo("Asia/Kuala_Lumpur")
DEFAULT_REMINDER_INTERVALS_DAYS: tuple[int, ...] = (7, 3, 1, 0)
OFFER_REMINDER_INTERVALS_DAYS: tuple[int, ...] = (3, 1)
TERMINAL_OR_SUBMITTED_STAGES = {
    ApplicationStage.SUBMITTED.value,
    ApplicationStage.OFFERED.value,
    ApplicationStage.UNSUCCESSFUL.value,
    ApplicationStage.WITHDRAWN.value,
}
ACTIVE_INTERVIEW_STATUSES = {"scheduled", "rescheduled"}


def _as_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _format_myt(dt: datetime) -> str:
    return _as_utc(dt).astimezone(MYT_ZONE).strftime("%d %b %Y, %I:%M %p MYT")


async def _create_reminder_idempotent(
    db: AsyncSession,
    *,
    user_id: str,
    reminder_key: str,
    reminder_type: str,
    remind_at: datetime,
    message: str,
    application_id: str | None = None,
    interview_id: str | None = None,
) -> bool:
    """Insert a reminder once per (user_id, reminder_key); cancelled keys stay suppressed."""
    existing = (
        await db.execute(
            select(Reminder.id).where(
                Reminder.user_id == user_id,
                Reminder.reminder_key == reminder_key,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return False

    reminder = Reminder(
        id=f"rem_{uuid.uuid4().hex[:12]}",
        user_id=user_id,
        application_id=application_id,
        interview_id=interview_id,
        remind_at=_as_utc(remind_at),
        reminder_type=reminder_type,
        reminder_key=reminder_key,
        message=message,
        is_sent=False,
        is_cancelled=False,
        suppressed_at=None,
    )
    try:
        async with db.begin_nested():
            db.add(reminder)
            await db.flush()
        return True
    except IntegrityError:
        return False


async def suppress_pending_deadline_reminders(
    db: AsyncSession,
    *,
    application_id: str,
    user_id: str | None = None,
    reason: str,
    now: datetime | None = None,
    created_at_cutoff: datetime | None = None,
) -> int:
    """
    Soft-suppress pending deadline reminders via Reminder.is_cancelled/suppressed_at
    and record append-only AuditLog entries (never deletes AuditLog rows).
    """
    now_utc = _as_utc(now or datetime.now(UTC))
    stmt = select(Reminder).where(
        Reminder.application_id == application_id,
        Reminder.reminder_type == "deadline",
        Reminder.is_sent.is_(False),
        Reminder.is_cancelled.is_(False),
    )
    if user_id is not None:
        stmt = stmt.where(Reminder.user_id == user_id)
    if created_at_cutoff is not None:
        stmt = stmt.where(Reminder.created_at <= _as_utc(created_at_cutoff))

    pending = list((await db.execute(stmt)).scalars().all())
    for rem in pending:
        rem.is_cancelled = True
        rem.suppressed_at = now_utc
        db.add(
            AuditLog(
                id=f"aud_{uuid.uuid4().hex[:16]}",
                actor_id=rem.user_id,
                action="reminder_suppressed",
                entity_type="reminder_key",
                entity_id=rem.reminder_key or rem.id,
                changes={
                    "reminder_id": rem.id,
                    "application_id": application_id,
                    "reason": reason,
                    "suppressed_at": now_utc.isoformat(),
                },
            )
        )
    if pending:
        await db.flush()
    return len(pending)


async def generate_deadline_reminders(
    db: AsyncSession,
    *,
    now: datetime,
    intervals_days: Sequence[int] = DEFAULT_REMINDER_INTERVALS_DAYS,
) -> int:
    """Generate idempotent reminders for upcoming application deadlines."""
    now_utc = _as_utc(now)
    created_count = 0

    stmt = (
        select(Application, Scholarship)
        .join(Scholarship, Scholarship.id == Application.scholarship_id)
        .where(Application.stage.notin_(TERMINAL_OR_SUBMITTED_STAGES))
    )
    rows = (await db.execute(stmt)).all()
    approved_by_scholarship = await load_latest_approved_versions(
        db, [scholarship.id for _, scholarship in rows]
    )

    for app_obj, scholarship in rows:
        if scholarship.is_demo or scholarship.status == "demo":
            continue
        approved_ver = approved_by_scholarship.get(scholarship.id)
        eff = compute_effective_deadline_status(scholarship, approved_ver, now=now_utc)
        if eff.deadline_passed or eff.application_status == ApplicationStatus.CLOSED:
            await suppress_pending_deadline_reminders(
                db,
                application_id=app_obj.id,
                user_id=app_obj.student_id,
                reason="deadline_passed_or_closed",
                now=now_utc,
            )
            continue
        if eff.deadline is None or eff.deadline_type != DeadlineType.FIXED:
            continue

        deadline_utc = eff.deadline
        title = resolve_effective_title(scholarship, approved_ver) or scholarship.title
        for days_before in intervals_days:
            if days_before < 0:
                continue
            remind_at = deadline_utc - timedelta(days=days_before)
            label = "today" if days_before == 0 else f"in {days_before} day(s)"
            key = f"deadline:{app_obj.id}:{days_before}d:{deadline_utc.date().isoformat()}"
            msg = f"Application deadline for {title} is {label} ({_format_myt(deadline_utc)})."
            if await _create_reminder_idempotent(
                db,
                user_id=app_obj.student_id,
                reminder_key=key,
                reminder_type="deadline",
                remind_at=remind_at,
                message=msg,
                application_id=app_obj.id,
            ):
                created_count += 1

    return created_count


async def generate_interview_reminders(
    db: AsyncSession,
    *,
    now: datetime,
    intervals_days: Sequence[int] = DEFAULT_REMINDER_INTERVALS_DAYS,
) -> int:
    """Generate idempotent reminders for upcoming scheduled/rescheduled interviews."""
    now_utc = _as_utc(now)
    created_count = 0

    stmt = (
        select(Interview, Application, Scholarship)
        .join(Application, Application.id == Interview.application_id)
        .join(Scholarship, Scholarship.id == Application.scholarship_id)
        .where(Interview.status.in_(ACTIVE_INTERVIEW_STATUSES))
    )
    rows = (await db.execute(stmt)).all()
    approved_by_scholarship = await load_latest_approved_versions(
        db, [scholarship.id for _, _, scholarship in rows]
    )

    for interview, app_obj, scholarship in rows:
        scheduled_utc = _as_utc(interview.scheduled_at)
        if scheduled_utc < now_utc:
            continue

        approved_ver = approved_by_scholarship.get(scholarship.id)
        title = resolve_effective_title(scholarship, approved_ver) or scholarship.title
        for days_before in intervals_days:
            if days_before < 0:
                continue
            remind_at = scheduled_utc - timedelta(days=days_before)
            label = "today" if days_before == 0 else f"in {days_before} day(s)"
            key = f"interview:{interview.id}:{days_before}d:{scheduled_utc.isoformat()}"
            msg = (
                f"Interview ({interview.round_name}) for {title} "
                f"is {label} at {_format_myt(scheduled_utc)}."
            )
            if await _create_reminder_idempotent(
                db,
                user_id=app_obj.student_id,
                reminder_key=key,
                reminder_type="interview",
                remind_at=remind_at,
                message=msg,
                application_id=app_obj.id,
                interview_id=interview.id,
            ):
                created_count += 1

    return created_count


def _offer_deadline_stamp(deadline_utc: datetime) -> str:
    return _as_utc(deadline_utc).strftime("%Y%m%dT%H%M%SZ")


def _extract_offer_deadline_stamp(reminder_key: str | None) -> str | None:
    if not reminder_key or not reminder_key.startswith("offer_deadline:"):
        return None
    parts = reminder_key.split(":")
    return parts[-1] if len(parts) >= 4 else None


def _format_remaining_window(deadline_utc: datetime, reference_utc: datetime) -> str:
    """Format human-accurate remaining time between `reference_utc` and `deadline_utc`."""
    delta_seconds = max(0.0, (_as_utc(deadline_utc) - _as_utc(reference_utc)).total_seconds())
    total_hours = int(delta_seconds // 3600)
    if total_hours < 1:
        return "in less than 1 hour"
    if total_hours < 24:
        return f"in {total_hours} hour(s)"
    days = max(1, round(delta_seconds / 86400.0))
    return f"in {days} day(s)"


async def generate_offer_deadline_reminders(
    db: AsyncSession,
    *,
    now: datetime,
    intervals_days: Sequence[int] = OFFER_REMINDER_INTERVALS_DAYS,
) -> int:
    """Generate idempotent reminders (3d, 1d) for pending AwardOffer response deadlines.

    Binds each reminder key to the full UTC deadline timestamp, cancels obsolete unsent
    reminders when the deadline changes, and coalesces already-elapsed intervals into a
    single catch-up reminder with an accurate remaining-time label.
    """
    now_utc = _as_utc(now)
    created_count = 0

    stmt = (
        select(AwardOffer, Application, Scholarship)
        .join(Application, Application.id == AwardOffer.application_id)
        .join(Scholarship, Scholarship.id == Application.scholarship_id)
        .where(
            AwardOffer.decision == "pending",
            AwardOffer.response_deadline.is_not(None),
            Application.stage != ApplicationStage.WITHDRAWN.value,
        )
    )
    rows = (await db.execute(stmt)).all()
    approved_by_scholarship = await load_latest_approved_versions(
        db, [scholarship.id for _, _, scholarship in rows]
    )

    valid_intervals = sorted({int(d) for d in intervals_days if int(d) >= 0}, reverse=True)

    for offer, app_obj, scholarship in rows:
        if scholarship.is_demo or scholarship.status == "demo" or offer.response_deadline is None:
            continue
        deadline_utc = _as_utc(offer.response_deadline)
        if deadline_utc < now_utc:
            continue

        stamp = _offer_deadline_stamp(deadline_utc)
        # Suppress any unsent offer reminders bound to an older response_deadline timestamp
        existing_unsent = (
            await db.scalars(
                select(Reminder).where(
                    Reminder.application_id == app_obj.id,
                    Reminder.reminder_type == "offer_deadline",
                    Reminder.is_sent.is_(False),
                    Reminder.is_cancelled.is_(False),
                )
            )
        ).all()
        for stale_rem in existing_unsent:
            if _extract_offer_deadline_stamp(stale_rem.reminder_key) != stamp:
                stale_rem.is_cancelled = True
                stale_rem.suppressed_at = now_utc

        approved_ver = approved_by_scholarship.get(scholarship.id)
        title = resolve_effective_title(scholarship, approved_ver) or scholarship.title

        elapsed: list[tuple[int, datetime]] = []
        upcoming: list[tuple[int, datetime]] = []
        for days_before in valid_intervals:
            scheduled = deadline_utc - timedelta(days=days_before)
            if scheduled <= now_utc:
                elapsed.append((days_before, scheduled))
            else:
                upcoming.append((days_before, scheduled))

        # Coalesce multiple already-elapsed intervals into a single catch-up reminder
        # (using the smallest/tightest elapsed interval) so students aren't double-alerted.
        selected_slots: list[tuple[int, datetime, datetime]] = []
        if elapsed:
            tightest_days, _ = min(elapsed, key=lambda pair: pair[0])
            selected_slots.append((tightest_days, now_utc, now_utc))
        for days_before, scheduled in upcoming:
            selected_slots.append((days_before, scheduled, scheduled))

        for days_before, remind_at, label_ref in selected_slots:
            remaining_label = _format_remaining_window(deadline_utc, label_ref)
            key = f"offer_deadline:{offer.id}:{days_before}d:{stamp}"
            msg = (
                f"Award offer response deadline for {title} is {remaining_label} "
                f"({_format_myt(deadline_utc)})."
            )
            if await _create_reminder_idempotent(
                db,
                user_id=app_obj.student_id,
                reminder_key=key,
                reminder_type="offer_deadline",
                remind_at=remind_at,
                message=msg,
                application_id=app_obj.id,
            ):
                created_count += 1

    return created_count


async def dispatch_due_reminders(db: AsyncSession, *, now: datetime) -> int:
    """
    Deliver due unsent reminders as in-app Notification records.
    Uses atomic conditional UPDATE (is_sent=False -> True) to prevent duplicate delivery
    across concurrent scheduler ticks or workers.
    """
    now_utc = _as_utc(now)
    stmt = (
        select(Reminder)
        .where(
            Reminder.is_sent.is_(False),
            Reminder.is_cancelled.is_(False),
            Reminder.remind_at <= now_utc,
        )
        .order_by(Reminder.remind_at.asc())
    )
    stmt = with_row_lock(stmt, db)
    due_reminders = list((await db.execute(stmt)).scalars().all())

    delivered = 0
    for rem in due_reminders:
        if rem.reminder_type == "deadline" and rem.application_id:
            app_row = await db.get(Application, rem.application_id)
            if app_row is None or app_row.stage in TERMINAL_OR_SUBMITTED_STAGES:
                rem.is_cancelled = True
                rem.suppressed_at = now_utc
                db.add(
                    AuditLog(
                        id=f"aud_{uuid.uuid4().hex[:16]}",
                        actor_id=rem.user_id,
                        action="reminder_suppressed",
                        entity_type="reminder_key",
                        entity_id=rem.reminder_key or rem.id,
                        changes={
                            "reminder_id": rem.id,
                            "application_id": rem.application_id,
                            "reason": (
                                f"stage_terminal:{app_row.stage}"
                                if app_row is not None
                                else "application_missing"
                            ),
                        },
                    )
                )
                continue
            sch_row = await db.get(Scholarship, app_row.scholarship_id)
            if sch_row is not None:
                approved_map = await load_latest_approved_versions(db, [sch_row.id])
                eff = compute_effective_deadline_status(
                    sch_row, approved_map.get(sch_row.id), now=now_utc
                )
                if eff.deadline_passed or eff.application_status == ApplicationStatus.CLOSED:
                    rem.is_cancelled = True
                    rem.suppressed_at = now_utc
                    db.add(
                        AuditLog(
                            id=f"aud_{uuid.uuid4().hex[:16]}",
                            actor_id=rem.user_id,
                            action="reminder_suppressed",
                            entity_type="reminder_key",
                            entity_id=rem.reminder_key or rem.id,
                            changes={
                                "reminder_id": rem.id,
                                "application_id": rem.application_id,
                                "reason": "deadline_passed_or_closed",
                            },
                        )
                    )
                    continue
        if rem.reminder_type == "interview" and rem.interview_id:
            interview_row = await db.get(Interview, rem.interview_id)
            if interview_row is None or interview_row.status not in ACTIVE_INTERVIEW_STATUSES:
                rem.is_cancelled = True
                rem.suppressed_at = now_utc
                db.add(
                    AuditLog(
                        id=f"aud_{uuid.uuid4().hex[:16]}",
                        actor_id=rem.user_id,
                        action="reminder_suppressed",
                        entity_type="reminder_key",
                        entity_id=rem.reminder_key or rem.id,
                        changes={
                            "reminder_id": rem.id,
                            "interview_id": rem.interview_id,
                            "reason": "interview_inactive",
                        },
                    )
                )
                continue
        if rem.reminder_type == "offer_deadline" and rem.application_id:
            offer_row = (
                await db.execute(
                    select(AwardOffer).where(AwardOffer.application_id == rem.application_id)
                )
            ).scalar_one_or_none()
            app_row = await db.get(Application, rem.application_id)
            stored_stamp = _extract_offer_deadline_stamp(rem.reminder_key)
            current_stamp = (
                _offer_deadline_stamp(offer_row.response_deadline)
                if offer_row is not None and offer_row.response_deadline is not None
                else None
            )
            deadline_changed = bool(
                stored_stamp and current_stamp and stored_stamp != current_stamp
            )
            if (
                offer_row is None
                or app_row is None
                or app_row.stage == ApplicationStage.WITHDRAWN.value
                or (offer_row.decision or "").strip().lower() != "pending"
                or offer_row.response_deadline is None
                or _as_utc(offer_row.response_deadline) < now_utc
                or deadline_changed
            ):
                rem.is_cancelled = True
                rem.suppressed_at = now_utc
                db.add(
                    AuditLog(
                        id=f"aud_{uuid.uuid4().hex[:16]}",
                        actor_id=rem.user_id,
                        action="reminder_suppressed",
                        entity_type="reminder_key",
                        entity_id=rem.reminder_key or rem.id,
                        changes={
                            "reminder_id": rem.id,
                            "application_id": rem.application_id,
                            "reason": (
                                "offer_deadline_changed"
                                if deadline_changed
                                else "offer_inactive_or_decided"
                            ),
                        },
                    )
                )
                continue
            # Refresh message remaining-time text relative to actual dispatch time
            sch_for_offer = await db.get(Scholarship, app_row.scholarship_id)
            if sch_for_offer is not None:
                approved_map = await load_latest_approved_versions(db, [sch_for_offer.id])
                eff_title = (
                    resolve_effective_title(sch_for_offer, approved_map.get(sch_for_offer.id))
                    or sch_for_offer.title
                )
                rem.message = (
                    f"Award offer response deadline for {eff_title} is "
                    f"{_format_remaining_window(offer_row.response_deadline, now_utc)} "
                    f"({_format_myt(offer_row.response_deadline)})."
                )

        claim = await db.execute(
            update(Reminder)
            .where(
                Reminder.id == rem.id,
                Reminder.is_sent.is_(False),
                Reminder.is_cancelled.is_(False),
            )
            .values(is_sent=True, sent_at=now_utc)
        )
        if claim.rowcount != 1:
            continue

        if rem.interview_id:
            title = "Upcoming Interview Reminder"
            link = f"/interviews#interview-{rem.interview_id}"
        elif rem.reminder_type == "offer_deadline":
            title = "Award Offer Response Deadline"
            link = "/comparison"
        elif rem.application_id:
            title = "Application Deadline Reminder"
            link = f"/applications#application-{rem.application_id}"
        else:
            title = "Scheduled Reminder"
            link = "/dashboard"

        db.add(
            Notification(
                id=f"notif_{uuid.uuid4().hex[:12]}",
                user_id=rem.user_id,
                title=title,
                content=rem.message,
                notification_type="reminder",
                reference_url=link,
                is_read=False,
            )
        )

        # Enqueue matching outbox email (idempotent by reminder.id; respects user prefs & Rule 3/7)
        sch_title: str | None = None
        official_portal_url: str | None = None
        interview_at: datetime | None = None
        interview_round: str | None = None
        offer_deadline: datetime | None = None
        is_demo_sch = False

        if rem.application_id:
            app_obj = await db.get(Application, rem.application_id)
            if app_obj is not None:
                sch_obj = await db.get(Scholarship, app_obj.scholarship_id)
                if sch_obj is not None:
                    is_demo_sch = bool(sch_obj.is_demo or sch_obj.status == "demo")
                    approved_map = await load_latest_approved_versions(db, [sch_obj.id])
                    sch_title = (
                        resolve_effective_title(sch_obj, approved_map.get(sch_obj.id))
                        or sch_obj.title
                    )
                    official_portal_url = sch_obj.official_portal_url
                if rem.reminder_type == "offer_deadline":
                    offer_obj = (
                        await db.execute(
                            select(AwardOffer).where(AwardOffer.application_id == app_obj.id)
                        )
                    ).scalar_one_or_none()
                    if offer_obj is not None:
                        offer_deadline = offer_obj.response_deadline
        if rem.interview_id:
            int_obj = await db.get(Interview, rem.interview_id)
            if int_obj is not None:
                interview_at = int_obj.scheduled_at
                interview_round = int_obj.round_name

        if not is_demo_sch:
            try:
                await enqueue_reminder_email(
                    db,
                    reminder=rem,
                    scholarship_title=sch_title,
                    official_portal_url=official_portal_url,
                    scheduled_at=interview_at,
                    round_name=interview_round,
                    response_deadline=offer_deadline,
                )
            except Exception:
                logger.exception("Failed enqueuing reminder email for %s", rem.id)

        delivered += 1

    return delivered


async def generate_and_dispatch_due_reminders(
    db: AsyncSession,
    *,
    now: datetime | None = None,
    intervals_days: Sequence[int] = DEFAULT_REMINDER_INTERVALS_DAYS,
) -> dict[str, int]:
    """Run deadline + interview + offer reminder generation and due notification delivery."""
    run_at = _as_utc(now or datetime.now(UTC))
    deadline_created = await generate_deadline_reminders(
        db, now=run_at, intervals_days=intervals_days
    )
    interview_created = await generate_interview_reminders(
        db, now=run_at, intervals_days=intervals_days
    )
    offer_created = await generate_offer_deadline_reminders(db, now=run_at)
    delivered = await dispatch_due_reminders(db, now=run_at)
    await db.commit()
    return {
        "deadline_reminders_created": deadline_created,
        "interview_reminders_created": interview_created,
        "offer_reminders_created": offer_created,
        "notifications_delivered": delivered,
    }


async def process_reminders_job(
    *,
    session_factory: async_sessionmaker[AsyncSession] = AsyncSessionLocal,
    now: datetime | None = None,
) -> dict[str, int]:
    """Scheduled background job entry point for reminder generation and delivery."""
    async with session_factory() as db:
        summary = await generate_and_dispatch_due_reminders(db, now=now)
    if any(summary.values()):
        logger.info("Reminder tick completed: %s", summary)
    return summary
