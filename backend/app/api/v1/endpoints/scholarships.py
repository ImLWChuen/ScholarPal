from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.exceptions import RequestValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db
from app.domain.scholarship_discovery.schemas import ScholarshipRead
from app.services.scholarship_catalogue import (
    get_published_catalogue_item,
    list_published_catalogue_page,
)

router = APIRouter()


@router.get("", response_model=list[ScholarshipRead])
async def list_published_scholarships(
    response: Response,
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    study_level: str | None = Query(
        default=None,
        description=(
            "Optional study level filter (Secondary, Pre-University, Undergraduate, Postgraduate)."
        ),
    ),
    destination: str | None = Query(
        default=None,
        description=(
            "Optional study destination filter (e.g. Malaysia, United Kingdom, United States, "
            "Australia, Overseas)."
        ),
    ),
    include_closed: bool = Query(
        default=False,
        description="Include expired, closed, and historical past-cycle scholarships.",
    ),
    db: AsyncSession = Depends(get_db),
) -> list[ScholarshipRead]:
    """List published, non-demo scholarships with their latest approved specification."""

    try:
        page = await list_published_catalogue_page(
            db,
            limit=limit,
            offset=offset,
            study_level=study_level,
            destination=destination,
            include_closed=include_closed,
        )
        response.headers["X-Has-More"] = "false" if page.exhausted else "true"
        if page.next_offset is not None:
            response.headers["X-Next-Offset"] = str(page.next_offset)
        return page.items
    except ValueError as exc:
        raise RequestValidationError(
            [
                {
                    "type": "value_error",
                    "loc": ("query", "study_level"),
                    "msg": str(exc),
                    "input": study_level,
                }
            ]
        ) from exc


@router.get("/{scholarship_id}", response_model=ScholarshipRead)
async def get_published_scholarship(
    scholarship_id: str,
    db: AsyncSession = Depends(get_db),
) -> ScholarshipRead:
    """Retrieve a single published, non-demo scholarship with its latest approved specification."""

    item = await get_published_catalogue_item(db, scholarship_id)
    if item is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scholarship not found",
        )
    return item
