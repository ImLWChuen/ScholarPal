"""
Administrator review and publication endpoints (Phase 5 hardened).
Rule 3: Human administrators explicitly review and approve before public discovery.
"""

from __future__ import annotations

import logging
from typing import Any, Literal

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_admin
from app.clients.llm.client import LLMExtractionError
from app.core.rate_limiter import get_client_ip
from app.domain.extraction_review.schemas import (
    AdminArchiveRequest,
    AdminClarificationPromoteRequest,
    AdminEvidenceOverrideRequest,
    AdminFileExtractionPreviewResponse,
    AdminReviewDecisionRequest,
    AdminReviewDecisionResponse,
    AdminReviewDetail,
    AdminReviewDraftUpdateRequest,
    AdminReviewQueueItem,
    AdminRollbackRequest,
    AdminVersionDiffRead,
    AdminVersionHistoryItem,
)
from app.domain.profile_preparation.models import User
from app.domain.shared_enums import VersionStatus
from app.repositories.audit_repository import audit_log_repository
from app.repositories.review_repository import (
    ReviewNotFoundError,
    StaleReviewDecisionError,
    review_repository,
)
from app.services.extraction_review import extraction_review_service
from app.services.manual_import import (
    MAX_PDF_UPLOAD_BYTES,
    ManualImportError,
    extract_uploaded_file_snapshot,
)

router = APIRouter()
logger = logging.getLogger(__name__)


@router.post(
    "/extract-file",
    response_model=AdminFileExtractionPreviewResponse,
    status_code=status.HTTP_200_OK,
)
async def preview_extract_uploaded_file(
    request: Request,
    file: UploadFile = File(...),
    provider: Literal["auto", "gemini", "ollama", "offline"] = Form(default="auto"),
    default_provider: str | None = Form(default=None, max_length=255),
    review_id: str | None = Form(default=None, max_length=128),
    current_admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminFileExtractionPreviewResponse:
    """
    Extract structured scholarship fields (requirements, documents, financial value)
    from an uploaded PDF/HTML/TXT brochure as a non-persistent preview for admin editing.
    Rule 3: Never writes or auto-publishes; admin verifies and saves explicitly.
    """
    filename = (file.filename or "upload.pdf").strip()
    raw_bytes = await file.read(MAX_PDF_UPLOAD_BYTES + 1)
    try:
        cleaned_text, source_type, content_hash = extract_uploaded_file_snapshot(
            raw_bytes, filename=filename
        )
        preview = await extraction_review_service.preview_extraction_from_text(
            cleaned_text,
            filename=filename,
            source_type=source_type,
            content_hash=content_hash,
            provider=provider,
            default_provider=default_provider,
        )
    except ManualImportError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except LLMExtractionError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Extraction provider '{provider}' failed: {exc}",
        ) from exc

    await audit_log_repository.record_event(
        db,
        actor_id=current_admin.id,
        action="admin_extract_file_preview",
        entity_type="extraction_review",
        entity_id=(review_id or content_hash[:16]),
        changes={
            "filename": filename,
            "source_type": source_type,
            "size_bytes": len(raw_bytes),
            "content_hash": content_hash,
            "provider_requested": provider,
            "provider_used": preview.provider_used,
            "requirements_count": len(preview.requirements),
            "documents_count": len(preview.required_documents),
            "has_coverage": preview.coverage_details is not None,
        },
        ip_address=get_client_ip(request),
    )
    return preview


@router.get("", response_model=list[AdminReviewQueueItem])
async def list_admin_reviews(
    review_status: str | None = Query(default=None, alias="status"),
    provider: str | None = Query(default=None),
    source_id: str | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200),
    include_reviewed: bool = Query(default=False),
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=200),
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    List reviewable scholarship versions and clarifications with triage filtering
    (pending_review, ai_pending, conflicts, deferred, published/approved, rejected,
    archived, freshness_uncertain, deadline_passed, keyword search `q`, and `source_id`).
    """
    return await review_repository.list_review_queue(
        db,
        status=review_status,
        provider=provider,
        source_id=source_id,
        q=q,
        include_reviewed=include_reviewed,
        skip=skip,
        limit=limit,
    )


@router.get(
    "/scholarships/{scholarship_id}/versions",
    response_model=list[AdminVersionHistoryItem],
)
async def list_scholarship_version_history(
    scholarship_id: str,
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """List immutable version history for a scholarship (newest first)."""
    return await review_repository.list_scholarship_versions(db, scholarship_id)


@router.get("/{version_id}", response_model=AdminReviewDetail)
async def get_admin_review_detail(
    version_id: str,
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Inspect draft version, extracted rules, provenance spans, and evidence results."""
    try:
        return await review_repository.get_review_detail(db, version_id)
    except ReviewNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@router.get("/{version_id}/diff", response_model=AdminVersionDiffRead)
async def get_admin_version_diff(
    version_id: str,
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Compare candidate version against currently published version (or parent version)."""
    try:
        return await review_repository.get_version_diff(db, version_id)
    except ReviewNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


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
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc


@router.post("/{version_id}/clone-draft", response_model=AdminReviewDetail, status_code=201)
async def clone_version_to_draft(
    version_id: str,
    request: Request,
    payload: AdminRollbackRequest | None = None,
    current_admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Copy-on-write clone of an approved/archived version into a brand-new editable draft."""
    try:
        return await review_repository.clone_published_to_draft(
            db,
            version_id=version_id,
            admin_id=current_admin.id,
            notes=payload.notes if payload else None,
            ip_address=get_client_ip(request),
        )
    except ReviewNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except StaleReviewDecisionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/{version_id}/rollback", response_model=AdminReviewDetail, status_code=201)
async def rollback_to_version(
    version_id: str,
    request: Request,
    payload: AdminRollbackRequest | None = None,
    current_admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Safe rollback: clones a historical approved/archived version into a new reviewable draft."""
    try:
        return await review_repository.clone_published_to_draft(
            db,
            version_id=version_id,
            admin_id=current_admin.id,
            notes=payload.notes if payload else "Safe rollback draft",
            action_name="review_rollback_draft_created",
            ip_address=get_client_ip(request),
        )
    except ReviewNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except StaleReviewDecisionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/{version_id}/archive", response_model=AdminReviewDetail)
async def archive_review_version(
    version_id: str,
    request: Request,
    payload: AdminArchiveRequest | None = None,
    current_admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Archive a published/active version out of student discovery without deleting history."""
    try:
        return await review_repository.archive_version(
            db,
            version_id=version_id,
            admin_id=current_admin.id,
            notes=payload.notes if payload else None,
            ip_address=get_client_ip(request),
        )
    except ReviewNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except StaleReviewDecisionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post(
    "/{version_id}/evidence-checks/{check_id}/override",
    response_model=AdminReviewDetail,
)
async def override_evidence_check(
    version_id: str,
    check_id: str,
    payload: AdminEvidenceOverrideRequest,
    request: Request,
    current_admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Record explicit admin verdict and mandatory rationale notes on an EvidenceCheck."""
    try:
        return await review_repository.override_evidence_check(
            db,
            version_id=version_id,
            check_id=check_id,
            admin_id=current_admin.id,
            admin_verdict=payload.admin_verdict,
            admin_notes=payload.admin_notes,
            ip_address=get_client_ip(request),
        )
    except ReviewNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except StaleReviewDecisionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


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
    Enforces publish gates (evidence override, conflicts, past-deadline guard) and runs
    idempotent reassessment on publish.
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
            allow_past_deadline_publish=payload.allow_past_deadline_publish,
            override_reason=payload.override_reason,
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


@router.post(
    "/clarifications/{clarification_id}/promote",
    response_model=AdminReviewDetail,
    status_code=status.HTTP_201_CREATED,
)
async def promote_versionless_clarification(
    clarification_id: str,
    payload: AdminClarificationPromoteRequest,
    request: Request,
    current_admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminReviewDetail:
    """Create an editable draft for an unresolved clarification."""
    try:
        return await review_repository.promote_clarification_to_draft(
            db,
            clarification_id=clarification_id,
            admin_id=current_admin.id,
            payload=payload,
            ip_address=get_client_ip(request),
        )
    except ReviewNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except StaleReviewDecisionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
