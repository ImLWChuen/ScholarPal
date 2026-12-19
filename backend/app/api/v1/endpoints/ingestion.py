from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_admin, require_ingestion_service
from app.domain.profile_preparation.models import User
from app.domain.scholarship_discovery.schemas import (
    RetrievalIngestRequest,
    RetrievalRead,
    RetrievalSourceSummary,
    RetrievalStatus,
)
from app.repositories.retrieval_repository import AmbiguousScholarshipMatchError
from app.services.ingestion import (
    SnapshotHashMismatchError,
    SourceNotFoundError,
    ingestion_service,
)

router = APIRouter()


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
