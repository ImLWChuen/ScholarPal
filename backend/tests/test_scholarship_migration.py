"""Migration planning and transaction regression tests; no live database required."""

from copy import deepcopy
from unittest.mock import AsyncMock, MagicMock

import pytest

from scripts import migrate_local_to_supabase as cli
from scripts import scholarship_migration as migration


def empty():
    return {table: [] for table in (*migration.SCHOLARSHIP_TABLES, "users")}


def provider(identifier="src-local"):
    return {
        "id": identifier,
        "name": "Provider",
        "base_url": "https://example.org/Scholarships",
        "portal_key": "provider",
        "config": {"last_crawl_run": {"run": "old"}, "limit": 8},
        "locked_until": "tomorrow",
        "lock_token": "old",
        "active_run_id": "old",
    }


def admin(identifier="local-admin", **changes):
    return {
        "id": identifier,
        "email": "admin@example.org",
        "role": "administrator",
        "is_verified": True,
        "is_active": True,
        **changes,
    }


def fixture_data():
    source = empty()
    source["sources"] = [provider()]
    source["users"] = [admin()]
    source["retrievals"] = [
        {
            "id": "ret",
            "source_id": "src-local",
            "url": "https://example.org/a",
            "content_hash": "hash",
            "cleaned_snapshot": "Cleaned content",
        },
        {
            "id": "demo-ret",
            "source_id": "src-local",
            "url": "https://example.org/b",
            "content_hash": "demo-hash",
        },
        {
            "id": "failed-ret",
            "source_id": "src-local",
            "url": "https://example.org/fail",
            "content_hash": None,
        },
    ]
    source["scholarships"] = [
        {
            "id": "sch",
            "source_id": "src-local",
            "provider": "Provider",
            "programme_key": "a",
            "status": "open",
            "is_demo": False,
            "last_reviewed_by": "local-admin",
            "freshness": "fresh",
        },
        {
            "id": "demo",
            "source_id": "src-local",
            "provider": "Provider",
            "programme_key": "b",
            "status": "demo",
            "is_demo": True,
        },
    ]
    source["scholarship_versions"] = [
        {
            "id": "v1",
            "scholarship_id": "sch",
            "retrieval_id": "ret",
            "application_cycle": "2026",
            "version_number": 1,
            "status": "approved",
            "approved_by": "local-admin",
            "approved_at": "date",
            "parent_version_id": None,
        },
        {
            "id": "v2",
            "scholarship_id": "sch",
            "retrieval_id": "ret",
            "application_cycle": "2026",
            "version_number": 2,
            "status": "draft",
            "parent_version_id": "v1",
        },
        {
            "id": "demo-v",
            "scholarship_id": "demo",
            "retrieval_id": "demo-ret",
            "application_cycle": "2026",
            "version_number": 1,
            "status": "draft",
        },
    ]
    source["requirements"] = [{"id": "req", "scholarship_version_id": "v1"}]
    source["required_documents"] = [{"id": "doc", "scholarship_version_id": "v1"}]
    source["evidence_checks"] = [
        {
            "id": "evidence",
            "scholarship_version_id": "v1",
            "requirement_id": "req",
            "retrieval_id": "ret",
            "jev_label": "supported",
        }
    ]
    source["extraction_reviews"] = [
        {
            "id": "review",
            "scholarship_id": "sch",
            "review_status": "pending_review",
            "extracted_data": {
                "retrieval_id": "ret",
                "scholarship_version_id": "v2",
                "source_id": "src-local",
            },
        }
    ]
    source["retrieval_processing_claims"] = [
        {
            "id": "completed",
            "source_id": "src-local",
            "url": "https://example.org/a",
            "content_hash": "hash",
            "processed_at": "date",
        },
        {
            "id": "in-flight",
            "source_id": "src-local",
            "url": "https://example.org/b",
            "content_hash": "demo-hash",
            "processed_at": None,
        },
    ]
    source["audit_log"] = [
        {
            "id": "approve",
            "entity_type": "scholarship_version",
            "entity_id": "v1",
            "actor_id": "local-admin",
            "action": "review_approve",
            "changes": {"scholarship_id": "sch", "new_status": "approved"},
        },
        {
            "id": "system",
            "entity_type": "retrieval",
            "entity_id": "ret",
            "action": "ingest",
            "actor_id": None,
            "changes": {},
        },
        {
            "id": "student",
            "entity_type": "student_profile",
            "entity_id": "p",
            "actor_id": "student",
            "action": "update",
            "changes": {},
        },
    ]
    target = empty()
    target["users"] = [admin("central-admin"), admin("student", role="student")]
    target["sources"] = [provider("central-source") | {"config": {"limit": 10}}]
    return source, target


def test_scoped_transfer_retains_relationships_and_target_configuration():
    source, target = fixture_data()
    original = deepcopy((source, target))
    plan = migration.build_plan(source, target)
    assert plan.report()["ready"], plan.conflicts
    assert plan.source_mapping == {"src-local": "central-source"}
    assert plan.admin_mapping == {"local-admin": "central-admin"}
    assert plan.inserts["sources"] == []
    assert {r["id"] for r in plan.inserts["retrievals"]} == {"ret", "failed-ret"}
    assert plan.inserts["scholarships"][0]["source_id"] == "central-source"
    assert [r["status"] for r in plan.inserts["scholarship_versions"]] == ["approved", "draft"]
    assert plan.inserts["scholarship_versions"][0]["approved_by"] == "central-admin"
    assert plan.inserts["evidence_checks"] == source["evidence_checks"]
    assert plan.inserts["extraction_reviews"][0]["extracted_data"]["source_id"] == "central-source"
    assert [r["id"] for r in plan.inserts["audit_log"]] == ["approve", "system"]
    assert [r["id"] for r in plan.inserts["retrieval_processing_claims"]] == ["completed"]
    assert "users" not in plan.inserts
    assert (source, target) == original


def test_repeat_is_idempotent_and_preserves_newer_central_freshness():
    source, target = fixture_data()
    first = migration.build_plan(source, target)
    assert not first.conflicts
    for table, rows in first.inserts.items():
        target[table].extend(deepcopy(rows))
    target["scholarships"][0]["freshness"] = "stale"
    second = migration.build_plan(source, target)
    assert second.report()["ready"], second.conflicts
    assert not any(second.inserts.values())
    assert second.skipped["scholarships"] == 1
    assert target["scholarships"][0]["freshness"] == "stale"


def test_new_provider_clears_in_flight_state():
    source, target = fixture_data()
    target["sources"] = []
    plan = migration.build_plan(source, target)
    assert not plan.conflicts
    new = plan.inserts["sources"][0]
    assert new["config"] == {"limit": 8}
    assert all(new[key] is None for key in ("locked_until", "lock_token", "active_run_id"))


@pytest.mark.parametrize(
    "field,value",
    [
        ("base_url", "https://example.org/scholarships"),
        ("portal_key", "another-provider"),
    ],
)
def test_incompatible_provider_blocks(field, value):
    source, target = fixture_data()
    target["sources"][0][field] = value
    assert not migration.build_plan(source, target).report()["ready"]


def test_duplicate_programme_blocks_instead_of_creating_new_identity():
    source, target = fixture_data()
    target["scholarships"] = [
        source["scholarships"][0] | {"id": "central-sch", "source_id": "central-source"}
    ]
    plan = migration.build_plan(source, target)
    assert any("collides with central-sch" in conflict for conflict in plan.conflicts)


def test_existing_live_catalogue_not_republished():
    source, target = fixture_data()
    target["scholarships"] = [
        source["scholarships"][0]
        | {"source_id": "central-source", "last_reviewed_by": "central-admin"}
    ]
    plan = migration.build_plan(source, target)
    assert any("would change live publication" in conflict for conflict in plan.conflicts)


def test_existing_immutable_version_cannot_gain_requirements():
    source, target = fixture_data()
    first = migration.build_plan(source, target)
    for table, rows in first.inserts.items():
        target[table].extend(deepcopy(rows))
    source["requirements"].append({"id": "new-requirement", "scholarship_version_id": "v1"})
    assert any("immutable version" in c for c in migration.build_plan(source, target).conflicts)


def test_draft_cannot_hide_existing_public_baseline():
    source, target = fixture_data()
    target["scholarships"] = [
        source["scholarships"][0]
        | {"source_id": "central-source", "last_reviewed_by": "central-admin"}
    ]
    plan = migration.build_plan(source, target)
    assert any("baseline visibility" in conflict for conflict in plan.conflicts)


def test_approval_without_verified_target_admin_or_audit_is_blocked():
    source, target = fixture_data()
    target["users"][0]["is_verified"] = False
    assert any(
        "verified target administrator" in c for c in migration.build_plan(source, target).conflicts
    )
    target["users"][0]["is_verified"] = True
    source["audit_log"] = []
    assert any("approval audit" in c for c in migration.build_plan(source, target).conflicts)


def test_missing_and_cross_scholarship_references_block():
    source, target = fixture_data()
    source["scholarship_versions"][1]["parent_version_id"] = "demo-v"
    source["evidence_checks"][0]["requirement_id"] = "missing"
    source["extraction_reviews"][0]["extracted_data"]["retrieval_id"] = "absent"
    conflicts = migration.build_plan(source, target).conflicts
    assert any("related version" in c for c in conflicts)
    assert any("requirement association" in c for c in conflicts)
    assert any("missing, invalid or excluded" in c for c in conflicts)


def test_versionless_open_record_cannot_accidentally_publish():
    source, target = fixture_data()
    source["scholarships"].append(
        {
            "id": "unreviewed",
            "source_id": "src-local",
            "status": "open",
            "provider": "Provider",
            "programme_key": "unreviewed",
        }
    )
    assert any("no review or version" in c for c in migration.build_plan(source, target).conflicts)


def test_scope_filter_and_explicit_demo_opt_in():
    source, target = fixture_data()
    assert not migration.build_plan(source, target, source_ids=("missing",)).report()["ready"]
    plan = migration.build_plan(source, target, source_ids=("src-local",), include_demo=True)
    assert plan.report()["ready"], plan.conflicts
    assert len(plan.inserts["scholarships"]) == 2


def test_same_database_urls_rejected_independent_of_password_and_ssl():
    assert cli._database_endpoint("postgresql://a:secret@localhost/db?sslmode=disable") == (
        cli._database_endpoint("postgresql+asyncpg://b:other@127.0.0.1:5432/db")
    )
    assert cli._database_endpoint("postgresql://postgres:secret@db.test.supabase.co/postgres") == (
        cli._database_endpoint(
            "postgresql://postgres.test:secret@region.pooler.supabase.com:5432/postgres"
        )
    )


@pytest.mark.parametrize("args,expected_dry_run", [([], True), (["--apply"], False)])
def test_cli_scholarship_mode_defaults_to_preview(monkeypatch, capsys, args, expected_dry_run):
    mock = AsyncMock(return_value={"ready": True, "applied": not expected_dry_run})
    monkeypatch.setattr(cli, "migrate_data", mock)
    monkeypatch.setattr("sys.argv", ["migration", "--scope", "scholarships", "--report", *args])
    assert cli.main() == 0
    assert mock.await_args.kwargs["dry_run"] is expected_dry_run
    assert '"ready": true' in capsys.readouterr().out


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "dry_run,conflict,should_insert",
    [
        (True, False, False),
        (False, False, True),
        (False, True, False),
    ],
)
async def test_transaction_only_inserts_conflict_free_apply(
    monkeypatch, dry_run, conflict, should_insert
):
    source, target = fixture_data()
    if conflict:
        target["users"] = []
    src, tgt = MagicMock(), MagicMock()
    src.execute = AsyncMock()
    tgt.execute = AsyncMock()
    monkeypatch.setattr(migration, "_columns", AsyncMock(return_value={"id": "varchar"}))
    monkeypatch.setattr(migration, "_read_data", AsyncMock(side_effect=[source, target]))
    insert = AsyncMock()
    monkeypatch.setattr(migration, "_insert_plan", insert)
    report = await migration.migrate_scholarships(src, tgt, dry_run=dry_run)
    assert report["applied"] is should_insert
    assert insert.await_count == int(should_insert)
    src.transaction.assert_called_once_with(isolation="repeatable_read", readonly=True)
    tgt.transaction.assert_called_once_with(isolation="serializable", readonly=dry_run)
    if dry_run:
        tgt.execute.assert_awaited_once_with("SET LOCAL row_security = off")


@pytest.mark.asyncio
async def test_insertion_repairs_only_new_version_parent_and_propagates_errors():
    conn = MagicMock(execute=AsyncMock(), executemany=AsyncMock())
    plan = migration.MigrationPlan()
    plan.inserts["scholarship_versions"] = [
        {"id": "new", "parent_version_id": "parent", "raw_extracted_data": {"a": 1}},
    ]
    cols = {
        "scholarship_versions": {
            "id": "varchar",
            "parent_version_id": "varchar",
            "raw_extracted_data": "json",
        }
    }
    await migration._insert_plan(conn, plan, cols)
    sql, values = conn.executemany.await_args.args
    assert "ON CONFLICT" not in sql
    assert values == [["new", None, '{"a": 1}']]
    assert conn.execute.await_args.args[1:] == ("parent", "new")
    conn.executemany.side_effect = RuntimeError("insert error")
    with pytest.raises(RuntimeError, match="insert error"):
        await migration._insert_plan(conn, plan, cols)
