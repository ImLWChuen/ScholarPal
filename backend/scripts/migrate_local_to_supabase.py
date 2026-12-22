"""
Idempotent, non-destructive PostgreSQL -> Supabase data migration script.

Usage (from `backend/`):
    python scripts/migrate_local_to_supabase.py \
        --source-url "postgresql://postgres:postgres@localhost:5432/scholarpal" \
        --target-url "$DATABASE_URL"

Prerequisites:
    1. Run `alembic upgrade head` against the target Supabase database first.
    2. Never deletes or modifies data in the source database.
    3. Uses `ON CONFLICT DO NOTHING` so repeated runs are strictly idempotent.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import asyncpg

# Allow importing `app.*` when invoked directly
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import settings  # noqa: E402
from app.core.db import _resolve_ssl_connect_arg, normalize_async_database_url  # noqa: E402

# Foreign-key topological order across all ScholarPal domain tables
TABLES_IN_FK_ORDER: tuple[str, ...] = (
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


def _to_asyncpg_dsn(raw_url: str, *, default_ssl_mode: str = "auto") -> tuple[str, Any]:
    clean_url, flags = normalize_async_database_url(raw_url)
    dsn = clean_url.replace("postgresql+asyncpg://", "postgresql://", 1)
    from sqlalchemy.engine import make_url

    parsed = make_url(clean_url)
    ssl_mode = flags.get("sslmode") or flags.get("ssl") or default_ssl_mode
    ssl_arg = _resolve_ssl_connect_arg(
        host=parsed.host,
        ssl_mode=ssl_mode,
        ssl_root_cert=settings.DB_SSL_ROOT_CERT,
    )
    return dsn, ssl_arg


async def _get_table_columns(conn: asyncpg.Connection, table: str) -> list[tuple[str, str]]:
    rows = await conn.fetch(
        """
        SELECT column_name, udt_name
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = $1
        ORDER BY ordinal_position
        """,
        table,
    )
    return [(r["column_name"], r["udt_name"]) for r in rows]


def _coerce_value(val: Any, udt_name: str) -> Any:
    if val is None:
        return None
    if udt_name in {"json", "jsonb"} and not isinstance(val, str):
        return json.dumps(val, ensure_ascii=False)
    return val


async def migrate_data(
    source_url: str, target_url: str, *, dry_run: bool = False
) -> dict[str, Any]:
    src_dsn, src_ssl = _to_asyncpg_dsn(source_url)
    tgt_dsn, tgt_ssl = _to_asyncpg_dsn(target_url)

    src_conn = await asyncpg.connect(src_dsn, ssl=src_ssl, timeout=15)
    tgt_conn = await asyncpg.connect(tgt_dsn, ssl=tgt_ssl, timeout=15)
    summary: dict[str, Any] = {}

    try:
        src_tables = {
            r["tablename"]
            for r in await src_conn.fetch(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
            )
        }
        tgt_tables = {
            r["tablename"]
            for r in await tgt_conn.fetch(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
            )
        }

        for table in TABLES_IN_FK_ORDER:
            if table not in src_tables or table not in tgt_tables:
                summary[table] = {"status": "skipped", "source": 0, "target_after": 0}
                continue

            src_cols = dict(await _get_table_columns(src_conn, table))
            tgt_cols = await _get_table_columns(tgt_conn, table)
            shared_cols = [(name, udt) for name, udt in tgt_cols if name in src_cols]
            if not shared_cols:
                continue

            col_names = [c[0] for c in shared_cols]
            quoted_cols = ", ".join(f'"{c}"' for c in col_names)
            placeholders = ", ".join(f"${i + 1}" for i in range(len(col_names)))

            rows = await src_conn.fetch(f'SELECT {quoted_cols} FROM public."{table}"')
            before_cnt = await tgt_conn.fetchval(f'SELECT COUNT(*) FROM public."{table}"')

            if not dry_run and rows:
                self_fk_col = {
                    "scholarship_versions": "parent_version_id",
                    "refresh_sessions": "replaced_by_id",
                }.get(table)
                has_self_fk = self_fk_col is not None and self_fk_col in col_names

                insert_sql = (
                    f'INSERT INTO public."{table}" ({quoted_cols}) '
                    f"VALUES ({placeholders}) ON CONFLICT DO NOTHING"
                )
                batch_vals = [
                    [
                        None
                        if (has_self_fk and col_name == self_fk_col)
                        else _coerce_value(row[col_name], udt_name)
                        for col_name, udt_name in shared_cols
                    ]
                    for row in rows
                ]
                async with tgt_conn.transaction():
                    await tgt_conn.executemany(insert_sql, batch_vals)
                    if has_self_fk and self_fk_col is not None:
                        fk_updates = [
                            (row[self_fk_col], row["id"])
                            for row in rows
                            if row[self_fk_col] is not None
                        ]
                        if fk_updates:
                            await tgt_conn.executemany(
                                f'UPDATE public."{table}" SET "{self_fk_col}" = $1 '
                                f'WHERE "id" = $2 AND "{self_fk_col}" IS NULL',
                                fk_updates,
                            )

            after_cnt = await tgt_conn.fetchval(f'SELECT COUNT(*) FROM public."{table}"')
            summary[table] = {
                "source": len(rows),
                "target_before": before_cnt,
                "target_after": after_cnt,
                "inserted": after_cnt - before_cnt,
            }
            print(
                f"  {table:30s} source={len(rows):4d}  "
                f"target_before={before_cnt:4d}  target_after={after_cnt:4d}  "
                f"(+{after_cnt - before_cnt})"
            )
    finally:
        await src_conn.close()
        await tgt_conn.close()

    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Migrate local PostgreSQL data into Supabase.")
    parser.add_argument(
        "--source-url",
        default="postgresql://postgres:postgres@localhost:5432/scholarpal",
        help="Source local PostgreSQL URL",
    )
    parser.add_argument(
        "--target-url",
        default=settings.DATABASE_URL,
        help="Target Supabase PostgreSQL URL (defaults to DATABASE_URL from .env)",
    )
    parser.add_argument("--dry-run", action="store_true", help="Inspect counts without inserting.")
    args = parser.parse_args()

    if args.source_url.strip() == args.target_url.strip():
        print("ERROR: source-url and target-url must be different databases.", file=sys.stderr)
        sys.exit(1)

    print("Starting non-destructive migration to shared Supabase PostgreSQL...")
    asyncio.run(migrate_data(args.source_url, args.target_url, dry_run=args.dry_run))
    print("Migration completed.")


if __name__ == "__main__":
    main()
