"""Plan and apply a non-destructive transfer of the scholarship domain only.

All planning is independent of database I/O. Existing target rows are never
updated, and only reviewed, conflict-free plans may be inserted.
"""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

import asyncpg

Row = dict[str, Any]
Rows = dict[str, list[Row]]

SCHOLARSHIP_TABLES = (
    "sources",
    "retrievals",
    "scholarships",
    "scholarship_versions",
    "requirements",
    "required_documents",
    "evidence_checks",
    "extraction_reviews",
    "retrieval_processing_claims",
    "audit_log",
)

# Historical examples shipped by the seed script are fixtures as well.
_SEED_EXAMPLE_IDS = {
    "sch-khazanah-global-2026",
    "sch-jpa-ppn-2026",
    "sch-petronas-pesp-2026",
}
_AUDIT_ENTITIES = {
    "source": "sources",
    "retrieval": "retrievals",
    "scholarship": "scholarships",
    "scholarship_version": "scholarship_versions",
    "requirement": "requirements",
    "required_document": "required_documents",
    "evidence_check": "evidence_checks",
    "extraction_review": "extraction_reviews",
}
_NATURAL_KEYS = {
    "scholarships": (("provider", "programme_key"), ("source_id", "programme_key")),
    "scholarship_versions": (
        ("scholarship_id", "application_cycle", "version_number"),
        ("canonical_url", "application_cycle", "version_number"),
    ),
    "evidence_checks": (("scholarship_version_id", "requirement_id"),),
    "retrieval_processing_claims": (("source_id", "url", "content_hash"),),
}
# Only timestamps reflecting mutable freshness may differ when reusing a
# scholarship. All identity, publication and content fields must agree.
_SCHOLARSHIP_HEALTH_FIELDS = {
    "freshness",
    "last_verified_at",
    "last_successful_check_at",
    "last_attempted_check_at",
    "updated_at",
}


class ScholarshipMigrationError(RuntimeError):
    """An unsafe migration was refused."""


@dataclass
class MigrationPlan:
    inserts: Rows = field(default_factory=lambda: {table: [] for table in SCHOLARSHIP_TABLES})
    selected: dict[str, int] = field(default_factory=dict)
    skipped: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    excluded: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    conflicts: list[str] = field(default_factory=list)
    source_mapping: dict[str, str] = field(default_factory=dict)
    admin_mapping: dict[str, str] = field(default_factory=dict)

    def report(self) -> dict[str, Any]:
        return {
            "tables": {
                table: {
                    "selected": self.selected.get(table, 0),
                    "insert": len(self.inserts[table]),
                    "skip": self.skipped.get(table, 0),
                    "excluded": self.excluded.get(table, 0),
                }
                for table in SCHOLARSHIP_TABLES
            },
            "source_mapping": self.source_mapping,
            "admin_mapping": self.admin_mapping,
            "conflicts": self.conflicts,
            "ready": not self.conflicts,
        }


def _by_id(rows: list[Row]) -> dict[str, Row]:
    return {row["id"]: row for row in rows}


def _is_demo(row: Row) -> bool:
    return bool(
        row.get("is_demo")
        or row.get("status") == "demo"
        or row.get("record_origin") == "demo"
        or (row["id"] in _SEED_EXAMPLE_IDS and row.get("record_origin") == "historical")
    )


def _source_compatible(source: Row, target: Row) -> bool:
    return (
        source["base_url"].rstrip("/") == target["base_url"].rstrip("/")
        and (
            not source.get("portal_key")
            or not target.get("portal_key")
            or source["portal_key"] == target["portal_key"]
        )
        and (
            source["name"].strip().casefold() == target["name"].strip().casefold()
            or (
                source.get("portal_key") is not None
                and source["portal_key"] == target.get("portal_key")
            )
        )
    )


def _source_matches(source: Row, target: Row) -> bool:
    return bool(
        source["id"] == target["id"]
        or source["name"].strip().casefold() == target["name"].strip().casefold()
        or (source.get("portal_key") and source["portal_key"] == target.get("portal_key"))
    )


def _review_payload(row: Row) -> dict[str, Any]:
    raw = row.get("extracted_data")
    return raw if isinstance(raw, dict) else {}


def _key(row: Row, columns: tuple[str, ...]) -> tuple[Any, ...] | None:
    values = tuple(row.get(col) for col in columns)
    return values if all(value is not None for value in values) else None


def _same_record(table: str, source: Row, target: Row) -> bool:
    ignored = _SCHOLARSHIP_HEALTH_FIELDS if table == "scholarships" else set()
    return {k: v for k, v in source.items() if k not in ignored} == {
        k: v for k, v in target.items() if k not in ignored
    }


def _admin_id(
    identifier: str | None,
    source_users: dict[str, Row],
    target_users: list[Row],
    plan: MigrationPlan,
    context: str,
) -> str | None:
    if identifier is None:
        return None
    if identifier in plan.admin_mapping:
        return plan.admin_mapping[identifier]
    user = source_users.get(identifier)
    if not user or user["role"] != "administrator" or not user["is_verified"]:
        plan.conflicts.append(f"{context}: unverified local administrator {identifier}")
        return identifier
    matches = [
        row
        for row in target_users
        if row["email"].strip().casefold() == user["email"].strip().casefold()
        and row["role"] == "administrator"
        and row["is_verified"]
        and row["is_active"]
    ]
    if len(matches) != 1:
        plan.conflicts.append(
            f"{context}: no unique verified target administrator for {identifier}"
        )
        return identifier
    plan.admin_mapping[identifier] = matches[0]["id"]
    return matches[0]["id"]


def _ref(plan: MigrationPlan, context: str, identifier: Any, allowed: set[str]) -> None:
    if identifier is not None and (not isinstance(identifier, str) or identifier not in allowed):
        plan.conflicts.append(f"{context}: missing, invalid or excluded reference")


def _version_ref(
    plan: MigrationPlan,
    context: str,
    identifier: Any,
    scholarship_id: str,
    versions: dict[str, Row],
) -> None:
    if identifier is None:
        return
    version = versions.get(identifier) if isinstance(identifier, str) else None
    if version is None or version["scholarship_id"] != scholarship_id:
        plan.conflicts.append(f"{context}: invalid related version reference")


def _record_rows(table: str, rows: list[Row], target: Rows, plan: MigrationPlan) -> None:
    plan.selected[table] = len(rows)
    existing = _by_id(target[table])
    indexes: dict[tuple[str, ...], dict[tuple[Any, ...], Row]] = {}
    for cols in _NATURAL_KEYS.get(table, ()):
        indexes[cols] = {key: row for row in target[table] if (key := _key(row, cols)) is not None}

    for row in rows:
        identifier = row["id"]
        old = existing.get(identifier)
        if old:
            if _same_record(table, row, old):
                plan.skipped[table] += 1
            else:
                plan.conflicts.append(f"{table}/{identifier}: same ID has different content")
            continue
        collision = False
        for cols, index in indexes.items():
            key = _key(row, cols)
            if key is not None and key in index:
                match = index[key]
                if table == "retrieval_processing_claims" and match.get("processed_at") is not None:
                    # The target already processed these bytes. Keep its claim.
                    plan.skipped[table] += 1
                else:
                    plan.conflicts.append(
                        f"{table}/{identifier}: {', '.join(cols)} collides with {match['id']}"
                    )
                collision = True
                break
        if collision:
            continue
        plan.inserts[table].append(row)
        existing[identifier] = row
        for cols, index in indexes.items():
            key = _key(row, cols)
            if key is not None:
                index[key] = row


def _audit_references(row: Row) -> list[tuple[str, str]]:
    changes = row.get("changes") or {}
    if not isinstance(changes, dict):
        return []
    references = []
    for key, table in (
        ("scholarship_id", "scholarships"),
        ("previous_live_version_id", "scholarship_versions"),
        ("source_version_id", "scholarship_versions"),
        ("new_draft_version_id", "scholarship_versions"),
        ("promoted_version_id", "scholarship_versions"),
        ("source_clarification_id", "extraction_reviews"),
    ):
        if isinstance(changes.get(key), str):
            references.append((table, changes[key]))
    for key in ("superseded_version_ids", "replacement_ids"):
        references.extend(
            ("scholarship_versions", value)
            for value in (changes.get(key) or [])
            if isinstance(value, str)
        )
    return references


def build_plan(
    source: Rows,
    target: Rows,
    *,
    source_ids: tuple[str, ...] = (),
    include_demo: bool = False,
) -> MigrationPlan:
    """Build a deterministic insert-only plan, with explicit blocking conflicts."""
    plan = MigrationPlan()
    all_sources = _by_id(source["sources"])
    requested = set(source_ids) if source_ids else set(all_sources)
    for missing in sorted(requested - all_sources.keys()):
        plan.conflicts.append(f"Unknown local source: {missing}")

    scholarships = [
        dict(row)
        for row in source["scholarships"]
        if (not source_ids or row.get("source_id") in requested)
        and (include_demo or not _is_demo(row))
    ]
    scholarship_ids = set(_by_id(scholarships))
    versions = [
        dict(row)
        for row in source["scholarship_versions"]
        if row["scholarship_id"] in scholarship_ids
    ]
    versions_by_id = _by_id(versions)
    version_ids = set(versions_by_id)
    reviews = [
        dict(row)
        for row in source["extraction_reviews"]
        if row["scholarship_id"] in scholarship_ids
    ]
    children = {
        table: [dict(row) for row in source[table] if row["scholarship_version_id"] in version_ids]
        for table in ("requirements", "required_documents", "evidence_checks")
    }

    def retrieval_refs(items: list[Row]) -> set[str]:
        return {row["retrieval_id"] for row in items if row.get("retrieval_id")}

    selected_refs = retrieval_refs(versions + children["evidence_checks"]) | {
        ref for row in reviews if (ref := _review_payload(row).get("retrieval_id"))
    }
    excluded_refs = retrieval_refs(
        [row for row in source["scholarship_versions"] if row["id"] not in version_ids]
        + [
            row
            for row in source["evidence_checks"]
            if row["scholarship_version_id"] not in version_ids
        ]
    ) | {
        ref
        for row in source["extraction_reviews"]
        if row["scholarship_id"] not in scholarship_ids
        and (ref := _review_payload(row).get("retrieval_id"))
    }
    retrievals = [
        dict(row)
        for row in source["retrievals"]
        if row["id"] in selected_refs
        or (row["source_id"] in requested and row["id"] not in excluded_refs)
    ]
    retrieval_ids = set(_by_id(retrievals))
    needed_sources = (
        requested
        | {row["source_id"] for row in retrievals + scholarships if row.get("source_id")}
        | {ref for row in reviews if (ref := _review_payload(row).get("source_id"))}
    )
    plan.selected["sources"] = len(needed_sources & all_sources.keys())
    for identifier in sorted(needed_sources):
        row = all_sources.get(identifier)
        if row is None:
            plan.conflicts.append(f"Missing local provider {identifier}")
            continue
        matches = [
            other
            for other in target["sources"] + plan.inserts["sources"]
            if _source_matches(row, other)
        ]
        if matches:
            if len(matches) != 1 or not _source_compatible(row, matches[0]):
                plan.conflicts.append(f"sources/{identifier}: ambiguous or incompatible provider")
                continue
            plan.source_mapping[identifier] = matches[0]["id"]
            plan.skipped["sources"] += 1
            continue
        entry = dict(row)
        for key in ("locked_until", "lock_token", "active_run_id"):
            if key in entry:
                entry[key] = None
        entry["config"] = {
            key: value for key, value in (entry["config"] or {}).items() if key != "last_crawl_run"
        }
        plan.source_mapping[identifier] = identifier
        plan.inserts["sources"].append(entry)

    selected: Rows = {
        "retrievals": retrievals,
        "scholarships": scholarships,
        "scholarship_versions": versions,
        **children,
        "extraction_reviews": reviews,
    }
    users = _by_id(source["users"])
    mapped_sources = set(plan.source_mapping)
    requirements_by_id = _by_id(children["requirements"])
    for table, rows in selected.items():
        for row in rows:
            context = f"{table}/{row['id']}"
            if row.get("source_id"):
                _ref(plan, context, row["source_id"], mapped_sources)
                row["source_id"] = plan.source_mapping.get(row["source_id"], row["source_id"])
            for field_name in ("last_reviewed_by", "approved_by", "reviewed_by"):
                if row.get(field_name):
                    row[field_name] = _admin_id(
                        row[field_name], users, target["users"], plan, context
                    )
            _ref(plan, context, row.get("retrieval_id"), retrieval_ids)
            if table == "scholarship_versions":
                _version_ref(
                    plan,
                    context,
                    row.get("parent_version_id"),
                    row["scholarship_id"],
                    versions_by_id,
                )
                if row["status"] == "approved" and (
                    not row.get("approved_by") or not row.get("approved_at")
                ):
                    plan.conflicts.append(f"{context}: approved version lacks approval metadata")
            if table == "extraction_reviews":
                # Clarification processing uses these JSON references as well as
                # relational foreign keys. Copy the payload before remapping it.
                data = dict(_review_payload(row))
                if source_id := data.get("source_id"):
                    _ref(plan, context, source_id, mapped_sources)
                    data["source_id"] = plan.source_mapping.get(source_id, source_id)
                row["extracted_data"] = data
                _ref(plan, context, data.get("retrieval_id"), retrieval_ids)
                for field_name in ("scholarship_version_id", "promoted_version_id"):
                    _version_ref(
                        plan, context, data.get(field_name), row["scholarship_id"], versions_by_id
                    )
            if table == "evidence_checks":
                requirement = requirements_by_id.get(row.get("requirement_id"))
                if row.get("requirement_id") and (
                    not requirement
                    or requirement["scholarship_version_id"] != row["scholarship_version_id"]
                ):
                    plan.conflicts.append(f"{context}: requirement association is invalid")
        _record_rows(table, rows, target, plan)

    # Do not insert a published version onto an existing catalogue entry, nor
    # attach criteria/documents to an already reviewed immutable version.
    existing_scholarships = set(_by_id(target["scholarships"]))
    with_review_or_version = {row["scholarship_id"] for row in versions + reviews}
    for row in plan.inserts["scholarships"]:
        # Public discovery also includes open records without versions/reviews.
        if row["status"] == "open" and row["id"] not in with_review_or_version:
            plan.conflicts.append(f"scholarships/{row['id']}: open record has no review or version")
    immutable_versions = {
        row["id"]
        for row in target["scholarship_versions"]
        if row["status"] in {"approved", "archived"}
    }
    existing_version_or_review = {
        row["scholarship_id"]
        for row in target["scholarship_versions"] + target["extraction_reviews"]
    }
    public_baselines = {
        row["id"]
        for row in target["scholarships"]
        if row["status"] == "open" and row["id"] not in existing_version_or_review
    }
    for table in ("scholarship_versions", "extraction_reviews"):
        for row in plan.inserts[table]:
            if row["scholarship_id"] in public_baselines:
                plan.conflicts.append(f"{table}/{row['id']}: would change live baseline visibility")
    for row in plan.inserts["scholarship_versions"]:
        if row["status"] == "approved" and row["scholarship_id"] in existing_scholarships:
            plan.conflicts.append(
                f"scholarship_versions/{row['id']}: would change live publication"
            )
    for table in ("requirements", "required_documents", "evidence_checks"):
        for row in plan.inserts[table]:
            if row["scholarship_version_id"] in immutable_versions:
                plan.conflicts.append(f"{table}/{row['id']}: would change immutable version")

    # Only carry completed claims when the associated retrieval is present and
    # no excluded scholarship artifact shares that source/URL/hash.
    original_retrievals = _by_id(source["retrievals"])

    def capture_key(row: Row) -> tuple[Any, ...] | None:
        return _key(row, ("source_id", "url", "content_hash"))

    safe_keys = {
        capture_key(original_retrievals[identifier])
        for identifier in selected_refs & original_retrievals.keys()
    } - {
        capture_key(original_retrievals[identifier])
        for identifier in excluded_refs & original_retrievals.keys()
    }
    claims = [
        {**row, "source_id": plan.source_mapping[row["source_id"]]}
        for row in source["retrieval_processing_claims"]
        if row.get("processed_at") is not None
        and capture_key(row) in safe_keys
        and row["source_id"] in plan.source_mapping
    ]
    _record_rows("retrieval_processing_claims", claims, target, plan)

    ids = {table: set(_by_id(rows)) for table, rows in selected.items()}
    ids["sources"] = set(plan.source_mapping)
    audit = []
    for entry in source["audit_log"]:
        table = _AUDIT_ENTITIES.get(entry["entity_type"])
        if table is None or entry["entity_id"] not in ids.get(table, set()):
            continue
        row = dict(entry)
        if table == "sources":
            mapped = plan.source_mapping[row["entity_id"]]
            row["entity_id"] = mapped
        row["actor_id"] = _admin_id(
            row.get("actor_id"), users, target["users"], plan, f"audit_log/{row['id']}"
        )
        # Preserve original audit payload and reject references outside the transfer.
        for ref_table, identifier in _audit_references(row):
            _ref(plan, f"audit_log/{row['id']}", identifier, ids.get(ref_table, set()))
        audit.append(row)
    _record_rows("audit_log", audit, target, plan)

    # A newly copied approved version must have real human approval history.
    # Do not manufacture approval events or infer them from model evidence.
    approvals = {
        (row["entity_id"], row["actor_id"])
        for row in audit
        if row["entity_type"] == "scholarship_version"
        and row["action"] == "review_approve"
        and (row.get("changes") or {}).get("new_status") == "approved"
    }
    for row in plan.inserts["scholarship_versions"]:
        if row["status"] == "approved" and (row["id"], row.get("approved_by")) not in approvals:
            plan.conflicts.append(f"scholarship_versions/{row['id']}: missing human approval audit")

    for table in SCHOLARSHIP_TABLES:
        plan.excluded[table] = len(source[table]) - plan.selected.get(table, 0)
    return plan


def coerce_pg_value(val: Any, udt_name: str) -> Any:
    """Serialize Python JSON structures for asyncpg json/jsonb bind parameters."""
    if val is None:
        return None
    if udt_name in {"json", "jsonb"} and not isinstance(val, str):
        return json.dumps(val, ensure_ascii=False)
    return val


async def fetch_table_columns(conn: asyncpg.Connection, table: str) -> dict[str, str]:
    rows = await conn.fetch(
        """SELECT column_name, udt_name FROM information_schema.columns
           WHERE table_schema = 'public' AND table_name = $1 ORDER BY ordinal_position""",
        table,
    )
    return {row["column_name"]: row["udt_name"] for row in rows}


_columns = fetch_table_columns


async def _read_data(conn: asyncpg.Connection, columns: dict[str, dict[str, str]]) -> Rows:
    result: Rows = {}
    for table, fields in columns.items():
        # Never select passwords, OAuth credentials or session tokens.
        names = ", ".join(f'"{name}"' for name in fields)
        # Only administrators can own the scholarship review history.
        filter_sql = " WHERE role = 'administrator'" if table == "users" else ""
        records = await conn.fetch(f'SELECT {names} FROM public."{table}"{filter_sql} ORDER BY id')
        result[table] = [
            {
                name: json.loads(value)
                if value is not None and fields[name] in {"json", "jsonb"}
                else value
                for name, value in record.items()
            }
            for record in records
        ]
    return result


async def _insert_plan(
    conn: asyncpg.Connection, plan: MigrationPlan, columns: dict[str, dict[str, str]]
) -> None:
    if plan.conflicts:
        raise ScholarshipMigrationError("Migration blocked by unresolved conflicts.")
    for table, rows in plan.inserts.items():
        if not rows:
            continue
        fields = columns[table]
        names = ", ".join(f'"{name}"' for name in fields)
        params = ", ".join(f"${index}" for index in range(1, len(fields) + 1))
        values = [
            [
                None
                if table == "scholarship_versions" and name == "parent_version_id"
                else coerce_pg_value(row[name], kind)
                for name, kind in fields.items()
            ]
            for row in rows
        ]
        # No ON CONFLICT DO NOTHING: any unexpected collision rolls everything back.
        await conn.executemany(f'INSERT INTO public."{table}" ({names}) VALUES ({params})', values)
        if table == "scholarship_versions":
            for row in rows:
                if row.get("parent_version_id"):
                    await conn.execute(
                        "UPDATE public.scholarship_versions SET parent_version_id=$1 WHERE id=$2",
                        row["parent_version_id"],
                        row["id"],
                    )


async def migrate_scholarships(
    source_conn: asyncpg.Connection,
    target_conn: asyncpg.Connection,
    *,
    dry_run: bool,
    source_ids: tuple[str, ...] = (),
    include_demo: bool = False,
) -> dict[str, Any]:
    """Preview without writes, or insert atomically from a stable source snapshot."""
    async with source_conn.transaction(isolation="repeatable_read", readonly=True):
        async with target_conn.transaction(isolation="serializable", readonly=dry_run):
            # Refuse restricted snapshots instead of silently missing RLS-hidden rows.
            await source_conn.execute("SET LOCAL row_security = off")
            await target_conn.execute("SET LOCAL row_security = off")
            if not dry_run:
                # Prevent concurrent writes while validating and inserting a plan.
                # Fail promptly rather than waiting behind a busy shared service.
                await target_conn.execute("SET LOCAL lock_timeout = '5s'")
                tables = ", ".join(f'public."{table}"' for table in SCHOLARSHIP_TABLES)
                await target_conn.execute(f"LOCK TABLE {tables} IN SHARE ROW EXCLUSIVE MODE")
            columns = {}
            for table in SCHOLARSHIP_TABLES:
                source_fields = await _columns(source_conn, table)
                target_fields = await _columns(target_conn, table)
                if not source_fields or source_fields != target_fields:
                    raise ScholarshipMigrationError(
                        f"Schema mismatch for {table}. Apply compatible Alembic migrations first."
                    )
                columns[table] = target_fields
            columns["users"] = {
                "id": "varchar",
                "email": "varchar",
                "role": "varchar",
                "is_verified": "bool",
                "is_active": "bool",
            }
            plan = build_plan(
                await _read_data(source_conn, columns),
                await _read_data(target_conn, columns),
                source_ids=source_ids,
                include_demo=include_demo,
            )
            if not dry_run and not plan.conflicts:
                await _insert_plan(target_conn, plan, columns)
            return {
                **plan.report(),
                "dry_run": dry_run,
                "applied": not dry_run and not plan.conflicts,
            }
