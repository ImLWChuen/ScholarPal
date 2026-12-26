from __future__ import annotations

from collections.abc import Sequence
from uuid import uuid4

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.comparison.models import ComparisonSet, ComparisonSetItem
from app.domain.comparison.schemas import ComparisonItemRef
from app.domain.profile_preparation.models import User
from app.repositories.base import ScopedRepository, with_row_lock

_OFFER_PREFIX = "offer:"


class ComparisonReferenceMissingError(LookupError):
    """Raised when a referenced scholarship or offer is deleted concurrently before save."""


def _is_foreign_key_violation(exc: IntegrityError) -> bool:
    orig = getattr(exc, "orig", None)
    sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    if sqlstate == "23503":
        return True
    msg = str(orig or exc).lower()
    return "foreign key constraint" in msg or "is not present in table" in msg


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

    async def get_current_board_items(
        self, db: AsyncSession, *, student_id: str
    ) -> list[ComparisonSetItem]:
        board = await self.get_current_board(db, student_id=student_id)
        if board is None:
            return []
        stmt = (
            select(ComparisonSetItem)
            .where(ComparisonSetItem.comparison_set_id == board.id)
            .order_by(ComparisonSetItem.position.asc())
        )
        return list((await db.scalars(stmt)).all())

    async def save_current_board_items(
        self, db: AsyncSession, *, student_id: str, items: Sequence[ComparisonItemRef]
    ) -> ComparisonSet:
        """Persist the ordered bridge items while holding the student's board lock."""
        board = await self.get_current_board(db, student_id=student_id)
        if board is None:
            board = ComparisonSet(
                id=board_id_for_student(student_id),
                student_id=student_id,
                name="Current Comparison",
            )
            db.add(board)
            await db.flush()

        await db.execute(
            delete(ComparisonSetItem).where(ComparisonSetItem.comparison_set_id == board.id)
        )
        await db.flush()

        for position, item in enumerate(items):
            db.add(
                ComparisonSetItem(
                    id=f"cmpi_{uuid4().hex}",
                    comparison_set_id=board.id,
                    scholarship_id=item.item_id if item.item_type == "scholarship" else None,
                    award_offer_id=item.item_id if item.item_type == "award_offer" else None,
                    item_type=item.item_type,
                    item_ref_id=item.item_id,
                    position=position,
                )
            )
        try:
            await db.commit()
        except IntegrityError as exc:
            await db.rollback()
            if _is_foreign_key_violation(exc):
                raise ComparisonReferenceMissingError(
                    "One or more comparison items are no longer available. Please retry."
                ) from exc
            raise
        return board


comparison_repository = ComparisonRepository()
