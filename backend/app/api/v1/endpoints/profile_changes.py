from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_student
from app.domain.eligibility_impact.schemas import (
    ProfileChangeCancelResponse,
    ProfileChangeConfirmResponse,
    ProfileChangeProposalRead,
    ProfileChangeProposalRequest,
    ProfileChangeProposalResponse,
)
from app.domain.profile_preparation.models import User
from app.services.profile_change_service import (
    ProfileChangeError,
    cancel_proposal,
    confirm_proposal,
    create_proposal,
    get_proposal,
)

router = APIRouter()


@router.post("", response_model=ProfileChangeProposalResponse, status_code=201)
async def create_profile_change_proposal(
    payload: ProfileChangeProposalRequest,
    current_user: User = Depends(require_student),
    db: AsyncSession = Depends(get_db),
) -> ProfileChangeProposalResponse:
    return await _run(
        create_proposal(
            db,
            user_id=current_user.id,
            overrides=payload.overrides,
        )
    )


@router.get("/{proposal_id}", response_model=ProfileChangeProposalRead)
async def read_profile_change_proposal(
    proposal_id: str,
    current_user: User = Depends(require_student),
    db: AsyncSession = Depends(get_db),
) -> ProfileChangeProposalRead:
    return await _run(get_proposal(db, user_id=current_user.id, proposal_id=proposal_id))


@router.post("/{proposal_id}/confirm", response_model=ProfileChangeConfirmResponse)
async def confirm_profile_change_proposal(
    proposal_id: str,
    current_user: User = Depends(require_student),
    db: AsyncSession = Depends(get_db),
) -> ProfileChangeConfirmResponse:
    return await _run(confirm_proposal(db, user_id=current_user.id, proposal_id=proposal_id))


@router.post("/{proposal_id}/cancel", response_model=ProfileChangeCancelResponse)
async def cancel_profile_change_proposal(
    proposal_id: str,
    current_user: User = Depends(require_student),
    db: AsyncSession = Depends(get_db),
) -> ProfileChangeCancelResponse:
    return await _run(cancel_proposal(db, user_id=current_user.id, proposal_id=proposal_id))


async def _run(awaitable):
    try:
        return await awaitable
    except ProfileChangeError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
