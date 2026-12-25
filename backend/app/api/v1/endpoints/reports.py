"""Support & Issue Reporting endpoints (student-scoped + admin triage)."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, require_admin
from app.core.rate_limiter import get_client_ip
from app.domain.audit_notifications.models import Notification, SupportReport
from app.domain.audit_notifications.schemas import (
    SUPPORT_REPORT_STATUSES,
    SupportReportAdminUpdate,
    SupportReportCreateRequest,
    SupportReportRead,
)
from app.domain.profile_preparation.models import User
from app.domain.scholarship_discovery.models import Scholarship, published_scholarship_filter
from app.domain.shared_enums import UserRole
from app.repositories.audit_repository import audit_log_repository
from app.services.email_notification_service import (
    enqueue_admin_support_report_alert,
    enqueue_support_report_update_email,
)

logger = logging.getLogger(__name__)
router = APIRouter()

TERMINAL_REPORT_STATUSES = {"resolved", "dismissed"}


async def _hydrate_reports(
    db: AsyncSession,
    rows: list[SupportReport],
    *,
    include_reporter: bool = False,
) -> list[SupportReportRead]:
    if not rows:
        return []

    sch_ids = {r.scholarship_id for r in rows if r.scholarship_id}
    sch_titles: dict[str, str] = {}
    if sch_ids:
        sch_rows = (
            await db.execute(
                select(Scholarship.id, Scholarship.title).where(Scholarship.id.in_(sch_ids))
            )
        ).all()
        sch_titles = dict(sch_rows)

    users_by_id: dict[str, tuple[str | None, str | None]] = {}
    if include_reporter:
        user_ids = {r.user_id for r in rows}
        user_rows = (
            await db.execute(
                select(User.id, User.full_name, User.email).where(User.id.in_(user_ids))
            )
        ).all()
        users_by_id = {uid: (full_name, email) for uid, full_name, email in user_rows}

    results: list[SupportReportRead] = []
    for row in rows:
        reporter_name, reporter_email = users_by_id.get(row.user_id, (None, None))
        results.append(
            SupportReportRead(
                id=row.id,
                user_id=row.user_id,
                scholarship_id=row.scholarship_id,
                scholarship_title=sch_titles.get(row.scholarship_id)
                if row.scholarship_id
                else None,
                category=row.category,
                subject=row.subject,
                description=row.description,
                status=row.status,
                admin_notes=row.admin_notes,
                resolved_by=row.resolved_by,
                resolved_at=row.resolved_at,
                reporter_name=reporter_name if include_reporter else None,
                reporter_email=reporter_email if include_reporter else None,
                created_at=row.created_at,
                updated_at=row.updated_at,
            )
        )
    return results


@router.get("", response_model=list[SupportReportRead])
async def list_my_reports(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """List support reports submitted by the authenticated user (Rule 8 ownership)."""
    rows = list(
        (
            await db.scalars(
                select(SupportReport)
                .where(SupportReport.user_id == current_user.id)
                .order_by(SupportReport.created_at.desc())
                .offset(skip)
                .limit(limit)
            )
        ).all()
    )
    return await _hydrate_reports(db, rows, include_reporter=False)


@router.post("", response_model=SupportReportRead, status_code=status.HTTP_201_CREATED)
async def create_support_report(
    payload: SupportReportCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Create a persistent support report or scholarship data correction ticket."""
    scholarship_id = payload.scholarship_id.strip() if payload.scholarship_id else None
    if scholarship_id:
        if current_user.role == UserRole.ADMINISTRATOR.value:
            sch = await db.get(Scholarship, scholarship_id)
        else:
            sch = await db.scalar(
                select(Scholarship).where(
                    Scholarship.id == scholarship_id,
                    *published_scholarship_filter(include_demo=False),
                )
            )
        if sch is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Referenced scholarship not found",
            )

    report = SupportReport(
        id=f"rep_{uuid.uuid4().hex[:12]}",
        user_id=current_user.id,
        scholarship_id=scholarship_id,
        category=payload.category,
        subject=payload.subject,
        description=payload.description,
        status="open",
    )
    db.add(report)
    await db.commit()
    await db.refresh(report)
    hydrated = await _hydrate_reports(db, [report], include_reporter=False)
    try:
        await enqueue_admin_support_report_alert(
            db,
            report=report,
            scholarship_title=hydrated[0].scholarship_title,
            flush_now=True,
        )
    except Exception:
        logger.exception("Failed enqueuing admin support report alert for %s", report.id)
    return hydrated[0]


@router.delete("/{report_id}")
async def delete_my_report(
    report_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Delete a support report owned by the authenticated user (404 anti-enumeration)."""
    report = await db.scalar(
        select(SupportReport).where(
            SupportReport.id == report_id,
            SupportReport.user_id == current_user.id,
        )
    )
    if report is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Support report not found",
        )
    await db.delete(report)
    await db.commit()
    return {"message": "Support report deleted successfully"}


@router.get("/admin", response_model=list[SupportReportRead])
async def list_admin_reports(
    report_status: str | None = Query(default=None, alias="status"),
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=200),
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """List all user support reports for administrator triage."""
    stmt = select(SupportReport)
    if report_status is not None:
        normalized = report_status.strip().lower()
        if normalized not in SUPPORT_REPORT_STATUSES:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Invalid status filter '{report_status}'.",
            )
        stmt = stmt.where(SupportReport.status == normalized)

    rows = list(
        (
            await db.scalars(
                stmt.order_by(SupportReport.created_at.desc()).offset(skip).limit(limit)
            )
        ).all()
    )
    return await _hydrate_reports(db, rows, include_reporter=True)


@router.patch("/admin/{report_id}", response_model=SupportReportRead)
async def update_admin_report(
    report_id: str,
    payload: SupportReportAdminUpdate,
    request: Request,
    current_admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Update status or resolution notes on a student support report with audit logging."""
    report = await db.get(SupportReport, report_id)
    if report is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Support report not found",
        )

    previous_status = report.status
    now = datetime.now(UTC)
    update_data = payload.model_dump(exclude_unset=True)

    if "admin_notes" in update_data:
        notes = update_data["admin_notes"]
        report.admin_notes = notes.strip() if isinstance(notes, str) and notes.strip() else None

    if "status" in update_data and update_data["status"] is not None:
        next_status = update_data["status"]
        report.status = next_status
        if next_status in TERMINAL_REPORT_STATUSES:
            if next_status != previous_status or report.resolved_at is None:
                report.resolved_at = now
                report.resolved_by = current_admin.id
        else:
            report.resolved_at = None
            report.resolved_by = None

    try:
        await audit_log_repository.record_event(
            db,
            actor_id=current_admin.id,
            action="admin_update_support_report",
            entity_type="support_report",
            entity_id=report.id,
            changes={
                "previous_status": previous_status,
                "new_status": report.status,
                "admin_notes": report.admin_notes,
            },
            ip_address=get_client_ip(request),
            timestamp=now,
            commit=False,
        )
        if report.status in TERMINAL_REPORT_STATUSES and report.status != previous_status:
            status_label = "Resolved" if report.status == "resolved" else "Dismissed"
            note_suffix = f" Note: {report.admin_notes}" if report.admin_notes else ""
            db.add(
                Notification(
                    id=f"notif_{uuid.uuid4().hex[:12]}",
                    user_id=report.user_id,
                    title=f"Support Report {status_label}",
                    content=(
                        f'Your report "{report.subject}" was marked as {status_label}.{note_suffix}'
                    ),
                    notification_type="support_report",
                    reference_url="/report",
                    is_read=False,
                )
            )
        await db.commit()
        await db.refresh(report)
    except Exception:
        await db.rollback()
        raise

    if report.status in TERMINAL_REPORT_STATUSES and report.status != previous_status:
        try:
            await enqueue_support_report_update_email(db, report=report, flush_now=True)
        except Exception:
            logger.exception("Failed enqueuing support report update email for %s", report.id)

    hydrated = await _hydrate_reports(db, [report], include_reporter=True)
    return hydrated[0]
