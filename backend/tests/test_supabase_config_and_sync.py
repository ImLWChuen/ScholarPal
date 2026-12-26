"""Tests for Supabase PostgreSQL configuration, RLS migration safety, and shared DB sync.

Simulates two developers (Computer A & Computer B) plus server restarts connected to one
shared centralized database across Scenarios A-E.
"""

from __future__ import annotations

import ssl
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import asyncpg
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.api.deps import get_db
from app.core.config import Settings
from app.core.db import Base, build_async_engine_config, normalize_async_database_url
from app.core.security import create_access_token
from app.domain.profile_preparation.models import User
from app.domain.scholarship_discovery.models import (
    Scholarship,
    ScholarshipVersion,
    Source,
    VersionStatus,
)
from app.domain.shared_enums import DeadlineType, FreshnessStatus, RecordOrigin, UserRole
from app.main import app


def test_supabase_url_normalization_ssl_and_pgbouncer_detection():
    # 1. Standard postgres:// URL with ?sslmode=require is normalized for asyncpg
    clean, flags = normalize_async_database_url(
        "postgres://postgres:secret@db.jyubnhfimfuvfzeeqypf.supabase.co:5432/postgres?sslmode=require"
    )
    assert clean == (
        "postgresql+asyncpg://postgres:secret@db.jyubnhfimfuvfzeeqypf.supabase.co:5432/postgres"
    )
    assert flags["sslmode"] == "require"

    # 2. Direct Supabase host auto-enables TLS without PgBouncer statement disabling
    url_direct, kwargs_direct = build_async_engine_config(
        "postgresql://postgres:secret@db.jyubnhfimfuvfzeeqypf.supabase.co:5432/postgres",
        ssl_mode="auto",
        use_pgbouncer=None,
    )
    assert url_direct.startswith("postgresql+asyncpg://")
    assert kwargs_direct["connect_args"]["ssl"] == "require"
    assert "statement_cache_size" not in kwargs_direct["connect_args"]
    assert kwargs_direct["pool_pre_ping"] is True
    assert kwargs_direct["pool_recycle"] > 0

    # 3. Supabase Transaction Pooler (port 6543 / *.pooler.supabase.com) disables stmt cache
    _, kwargs_pooler = build_async_engine_config(
        "postgresql://postgres.jyubnhfimfuvfzeeqypf:secret@aws-0-ap-southeast-1.pooler.supabase.com:6543/postgres?sslmode=require",
        ssl_mode="auto",
        use_pgbouncer=None,
    )
    assert kwargs_pooler["connect_args"]["ssl"] == "require"
    assert kwargs_pooler["connect_args"]["statement_cache_size"] == 0
    assert kwargs_pooler["connect_args"]["prepared_statement_cache_size"] == 0

    # 4. verify-full returns a real SSLContext (avoids missing ~/.postgresql/root.crt on Windows)
    _, kwargs_verify = build_async_engine_config(
        "postgresql+asyncpg://postgres:secret@db.jyubnhfimfuvfzeeqypf.supabase.co:5432/postgres",
        ssl_mode="verify-full",
    )
    assert isinstance(kwargs_verify["connect_args"]["ssl"], ssl.SSLContext)
    assert kwargs_verify["connect_args"]["ssl"].check_hostname is True

    # 4b. Explicit disable returns False (not None) so asyncpg cannot inherit PGSSLMODE
    _, kwargs_disabled = build_async_engine_config(
        "postgresql+asyncpg://postgres:postgres@db:5432/scholarpal",
        ssl_mode="disable",
    )
    assert kwargs_disabled["connect_args"]["ssl"] is False

    # 4c. Auto mode on non-Supabase host omits ssl (returns None)
    _, kwargs_local_auto = build_async_engine_config(
        "postgresql+asyncpg://postgres:postgres@localhost:5432/scholarpal",
        ssl_mode="auto",
    )
    assert "ssl" not in kwargs_local_auto["connect_args"]

    # 4d. Migration script preserves configured target SSL mode and explicit disable=False
    import importlib.util

    script_path = Path(__file__).resolve().parents[1] / "scripts" / "migrate_local_to_supabase.py"
    spec = importlib.util.spec_from_file_location("migrate_local_to_supabase", script_path)
    assert spec is not None and spec.loader is not None
    mig_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig_mod)

    _, ssl_disabled = mig_mod._to_asyncpg_dsn(
        "postgresql://postgres:postgres@db:5432/scholarpal", default_ssl_mode="disable"
    )
    assert ssl_disabled is False
    _, ssl_verify = mig_mod._to_asyncpg_dsn(
        "postgresql+asyncpg://postgres:secret@db.jyubnhfimfuvfzeeqypf.supabase.co:5432/postgres",
        default_ssl_mode="verify-full",
    )
    assert isinstance(ssl_verify, ssl.SSLContext)
    assert ssl_verify.check_hostname is True

    # 5. Explicit Supabase DATABASE_URL is NOT overwritten by a stray POSTGRES_SERVER=db
    cfg = Settings(
        _env_file=None,
        POSTGRES_SERVER="db",
        DATABASE_URL=(
            "postgresql://postgres:secret@db.jyubnhfimfuvfzeeqypf.supabase.co:5432/"
            "postgres?sslmode=require"
        ),
    )
    assert "db.jyubnhfimfuvfzeeqypf.supabase.co" in cfg.DATABASE_URL
    assert cfg.DATABASE_URL.startswith("postgresql+asyncpg://")
    assert cfg.DB_SSL_MODE == "require"


def test_supabase_pooler_uri_encoded_password_nullpool_and_alembic_roundtrip(monkeypatch):
    from alembic.config import Config
    from sqlalchemy import pool
    from sqlalchemy.engine import make_url

    from app.core.db import create_scholar_async_engine

    synthetic_pooler_url = (
        "postgresql+asyncpg://postgres.projref:FAKE%2APASS%2F123"
        "@aws-1-eu-west-1.pooler.supabase.com:6543/postgres?sslmode=require&pgbouncer=true"
    )

    # 1. Settings strips asyncpg-incompatible query params and preserves percent-encoded password
    cfg = Settings(_env_file=None, DATABASE_URL=synthetic_pooler_url)
    assert cfg.DB_SSL_MODE == "require"
    assert cfg.DB_USE_PGBOUNCER is True
    assert "pgbouncer" not in cfg.DATABASE_URL
    assert "sslmode" not in cfg.DATABASE_URL
    assert make_url(cfg.DATABASE_URL).password == "FAKE*PASS/123"

    # 2. Direct build_async_engine_config handles raw pooler URI cleanly
    clean_url, kwargs = build_async_engine_config(
        synthetic_pooler_url,
        ssl_mode="auto",
        use_pgbouncer=None,
        use_null_pool=True,
    )
    assert "pgbouncer" not in clean_url
    assert "sslmode" not in clean_url
    assert make_url(clean_url).password == "FAKE*PASS/123"
    assert kwargs["connect_args"]["ssl"] == "require"
    assert kwargs["connect_args"]["statement_cache_size"] == 0
    assert kwargs["connect_args"]["prepared_statement_cache_size"] == 0
    assert kwargs["poolclass"] is pool.NullPool

    # 3. Alembic ConfigParser escaping (replace % -> %%) round-trips without double-escaping
    alembic_ini = Path(__file__).resolve().parents[1] / "alembic.ini"
    alembic_cfg = Config(str(alembic_ini))
    alembic_cfg.set_main_option("sqlalchemy.url", cfg.DATABASE_URL.replace("%", "%%"))
    roundtripped_url = alembic_cfg.get_main_option("sqlalchemy.url")
    assert roundtripped_url == cfg.DATABASE_URL
    assert make_url(roundtripped_url).password == "FAKE*PASS/123"

    # 4. create_scholar_async_engine honors VERCEL=1 & DB_USE_NULL_POOL and decodes password cleanly
    monkeypatch.setenv("VERCEL", "1")
    engine_vercel = create_scholar_async_engine(roundtripped_url, echo=False)
    try:
        assert isinstance(engine_vercel.sync_engine.pool, pool.NullPool)
        assert engine_vercel.url.password == "FAKE*PASS/123"
        _, cparams = engine_vercel.sync_engine.dialect.create_connect_args(engine_vercel.url)
        assert cparams["password"] == "FAKE*PASS/123"
        assert cparams["port"] == 6543
        assert "pgbouncer" not in cparams
        assert "sslmode" not in cparams
    finally:
        engine_vercel.sync_engine.dispose()

    monkeypatch.setenv("VERCEL", "0")
    monkeypatch.setattr("app.core.db.settings.DB_USE_NULL_POOL", True)
    engine_flag = create_scholar_async_engine(roundtripped_url, echo=False)
    try:
        assert isinstance(engine_flag.sync_engine.pool, pool.NullPool)
    finally:
        engine_flag.sync_engine.dispose()

    monkeypatch.setattr("app.core.db.settings.DB_USE_NULL_POOL", False)
    engine_pooled = create_scholar_async_engine(roundtripped_url, echo=False)
    try:
        assert not isinstance(engine_pooled.sync_engine.pool, pool.NullPool)
    finally:
        engine_pooled.sync_engine.dispose()


def test_alembic_revisions_fit_postgres_varchar32_and_have_single_head():
    """Guard against PostgreSQL alembic_version.version_num VARCHAR(32) truncation."""
    from alembic.script import ScriptDirectory

    alembic_dir = Path(__file__).resolve().parents[1] / "alembic"
    script_dir = ScriptDirectory(str(alembic_dir))

    revisions = list(script_dir.walk_revisions())
    assert revisions, "Expected at least one Alembic revision"

    too_long = [(rev.revision, len(rev.revision)) for rev in revisions if len(rev.revision) > 32]
    assert not too_long, f"Alembic revision ID(s) exceed PostgreSQL VARCHAR(32): {too_long}"

    heads = script_dir.get_heads()
    assert len(heads) == 1, f"Expected exactly 1 Alembic head, found: {heads}"


@pytest.mark.asyncio
async def test_health_db_endpoint(async_client: AsyncClient):
    resp = await async_client.get("/api/v1/health/db")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["database"] == "connected"


@pytest.mark.asyncio
async def test_health_db_returns_503_on_raw_asyncpg_invalid_password():
    fake_db = AsyncMock()
    fake_db.execute.side_effect = asyncpg.InvalidPasswordError(
        'password authentication failed for user "postgres"'
    )

    async def _failing_db():
        yield fake_db

    prev_override = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = _failing_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.get("/api/v1/health/db")
        assert resp.status_code == 503
        assert resp.json() == {"detail": "Database connection failed."}
    finally:
        if prev_override is not None:
            app.dependency_overrides[get_db] = prev_override
        else:
            app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_shared_database_sync_scenarios_a_through_e(tmp_path: Path):
    """
    Simulate two developers on separate machines (separate engines & HTTP clients)
    plus a full server restart against one centralized shared database.
    """
    shared_db_file = tmp_path / "shared_central_db.sqlite3"
    shared_url = f"sqlite+aiosqlite:///{shared_db_file.as_posix()}"

    # Initialize shared schema once
    init_engine = create_async_engine(shared_url, future=True)
    async with init_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    init_session = async_sessionmaker(init_engine, class_=AsyncSession, expire_on_commit=False)
    async with init_session() as db:
        db.add_all(
            [
                User(
                    id="usr-dev1-student",
                    email="dev1.student@scholarpal.my",
                    full_name="Developer One Student",
                    role=UserRole.STUDENT.value,
                    is_active=True,
                    is_verified=True,
                ),
                User(
                    id="usr-dev2-student",
                    email="dev2.student@scholarpal.my",
                    full_name="Developer Two Student",
                    role=UserRole.STUDENT.value,
                    is_active=True,
                    is_verified=True,
                ),
                User(
                    id="usr-shared-admin",
                    email="admin.shared@scholarpal.my",
                    full_name="Shared Admin",
                    role=UserRole.ADMINISTRATOR.value,
                    is_active=True,
                    is_verified=True,
                ),
                Source(
                    id="src-shared-yk",
                    name="Yayasan Khazanah",
                    base_url="https://www.yayasankhazanah.com.my",
                    config={"spider_name": "yayasan_khazanah"},
                    schedule="0 2 * * *",
                    is_active=True,
                ),
                Scholarship(
                    id="sch-shared-global",
                    source_id="src-shared-yk",
                    title="Khazanah Global Scholarship 2027",
                    provider="Yayasan Khazanah",
                    official_portal_url="https://www.yayasankhazanah.com.my/global",
                    deadline=datetime(2027, 6, 30, 15, 59, 59, tzinfo=UTC),
                    deadline_type=DeadlineType.FIXED.value,
                    status="open",
                    application_status="open",
                    freshness=FreshnessStatus.VERIFIED.value,
                    record_origin=RecordOrigin.LIVE_CRAWL.value,
                ),
                ScholarshipVersion(
                    id="ver-shared-global-1",
                    scholarship_id="sch-shared-global",
                    application_cycle="2027",
                    version_number=1,
                    title="Khazanah Global Scholarship 2027",
                    deadline=datetime(2027, 6, 30, 15, 59, 59, tzinfo=UTC),
                    deadline_type=DeadlineType.FIXED.value,
                    status=VersionStatus.APPROVED.value,
                    approved_by="usr-shared-admin",
                    approved_at=datetime.now(UTC),
                ),
            ]
        )
        await db.commit()
    await init_engine.dispose()

    def _make_client_for_engine(eng):
        session_factory = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)

        async def _override():
            async with session_factory() as s:
                yield s

        app.dependency_overrides[get_db] = _override
        return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")

    dev1_headers = {
        "Authorization": f"Bearer {create_access_token('usr-dev1-student', UserRole.STUDENT.value)}"
    }
    dev2_headers = {
        "Authorization": f"Bearer {create_access_token('usr-dev2-student', UserRole.STUDENT.value)}"
    }
    admin_headers = {
        "Authorization": (
            f"Bearer {create_access_token('usr-shared-admin', UserRole.ADMINISTRATOR.value)}"
        )
    }

    # --- Scenario A: Developer 1 creates data on Machine 1 ---
    engine_machine_1 = create_async_engine(shared_url, future=True)
    try:
        async with _make_client_for_engine(engine_machine_1) as client_m1:
            prof_create = await client_m1.post(
                "/api/v1/profiles",
                headers=dev1_headers,
                json={
                    "study_level": "Undergraduate",
                    "nationality": "Malaysian",
                    "cgpa": 3.85,
                    "field_of_study": "Computer Science",
                    "supplementary_data": {
                        "institution": "Universiti Sains Malaysia",
                        "disabilityStatus": "None",
                    },
                },
            )
            assert prof_create.status_code == 201

            app_create = await client_m1.post(
                "/api/v1/applications",
                headers=dev1_headers,
                json={"scholarship_id": "sch-shared-global", "stage": "Saved"},
            )
            assert app_create.status_code == 201
            app_id = app_create.json()["id"]

            task_create = await client_m1.post(
                "/api/v1/tasks",
                headers=dev1_headers,
                json={"application_id": app_id, "title": "Prepare Transcript"},
            )
            assert task_create.status_code == 201
            task_id = task_create.json()["id"]

            interview_dt = (datetime.now(UTC) + timedelta(days=14)).isoformat()
            int_create = await client_m1.post(
                "/api/v1/interviews",
                headers=dev1_headers,
                json={
                    "application_id": app_id,
                    "round_name": "Panel Interview",
                    "scheduled_at": interview_dt,
                },
            )
            assert int_create.status_code == 201
            interview_id = int_create.json()["id"]

            cmp_add = await client_m1.post(
                "/api/v1/comparisons/current/items",
                headers=dev1_headers,
                json={"item_type": "scholarship", "item_id": "sch-shared-global"},
            )
            assert cmp_add.status_code == 200

            rep_create = await client_m1.post(
                "/api/v1/reports",
                headers=dev1_headers,
                json={
                    "category": "data_correction",
                    "subject": "Shared report test",
                    "description": "Created on machine 1 to test shared Supabase sync.",
                    "scholarship_id": "sch-shared-global",
                },
            )
            assert rep_create.status_code == 201
            report_id = rep_create.json()["id"]
    finally:
        await engine_machine_1.dispose()

    # --- Scenario A & B & E: Machine 2 (fresh engine) reads, updates, and enforces RBAC ---
    engine_machine_2 = create_async_engine(shared_url, future=True)
    try:
        async with _make_client_for_engine(engine_machine_2) as client_m2:
            # Same user logging in from Machine 2 sees everything Machine 1 saved
            me_prof = await client_m2.get("/api/v1/profiles/me", headers=dev1_headers)
            assert me_prof.status_code == 200
            assert (
                me_prof.json()["supplementary_data"]["institution"] == "Universiti Sains Malaysia"
            )

            me_apps = await client_m2.get("/api/v1/applications", headers=dev1_headers)
            assert any(a["id"] == app_id for a in me_apps.json())

            me_cmp = await client_m2.get("/api/v1/comparisons/current", headers=dev1_headers)
            assert any(item["item_id"] == "sch-shared-global" for item in me_cmp.json()["items"])

            # Admin on Machine 2 sees the support report created by Student on Machine 1
            admin_reports = await client_m2.get("/api/v1/reports/admin", headers=admin_headers)
            assert admin_reports.status_code == 200
            assert any(r["id"] == report_id for r in admin_reports.json())

            # Scenario E: Dev 2 (different student) cannot read Dev 1's private records (IDOR)
            assert (
                await client_m2.get(f"/api/v1/applications/{app_id}", headers=dev2_headers)
            ).status_code == 404
            assert (
                await client_m2.get("/api/v1/reports/admin", headers=dev2_headers)
            ).status_code == 403
            # Dev 2 CAN read the shared published scholarship catalogue
            shared_cat = await client_m2.get("/api/v1/scholarships", headers=dev2_headers)
            assert any(s["id"] == "sch-shared-global" for s in shared_cat.json())

            # Scenario B: Machine 2 updates application stage, task, and supplementary profile
            upd_app = await client_m2.put(
                f"/api/v1/applications/{app_id}",
                headers=dev1_headers,
                json={"stage": "Preparing", "notes": "Updated on machine 2"},
            )
            assert upd_app.status_code == 200

            upd_task = await client_m2.put(
                f"/api/v1/tasks/{task_id}",
                headers=dev1_headers,
                json={"is_completed": True},
            )
            assert upd_task.status_code == 200

            upd_supp = await client_m2.put(
                "/api/v1/profiles/me/supplementary",
                headers=dev1_headers,
                json={
                    "supplementary_data": {"institution": "Universiti Malaya"},
                    "merge": True,
                },
            )
            assert upd_supp.status_code == 200
    finally:
        await engine_machine_2.dispose()

    # --- Scenario C & D: Restart (Engine 3) verifies persistence + full Delete ---
    engine_after_restart = create_async_engine(shared_url, future=True)
    try:
        async with _make_client_for_engine(engine_after_restart) as client_m3:
            prof_after = await client_m3.get("/api/v1/profiles/me", headers=dev1_headers)
            assert prof_after.json()["supplementary_data"]["institution"] == "Universiti Malaya"

            app_after = await client_m3.get(f"/api/v1/applications/{app_id}", headers=dev1_headers)
            assert app_after.json()["stage"] == "Preparing"
            assert app_after.json()["notes"] == "Updated on machine 2"

            tasks_after = await client_m3.get(
                f"/api/v1/tasks?application_id={app_id}", headers=dev1_headers
            )
            assert any(t["id"] == task_id and t["is_completed"] is True for t in tasks_after.json())

            # Delete operations reflected in shared DB
            assert (
                await client_m3.delete(f"/api/v1/interviews/{interview_id}", headers=dev1_headers)
            ).status_code == 200
            assert (
                await client_m3.delete(f"/api/v1/tasks/{task_id}", headers=dev1_headers)
            ).status_code == 200
            assert (
                await client_m3.delete(f"/api/v1/applications/{app_id}", headers=dev1_headers)
            ).status_code == 200
            assert (
                await client_m3.get(f"/api/v1/applications/{app_id}", headers=dev1_headers)
            ).status_code == 404
    finally:
        app.dependency_overrides.clear()
        await engine_after_restart.dispose()


@pytest.mark.asyncio
async def test_migrate_local_to_supabase_comparison_preflight_reconciliation_and_outbox_exclusion(
    monkeypatch,
):
    import importlib.util

    script_path = Path(__file__).resolve().parents[1] / "scripts" / "migrate_local_to_supabase.py"
    spec = importlib.util.spec_from_file_location("migrate_local_to_supabase_test", script_path)
    assert spec is not None and spec.loader is not None
    mig_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig_mod)

    # 1. Actionable email_deliveries outbox is excluded from full DB transfer; preferences included
    assert "email_deliveries" not in mig_mod.TABLES_IN_FK_ORDER
    assert "email_preferences" in mig_mod.TABLES_IN_FK_ORDER
    assert "comparison_set_items" in mig_mod.TABLES_IN_FK_ORDER

    # 2. Legacy 0020 source -> 0021 target schema mismatch is rejected before writing
    src_conn = AsyncMock()
    tgt_conn = AsyncMock()

    async def fake_fetch_cols(conn, table):
        if conn is src_conn:
            return {"id": "varchar", "student_id": "varchar", "scholarship_ids": "json"}
        return {"id": "varchar", "student_id": "varchar", "name": "varchar"}

    monkeypatch.setattr(mig_mod, "fetch_table_columns", fake_fetch_cols)
    issues = await mig_mod._preflight_schema_compatibility(
        src_conn,
        tgt_conn,
        src_tables={"comparison_sets"},
        tgt_tables={"comparison_sets", "comparison_set_items"},
    )
    assert len(issues) == 1
    assert "alembic upgrade head" in issues[0]

    # 3. Board-level reconciliation skips preexisting boards as a whole (no hybrid [C, B])
    #    and reports differing boards while keeping items for newly transferred boards.
    tgt_conn.fetch = AsyncMock(
        return_value=[
            {
                "comparison_set_id": "cmp-existing",
                "position": 0,
                "item_type": "scholarship",
                "item_ref_id": "sch-C",
            }
        ]
    )
    src_rows = [
        {
            "id": "cmpi-1",
            "comparison_set_id": "cmp-existing",
            "position": 0,
            "item_type": "scholarship",
            "item_ref_id": "sch-A",
        },
        {
            "id": "cmpi-2",
            "comparison_set_id": "cmp-existing",
            "position": 1,
            "item_type": "scholarship",
            "item_ref_id": "sch-B",
        },
        {
            "id": "cmpi-3",
            "comparison_set_id": "cmp-new",
            "position": 0,
            "item_type": "scholarship",
            "item_ref_id": "sch-D",
        },
    ]
    filtered, differing = await mig_mod._reconcile_comparison_set_items(
        tgt_conn,
        src_rows,
        preexisting_board_ids={"cmp-existing"},
    )
    assert [r["id"] for r in filtered] == ["cmpi-3"]
    assert differing == ["cmp-existing"]
