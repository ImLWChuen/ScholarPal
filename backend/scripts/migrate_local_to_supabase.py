"""
Idempotent, non-destructive PostgreSQL -> Supabase data migration script.

Scholarship-only preview (from `backend/`):
    python scripts/migrate_local_to_supabase.py --scope scholarships --dry-run --report

Legacy full database transfer:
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
import os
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
from scripts.scholarship_migration import (  # noqa: E402
    ScholarshipMigrationError,
    coerce_pg_value,
    fetch_table_columns,
    migrate_scholarships,
)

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
    "email_preferences",
    # `email_deliveries` is intentionally excluded from full DB copy: transferring
    # actionable `pending`/`processing` outbox rows without retiring the source scheduler
    # would grant the destination authority to double-send or fire local-queued mail.
    "comparison_sets",
    "comparison_set_items",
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


async def _preflight_schema_compatibility(
    src_conn: asyncpg.Connection,
    tgt_conn: asyncpg.Connection,
    src_tables: set[str],
    tgt_tables: set[str],
) -> list[str]:
    """Reject schema-revision mismatches that would silently drop comparison selections."""
    issues: list[str] = []
    if "comparison_sets" in src_tables and "comparison_sets" in tgt_tables:
        src_cmp_cols = set(await fetch_table_columns(src_conn, "comparison_sets"))
        tgt_cmp_cols = set(await fetch_table_columns(tgt_conn, "comparison_sets"))
        src_is_legacy = (
            "scholarship_ids" in src_cmp_cols and "comparison_set_items" not in src_tables
        )
        tgt_is_normalized = (
            "comparison_set_items" in tgt_tables and "scholarship_ids" not in tgt_cmp_cols
        )
        src_is_normalized = (
            "comparison_set_items" in src_tables and "scholarship_ids" not in src_cmp_cols
        )
        tgt_is_legacy = (
            "scholarship_ids" in tgt_cmp_cols and "comparison_set_items" not in tgt_tables
        )
        if src_is_legacy and tgt_is_normalized:
            issues.append(
                "Schema mismatch on comparison_sets: source is on a pre-0021 revision "
                "(has scholarship_ids, missing comparison_set_items) while target is on "
                "revision 0021+. Run `alembic upgrade head` on the source database before "
                "running the transfer so comparison selections are preserved."
            )
        elif src_is_normalized and tgt_is_legacy:
            issues.append(
                "Schema mismatch on comparison_sets: source is on revision 0021+ "
                "(has comparison_set_items) while target is on a pre-0021 revision. "
                "Run `alembic upgrade head` on the target database first."
            )
    return issues


async def _reconcile_comparison_set_items(
    tgt_conn: asyncpg.Connection,
    rows: list[Any],
    preexisting_board_ids: set[str],
) -> tuple[list[Any], list[str]]:
    """
    Apply conflict policy at the whole-board level for `comparison_set_items`.

    Boards that already existed on the target before this run are preserved as a unit
    (none of their source items are inserted, preventing hybrid boards like [C, B]).
    Boards whose target item list differs from source are returned for reporting.
    """
    if not preexisting_board_ids:
        return list(rows), []

    src_by_board: dict[str, list[tuple[int, str, str]]] = {}
    filtered_rows: list[Any] = []
    for row in rows:
        board_id = str(row["comparison_set_id"])
        if board_id in preexisting_board_ids:
            src_by_board.setdefault(board_id, []).append(
                (int(row["position"]), str(row["item_type"]), str(row["item_ref_id"]))
            )
        else:
            filtered_rows.append(row)

    differing_boards: list[str] = []
    if src_by_board:
        tgt_item_rows = await tgt_conn.fetch(
            'SELECT "comparison_set_id", "position", "item_type", "item_ref_id" '
            'FROM public."comparison_set_items" '
            'WHERE "comparison_set_id" = ANY($1::text[]) '
            'ORDER BY "comparison_set_id", "position" ASC',
            list(src_by_board.keys()),
        )
        tgt_by_board: dict[str, list[tuple[int, str, str]]] = {}
        for row in tgt_item_rows:
            tgt_by_board.setdefault(str(row["comparison_set_id"]), []).append(
                (int(row["position"]), str(row["item_type"]), str(row["item_ref_id"]))
            )
        for board_id, src_items in sorted(src_by_board.items()):
            src_sig = [(t, ref) for _, t, ref in sorted(src_items)]
            tgt_sig = [(t, ref) for _, t, ref in sorted(tgt_by_board.get(board_id, []))]
            if src_sig != tgt_sig:
                differing_boards.append(board_id)

    return filtered_rows, differing_boards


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
        src_col_names = set(await fetch_table_columns(src_conn, table))
        tgt_col_names = set(await fetch_table_columns(tgt_conn, table))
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
    scope: str = "all",
    source_ids: tuple[str, ...] = (),
    include_demo: bool = False,
) -> dict[str, Any]:
    if scope not in {"all", "scholarships"}:
        raise ValueError("Unknown migration scope.")
    if _database_endpoint(source_url) == _database_endpoint(target_url):
        raise ScholarshipMigrationError("Source and target must be different databases.")
    if scope == "scholarships" and any(
        _is_transaction_pooler(url) for url in (source_url, target_url)
    ):
        raise ScholarshipMigrationError("Use the direct or session pooler database URL.")
    src_dsn, src_ssl = _to_asyncpg_dsn(source_url, default_ssl_mode="auto")
    tgt_dsn, tgt_ssl = _to_asyncpg_dsn(
        target_url,
        default_ssl_mode=target_ssl_mode or settings.DB_SSL_MODE,
    )

    src_conn = await _connect_asyncpg(src_dsn, src_ssl)
    try:
        tgt_conn = await _connect_asyncpg(tgt_dsn, tgt_ssl)
    except BaseException:
        await src_conn.close()
        raise
    summary: dict[str, Any] = {}

    try:
        if scope == "scholarships":
            return await migrate_scholarships(
                src_conn,
                tgt_conn,
                dry_run=dry_run,
                source_ids=source_ids,
                include_demo=include_demo,
            )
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

        schema_issues = await _preflight_schema_compatibility(
            src_conn, tgt_conn, src_tables, tgt_tables
        )
        if schema_issues:
            details = "\n  - ".join(schema_issues)
            raise MigrationConflictError(
                f"Preflight detected incompatible schemas before writing any data:\n  - {details}"
            )

        conflicts = await _preflight_identity_conflicts(src_conn, tgt_conn, src_tables, tgt_tables)
        if conflicts:
            details = "\n  - ".join(conflicts)
            raise MigrationConflictError(
                "Preflight detected primary-key/natural-key conflicts between source and target "
                f"before writing any data:\n  - {details}\n"
                "Reconcile conflicting records before re-running migration."
            )

        async def _copy_all_tables() -> None:
            preexisting_comparison_set_ids: set[str] = set()
            if "comparison_sets" in tgt_tables:
                preexisting_comparison_set_ids = {
                    str(r["id"])
                    for r in await tgt_conn.fetch('SELECT "id" FROM public."comparison_sets"')
                }

            for table in TABLES_IN_FK_ORDER:
                if table not in src_tables or table not in tgt_tables:
                    summary[table] = {"status": "skipped", "source": 0, "target_after": 0}
                    continue

                src_cols = await fetch_table_columns(src_conn, table)
                tgt_cols = await fetch_table_columns(tgt_conn, table)
                shared_cols = [(name, udt) for name, udt in tgt_cols.items() if name in src_cols]
                if not shared_cols:
                    continue

                col_names = [c[0] for c in shared_cols]
                quoted_cols = ", ".join(f'"{c}"' for c in col_names)
                placeholders = ", ".join(f"${i + 1}" for i in range(len(col_names)))

                rows = await src_conn.fetch(f'SELECT {quoted_cols} FROM public."{table}"')
                before_cnt = await tgt_conn.fetchval(f'SELECT COUNT(*) FROM public."{table}"')

                rows_to_insert = list(rows)
                differing_boards: list[str] = []
                if table == "comparison_set_items":
                    rows_to_insert, differing_boards = await _reconcile_comparison_set_items(
                        tgt_conn, rows_to_insert, preexisting_comparison_set_ids
                    )

                if not dry_run and rows_to_insert:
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
                            else coerce_pg_value(row[col_name], udt_name)
                            for col_name, udt_name in shared_cols
                        ]
                        for row in rows_to_insert
                    ]
                    await tgt_conn.executemany(insert_sql, batch_vals)

                    if has_self_fk and self_fk_col is not None and "id" in col_names:
                        # Restrict deferred self-reference repairs strictly to newly inserted rows
                        fk_updates = [
                            (row[self_fk_col], row["id"])
                            for row in rows_to_insert
                            if row[self_fk_col] is not None and str(row["id"]) not in existing_ids
                        ]
                        if fk_updates:
                            await tgt_conn.executemany(
                                f'UPDATE public."{table}" SET "{self_fk_col}" = $1 '
                                f'WHERE "id" = $2 AND "{self_fk_col}" IS NULL',
                                fk_updates,
                            )

                after_cnt = await tgt_conn.fetchval(f'SELECT COUNT(*) FROM public."{table}"')
                table_summary: dict[str, Any] = {
                    "source": len(rows),
                    "target_before": before_cnt,
                    "target_after": after_cnt,
                    "inserted": after_cnt - before_cnt,
                }
                if table == "comparison_set_items" and differing_boards:
                    table_summary["preserved_differing_boards"] = differing_boards
                    print(
                        "  [warn] Preserved existing target comparison_set(s) whose items differ "
                        f"from source (skipped as a unit): {', '.join(differing_boards)}"
                    )
                summary[table] = table_summary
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


def _database_endpoint(raw_url: str) -> tuple[str, int, str | None]:
    """Ignore credentials and SSL flags when comparing common database endpoints."""
    clean, _ = normalize_async_database_url(raw_url)
    url = make_url(clean)
    host = (url.host or "").lower().rstrip(".")
    if host in {"localhost", "127.0.0.1", "::1"}:
        host = "localhost"
    # Supabase poolers share a hostname between projects. The username identifies
    # the project; don't treat two different project tenants as one database.
    port = url.port or 5432
    if host.endswith(".pooler.supabase.com"):
        tenant = (url.username or "").partition(".")[2]
        if tenant:
            host = f"db.{tenant}.supabase.co"
            port = 5432
    return host, port, url.database


def _is_transaction_pooler(raw_url: str) -> bool:
    clean, _ = normalize_async_database_url(raw_url)
    url = make_url(clean)
    return bool(url.host and url.host.endswith(".pooler.supabase.com") and url.port == 6543)


def main() -> int:
    parser = argparse.ArgumentParser(description="Migrate local PostgreSQL data into Supabase.")
    parser.add_argument(
        "--source-url",
        default=os.environ.get(
            "MIGRATION_SOURCE_URL", "postgresql://postgres:postgres@localhost:5432/scholarpal"
        ),
        help="Source local PostgreSQL URL",
    )
    parser.add_argument(
        "--target-url",
        default=None,
        help="Target Supabase PostgreSQL URL (defaults to DATABASE_URL from .env)",
    )
    parser.add_argument("--scope", choices=("all", "scholarships"), default="all")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Preview without inserting.")
    mode.add_argument("--apply", action="store_true", help="Apply the scholarship migration.")
    parser.add_argument(
        "--source-id", action="append", default=[], help="Local provider ID (repeatable)."
    )
    parser.add_argument(
        "--include-demo", action="store_true", help="Include demo and seed examples."
    )
    parser.add_argument(
        "--report", action="store_true", help="Output the scholarship plan as JSON."
    )
    args = parser.parse_args()

    if args.scope != "scholarships" and (
        args.source_id or args.include_demo or args.report or args.apply
    ):
        parser.error(
            "--source-id, --include-demo, --report and --apply require --scope scholarships"
        )
    target_url = (args.target_url or "").strip() or settings.DATABASE_URL
    dry_run = args.dry_run or (args.scope == "scholarships" and not args.apply)
    if not args.report:
        print("Starting non-destructive migration to shared PostgreSQL...")
    try:
        summary = asyncio.run(
            migrate_data(
                args.source_url,
                target_url,
                dry_run=dry_run,
                target_ssl_mode=settings.DB_SSL_MODE,
                scope=args.scope,
                source_ids=tuple(args.source_id),
                include_demo=args.include_demo,
            )
        )
    except (ScholarshipMigrationError, MigrationConflictError) as exc:
        print(f"Migration refused: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        # Database exceptions may contain credentials or full row contents.
        print(
            f"Migration failed ({type(exc).__name__}). Check connectivity/schema and retry.",
            file=sys.stderr,
        )
        return 1
    if args.scope == "scholarships":
        if args.report:
            print(json.dumps(summary, indent=2))
        else:
            for table, counts in summary["tables"].items():
                print(f"  {table:30s} {counts}")
            for conflict in summary["conflicts"]:
                print(f"  Conflict: {conflict}", file=sys.stderr)
            print(
                "Preview complete."
                if dry_run
                else "Migration applied."
                if summary["applied"]
                else "Migration blocked."
            )
        return 0 if summary["ready"] else 1
    print("Migration preview completed." if dry_run else "Migration completed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
