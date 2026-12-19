"""add supplementary_data JSON column to student_profiles for full profile persistence

Revision ID: 0012_profile_supplementary_data
Revises: 0011_support_reports
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0012_profile_supplementary_data"
down_revision: str | None = "0011_support_reports"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "student_profiles",
        sa.Column("supplementary_data", sa.JSON(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("student_profiles", "supplementary_data")
