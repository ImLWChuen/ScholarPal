"""add programme_key column and uniqueness index to scholarships

Revision ID: 0006_scholarship_programme_key
Revises: 0005_retrieval_cleaned_snapshot
Create Date: 2026-12-03 17:10:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0006_scholarship_programme_key"
down_revision: str | None = "0005_retrieval_cleaned_snapshot"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("scholarships", sa.Column("programme_key", sa.String(), nullable=True))
    op.create_index(
        "ix_scholarships_programme_key", "scholarships", ["programme_key"], unique=False
    )
    op.create_index(
        "uq_scholarships_provider_programme_key",
        "scholarships",
        ["provider", "programme_key"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_scholarships_provider_programme_key", table_name="scholarships")
    op.drop_index("ix_scholarships_programme_key", table_name="scholarships")
    op.drop_column("scholarships", "programme_key")
