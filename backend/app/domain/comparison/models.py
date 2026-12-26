"""
SQLAlchemy models for Comparison domain.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.core.db import Base


class ComparisonSet(Base):
    __tablename__ = "comparison_sets"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    # Rule 8: student ownership
    student_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("users.id", ondelete="CASCADE", name="fk_comparison_sets_student_id"),
        index=True,
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String, nullable=False)

    items: Mapped[list[ComparisonSetItem]] = relationship(
        "ComparisonSetItem",
        back_populates="comparison_set",
        cascade="all, delete-orphan",
        order_by="ComparisonSetItem.position",
    )


class ComparisonSetItem(Base):
    """Associative bridge entity linking a ComparisonSet to Scholarships or AwardOffers."""

    __tablename__ = "comparison_set_items"
    __table_args__ = (
        UniqueConstraint(
            "comparison_set_id",
            "position",
            name="uq_comparison_set_items_set_pos",
        ),
        UniqueConstraint(
            "comparison_set_id",
            "item_type",
            "item_ref_id",
            name="uq_comparison_set_items_set_ref",
        ),
        CheckConstraint(
            "item_type IN ('scholarship', 'award_offer')",
            name="ck_comparison_set_items_type",
        ),
        CheckConstraint(
            "NOT (scholarship_id IS NOT NULL AND award_offer_id IS NOT NULL)",
            name="ck_comparison_set_items_exclusive_target",
        ),
        CheckConstraint(
            "position >= 0",
            name="ck_comparison_set_items_position_nonneg",
        ),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    comparison_set_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("comparison_sets.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    scholarship_id: Mapped[str | None] = mapped_column(
        String,
        ForeignKey("scholarships.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    award_offer_id: Mapped[str | None] = mapped_column(
        String,
        ForeignKey("award_offers.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    item_type: Mapped[str] = mapped_column(String(32), nullable=False)
    item_ref_id: Mapped[str] = mapped_column(String(128), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    comparison_set: Mapped[ComparisonSet] = relationship("ComparisonSet", back_populates="items")
