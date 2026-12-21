from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.audit_notifications.models import Reminder
from app.repositories.base import ScopedRepository


class ReminderRepository(ScopedRepository[Reminder]):
    """Repository for student reminder records scoped by user_id."""

    def __init__(self) -> None:
        super().__init__(model=Reminder, owner_field="user_id")

    async def list_scoped(
        self,
        db: AsyncSession,
        user_id: str,
        skip: int = 0,
        limit: int = 100,
        *,
        include_sent: bool = True,
        include_cancelled: bool = False,
    ) -> list[Reminder]:
        stmt = select(self.model).order_by(self.model.remind_at.asc())
        stmt = self.apply_ownership_scope(stmt, user_id)
        if not include_cancelled:
            stmt = stmt.where(self.model.is_cancelled.is_(False))
        if not include_sent:
            stmt = stmt.where(self.model.is_sent.is_(False))
        stmt = stmt.offset(skip).limit(limit)
        result = await db.execute(stmt)
        return list(result.scalars().all())


reminder_repository = ReminderRepository()
