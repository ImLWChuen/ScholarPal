from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db
from app.domain.scholarship_discovery.models import Scholarship, published_scholarship_filter
from app.domain.scholarship_discovery.schemas import ScholarshipRead

router = APIRouter()


@router.get("", response_model=list[ScholarshipRead])
async def list_published_scholarships(
    limit: int = Query(default=100, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
) -> list[Scholarship]:
    """List published, non-demo scholarships for the public catalogue."""

    result = await db.scalars(
        select(Scholarship)
        .where(*published_scholarship_filter(include_demo=False))
        .order_by(Scholarship.title, Scholarship.id)
        .limit(limit)
    )
    return list(result.all())
