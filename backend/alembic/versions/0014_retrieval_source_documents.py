"""add retrieval source_documents manifest and evidence_check provenance columns

Revision ID: 0014_retrieval_source_documents
Revises: 0013_tier_scoped_schema_v2
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0014_retrieval_source_documents"
down_revision: str | None = "0013_tier_scoped_schema_v2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("retrievals", sa.Column("source_documents", sa.JSON(), nullable=True))

    op.add_column(
        "evidence_checks", sa.Column("source_doc_id", sa.String(length=64), nullable=True)
    )
    op.add_column("evidence_checks", sa.Column("source_url", sa.String(), nullable=True))
    op.add_column(
        "evidence_checks", sa.Column("source_type", sa.String(length=32), nullable=True)
    )
    op.add_column(
        "evidence_checks", sa.Column("source_doc_hash", sa.String(length=64), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("evidence_checks", "source_doc_hash")
    op.drop_column("evidence_checks", "source_type")
    op.drop_column("evidence_checks", "source_url")
    op.drop_column("evidence_checks", "source_doc_id")

    op.drop_column("retrievals", "source_documents")
