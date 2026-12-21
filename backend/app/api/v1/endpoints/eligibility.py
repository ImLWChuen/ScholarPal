from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_student
from app.domain.eligibility_impact.registry import ProfileView
from app.domain.eligibility_impact.schemas import (
    EligibilityEvaluationBatch,
    EligibilityEvaluationRequest,
    EligibilityEvaluationResult,
    EligibilityWhatIfRequest,
    EligibilityWhatIfResponse,
)
from app.domain.profile_preparation.models import User
from app.services.eligibility_service import (
    evaluate_many,
    evaluate_scholarship,
    get_profile_view,
    what_if,
)

router = APIRouter()


async def _require_profile(db: AsyncSession, user_id: str) -> ProfileView:
    profile = await get_profile_view(db, user_id)
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Profile not found",
        )
    return profile


@router.post("/evaluate", response_model=EligibilityEvaluationResult)
async def evaluate_eligibility(
    request: EligibilityEvaluationRequest,
    current_user: User = Depends(require_student),
    db: AsyncSession = Depends(get_db),
) -> EligibilityEvaluationResult:
    """Evaluate the authenticated student's profile against approved requirements."""

    profile = await _require_profile(db, current_user.id)
    result = await evaluate_scholarship(
        db,
        user_id=current_user.id,
        profile=profile,
        scholarship_id=request.scholarship_id,
        published_only=True,
    )
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scholarship not found",
        )
    return result


@router.post("/what-if", response_model=EligibilityWhatIfResponse)
async def evaluate_what_if(
    request: EligibilityWhatIfRequest,
    current_user: User = Depends(require_student),
    db: AsyncSession = Depends(get_db),
) -> EligibilityWhatIfResponse:
    """Compare saved profile eligibility with a hypothetical, non-persistent overlay."""

    profile = await _require_profile(db, current_user.id)
    try:
        return await what_if(
            db,
            user_id=current_user.id,
            profile=profile,
            request=request,
            published_only=True,
        )
    except LookupError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@router.get("/saved", response_model=EligibilityEvaluationBatch)
async def evaluate_saved_eligibility(
    current_user: User = Depends(require_student),
    db: AsyncSession = Depends(get_db),
) -> EligibilityEvaluationBatch:
    """Evaluate all of the authenticated student's saved scholarships."""

    profile = await _require_profile(db, current_user.id)
    return await evaluate_many(
        db,
        current_user.id,
        profile,
        "saved",
        now=None,
        include_demo=False,
    )


@router.get("/published", response_model=EligibilityEvaluationBatch)
async def evaluate_published_eligibility(
    limit: int = Query(default=100, ge=1, le=100),
    include_closed: bool = Query(default=False),
    current_user: User = Depends(require_student),
    db: AsyncSession = Depends(get_db),
) -> EligibilityEvaluationBatch:
    """Evaluate published non-demo scholarships for the authenticated student."""

    profile = await _require_profile(db, current_user.id)
    return await evaluate_many(
        db,
        current_user.id,
        profile,
        "all",
        limit=limit,
        now=None,
        include_demo=False,
        include_closed=include_closed,
    )
