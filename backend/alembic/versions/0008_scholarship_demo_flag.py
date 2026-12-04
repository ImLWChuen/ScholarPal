"""add explicit scholarship demo flag

Revision ID: 0008_scholarship_demo_flag
Revises: 0007_profile_change_proposals
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0008_scholarship_demo_flag"
down_revision: str | None = "0007_profile_change_proposals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "scholarships",
        sa.Column("is_demo", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.create_index("ix_scholarships_is_demo", "scholarships", ["is_demo"])
    op.execute("UPDATE scholarships SET is_demo = true WHERE id LIKE 'sch-%'")


def downgrade() -> None:
    op.drop_index("ix_scholarships_is_demo", table_name="scholarships")
    op.drop_column("scholarships", "is_demo")
