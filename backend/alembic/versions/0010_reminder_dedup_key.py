"""add reminder_type and reminder_key dedup index to reminders

Revision ID: 0010_reminder_dedup_key
Revises: 0009_interview_duration_minutes
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0010_reminder_dedup_key"
down_revision: str | None = "0009_interview_duration_minutes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "reminders",
        sa.Column("reminder_type", sa.String(32), server_default="custom", nullable=False),
    )
    op.add_column(
        "reminders",
        sa.Column("reminder_key", sa.String(255), nullable=True),
    )
    op.create_index(
        "uq_reminders_user_key",
        "reminders",
        ["user_id", "reminder_key"],
        unique=True,
        postgresql_where=sa.text("reminder_key IS NOT NULL"),
        sqlite_where=sa.text("reminder_key IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_reminders_user_key", table_name="reminders")
    op.drop_column("reminders", "reminder_key")
    op.drop_column("reminders", "reminder_type")
