from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.audit_notifications.models import Notification
from app.repositories.base import ScopedRepository


class NotificationRepository(ScopedRepository[Notification]):
    """Repository for in-app notification records scoped by user_id."""

    def __init__(self) -> None:
        super().__init__(model=Notification, owner_field="user_id")

    async def update_scoped(
        self,
        db: AsyncSession,
        id: str,
        user_id: str,
        update_data: BaseModel | dict[str, Any],
    ) -> Notification | None:
        db_obj = await self.get_by_id_scoped(db, id, user_id)
        if not db_obj:
            return None

        data = (
            update_data.model_dump(exclude_unset=True)
            if isinstance(update_data, BaseModel)
            else update_data
        )
        for field, value in data.items():
            if hasattr(db_obj, field):
                setattr(db_obj, field, value)

        if "is_read" in data:
            if data["is_read"] is True and db_obj.read_at is None:
                db_obj.read_at = datetime.now(UTC)
            elif data["is_read"] is False:
                db_obj.read_at = None

        db.add(db_obj)
        await db.commit()
        await db.refresh(db_obj)
        return db_obj


notification_repository = NotificationRepository()
