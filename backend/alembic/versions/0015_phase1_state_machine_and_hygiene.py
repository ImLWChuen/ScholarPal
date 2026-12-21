"""Phase 1: schema state machine, deadline/freshness/origin columns, reminder suppression

Revision ID: 0015_phase1_state_machine
Revises: 0014_retrieval_source_documents
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0015_phase1_state_machine"
down_revision: str | None = "0014_retrieval_source_documents"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_HISTORICAL_SAMPLE_IDS = (
    "'sch-khazanah-global-2026'",
    "'sch-jpa-ppn-2026'",
    "'sch-petronas-pesp-2026'",
)


def upgrade() -> None:
    bind = op.get_bind()
    is_sqlite = bind.dialect.name == "sqlite"

    # 1. Harden scholarships with explicit deadline_type, application_status, record_origin,
    #    and check/review audit timestamps. Use direct ADD COLUMN (never recreate parent table).
    op.add_column(
        "scholarships",
        sa.Column(
            "deadline_type",
            sa.String(length=16),
            nullable=False,
            server_default="unknown",
        ),
    )
    op.add_column(
        "scholarships",
        sa.Column(
            "application_status",
            sa.String(length=16),
            nullable=False,
            server_default="unknown",
        ),
    )
    op.add_column(
        "scholarships",
        sa.Column(
            "record_origin",
            sa.String(length=32),
            nullable=False,
            server_default="live_crawl",
        ),
    )
    op.add_column(
        "scholarships",
        sa.Column("last_successful_check_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "scholarships",
        sa.Column("last_attempted_check_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "scholarships",
        sa.Column("last_reviewed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "scholarships",
        sa.Column("last_reviewed_by", sa.String(), nullable=True),
    )
    if not is_sqlite:
        op.create_foreign_key(
            "fk_scholarships_last_reviewed_by_users",
            "scholarships",
            "users",
            ["last_reviewed_by"],
            ["id"],
            ondelete="SET NULL",
        )
    op.create_index("ix_scholarships_application_status", "scholarships", ["application_status"])
    op.create_index("ix_scholarships_record_origin", "scholarships", ["record_origin"])
    op.create_index("ix_scholarships_last_reviewed_by", "scholarships", ["last_reviewed_by"])

    # 2. Harden scholarship_versions with deadline_type, canonical_url dedupe, and
    #    parent_version_id for copy-on-write clone-to-draft edits.
    op.add_column(
        "scholarship_versions",
        sa.Column(
            "deadline_type",
            sa.String(length=16),
            nullable=False,
            server_default="unknown",
        ),
    )
    op.add_column(
        "scholarship_versions",
        sa.Column("canonical_url", sa.String(), nullable=True),
    )
    op.add_column(
        "scholarship_versions",
        sa.Column("parent_version_id", sa.String(), nullable=True),
    )
    if not is_sqlite:
        op.create_foreign_key(
            "fk_scholarship_versions_parent_version_id",
            "scholarship_versions",
            "scholarship_versions",
            ["parent_version_id"],
            ["id"],
            ondelete="SET NULL",
        )
    op.create_index(
        "ix_scholarship_versions_canonical_url",
        "scholarship_versions",
        ["canonical_url"],
    )
    op.create_index(
        "ix_scholarship_versions_parent_version_id",
        "scholarship_versions",
        ["parent_version_id"],
    )
    op.create_index(
        "uq_scholarship_versions_canonical_url_cycle_ver",
        "scholarship_versions",
        ["canonical_url", "application_cycle", "version_number"],
        unique=True,
        postgresql_where=sa.text("canonical_url IS NOT NULL"),
        sqlite_where=sa.text("canonical_url IS NOT NULL"),
    )

    # 3. Add explicit reminder suppression columns so AuditLog stays strictly append-only.
    op.add_column(
        "reminders",
        sa.Column(
            "is_cancelled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.add_column(
        "reminders",
        sa.Column("suppressed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_reminders_is_cancelled", "reminders", ["is_cancelled"])

    # 4. Safe backfills for populated 0014 databases.
    historical_csv = ", ".join(_HISTORICAL_SAMPLE_IDS)
    op.execute(
        sa.text(
            f"""
            UPDATE scholarships
            SET record_origin = CASE
                WHEN is_demo = TRUE OR status = 'demo' THEN 'demo'
                WHEN id IN ({historical_csv}) THEN 'historical'
                ELSE 'live_crawl'
            END,
            deadline_type = CASE
                WHEN deadline IS NOT NULL THEN 'fixed'
                ELSE 'unknown'
            END,
            application_status = CASE
                WHEN status = 'closed' OR id IN ({historical_csv}) THEN 'closed'
                WHEN status = 'upcoming' THEN 'upcoming'
                WHEN status = 'open' THEN 'open'
                ELSE 'unknown'
            END,
            last_successful_check_at = COALESCE(last_successful_check_at, last_verified_at),
            last_attempted_check_at = COALESCE(last_attempted_check_at, last_verified_at),
            last_reviewed_at = COALESCE(
                last_reviewed_at,
                (
                    SELECT sv.approved_at
                    FROM scholarship_versions sv
                    WHERE sv.scholarship_id = scholarships.id
                      AND sv.status = 'approved'
                    ORDER BY sv.approved_at DESC, sv.version_number DESC
                    LIMIT 1
                )
            ),
            last_reviewed_by = COALESCE(
                last_reviewed_by,
                (
                    SELECT sv.approved_by
                    FROM scholarship_versions sv
                    WHERE sv.scholarship_id = scholarships.id
                      AND sv.status = 'approved'
                    ORDER BY sv.approved_at DESC, sv.version_number DESC
                    LIMIT 1
                )
            )
            """
        )
    )
    op.execute(
        sa.text(
            """
            UPDATE scholarship_versions
            SET deadline_type = CASE
                WHEN deadline IS NOT NULL THEN 'fixed'
                ELSE 'unknown'
            END
            """
        )
    )

    # 5. Drop unused legacy eligibility_rules table (replaced by Requirement on ScholarshipVersion).
    inspector = sa.inspect(bind)
    if "eligibility_rules" in inspector.get_table_names():
        existing_indexes = {idx["name"] for idx in inspector.get_indexes("eligibility_rules")}
        if "ix_eligibility_rules_scholarship_id" in existing_indexes:
            op.drop_index("ix_eligibility_rules_scholarship_id", table_name="eligibility_rules")
        op.drop_table("eligibility_rules")


def downgrade() -> None:
    bind = op.get_bind()
    is_sqlite = bind.dialect.name == "sqlite"

    # 5. Recreate legacy eligibility_rules table.
    op.create_table(
        "eligibility_rules",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("scholarship_id", sa.String(), nullable=False),
        sa.Column("criterion_code", sa.String(), nullable=False),
        sa.Column("rule_type", sa.String(), nullable=False),
        sa.Column("rule_parameters", sa.JSON(), nullable=False),
        sa.Column(
            "is_mandatory",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_eligibility_rules_scholarship_id",
        "eligibility_rules",
        ["scholarship_id"],
        unique=False,
    )

    # 3. Drop reminder suppression columns.
    op.drop_index("ix_reminders_is_cancelled", table_name="reminders")
    op.drop_column("reminders", "suppressed_at")
    op.drop_column("reminders", "is_cancelled")

    # 2. Drop scholarship_versions Phase 1 columns & indexes.
    op.drop_index(
        "uq_scholarship_versions_canonical_url_cycle_ver",
        table_name="scholarship_versions",
    )
    op.drop_index("ix_scholarship_versions_parent_version_id", table_name="scholarship_versions")
    op.drop_index("ix_scholarship_versions_canonical_url", table_name="scholarship_versions")
    if not is_sqlite:
        op.drop_constraint(
            "fk_scholarship_versions_parent_version_id",
            "scholarship_versions",
            type_="foreignkey",
        )
    op.drop_column("scholarship_versions", "parent_version_id")
    op.drop_column("scholarship_versions", "canonical_url")
    op.drop_column("scholarship_versions", "deadline_type")

    # 1. Drop scholarships Phase 1 columns & indexes.
    op.drop_index("ix_scholarships_last_reviewed_by", table_name="scholarships")
    op.drop_index("ix_scholarships_record_origin", table_name="scholarships")
    op.drop_index("ix_scholarships_application_status", table_name="scholarships")
    if not is_sqlite:
        op.drop_constraint(
            "fk_scholarships_last_reviewed_by_users",
            "scholarships",
            type_="foreignkey",
        )
    op.drop_column("scholarships", "last_reviewed_by")
    op.drop_column("scholarships", "last_reviewed_at")
    op.drop_column("scholarships", "last_attempted_check_at")
    op.drop_column("scholarships", "last_successful_check_at")
    op.drop_column("scholarships", "record_origin")
    op.drop_column("scholarships", "application_status")
    op.drop_column("scholarships", "deadline_type")
