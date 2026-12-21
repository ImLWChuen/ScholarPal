from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_admin, require_ingestion_service
from app.clients.evidence_verifier.factory import create_evidence_verifier
from app.clients.llm.client import LLMClient
from app.core.config import settings
from app.core.rate_limiter import get_client_ip
from app.domain.extraction_review.schemas import RetrievalReextractResponse
from app.domain.profile_preparation.models import User
from app.domain.scholarship_discovery.schemas import (
    RetrievalIngestRequest,
    RetrievalRead,
    RetrievalSourceSummary,
    RetrievalStatus,
)
from app.repositories.audit_repository import audit_log_repository
from app.repositories.retrieval_repository import AmbiguousScholarshipMatchError
from app.services.ingestion import (
    RetrievalNotFoundError,
    SnapshotHashMismatchError,
    SourceNotFoundError,
    ingestion_service,
)

router = APIRouter()
admin_retrievals_router = APIRouter()


@router.post(
    "/retrievals",
    response_model=RetrievalRead,
    status_code=status.HTTP_201_CREATED,
)
async def record_retrieval(
    payload: RetrievalIngestRequest,
    _: None = Depends(require_ingestion_service),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Record a crawler retrieval attempt and trigger snapshot ingestion on success."""
    try:
        retrieval, _result = await ingestion_service.ingest_and_process_retrieval(db, payload)
        return retrieval
    except SourceNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except SnapshotHashMismatchError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except AmbiguousScholarshipMatchError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc


@router.get("/sources", response_model=list[RetrievalSourceSummary])
async def list_retrieval_sources(
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """List scholarship sources with aggregated retrieval counts (administrator only)."""
    return await ingestion_service.list_retrieval_source_summaries(db)


@router.get("/retrievals", response_model=list[RetrievalRead])
async def list_retrieval_history(
    source_id: str | None = Query(default=None),
    retrieval_status: RetrievalStatus | None = Query(default=None, alias="status"),
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=200),
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """List retrieval history ordered from newest to oldest (administrator only)."""
    status_filter = retrieval_status.value if retrieval_status is not None else None
    return await ingestion_service.list_retrieval_history(
        db,
        source_id=source_id,
        status=status_filter,
        skip=skip,
        limit=limit,
    )


@admin_retrievals_router.post(
    "/{retrieval_id}/reextract",
    response_model=RetrievalReextractResponse,
    status_code=status.HTTP_200_OK,
)
async def reextract_retrieval_snapshot(
    retrieval_id: str,
    request: Request,
    force: bool = Query(default=True),
    provider: Literal["auto", "gemini", "ollama", "offline"] = Query(default="auto"),
    current_admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    Re-run structured extraction and evidence verification on a stored retrieval
    snapshot without re-crawling (administrator only; always creates a draft version).
    Supports explicit provider selection: `auto`, `gemini`, `ollama`, or `offline`.
    """
    selected_llm: LLMClient | None = None
    selected_verifier = None
    if provider == "offline":
        selected_llm = LLMClient(api_key="", ollama_fallback_enabled=False)
        selected_verifier = create_evidence_verifier("deterministic_only")
    elif provider == "gemini":
        selected_llm = LLMClient(
            api_key=settings.resolved_gemini_api_key or "",
            ollama_fallback_enabled=False,
        )
    elif provider == "ollama":
        selected_llm = LLMClient(
            api_key="",
            ollama_fallback_enabled=True,
        )

    try:
        result = await ingestion_service.reextract_retrieval(
            db,
            retrieval_id,
            force=force,
            llm_client=selected_llm,
            verifier=selected_verifier,
            audit_admin_id=current_admin.id,
        )
    except RetrievalNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    await audit_log_repository.record_event(
        db,
        actor_id=current_admin.id,
        action="admin_reextract_retrieval",
        entity_type="retrieval",
        entity_id=retrieval_id,
        changes={
            "provider": provider,
            "force": force,
            "version_id": result.version.id if result.version else None,
            "status": result.status,
        },
        ip_address=get_client_ip(request),
    )

    supported_count = sum(1 for check in result.evidence_checks if check.jev_label == "supported")
    return RetrievalReextractResponse(
        retrieval_id=result.retrieval_id,
        status=result.status,
        version_id=result.version.id if result.version else None,
        scholarship_id=(
            result.version.scholarship_id
            if result.version
            else (result.clarification.scholarship_id if result.clarification else None)
        ),
        application_cycle=result.version.application_cycle if result.version else None,
        cycle_status=result.extracted.cycle_status,
        requirements_count=len(result.requirements),
        required_documents_count=len(result.required_documents),
        evidence_checks_count=len(result.evidence_checks),
        supported_checks_count=supported_count,
        clarification_id=result.clarification.id if result.clarification else None,
    )
