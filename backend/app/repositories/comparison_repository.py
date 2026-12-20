from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.comparison.models import ComparisonSet
from app.domain.comparison.schemas import ComparisonItemRef
from app.domain.profile_preparation.models import User
from app.repositories.base import ScopedRepository, with_row_lock

_OFFER_PREFIX = "offer:"


def encode_item_ref(ref: ComparisonItemRef) -> str:
    return f"{_OFFER_PREFIX}{ref.item_id}" if ref.item_type == "award_offer" else ref.item_id


def decode_item_token(token: str) -> ComparisonItemRef:
    if token.startswith(_OFFER_PREFIX):
        return ComparisonItemRef(item_type="award_offer", item_id=token.removeprefix(_OFFER_PREFIX))
    return ComparisonItemRef(item_type="scholarship", item_id=token)


def board_id_for_student(student_id: str) -> str:
    return f"cmp_current_{student_id}"


class ComparisonRepository(ScopedRepository[ComparisonSet]):
    def __init__(self) -> None:
        super().__init__(model=ComparisonSet, owner_field="student_id")

    async def lock_current_board(self, db: AsyncSession, *, student_id: str) -> None:
        # The user row exists even before the first board write. Hold the lock until commit
        # or rollback so pruning and all read-modify-write operations share one transaction.
        stmt = select(User.id).where(User.id == student_id)
        await db.execute(with_row_lock(stmt, db))

    async def get_current_board(self, db: AsyncSession, *, student_id: str) -> ComparisonSet | None:
        return await self.get_by_id_scoped(
            db, id=board_id_for_student(student_id), user_id=student_id
        )

    async def save_current_board_items(
        self, db: AsyncSession, *, student_id: str, items: Sequence[ComparisonItemRef]
    ) -> ComparisonSet:
        """Persist the slots while holding the student's board lock."""
        board = await self.get_current_board(db, student_id=student_id)
        if board is None:
            board = ComparisonSet(
                id=board_id_for_student(student_id),
                student_id=student_id,
                name="Current Comparison",
            )
            db.add(board)
        board.scholarship_ids = [encode_item_ref(item) for item in items]
        await db.commit()
        return board


comparison_repository = ComparisonRepository()
