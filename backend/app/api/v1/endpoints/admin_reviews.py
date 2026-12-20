"""
Administrator review and publication endpoints (Phase 7).
Rule 3: Human administrators explicitly review and approve before public discovery.
"""

from __future__ import annotations

import logging
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_admin
from app.core.rate_limiter import get_client_ip
from app.domain.extraction_review.schemas import (
    AdminReviewDecisionRequest,
    AdminReviewDecisionResponse,
    AdminReviewDetail,
    AdminReviewDraftUpdateRequest,
    AdminReviewQueueItem,
)
from app.domain.profile_preparation.models import User
from app.domain.shared_enums import VersionStatus
from app.repositories.review_repository import (
    ReviewNotFoundError,
    StaleReviewDecisionError,
    review_repository,
)

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("", response_model=list[AdminReviewQueueItem])
async def list_admin_reviews(
    review_status: VersionStatus | Literal["needs_clarification"] | None = Query(
        default=None, alias="status"
    ),
    provider: str | None = Query(default=None),
    include_reviewed: bool = Query(default=False),
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=200),
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    List reviewable scholarship versions and versionless missing-cycle clarifications
    with programme, cycle, retrieval date, and review status metadata.
    Supports filtering by `?status=deferred` or `?status=needs_clarification`.
    """
    return await review_repository.list_review_queue(
        db,
        status=review_status,
        provider=provider,
        include_reviewed=include_reviewed,
        skip=skip,
        limit=limit,
    )


@router.get("/{version_id}", response_model=AdminReviewDetail)
async def get_admin_review_detail(
    version_id: str,
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    Inspect the exact draft version, extracted requirements and required documents,
    official portal URL, captured source snapshot, and teammate Jev evidence results.
    """
    try:
        return await review_repository.get_review_detail(db, version_id)
    except ReviewNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@router.patch("/{version_id}", response_model=AdminReviewDetail)
async def correct_draft(
    version_id: str,
    payload: AdminReviewDraftUpdateRequest,
    current_admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    try:
        return await review_repository.update_draft(
            db, version_id=version_id, admin_id=current_admin.id, payload=payload
        )
    except ReviewNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except StaleReviewDecisionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/{version_id}/reverify", response_model=AdminReviewDetail)
async def reverify_evidence(
    version_id: str,
    current_admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    try:
        return await review_repository.reverify_version(
            db, version_id=version_id, admin_id=current_admin.id
        )
    except ReviewNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except StaleReviewDecisionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/{version_id}/decision", response_model=AdminReviewDecisionResponse)
async def decide_admin_review(
    version_id: str,
    payload: AdminReviewDecisionRequest,
    request: Request,
    current_admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    Record an auditable administrator decision (`approve`, `reject`, or `defer`).
    Rejects stale or conflicting transitions with 409 Conflict.
    """
    client_ip = get_client_ip(request)
    try:
        result = await review_repository.apply_decision(
            db,
            version_id=version_id,
            admin_id=current_admin.id,
            decision=payload.decision,
            notes=payload.notes,
            acknowledge_conflicts=payload.acknowledge_conflicts,
            expected_status=payload.expected_status,
            expected_revision=payload.expected_revision,
            ip_address=client_ip,
        )
        if result.review_status == VersionStatus.APPROVED:
            from app.services.reassessment_service import reassess_after_publish

            try:
                await reassess_after_publish(
                    db,
                    scholarship_id=result.scholarship_id,
                    new_version_id=result.version_id,
                )
            except Exception:
                logger.exception(
                    "Approved version reassessment failed; scheduler repair will retry: %s",
                    result.version_id,
                )
        return result
    except ReviewNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except StaleReviewDecisionError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc


@router.post("/clarifications/{clarification_id}/dismiss")
async def dismiss_versionless_clarification(
    clarification_id: str,
    request: Request,
    notes: str | None = Query(default=None),
    current_admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Dismiss a versionless clarification record (e.g., missing application cycle)."""
    try:
        return await review_repository.dismiss_clarification(
            db,
            clarification_id=clarification_id,
            admin_id=current_admin.id,
            notes=notes,
            ip_address=get_client_ip(request),
        )
    except ReviewNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except StaleReviewDecisionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
