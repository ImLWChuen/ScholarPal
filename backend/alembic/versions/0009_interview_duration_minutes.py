"""add duration_minutes to interviews

Revision ID: 0009_interview_duration_minutes
Revises: 0008_scholarship_demo_flag
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0009_interview_duration_minutes"
down_revision: str | None = "0008_scholarship_demo_flag"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "interviews",
        sa.Column("duration_minutes", sa.Integer(), server_default="60", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("interviews", "duration_minutes")
