from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.domain.applications_interviews.models import Application, Interview
from app.repositories.base import ScopedRepository, with_row_lock


class InterviewRepository(ScopedRepository[Interview]):
    """Repository for application interview records scoped via application.student_id."""

    def __init__(self) -> None:
        super().__init__(
            model=Interview,
            parent_model=Application,
            parent_fk="application_id",
            parent_owner_field="student_id",
        )

    async def list_scoped(
        self, db: AsyncSession, user_id: str, skip: int = 0, limit: int = 100
    ) -> list[Interview]:
        """List interviews scoped to the student, ordered by scheduled_at."""
        stmt = (
            select(self.model)
            .options(selectinload(self.model.application).selectinload(Application.scholarship))
            .order_by(self.model.scheduled_at.asc())
        )
        stmt = self.apply_ownership_scope(stmt, user_id)
        stmt = stmt.offset(skip).limit(limit)
        result = await db.execute(stmt)
        return list(result.scalars().all())

    async def get_by_id_scoped(
        self, db: AsyncSession, id: str, user_id: str
    ) -> Interview | None:
        """Fetch an interview by ID scoped to the student with application/scholarship loaded."""
        stmt = (
            select(self.model)
            .options(selectinload(self.model.application).selectinload(Application.scholarship))
            .where(self.model.id == id)
        )
        stmt = self.apply_ownership_scope(stmt, user_id)
        result = await db.execute(stmt)
        return result.scalars().first()

    async def list_student_interviews_for_conflict_check(
        self, db: AsyncSession, user_id: str
    ) -> list[Interview]:
        """Fetch all interviews for a student with row locking where supported."""
        stmt = select(self.model)
        stmt = self.apply_ownership_scope(stmt, user_id)
        stmt = with_row_lock(stmt, db)
        result = await db.execute(stmt)
        return list(result.scalars().all())


interview_repository = InterviewRepository()
