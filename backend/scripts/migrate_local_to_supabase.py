"""
Idempotent, non-destructive PostgreSQL -> Supabase data migration script.

Usage (from `backend/`):
    python scripts/migrate_local_to_supabase.py \
        --source-url "postgresql://postgres:postgres@localhost:5432/scholarpal"

Prerequisites:
    1. Run `alembic upgrade head` against the target Supabase database first.
    2. Never deletes or modifies data in the source database.
    3. Preflights unique-identity conflicts before writing and runs inside one atomic
       transaction so partial commits never occur.
    4. Uses `ON CONFLICT DO NOTHING` and repairs deferred self-references strictly on
       rows newly inserted in this run.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import asyncpg
from sqlalchemy.engine import make_url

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

# Unique natural keys whose collision with a different primary key would cause downstream
# foreign-key failures if the conflicting parent row were silently skipped.
_PREFLIGHT_UNIQUE_CHECKS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("users", ("email",)),
    ("student_profiles", ("user_id",)),
    ("sources", ("name",)),
    ("scholarships", ("source_id", "programme_key")),
)

_SELF_REFERENTIAL_FK_COLS: dict[str, str] = {
    "scholarship_versions": "parent_version_id",
    "refresh_sessions": "replaced_by_id",
}


class MigrationConflictError(RuntimeError):
    """Raised when source and target share natural keys with mismatched primary keys."""


def _to_asyncpg_dsn(raw_url: str, *, default_ssl_mode: str = "auto") -> tuple[str, Any]:
    clean_url, flags = normalize_async_database_url(raw_url)
    dsn = clean_url.replace("postgresql+asyncpg://", "postgresql://", 1)
    parsed = make_url(clean_url)
    ssl_mode = flags.get("sslmode") or flags.get("ssl") or default_ssl_mode
    ssl_arg = _resolve_ssl_connect_arg(
        host=parsed.host,
        ssl_mode=ssl_mode,
        ssl_root_cert=settings.DB_SSL_ROOT_CERT,
    )
    return dsn, ssl_arg


async def _connect_asyncpg(dsn: str, ssl_arg: Any) -> asyncpg.Connection:
    connect_kwargs: dict[str, Any] = {"timeout": settings.DB_CONNECT_TIMEOUT_SECONDS}
    # Preserve explicit `False` (SSL disabled) as well as `"require"` / `SSLContext`
    if ssl_arg is not None:
        connect_kwargs["ssl"] = ssl_arg
    return await asyncpg.connect(dsn, **connect_kwargs)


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


async def _preflight_identity_conflicts(
    src_conn: asyncpg.Connection,
    tgt_conn: asyncpg.Connection,
    src_tables: set[str],
    tgt_tables: set[str],
) -> list[str]:
    """Detect natural-key collisions where source and target have different primary keys."""
    conflicts: list[str] = []
    for table, key_cols in _PREFLIGHT_UNIQUE_CHECKS:
        if table not in src_tables or table not in tgt_tables:
            continue
        src_col_names = {c for c, _ in await _get_table_columns(src_conn, table)}
        tgt_col_names = {c for c, _ in await _get_table_columns(tgt_conn, table)}
        if not ({"id", *key_cols} <= src_col_names and {"id", *key_cols} <= tgt_col_names):
            continue

        quoted = ", ".join(f'"{c}"' for c in ("id", *key_cols))
        src_rows = await src_conn.fetch(f'SELECT {quoted} FROM public."{table}"')
        tgt_rows = await tgt_conn.fetch(f'SELECT {quoted} FROM public."{table}"')

        tgt_by_key: dict[tuple[Any, ...], str] = {}
        for row in tgt_rows:
            key = tuple(row[c] for c in key_cols)
            if any(part is None for part in key):
                continue
            tgt_by_key[key] = str(row["id"])

        for row in src_rows:
            key = tuple(row[c] for c in key_cols)
            if any(part is None for part in key):
                continue
            existing_id = tgt_by_key.get(key)
            if existing_id is not None and existing_id != str(row["id"]):
                conflicts.append(
                    f"{table} natural key {dict(zip(key_cols, key, strict=True))}: "
                    f"source id={row['id']} != target id={existing_id}"
                )
    return conflicts


async def migrate_data(
    source_url: str,
    target_url: str,
    *,
    dry_run: bool = False,
    target_ssl_mode: str | None = None,
) -> dict[str, Any]:
    src_dsn, src_ssl = _to_asyncpg_dsn(source_url, default_ssl_mode="auto")
    tgt_dsn, tgt_ssl = _to_asyncpg_dsn(
        target_url,
        default_ssl_mode=target_ssl_mode or settings.DB_SSL_MODE,
    )

    src_conn = await _connect_asyncpg(src_dsn, src_ssl)
    tgt_conn = await _connect_asyncpg(tgt_dsn, tgt_ssl)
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

        conflicts = await _preflight_identity_conflicts(src_conn, tgt_conn, src_tables, tgt_tables)
        if conflicts:
            details = "\n  - ".join(conflicts)
            raise MigrationConflictError(
                "Preflight detected primary-key/natural-key conflicts between source and target "
                f"before writing any data:\n  - {details}\n"
                "Reconcile conflicting records before re-running migration."
            )

        async def _copy_all_tables() -> None:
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
                    self_fk_col = _SELF_REFERENTIAL_FK_COLS.get(table)
                    has_self_fk = self_fk_col is not None and self_fk_col in col_names

                    existing_ids: set[str] = set()
                    if has_self_fk and "id" in col_names:
                        existing_ids = {
                            str(r["id"])
                            for r in await tgt_conn.fetch(f'SELECT "id" FROM public."{table}"')
                        }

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
                    await tgt_conn.executemany(insert_sql, batch_vals)

                    if has_self_fk and self_fk_col is not None and "id" in col_names:
                        # Restrict deferred self-reference repairs strictly to newly inserted rows
                        fk_updates = [
                            (row[self_fk_col], row["id"])
                            for row in rows
                            if row[self_fk_col] is not None and str(row["id"]) not in existing_ids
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

        if dry_run:
            await _copy_all_tables()
        else:
            # Atomic all-or-nothing transaction across all tables
            async with tgt_conn.transaction():
                await _copy_all_tables()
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
        default=None,
        help="Target Supabase PostgreSQL URL (defaults to DATABASE_URL from .env)",
    )
    parser.add_argument("--dry-run", action="store_true", help="Inspect counts without inserting.")
    args = parser.parse_args()

    target_url = (args.target_url or "").strip() or settings.DATABASE_URL
    if args.source_url.strip() == target_url.strip():
        print("ERROR: source-url and target-url must be different databases.", file=sys.stderr)
        sys.exit(1)

    print("Starting non-destructive migration to shared Supabase PostgreSQL...")
    asyncio.run(
        migrate_data(
            args.source_url,
            target_url,
            dry_run=args.dry_run,
            target_ssl_mode=settings.DB_SSL_MODE,
        )
    )
    print("Migration completed.")


if __name__ == "__main__":
    main()
