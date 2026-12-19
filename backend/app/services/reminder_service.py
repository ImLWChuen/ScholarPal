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
    Interview,
)
from app.domain.audit_notifications.models import AuditLog, Notification, Reminder
from app.domain.scholarship_discovery.models import Scholarship
from app.repositories.base import with_row_lock
from app.services.scholarship_catalogue import (
    load_latest_approved_versions,
    resolve_effective_deadline,
    resolve_effective_title,
)

logger = logging.getLogger(__name__)

MYT_ZONE = ZoneInfo("Asia/Kuala_Lumpur")
DEFAULT_REMINDER_INTERVALS_DAYS: tuple[int, ...] = (7, 3, 1, 0)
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
    """Insert a reminder once per (user_id, reminder_key); return True if created."""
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

    cancelled = (
        await db.execute(
            select(AuditLog.id).where(
                AuditLog.actor_id == user_id,
                AuditLog.action == "reminder_cancelled",
                AuditLog.entity_type == "reminder_key",
                AuditLog.entity_id == reminder_key,
            )
        )
    ).scalar_one_or_none()
    if cancelled is not None:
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
    )
    try:
        async with db.begin_nested():
            db.add(reminder)
            await db.flush()
        return True
    except IntegrityError:
        return False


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
        approved_ver = approved_by_scholarship.get(scholarship.id)
        raw_deadline = resolve_effective_deadline(scholarship, approved_ver)
        if raw_deadline is None:
            continue

        deadline_utc = _as_utc(raw_deadline)
        if deadline_utc < now_utc:
            continue

        title = resolve_effective_title(scholarship, approved_ver) or scholarship.title
        for days_before in intervals_days:
            if days_before < 0:
                continue
            remind_at = deadline_utc - timedelta(days=days_before)
            if remind_at > now_utc + timedelta(days=1):
                # Also allow future scheduled slots within the configured window
                pass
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


async def dispatch_due_reminders(db: AsyncSession, *, now: datetime) -> int:
    """
    Deliver due unsent reminders as in-app Notification records.
    Uses atomic conditional UPDATE (is_sent=False -> True) to prevent duplicate delivery
    across concurrent scheduler ticks or workers.
    """
    now_utc = _as_utc(now)
    stmt = (
        select(Reminder)
        .where(Reminder.is_sent.is_(False), Reminder.remind_at <= now_utc)
        .order_by(Reminder.remind_at.asc())
    )
    stmt = with_row_lock(stmt, db)
    due_reminders = list((await db.execute(stmt)).scalars().all())

    delivered = 0
    for rem in due_reminders:
        claim = await db.execute(
            update(Reminder)
            .where(Reminder.id == rem.id, Reminder.is_sent.is_(False))
            .values(is_sent=True, sent_at=now_utc)
        )
        if claim.rowcount != 1:
            continue

        if rem.interview_id:
            title = "Upcoming Interview Reminder"
            link = f"/interviews#interview-{rem.interview_id}"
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
        delivered += 1

    return delivered


async def generate_and_dispatch_due_reminders(
    db: AsyncSession,
    *,
    now: datetime | None = None,
    intervals_days: Sequence[int] = DEFAULT_REMINDER_INTERVALS_DAYS,
) -> dict[str, int]:
    """Run deadline + interview reminder generation and due notification delivery."""
    run_at = _as_utc(now or datetime.now(UTC))
    deadline_created = await generate_deadline_reminders(
        db, now=run_at, intervals_days=intervals_days
    )
    interview_created = await generate_interview_reminders(
        db, now=run_at, intervals_days=intervals_days
    )
    delivered = await dispatch_due_reminders(db, now=run_at)
    await db.commit()
    return {
        "deadline_reminders_created": deadline_created,
        "interview_reminders_created": interview_created,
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
