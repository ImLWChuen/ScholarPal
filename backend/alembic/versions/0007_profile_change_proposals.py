"""add durable profile change proposals and reassessment deduplication

Revision ID: 0007_profile_change_proposals
Revises: 0006_scholarship_programme_key
Create Date: 2026-12-04
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0007_profile_change_proposals"
down_revision: str | None = "0006_scholarship_programme_key"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "profile_change_proposals",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("changes", sa.JSON(), nullable=False),
        sa.Column("base_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("result", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_profile_change_proposals_user_id",
        "profile_change_proposals",
        ["user_id"],
    )
    op.create_index(
        "ix_profile_change_proposals_status",
        "profile_change_proposals",
        ["status"],
    )
    op.create_index(
        "ix_profile_change_proposals_expires_at",
        "profile_change_proposals",
        ["expires_at"],
    )
    op.create_index(
        "uq_profile_change_proposals_pending_user",
        "profile_change_proposals",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
        sqlite_where=sa.text("status = 'pending'"),
    )
    op.create_index(
        "uq_notifications_scholarship_reassessment",
        "notifications",
        ["user_id", "notification_type", "reference_url"],
        unique=True,
        postgresql_where=sa.text("notification_type = 'scholarship_reassessment'"),
        sqlite_where=sa.text("notification_type = 'scholarship_reassessment'"),
    )


def downgrade() -> None:
    op.drop_index("uq_notifications_scholarship_reassessment", table_name="notifications")
    op.drop_index("uq_profile_change_proposals_pending_user", table_name="profile_change_proposals")
    op.drop_index("ix_profile_change_proposals_expires_at", table_name="profile_change_proposals")
    op.drop_index("ix_profile_change_proposals_status", table_name="profile_change_proposals")
    op.drop_index("ix_profile_change_proposals_user_id", table_name="profile_change_proposals")
    op.drop_table("profile_change_proposals")
