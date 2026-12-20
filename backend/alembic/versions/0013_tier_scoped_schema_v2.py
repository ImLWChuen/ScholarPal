"""add tier-scoped study_level_scope and structured v2 metadata columns

Revision ID: 0013_tier_scoped_schema_v2
Revises: 0012_profile_supplementary_data
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0013_tier_scoped_schema_v2"
down_revision: str | None = "0012_profile_supplementary_data"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("requirements", sa.Column("study_level_scope", sa.JSON(), nullable=True))
    op.add_column("requirements", sa.Column("confidence", sa.String(length=16), nullable=True))
    op.add_column("requirements", sa.Column("uncertainty_note", sa.Text(), nullable=True))

    op.add_column("required_documents", sa.Column("study_level_scope", sa.JSON(), nullable=True))

    op.add_column(
        "scholarship_versions", sa.Column("cycle_status", sa.String(length=32), nullable=True)
    )
    op.add_column("scholarship_versions", sa.Column("cycle_windows", sa.JSON(), nullable=True))
    op.add_column("scholarship_versions", sa.Column("field_restrictions", sa.JSON(), nullable=True))
    op.add_column("scholarship_versions", sa.Column("study_destinations", sa.JSON(), nullable=True))
    op.add_column(
        "scholarship_versions", sa.Column("approved_universities", sa.JSON(), nullable=True)
    )
    op.add_column(
        "scholarship_versions", sa.Column("extraction_warnings", sa.JSON(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("scholarship_versions", "extraction_warnings")
    op.drop_column("scholarship_versions", "approved_universities")
    op.drop_column("scholarship_versions", "study_destinations")
    op.drop_column("scholarship_versions", "field_restrictions")
    op.drop_column("scholarship_versions", "cycle_windows")
    op.drop_column("scholarship_versions", "cycle_status")

    op.drop_column("required_documents", "study_level_scope")

    op.drop_column("requirements", "uncertainty_note")
    op.drop_column("requirements", "confidence")
    op.drop_column("requirements", "study_level_scope")
