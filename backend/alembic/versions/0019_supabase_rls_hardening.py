"""Supabase Row Level Security (RLS) and PostgREST role hardening

Revision ID: 0019_supabase_rls_hardening
Revises: 0018_ai_pending_and_model_id
Create Date: 2026-12-22 08:35:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0019_supabase_rls_hardening"
down_revision: str | None = "0018_ai_pending_and_model_id"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# All ScholarPal application tables in the public schema.
# FastAPI connects server-side with the PostgreSQL owner / service role and enforces
# JWT auth, RBAC, and student ownership checks. Enabling RLS without FORCE and revoking
# direct privileges from Supabase's `anon` and `authenticated` PostgREST roles prevents
# any direct unauthenticated browser/PostgREST access to application tables.
MANAGED_TABLES: tuple[str, ...] = (
    "users",
    "oauth_accounts",
    "refresh_sessions",
    "student_profiles",
    "sources",
    "retrievals",
    "retrieval_processing_claims",
    "scholarships",
    "scholarship_versions",
    "requirements",
    "required_documents",
    "evidence_checks",
    "extraction_reviews",
    "applications",
    "application_tasks",
    "document_checklist_items",
    "interviews",
    "award_offers",
    "reminders",
    "notifications",
    "audit_log",
    "profile_change_proposals",
    "support_reports",
    "comparison_sets",
)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    for table in MANAGED_TABLES:
        op.execute(f'ALTER TABLE IF EXISTS public."{table}" ENABLE ROW LEVEL SECURITY;')
        op.execute(
            f"""
            DO $$
            BEGIN
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                    EXECUTE 'REVOKE ALL ON TABLE public."{table}" FROM anon';
                END IF;
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                    EXECUTE 'REVOKE ALL ON TABLE public."{table}" FROM authenticated';
                END IF;
            END $$;
            """
        )

    # Also protect Alembic's migration version table from direct PostgREST access
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM information_schema.tables
                WHERE table_schema = 'public' AND table_name = 'alembic_version'
            ) THEN
                ALTER TABLE public."alembic_version" ENABLE ROW LEVEL SECURITY;
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                    REVOKE ALL ON TABLE public."alembic_version" FROM anon;
                END IF;
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                    REVOKE ALL ON TABLE public."alembic_version" FROM authenticated;
                END IF;
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    for table in reversed(MANAGED_TABLES):
        op.execute(f'ALTER TABLE IF EXISTS public."{table}" DISABLE ROW LEVEL SECURITY;')
