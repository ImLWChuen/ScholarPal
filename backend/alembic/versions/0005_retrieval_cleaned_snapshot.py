"""add cleaned_snapshot column to retrievals

Revision ID: 0005_retrieval_cleaned_snapshot
Revises: 0004_terms_acceptance
Create Date: 2026-12-03 16:56:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0005_retrieval_cleaned_snapshot"
down_revision: str | None = "0004_terms_acceptance"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("retrievals", sa.Column("cleaned_snapshot", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("retrievals", "cleaned_snapshot")
