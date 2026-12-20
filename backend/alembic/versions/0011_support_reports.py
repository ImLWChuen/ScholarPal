"""add support_reports table for persistent issue and data-correction tracking

Revision ID: 0011_support_reports
Revises: 0010_reminder_dedup_key
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0011_support_reports"
down_revision: str | None = "0010_reminder_dedup_key"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "support_reports",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column(
            "user_id",
            sa.String(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "scholarship_id",
            sa.String(),
            sa.ForeignKey("scholarships.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("category", sa.String(100), nullable=False),
        sa.Column("subject", sa.String(255), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("status", sa.String(32), server_default="open", nullable=False),
        sa.Column("admin_notes", sa.Text(), nullable=True),
        sa.Column(
            "resolved_by",
            sa.String(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index("ix_support_reports_user_id", "support_reports", ["user_id"])
    op.create_index("ix_support_reports_scholarship_id", "support_reports", ["scholarship_id"])
    op.create_index("ix_support_reports_status", "support_reports", ["status"])
    op.create_index("ix_support_reports_created_at", "support_reports", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_support_reports_created_at", table_name="support_reports")
    op.drop_index("ix_support_reports_status", table_name="support_reports")
    op.drop_index("ix_support_reports_scholarship_id", table_name="support_reports")
    op.drop_index("ix_support_reports_user_id", table_name="support_reports")
    op.drop_table("support_reports")
