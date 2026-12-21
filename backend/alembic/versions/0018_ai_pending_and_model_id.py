"""Phase 5: ai_verification_status on versions and model_id/explanation on checks

Revision ID: 0018_ai_pending_and_model_id
Revises: 0017_source_health_and_outcomes
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0018_ai_pending_and_model_id"
down_revision: str | None = "0017_source_health_and_outcomes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "scholarship_versions",
        sa.Column(
            "ai_verification_status",
            sa.String(length=32),
            nullable=False,
            server_default="verified",
        ),
    )
    op.create_index(
        "ix_scholarship_versions_ai_verification_status",
        "scholarship_versions",
        ["ai_verification_status"],
        unique=False,
    )

    op.add_column(
        "evidence_checks",
        sa.Column("provider_name", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "evidence_checks",
        sa.Column("model_id", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "evidence_checks",
        sa.Column("explanation", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("evidence_checks", "explanation")
    op.drop_column("evidence_checks", "model_id")
    op.drop_column("evidence_checks", "provider_name")

    op.drop_index(
        "ix_scholarship_versions_ai_verification_status",
        table_name="scholarship_versions",
    )
    op.drop_column("scholarship_versions", "ai_verification_status")
