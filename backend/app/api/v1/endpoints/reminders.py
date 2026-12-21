from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_student
from app.domain.audit_notifications.models import AuditLog, Reminder
from app.domain.audit_notifications.schemas import ReminderCreateRequest, ReminderRead
from app.domain.profile_preparation.models import User
from app.domain.scholarship_discovery.models import Scholarship
from app.repositories import application_repository, interview_repository
from app.repositories.reminder_repository import reminder_repository
from app.services.scholarship_catalogue import (
    get_latest_approved_version,
    resolve_effective_deadline,
    resolve_effective_title,
)

router = APIRouter()


def _as_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


@router.get("", response_model=list[ReminderRead])
async def list_reminders(
    include_sent: bool = Query(True),
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=100),
    current_user: User = Depends(require_student),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """List reminders strictly scoped to the authenticated student."""
    return await reminder_repository.list_scoped(
        db,
        user_id=current_user.id,
        skip=skip,
        limit=limit,
        include_sent=include_sent,
    )


@router.post("", response_model=ReminderRead, status_code=status.HTTP_201_CREATED)
async def create_reminder(
    rem_in: ReminderCreateRequest,
    current_user: User = Depends(require_student),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    Schedule a reminder for an application deadline or interview owned by the student.
    Supports either explicit `remind_at` or `days_before` relative to target date.
    """
    resolved_remind_at = rem_in.remind_at
    resolved_app_id = rem_in.application_id
    resolved_interview_id = rem_in.interview_id
    reminder_type = "custom"
    reminder_key: str | None = None
    default_message = rem_in.message

    if rem_in.interview_id is not None:
        interview = await interview_repository.get_by_id_scoped(
            db, id=rem_in.interview_id, user_id=current_user.id
        )
        if not interview:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Interview not found",
            )
        resolved_app_id = interview.application_id
        reminder_type = "interview"
        scheduled_utc = _as_utc(interview.scheduled_at)
        if resolved_remind_at is None:
            days = rem_in.days_before if rem_in.days_before is not None else 1
            resolved_remind_at = scheduled_utc - timedelta(days=days)
            reminder_key = f"interview:{interview.id}:{days}d:{scheduled_utc.isoformat()}"
        if not default_message:
            app_obj = await application_repository.get_by_id_scoped(
                db, id=interview.application_id, user_id=current_user.id
            )
            sch = await db.get(Scholarship, app_obj.scholarship_id) if app_obj else None
            title = sch.title if sch else "Scholarship"
            default_message = f"Upcoming interview ({interview.round_name}) for {title}."
    elif rem_in.application_id is not None:
        app_obj = await application_repository.get_by_id_scoped(
            db, id=rem_in.application_id, user_id=current_user.id
        )
        if not app_obj:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Application not found",
            )
        reminder_type = "deadline"
        sch = await db.get(Scholarship, app_obj.scholarship_id)
        approved_ver = await get_latest_approved_version(db, app_obj.scholarship_id)
        deadline = resolve_effective_deadline(sch, approved_ver)
        if resolved_remind_at is None:
            if deadline is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=(
                        "Application scholarship has no recorded deadline; "
                        "provide an explicit remind_at timestamp."
                    ),
                )
            days = rem_in.days_before if rem_in.days_before is not None else 3
            deadline_utc = _as_utc(deadline)
            resolved_remind_at = deadline_utc - timedelta(days=days)
            reminder_key = f"deadline:{app_obj.id}:{days}d:{deadline_utc.date().isoformat()}"
        if not default_message:
            title = resolve_effective_title(sch, approved_ver) or "Scholarship"
            default_message = f"Application deadline reminder for {title}."

    if resolved_remind_at is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                "remind_at is required when no target interview or application deadline is used."
            ),
        )

    if not default_message:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="message is required.",
        )

    existing_for_key: Reminder | None = None
    if reminder_key is not None:
        existing_for_key = (
            await db.execute(
                select(Reminder).where(
                    Reminder.user_id == current_user.id,
                    Reminder.reminder_key == reminder_key,
                )
            )
        ).scalar_one_or_none()
        if existing_for_key is not None and not existing_for_key.is_cancelled:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A reminder for this schedule interval already exists.",
            )

    if existing_for_key is not None and existing_for_key.is_cancelled:
        existing_for_key.application_id = resolved_app_id
        existing_for_key.interview_id = resolved_interview_id
        existing_for_key.remind_at = _as_utc(resolved_remind_at)
        existing_for_key.reminder_type = reminder_type
        existing_for_key.message = default_message
        existing_for_key.is_sent = False
        existing_for_key.sent_at = None
        existing_for_key.is_cancelled = False
        existing_for_key.suppressed_at = None
        db.add(
            AuditLog(
                id=f"aud_{uuid.uuid4().hex[:16]}",
                actor_id=current_user.id,
                action="reminder_restored",
                entity_type="reminder_key",
                entity_id=reminder_key,
                changes={
                    "reminder_id": existing_for_key.id,
                    "reminder_type": existing_for_key.reminder_type,
                },
            )
        )
        await db.commit()
        await db.refresh(existing_for_key)
        return existing_for_key

    reminder = Reminder(
        id=f"rem_{uuid.uuid4().hex[:12]}",
        user_id=current_user.id,
        application_id=resolved_app_id,
        interview_id=resolved_interview_id,
        remind_at=_as_utc(resolved_remind_at),
        reminder_type=reminder_type,
        reminder_key=reminder_key,
        message=default_message,
        is_sent=False,
        is_cancelled=False,
        suppressed_at=None,
    )
    try:
        return await reminder_repository.create(db, reminder)
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A reminder for this schedule interval already exists.",
        ) from exc


@router.delete("/{id}")
async def cancel_reminder(
    id: str,
    current_user: User = Depends(require_student),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Suppress/cancel a reminder scoped to the authenticated student (append-only audit)."""
    existing = await reminder_repository.get_by_id_scoped(db, id=id, user_id=current_user.id)
    if not existing or existing.is_cancelled:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Reminder not found",
        )
    now_utc = datetime.now(UTC)
    if existing.reminder_key:
        existing.is_cancelled = True
        existing.suppressed_at = now_utc
        db.add(
            AuditLog(
                id=f"aud_{uuid.uuid4().hex[:16]}",
                actor_id=current_user.id,
                action="reminder_cancelled",
                entity_type="reminder_key",
                entity_id=existing.reminder_key,
                changes={
                    "reminder_id": existing.id,
                    "reminder_type": existing.reminder_type,
                    "suppressed_at": now_utc.isoformat(),
                },
            )
        )
    else:
        await db.delete(existing)
    await db.commit()
    return {"message": "Reminder cancelled successfully"}
