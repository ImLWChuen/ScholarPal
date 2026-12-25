from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, require_student
from app.domain.audit_notifications.models import Notification
from app.domain.audit_notifications.schemas import (
    EmailPreferencesRead,
    EmailPreferencesUpdate,
    EmailUnsubscribeResponse,
    NotificationCreate,
    NotificationRead,
    NotificationUpdate,
)
from app.domain.profile_preparation.models import User
from app.repositories import notification_repository
from app.services.email_notification_service import (
    apply_unsubscribe_token,
    get_user_email_preferences,
    preview_unsubscribe_token,
    update_user_email_preferences,
)

router = APIRouter()


@router.get("/preferences", response_model=EmailPreferencesRead)
async def get_my_email_preferences(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Return authenticated user's own email notification preferences (Rule 8)."""
    return await get_user_email_preferences(db, current_user.id)


@router.patch("/preferences", response_model=EmailPreferencesRead)
async def patch_my_email_preferences(
    payload: EmailPreferencesUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Update authenticated user's own email notification preferences (Rule 8)."""
    updates = payload.model_dump(exclude_unset=True)
    return await update_user_email_preferences(db, current_user.id, updates)


@router.get("/unsubscribe", response_model=EmailUnsubscribeResponse)
async def preview_email_unsubscribe(
    token: str | None = Query(default=None, min_length=1),
    db: AsyncSession = Depends(get_db),
) -> EmailUnsubscribeResponse:
    """
    Read-only validation for unsubscribe links (RFC 8058 §1).
    Does NOT mutate preferences on GET so automated email security scanners
    fetching `List-Unsubscribe` URLs cannot accidentally unsubscribe recipients.
    """
    resolved_token = (token or "").strip()
    if not resolved_token:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing unsubscribe token.",
        )

    try:
        category, message = await preview_unsubscribe_token(db, resolved_token)
    except ValueError as err:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(err),
        ) from err

    return EmailUnsubscribeResponse(
        unsubscribed=False,
        category=category,
        message=message,
    )


@router.post("/unsubscribe", response_model=EmailUnsubscribeResponse)
async def unsubscribe_email_notifications(
    request: Request,
    token: str | None = Query(default=None, min_length=1),
    db: AsyncSession = Depends(get_db),
) -> EmailUnsubscribeResponse:
    """
    Signed stateless one-click unsubscribe endpoint (RFC 8058 POST
    `List-Unsubscribe=One-Click` with `?token=...` or intentional browser POST).
    Security alerts cannot be unsubscribed.
    """
    resolved_token = (token or "").strip()
    if not resolved_token:
        content_type = (request.headers.get("content-type") or "").lower()
        if "application/json" in content_type:
            try:
                body = await request.json()
                if isinstance(body, dict) and isinstance(body.get("token"), str):
                    resolved_token = body["token"].strip()
            except ValueError:
                pass
    if not resolved_token:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing unsubscribe token.",
        )

    try:
        category, message = await apply_unsubscribe_token(db, resolved_token)
    except ValueError as err:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(err),
        ) from err

    return EmailUnsubscribeResponse(
        unsubscribed=True,
        category=category,
        message=message,
    )


@router.get("", response_model=list[NotificationRead])
async def list_notifications(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=100),
    current_user: User = Depends(require_student),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """List notifications strictly scoped to current student."""
    return await notification_repository.list_scoped(
        db, user_id=current_user.id, skip=skip, limit=limit
    )


@router.post("", response_model=NotificationRead, status_code=status.HTTP_201_CREATED)
async def create_notification(
    notif_in: NotificationCreate,
    current_user: User = Depends(require_student),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Create a new notification for the current student."""
    notif_obj = Notification(
        id=f"notif_{uuid.uuid4().hex[:12]}",
        user_id=current_user.id,
        title=notif_in.title,
        content=notif_in.content,
        is_read=notif_in.is_read,
        reference_url=notif_in.link,
    )
    return await notification_repository.create(db, notif_obj)


@router.get("/{id}", response_model=NotificationRead)
async def get_notification_by_id(
    id: str,
    current_user: User = Depends(require_student),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    Retrieve notification by ID scoped to current student.
    Returns 404 if notification does not exist or belongs to another student.
    """
    notif = await notification_repository.get_by_id_scoped(db, id=id, user_id=current_user.id)
    if not notif:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Notification not found",
        )
    return notif


@router.put("/{id}", response_model=NotificationRead)
@router.patch("/{id}", response_model=NotificationRead)
async def update_notification(
    id: str,
    notif_in: NotificationUpdate,
    current_user: User = Depends(require_student),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    Update notification by ID scoped to current student.
    Returns 404 if notification does not exist or belongs to another student.
    """
    updated = await notification_repository.update_scoped(
        db, id=id, user_id=current_user.id, update_data=notif_in
    )
    if not updated:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Notification not found",
        )
    return updated


@router.delete("/{id}")
async def delete_notification(
    id: str,
    current_user: User = Depends(require_student),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    Delete notification by ID scoped to current student.
    Returns 404 if notification does not exist or belongs to another student.
    """
    deleted = await notification_repository.delete_scoped(db, id=id, user_id=current_user.id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Notification not found",
        )
    return {"message": "Notification deleted successfully"}
