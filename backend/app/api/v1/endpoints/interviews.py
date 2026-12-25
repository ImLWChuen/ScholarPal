from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_student
from app.core.rate_limiter import get_client_ip
from app.domain.applications_interviews.models import Interview
from app.domain.applications_interviews.schemas import (
    InterviewCreate,
    InterviewRead,
    InterviewUpdate,
)
from app.domain.audit_notifications.models import Notification, Reminder
from app.domain.profile_preparation.models import User
from app.repositories import (
    application_repository,
    interview_repository,
    notification_repository,
)
from app.repositories.audit_repository import audit_log_repository
from app.services.email_notification_service import enqueue_interview_email

logger = logging.getLogger(__name__)
router = APIRouter()

INACTIVE_INTERVIEW_STATUSES = {"cancelled", "completed"}
MYT_ZONE = ZoneInfo("Asia/Kuala_Lumpur")


def _format_myt(dt: datetime) -> str:
    return _as_utc(dt).astimezone(MYT_ZONE).strftime("%d %b %Y, %I:%M %p MYT")


def _as_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _compute_conflicts(
    target: Interview,
    all_student_interviews: list[Interview],
) -> list[str]:
    """
    Overlap condition:
        Existing Start < New End AND New Start < Existing End
    Back-to-back interviews (End == Start) are not conflicts.
    Cancelled and completed interviews are excluded from active conflicts.
    """
    if target.status.lower() in INACTIVE_INTERVIEW_STATUSES:
        return []

    start1 = _as_utc(target.scheduled_at)
    end1 = start1 + timedelta(minutes=target.duration_minutes)

    conflicts: list[str] = []
    for other in all_student_interviews:
        if other.id == target.id:
            continue
        if other.status.lower() in INACTIVE_INTERVIEW_STATUSES:
            continue
        start2 = _as_utc(other.scheduled_at)
        end2 = start2 + timedelta(minutes=other.duration_minutes)
        if start1 < end2 and start2 < end1:
            conflicts.append(other.id)
    return conflicts


def _serialize_interview(
    interview: Interview,
    all_student_interviews: list[Interview],
) -> InterviewRead:
    app_obj = getattr(interview, "application", None)
    scholarship = getattr(app_obj, "scholarship", None) if app_obj is not None else None
    start_utc = _as_utc(interview.scheduled_at)
    end_utc = start_utc + timedelta(minutes=interview.duration_minutes)
    conflicting_ids = _compute_conflicts(interview, all_student_interviews)

    return InterviewRead(
        id=interview.id,
        application_id=interview.application_id,
        scheduled_at=start_utc,
        duration_minutes=interview.duration_minutes,
        location_or_link=interview.location_or_url,
        round_name=interview.round_name,
        format=interview.format,
        status=interview.status,
        feedback=interview.feedback_or_notes,
        created_at=interview.created_at,
        end_at=end_utc,
        scholarship_id=app_obj.scholarship_id if app_obj is not None else None,
        scholarship_title=scholarship.title if scholarship is not None else None,
        scholarship_provider=scholarship.provider if scholarship is not None else None,
        has_conflict=bool(conflicting_ids),
        conflicting_interview_ids=conflicting_ids,
    )


@router.get("", response_model=list[InterviewRead])
async def list_interviews(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=100),
    current_user: User = Depends(require_student),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """List interviews strictly scoped to current student's applications."""
    all_interviews = await interview_repository.list_scoped(
        db, user_id=current_user.id, skip=0, limit=500
    )
    page_items = all_interviews[skip : skip + limit]
    return [_serialize_interview(item, all_interviews) for item in page_items]


@router.post("", response_model=InterviewRead, status_code=status.HTTP_201_CREATED)
async def create_interview(
    interview_in: InterviewCreate,
    current_user: User = Depends(require_student),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    Create a new interview for an application owned by the current student.
    Returns 404 if application does not exist or belongs to another student.
    """
    app_obj = await application_repository.get_by_id_scoped(
        db, id=interview_in.application_id, user_id=current_user.id
    )
    if not app_obj:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Application not found",
        )

    interview_obj = Interview(
        id=f"int_{uuid.uuid4().hex[:12]}",
        application_id=interview_in.application_id,
        round_name=interview_in.round_name,
        scheduled_at=interview_in.scheduled_at,
        duration_minutes=interview_in.duration_minutes,
        location_or_url=interview_in.location_or_link,
        format=interview_in.format,
        status=interview_in.status,
        feedback_or_notes=interview_in.feedback,
    )
    created = await interview_repository.create(db, interview_obj)
    hydrated = await interview_repository.get_by_id_scoped(
        db, id=created.id, user_id=current_user.id
    )
    all_interviews = await interview_repository.list_student_interviews_for_conflict_check(
        db, user_id=current_user.id
    )
    serialized = _serialize_interview(hydrated or created, all_interviews)
    try:
        await enqueue_interview_email(
            db,
            user=current_user,
            event_type="created",
            interview_id=serialized.id,
            scholarship_title=serialized.scholarship_title,
            round_name=serialized.round_name,
            scheduled_at=serialized.scheduled_at,
            duration_minutes=serialized.duration_minutes,
            interview_format=serialized.format,
            location_or_link=serialized.location_or_link,
            status_label=serialized.status,
            idempotency_key=f"interview_created:{serialized.id}",
            flush_now=True,
        )
    except Exception:
        logger.exception("Failed enqueuing interview confirmation email for %s", serialized.id)

    if serialized.has_conflict:
        await notification_repository.create(
            db,
            Notification(
                id=f"notif_{uuid.uuid4().hex[:12]}",
                user_id=current_user.id,
                title="Interview Scheduling Conflict",
                content=(
                    f"Your interview ({serialized.round_name}) for "
                    f"{serialized.scholarship_title or 'your tracked scholarship'} overlaps "
                    f"with another active interview."
                ),
                notification_type="interview_conflict",
                reference_url=f"/interviews#interview-{serialized.id}",
                is_read=False,
            ),
        )
        try:
            conflict_sig = ",".join(sorted(serialized.conflicting_interview_ids))
            await enqueue_interview_email(
                db,
                user=current_user,
                event_type="conflict",
                interview_id=serialized.id,
                scholarship_title=serialized.scholarship_title,
                round_name=serialized.round_name,
                scheduled_at=serialized.scheduled_at,
                duration_minutes=serialized.duration_minutes,
                interview_format=serialized.format,
                location_or_link=serialized.location_or_link,
                status_label=serialized.status,
                idempotency_key=f"interview_conflict:{serialized.id}:{conflict_sig}",
                flush_now=True,
            )
        except Exception:
            logger.exception("Failed enqueuing interview conflict email for %s", serialized.id)
    return serialized


@router.get("/{id}", response_model=InterviewRead)
async def get_interview_by_id(
    id: str,
    current_user: User = Depends(require_student),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    Retrieve interview by ID scoped to current student.
    Returns 404 if interview does not exist or belongs to another student.
    """
    interview = await interview_repository.get_by_id_scoped(db, id=id, user_id=current_user.id)
    if not interview:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Interview not found",
        )
    all_interviews = await interview_repository.list_student_interviews_for_conflict_check(
        db, user_id=current_user.id
    )
    return _serialize_interview(interview, all_interviews)


@router.put("/{id}", response_model=InterviewRead)
@router.patch("/{id}", response_model=InterviewRead)
async def update_interview(
    request: Request,
    id: str,
    interview_in: InterviewUpdate,
    current_user: User = Depends(require_student),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    Update or reschedule an interview by ID scoped to current student.
    Records an audit event when scheduled_at or status changes.
    Returns 404 if interview does not exist or belongs to another student.
    """
    existing = await interview_repository.get_by_id_scoped(db, id=id, user_id=current_user.id)
    if not existing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Interview not found",
        )

    before_snapshot = {
        "scheduled_at": _as_utc(existing.scheduled_at).isoformat(),
        "duration_minutes": existing.duration_minutes,
        "status": existing.status,
    }

    update_fields = interview_in.model_dump(exclude_unset=True)
    field_map = {
        "location_or_link": "location_or_url",
        "feedback": "feedback_or_notes",
    }
    for key, value in update_fields.items():
        setattr(existing, field_map.get(key, key), value)

    after_snapshot = {
        "scheduled_at": _as_utc(existing.scheduled_at).isoformat(),
        "duration_minutes": existing.duration_minutes,
        "status": existing.status,
    }
    try:
        await db.flush()
        if before_snapshot != after_snapshot:
            if (
                before_snapshot["scheduled_at"] != after_snapshot["scheduled_at"]
                or after_snapshot["status"] in INACTIVE_INTERVIEW_STATUSES
            ):
                await db.execute(
                    delete(Reminder).where(
                        Reminder.interview_id == existing.id,
                        Reminder.is_sent.is_(False),
                    )
                )
            await audit_log_repository.record_event(
                db,
                actor_id=current_user.id,
                action="interview_rescheduled"
                if before_snapshot["scheduled_at"] != after_snapshot["scheduled_at"]
                else "interview_updated",
                entity_type="interview",
                entity_id=existing.id,
                changes={"before": before_snapshot, "after": after_snapshot},
                ip_address=get_client_ip(request),
                commit=False,
            )
        await db.commit()
        await db.refresh(existing)
    except Exception:
        await db.rollback()
        raise
    updated = existing

    hydrated = await interview_repository.get_by_id_scoped(
        db, id=updated.id, user_id=current_user.id
    )
    all_interviews = await interview_repository.list_student_interviews_for_conflict_check(
        db, user_id=current_user.id
    )
    serialized = _serialize_interview(hydrated or updated, all_interviews)

    if before_snapshot["scheduled_at"] != after_snapshot["scheduled_at"]:
        await notification_repository.create(
            db,
            Notification(
                id=f"notif_{uuid.uuid4().hex[:12]}",
                user_id=current_user.id,
                title="Interview Rescheduled",
                content=(
                    f"{serialized.scholarship_title or 'Tracked application'} "
                    f"({serialized.round_name}) is now scheduled for "
                    f"{_format_myt(serialized.scheduled_at)}."
                ),
                notification_type="interview_rescheduled",
                reference_url=f"/interviews#interview-{serialized.id}",
                is_read=False,
            ),
        )
        try:
            await enqueue_interview_email(
                db,
                user=current_user,
                event_type="rescheduled",
                interview_id=serialized.id,
                scholarship_title=serialized.scholarship_title,
                round_name=serialized.round_name,
                scheduled_at=serialized.scheduled_at,
                duration_minutes=serialized.duration_minutes,
                interview_format=serialized.format,
                location_or_link=serialized.location_or_link,
                status_label=serialized.status,
                idempotency_key=(
                    f"interview_rescheduled:{serialized.id}:{after_snapshot['scheduled_at']}"
                ),
                flush_now=True,
            )
        except Exception:
            logger.exception("Failed enqueuing interview rescheduled email for %s", serialized.id)
    elif before_snapshot["status"] != after_snapshot["status"]:
        try:
            await enqueue_interview_email(
                db,
                user=current_user,
                event_type="status_changed",
                interview_id=serialized.id,
                scholarship_title=serialized.scholarship_title,
                round_name=serialized.round_name,
                scheduled_at=serialized.scheduled_at,
                duration_minutes=serialized.duration_minutes,
                interview_format=serialized.format,
                location_or_link=serialized.location_or_link,
                status_label=serialized.status,
                idempotency_key=(
                    f"interview_status:{serialized.id}:{after_snapshot['status']}:"
                    f"{after_snapshot['scheduled_at']}"
                ),
                flush_now=True,
            )
        except Exception:
            logger.exception("Failed enqueuing interview status email for %s", serialized.id)

    if before_snapshot != after_snapshot and serialized.has_conflict:
        await notification_repository.create(
            db,
            Notification(
                id=f"notif_{uuid.uuid4().hex[:12]}",
                user_id=current_user.id,
                title="Interview Scheduling Conflict",
                content=(
                    f"Your interview ({serialized.round_name}) for "
                    f"{serialized.scholarship_title or 'your tracked scholarship'} overlaps "
                    f"with another active interview."
                ),
                notification_type="interview_conflict",
                reference_url=f"/interviews#interview-{serialized.id}",
                is_read=False,
            ),
        )
        try:
            conflict_sig = ",".join(sorted(serialized.conflicting_interview_ids))
            await enqueue_interview_email(
                db,
                user=current_user,
                event_type="conflict",
                interview_id=serialized.id,
                scholarship_title=serialized.scholarship_title,
                round_name=serialized.round_name,
                scheduled_at=serialized.scheduled_at,
                duration_minutes=serialized.duration_minutes,
                interview_format=serialized.format,
                location_or_link=serialized.location_or_link,
                status_label=serialized.status,
                idempotency_key=(
                    f"interview_conflict:{serialized.id}:{after_snapshot['scheduled_at']}:"
                    f"{conflict_sig}"
                ),
                flush_now=True,
            )
        except Exception:
            logger.exception("Failed enqueuing interview conflict email for %s", serialized.id)
    return serialized


@router.delete("/{id}")
async def delete_interview(
    id: str,
    current_user: User = Depends(require_student),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    Delete interview by ID scoped to current student.
    Returns 404 if interview does not exist or belongs to another student.
    """
    deleted = await interview_repository.delete_scoped(db, id=id, user_id=current_user.id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Interview not found",
        )
    return {"message": "Interview deleted successfully"}
