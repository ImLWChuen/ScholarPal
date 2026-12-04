from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_student
from app.clients.chat_llm.router import ProviderRouter
from app.core.config import settings
from app.domain.profile_preparation.models import User
from app.services.chat.orchestrator import (
    ChatInputError,
    ChatOrchestrator,
    ChatServiceUnavailable,
    ChatServiceWarmingUp,
)
from app.services.chat.renderer import text
from app.services.chat.schemas import (
    ChatMessageRequest,
    ChatMessageResponse,
    ChatStatusResponse,
    NoticeBlock,
)
from app.services.chat.state import (
    ChatRateLimiter,
    ChatSessionBusy,
    ChatStateError,
    ChatStateStore,
    chat_rate_limiter,
    chat_state_store,
)

router = APIRouter()
provider_router = ProviderRouter()
chat_orchestrator = ChatOrchestrator(provider_router, chat_state_store)


async def require_chat_enabled() -> None:
    if not settings.CHAT_ENABLED:
        raise HTTPException(status_code=404, detail="Chat is disabled")


def get_orchestrator() -> ChatOrchestrator:
    return chat_orchestrator


def get_state_store() -> ChatStateStore:
    return chat_state_store


def get_rate_limiter() -> ChatRateLimiter:
    return chat_rate_limiter


@router.get("/status", response_model=ChatStatusResponse)
async def get_chat_status(
    _current_user: User = Depends(require_student),
    orchestrator: ChatOrchestrator = Depends(get_orchestrator),
) -> ChatStatusResponse:
    if not settings.CHAT_ENABLED:
        return ChatStatusResponse(
            enabled=False,
            assistant_available=False,
            warming_up=False,
            external_llm_allowed=settings.CHAT_ALLOW_EXTERNAL_LLM,
        )
    return ChatStatusResponse(
        enabled=True,
        assistant_available=orchestrator.provider_router.is_available(),
        warming_up=orchestrator.provider_router.is_warming_up,
        external_llm_allowed=settings.CHAT_ALLOW_EXTERNAL_LLM,
    )


@router.post(
    "/messages",
    response_model=ChatMessageResponse,
    dependencies=[Depends(require_chat_enabled)],
)
async def post_message(
    request: ChatMessageRequest,
    current_user: User = Depends(require_student),
    db: AsyncSession = Depends(get_db),
    orchestrator: ChatOrchestrator = Depends(get_orchestrator),
    state_store: ChatStateStore = Depends(get_state_store),
    limiter: ChatRateLimiter = Depends(get_rate_limiter),
) -> ChatMessageResponse:
    retry_after = await limiter.check(current_user.id)
    if retry_after is not None:
        raise HTTPException(
            status_code=429,
            detail="Chat rate limit exceeded",
            headers={"Retry-After": str(retry_after)},
        )
    try:
        session = await state_store.get_or_create(current_user.id, request.session_id)
        await state_store.acquire(session)
    except ChatStateError as exc:
        raise HTTPException(status_code=404, detail="Chat session not found") from exc
    except ChatSessionBusy:
        return ChatMessageResponse(
            session_id=request.session_id or "",
            blocks=[NoticeBlock(code="busy", text=text("busy"))],
        )
    try:
        if len(request.message) > settings.CHAT_MAX_MESSAGE_CHARS:
            raise HTTPException(status_code=422, detail="Message is too long")
        return await asyncio.wait_for(
            orchestrator.handle(
                db,
                user_id=current_user.id,
                session=session,
                message=request.message,
                action=request.action,
            ),
            timeout=settings.CHAT_REQUEST_TIMEOUT_S,
        )
    except ChatServiceWarmingUp as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "assistant_warming_up", "message": text("assistant_warming_up")},
        ) from exc
    except ChatServiceUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "assistant_unavailable", "message": "Assistant is unavailable"},
        ) from exc
    except ChatInputError as exc:
        if str(exc) == text("proposal_not_found"):
            raise HTTPException(status_code=404, detail=text("proposal_not_found")) from exc
        if str(exc) == text("profile_not_found"):
            raise HTTPException(status_code=404, detail="Profile not found") from exc
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except TimeoutError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "assistant_unavailable", "message": "Assistant timed out"},
        ) from exc
    finally:
        session.lock.release()


@router.delete(
    "/sessions/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_chat_enabled)],
)
async def delete_session(
    session_id: str,
    current_user: User = Depends(require_student),
    state_store: ChatStateStore = Depends(get_state_store),
) -> Response:
    try:
        await state_store.delete(current_user.id, session_id)
    except ChatStateError as exc:
        raise HTTPException(status_code=404, detail="Chat session not found") from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
