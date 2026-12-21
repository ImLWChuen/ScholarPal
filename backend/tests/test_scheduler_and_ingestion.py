"""Tests for Phase 2 scheduled retrieval, overlap guarding, and retrieval history."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.core.config import settings
from app.core.security import create_access_token
from app.domain.profile_preparation.models import User
from app.domain.scholarship_discovery.models import (
    Retrieval,
    Scholarship,
    ScholarshipVersion,
    Source,
)
from app.domain.shared_enums import FreshnessStatus, ScholarshipStatus, UserRole
from app.jobs.scheduler import (
    CrawlLaunchResult,
    _in_flight_sources,
    audit_freshness_job,
    discover_registered_spiders,
    is_source_due,
    stale_verification_cutoff,
    trigger_crawler_sync_job,
)
from app.services.ingestion import ingestion_service


def test_cron_due_time_evaluation():
    active_never_run = Source(
        id="src-due-never",
        name="Active Never Run",
        base_url="https://example.my",
        config={"spider_name": "yayasan_khazanah"},
        schedule="0 * * * *",
        is_active=True,
        last_retrieved_at=None,
    )
    assert is_source_due(active_never_run, datetime(2026, 12, 3, 10, 5, tzinfo=UTC)) is True

    inactive_source = Source(
        id="src-inactive",
        name="Inactive",
        base_url="https://example.my",
        config={"spider_name": "yayasan_khazanah"},
        schedule="0 * * * *",
        is_active=False,
        last_retrieved_at=None,
    )
    assert is_source_due(inactive_source, datetime(2026, 12, 3, 10, 5, tzinfo=UTC)) is False

    hourly_source = Source(
        id="src-hourly",
        name="Hourly",
        base_url="https://example.my",
        config={"spider_name": "yayasan_khazanah"},
        schedule="0 * * * *",
        is_active=True,
        last_retrieved_at=datetime(2026, 12, 3, 9, 30, tzinfo=UTC),
    )
    assert is_source_due(hourly_source, datetime(2026, 12, 3, 10, 5, tzinfo=UTC)) is True

    hourly_source.last_retrieved_at = datetime(2026, 12, 3, 10, 5, tzinfo=UTC)
    assert is_source_due(hourly_source, datetime(2026, 12, 3, 10, 45, tzinfo=UTC)) is False
    assert is_source_due(hourly_source, datetime(2026, 12, 3, 11, 0, tzinfo=UTC)) is True


def test_discover_registered_spiders_finds_implemented_spiders():
    spiders = discover_registered_spiders()
    assert spiders is not None
    assert {
        "yayasan_khazanah",
        "jpa",
        "petronas",
        "yayasan_sarawak",
        "generic_malaysia",
    }.issubset(spiders)
    assert "bnm" not in spiders
    assert "unimplemented_spider" not in spiders


@pytest.mark.asyncio
async def test_scheduler_runs_active_due_once_and_skips_inactive_and_unimplemented(async_db):
    async with async_db() as db:
        db.add_all(
            [
                Source(
                    id="src-yayasan-khazanah",
                    name="Yayasan Khazanah",
                    base_url="https://www.yayasankhazanah.com.my",
                    config={
                        "spider_name": "yayasan_khazanah",
                        "listing_url": "https://www.yayasankhazanah.com.my/scholarship-programmes",
                    },
                    schedule="0 2 * * *",
                    is_active=True,
                    last_retrieved_at=None,
                ),
                Source(
                    id="src-inactive-provider",
                    name="Inactive Provider",
                    base_url="https://inactive.example.my",
                    config={"spider_name": "yayasan_khazanah"},
                    schedule="0 2 * * *",
                    is_active=False,
                    last_retrieved_at=None,
                ),
                Source(
                    id="src-jpa-penajaan",
                    name="JPA Penajaan (eSila)",
                    base_url="https://penajaan.jpa.gov.my",
                    config={"spider_name": "jpa"},
                    schedule="0 2 * * *",
                    is_active=True,
                    last_retrieved_at=None,
                ),
                Source(
                    id="src-kuok-foundation",
                    name="Kuok Foundation Berhad",
                    base_url="https://kuokfoundation.com",
                    config={"spider_name": "generic_malaysia", "portal_key": "kuok_foundation"},
                    schedule="0 2 * * *",
                    is_active=True,
                    last_retrieved_at=None,
                ),
                Source(
                    id="src-yayasan-sarawak",
                    name="Yayasan Sarawak",
                    base_url="https://yayasansarawak.org.my",
                    config={"spider_name": "yayasan_sarawak"},
                    schedule="0 2 * * *",
                    is_active=True,
                    last_retrieved_at=None,
                ),
                Source(
                    id="src-unimplemented-provider",
                    name="Unimplemented Provider",
                    base_url="https://unimplemented.example.my",
                    config={"spider_name": "unimplemented_spider"},
                    schedule="0 2 * * *",
                    is_active=True,
                    last_retrieved_at=None,
                ),
            ]
        )
        await db.commit()

    launched_calls: list[str] = []

    async def fake_launcher(source: Source) -> CrawlLaunchResult:
        launched_calls.append(source.id)
        return CrawlLaunchResult(exit_code=0)

    first_tick = datetime(2026, 12, 3, 2, 10, tzinfo=UTC)
    second_tick = datetime(2026, 12, 3, 2, 11, tzinfo=UTC)

    ran_first = await trigger_crawler_sync_job(
        session_factory=async_db,
        spider_launcher=fake_launcher,
        now=first_tick,
    )
    ran_second = await trigger_crawler_sync_job(
        session_factory=async_db,
        spider_launcher=fake_launcher,
        now=second_tick,
    )

    expected_due = [
        "src-jpa-penajaan",
        "src-kuok-foundation",
        "src-yayasan-khazanah",
        "src-yayasan-sarawak",
    ]
    assert sorted(ran_first) == expected_due
    assert ran_second == []
    assert sorted(launched_calls) == expected_due


@pytest.mark.asyncio
async def test_scheduler_prevents_overlapping_ticks(async_db):
    async with async_db() as db:
        db.add(
            Source(
                id="src-yayasan-khazanah",
                name="Yayasan Khazanah",
                base_url="https://www.yayasankhazanah.com.my",
                config={"spider_name": "yayasan_khazanah"},
                schedule="*/5 * * * *",
                is_active=True,
                last_retrieved_at=None,
            )
        )
        await db.commit()

    started_event = asyncio.Event()
    release_event = asyncio.Event()
    launched_calls: list[str] = []

    async def slow_launcher(source: Source) -> CrawlLaunchResult:
        launched_calls.append(source.id)
        started_event.set()
        await release_event.wait()
        return CrawlLaunchResult(exit_code=0)

    tick_time = datetime(2026, 12, 3, 10, 5, tzinfo=UTC)
    first_task = asyncio.create_task(
        trigger_crawler_sync_job(
            session_factory=async_db,
            spider_launcher=slow_launcher,
            now=tick_time,
        )
    )
    await started_event.wait()

    second_result = await trigger_crawler_sync_job(
        session_factory=async_db,
        spider_launcher=slow_launcher,
        now=tick_time,
    )
    assert second_result == []

    release_event.set()
    first_result = await first_task

    assert first_result == ["src-yayasan-khazanah"]
    assert launched_calls == ["src-yayasan-khazanah"]


@pytest.mark.asyncio
async def test_ingestion_endpoints_record_and_enforce_admin_on_history(
    async_client: AsyncClient,
    async_db,
):
    async with async_db() as db:
        db.add_all(
            [
                Source(
                    id="src-yayasan-khazanah",
                    name="Yayasan Khazanah",
                    base_url="https://www.yayasankhazanah.com.my",
                    config={"spider_name": "yayasan_khazanah"},
                    schedule="0 2 * * *",
                    is_active=True,
                ),
                User(
                    id="usr-student-1",
                    email="student1@scholarpal.my",
                    full_name="Student One",
                    role=UserRole.STUDENT.value,
                    is_active=True,
                    is_verified=True,
                ),
                User(
                    id="usr-admin-1",
                    email="admin1@scholarpal.my",
                    full_name="Admin One",
                    role=UserRole.ADMINISTRATOR.value,
                    is_active=True,
                    is_verified=True,
                ),
            ]
        )
        await db.commit()

    student_token = create_access_token(subject="usr-student-1", role=UserRole.STUDENT.value)
    admin_token = create_access_token(subject="usr-admin-1", role=UserRole.ADMINISTRATOR.value)

    service_headers = {"X-Ingestion-Token": settings.INGESTION_API_KEY}
    detail_url = (
        "https://www.yayasankhazanah.com.my/scholarship-programmes/"
        "khazanah-global-scholarship-programme"
    )
    ok_resp = await async_client.post(
        "/api/v1/ingestion/retrievals",
        headers=service_headers,
        json={
            "source_id": "src-yayasan-khazanah",
            "url": detail_url,
            "status": "success",
            "http_status_code": 200,
            "retrieved_at": "2026-12-03T02:00:01+00:00",
        },
    )
    assert ok_resp.status_code == 201
    assert ok_resp.json()["status"] == "success"

    timeout_resp = await async_client.post(
        "/api/v1/ingestion/retrievals",
        headers=service_headers,
        json={
            "source_id": "src-yayasan-khazanah",
            "url": detail_url,
            "status": "failed",
            "http_status_code": None,
            "error": "TimeoutError: Request timed out after 15s",
            "retrieved_at": "2026-12-03T02:05:00+00:00",
        },
    )
    assert timeout_resp.status_code == 201
    assert timeout_resp.json()["status"] == "failed"

    unauth_resp = await async_client.get("/api/v1/ingestion/retrievals")
    assert unauth_resp.status_code == 401

    student_resp = await async_client.get(
        "/api/v1/ingestion/retrievals",
        headers={"Authorization": f"Bearer {student_token}"},
    )
    assert student_resp.status_code == 403

    history_resp = await async_client.get(
        "/api/v1/ingestion/retrievals",
        params={"source_id": "src-yayasan-khazanah", "status": "failed"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert history_resp.status_code == 200
    items = history_resp.json()
    assert len(items) == 1
    assert items[0]["url"] == detail_url
    assert items[0]["error"] == "TimeoutError: Request timed out after 15s"
    assert items[0]["http_status_code"] is None

    missing_src_resp = await async_client.post(
        "/api/v1/ingestion/retrievals",
        headers=service_headers,
        json={
            "source_id": "src-unknown",
            "url": detail_url,
            "status": "failed",
            "error": "Timeout",
        },
    )
    assert missing_src_resp.status_code == 404


@pytest.mark.asyncio
async def test_scheduler_records_failed_retrieval_on_launcher_failure(async_db):
    listing_url = "https://www.yayasankhazanah.com.my/scholarship-programmes"
    async with async_db() as db:
        db.add(
            Source(
                id="src-yayasan-khazanah",
                name="Yayasan Khazanah",
                base_url="https://www.yayasankhazanah.com.my",
                config={
                    "spider_name": "yayasan_khazanah",
                    "listing_url": listing_url,
                },
                schedule="0 2 * * *",
                is_active=True,
                last_retrieved_at=None,
            )
        )
        await db.commit()

    async def failing_launcher(source: Source) -> CrawlLaunchResult:
        return CrawlLaunchResult(exit_code=1, error="TimeoutError: crawler subprocess timed out")

    await trigger_crawler_sync_job(
        session_factory=async_db,
        spider_launcher=failing_launcher,
        now=datetime(2026, 12, 3, 2, 10, tzinfo=UTC),
    )

    async with async_db() as db:
        history = await ingestion_service.list_retrieval_history(
            db, source_id="src-yayasan-khazanah", status="failed"
        )
        assert len(history) == 1
        assert history[0].url == listing_url
        assert "TimeoutError" in (history[0].error or "")


@pytest.mark.asyncio
async def test_ingestion_persists_cleaned_snapshot_and_rejects_empty_snapshot(
    async_client: AsyncClient,
    async_db,
):
    async with async_db() as db:
        db.add_all(
            [
                Source(
                    id="src-yayasan-khazanah",
                    name="Yayasan Khazanah",
                    base_url="https://www.yayasankhazanah.com.my",
                    config={"spider_name": "yayasan_khazanah"},
                    schedule="0 2 * * *",
                    is_active=True,
                ),
                User(
                    id="usr-admin-snap",
                    email="admin.snap@scholarpal.my",
                    full_name="Admin Snap",
                    role=UserRole.ADMINISTRATOR.value,
                    is_active=True,
                    is_verified=True,
                ),
            ]
        )
        await db.commit()

    admin_token = create_access_token(subject="usr-admin-snap", role=UserRole.ADMINISTRATOR.value)
    detail_url = (
        "https://www.yayasankhazanah.com.my/scholarship-programmes/"
        "khazanah-global-scholarship-programme"
    )
    snapshot_text = "## Eligibility\n| Minimum CGPA | 3.50 |"

    service_headers = {"X-Ingestion-Token": settings.INGESTION_API_KEY}
    snap_resp = await async_client.post(
        "/api/v1/ingestion/retrievals",
        headers=service_headers,
        json={
            "source_id": "src-yayasan-khazanah",
            "url": detail_url,
            "status": "success",
            "http_status_code": 200,
            "cleaned_snapshot": snapshot_text,
        },
    )
    assert snap_resp.status_code == 201
    snap_body = snap_resp.json()
    assert snap_body["cleaned_snapshot"] == snapshot_text
    assert len(snap_body["content_hash"]) == 64

    empty_resp = await async_client.post(
        "/api/v1/ingestion/retrievals",
        headers=service_headers,
        json={
            "source_id": "src-yayasan-khazanah",
            "url": detail_url,
            "status": "success",
            "http_status_code": 200,
            "cleaned_snapshot": "   \n\t ",
        },
    )
    assert empty_resp.status_code == 201
    empty_body = empty_resp.json()
    assert empty_body["status"] == "failed"
    assert empty_body["cleaned_snapshot"] is None
    assert "Parsing failed" in empty_body["error"]

    history_resp = await async_client.get(
        "/api/v1/ingestion/retrievals",
        params={"source_id": "src-yayasan-khazanah", "status": "success"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert history_resp.status_code == 200
    assert history_resp.json()[0]["cleaned_snapshot"] == snapshot_text


def test_alembic_0005_retrieval_cleaned_snapshot_migration(tmp_path):
    from pathlib import Path

    from alembic.config import Config
    from sqlalchemy import create_engine, inspect

    from alembic import command

    backend_root = Path(__file__).resolve().parent.parent
    db_file = tmp_path / "mig0005.db"
    cfg = Config(str(backend_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_root / "alembic"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_file.as_posix()}")

    command.upgrade(cfg, "head")
    engine = create_engine(f"sqlite:///{db_file.as_posix()}")
    cols = {col["name"] for col in inspect(engine).get_columns("retrievals")}
    assert "cleaned_snapshot" in cols

    command.downgrade(cfg, "0004_terms_acceptance")
    cols_after = {col["name"] for col in inspect(engine).get_columns("retrievals")}
    assert "cleaned_snapshot" not in cols_after


@pytest.mark.asyncio
async def test_ingestion_endpoint_auth_hash_check_idempotency_and_e2e_version(
    async_client: AsyncClient,
    async_db,
):
    async with async_db() as db:
        db.add(
            Source(
                id="src-yayasan-khazanah",
                name="Yayasan Khazanah",
                base_url="https://www.yayasankhazanah.com.my",
                config={"spider_name": "yayasan_khazanah"},
                schedule="0 2 * * *",
                is_active=True,
            )
        )
        await db.commit()

    detail_url = (
        "https://www.yayasankhazanah.com.my/scholarship-programmes/"
        "khazanah-global-scholarship-programme"
    )
    snapshot = "# Khazanah Global Scholarship Programme\n\n2027 intake is now open."

    missing_token = await async_client.post(
        "/api/v1/ingestion/retrievals",
        json={
            "source_id": "src-yayasan-khazanah",
            "url": detail_url,
            "status": "success",
            "http_status_code": 200,
            "cleaned_snapshot": snapshot,
        },
    )
    assert missing_token.status_code == 401

    bad_token = await async_client.post(
        "/api/v1/ingestion/retrievals",
        headers={"X-Ingestion-Token": "wrong-token"},
        json={
            "source_id": "src-yayasan-khazanah",
            "url": detail_url,
            "status": "success",
            "http_status_code": 200,
            "cleaned_snapshot": snapshot,
        },
    )
    assert bad_token.status_code == 401

    service_headers = {"X-Ingestion-Token": settings.INGESTION_API_KEY}
    bad_hash = await async_client.post(
        "/api/v1/ingestion/retrievals",
        headers=service_headers,
        json={
            "source_id": "src-yayasan-khazanah",
            "url": detail_url,
            "status": "success",
            "http_status_code": 200,
            "cleaned_snapshot": snapshot,
            "content_hash": "0" * 64,
        },
    )
    assert bad_hash.status_code == 422

    payload = {
        "source_id": "src-yayasan-khazanah",
        "url": detail_url,
        "status": "success",
        "http_status_code": 200,
        "cleaned_snapshot": snapshot,
        "idempotency_key": "crawl-item-key-1",
        "title": "Khazanah Global Scholarship Programme",
        "programme_key": "khazanah-global-scholarship-programme",
    }
    first = await async_client.post(
        "/api/v1/ingestion/retrievals",
        headers=service_headers,
        json=payload,
    )
    assert first.status_code == 201
    replay = await async_client.post(
        "/api/v1/ingestion/retrievals",
        headers=service_headers,
        json=payload,
    )
    assert replay.status_code == 201
    assert replay.json()["id"] == first.json()["id"]

    async with async_db() as db:
        retrievals = list((await db.execute(select(Retrieval))).scalars().all())
        scholarships = list((await db.execute(select(Scholarship))).scalars().all())
        versions = list((await db.execute(select(ScholarshipVersion))).scalars().all())
        assert len(retrievals) == 1
        assert len(scholarships) == 1
        assert scholarships[0].programme_key == "khazanah-global-scholarship-programme"
        assert len(versions) == 1
        assert versions[0].application_cycle == "2027"
        assert versions[0].version_number == 1


@pytest.mark.asyncio
async def test_scheduler_multi_source_handles_partial_exception(async_db):
    async with async_db() as db:
        db.add_all(
            [
                Source(
                    id="src-fail-exc",
                    name="Failing Source",
                    base_url="https://fail.example.my",
                    config={"spider_name": "yayasan_khazanah"},
                    schedule="0 * * * *",
                    is_active=True,
                ),
                Source(
                    id="src-ok-sibling",
                    name="Healthy Source",
                    base_url="https://ok.example.my",
                    config={"spider_name": "yayasan_khazanah"},
                    schedule="0 * * * *",
                    is_active=True,
                ),
            ]
        )
        await db.commit()

    async def mixed_launcher(source: Source) -> CrawlLaunchResult:
        if source.id == "src-fail-exc":
            raise RuntimeError("Simulated launcher crash")
        return CrawlLaunchResult(exit_code=0)

    launched = await trigger_crawler_sync_job(
        session_factory=async_db,
        spider_launcher=mixed_launcher,
        available_spiders={"yayasan_khazanah"},
        now=datetime(2026, 12, 3, 12, 0, tzinfo=UTC),
    )
    assert launched == ["src-ok-sibling"]
    assert "src-fail-exc" not in _in_flight_sources
    assert "src-ok-sibling" not in _in_flight_sources


@pytest.mark.asyncio
async def test_audit_freshness_job_marks_failed_scholarships_uncertain(async_db):
    listing_url = "https://www.yayasankhazanah.com.my/scholarship-programmes"
    url_a = f"{listing_url}/programme-a"
    url_b = f"{listing_url}/programme-b"

    async with async_db() as db:
        db.add(
            Source(
                id="src-yayasan-khazanah",
                name="Yayasan Khazanah",
                base_url="https://www.yayasankhazanah.com.my",
                config={
                    "spider_name": "yayasan_khazanah",
                    "listing_url": listing_url,
                },
                schedule="0 2 * * *",
                is_active=True,
                last_retrieved_at=None,
            )
        )
        db.add_all(
            [
                Scholarship(
                    id="sch-a",
                    source_id="src-yayasan-khazanah",
                    title="Programme A",
                    provider="Yayasan Khazanah",
                    programme_key="programme-a",
                    official_portal_url=url_a,
                    status=ScholarshipStatus.OPEN.value,
                    freshness=FreshnessStatus.FRESH.value,
                ),
                Scholarship(
                    id="sch-b",
                    source_id="src-yayasan-khazanah",
                    title="Programme B",
                    provider="Yayasan Khazanah",
                    programme_key="programme-b",
                    official_portal_url=url_b,
                    status=ScholarshipStatus.OPEN.value,
                    freshness=FreshnessStatus.FRESH.value,
                ),
            ]
        )
        # Programme A latest retrieval failed; Programme B succeeded after an older fail.
        db.add_all(
            [
                Retrieval(
                    id="ret-list-fail",
                    source_id="src-yayasan-khazanah",
                    url=listing_url,
                    status="failed",
                    error="HTTP 503",
                    retrieved_at=datetime(2026, 12, 1, 2, 0, tzinfo=UTC),
                ),
                Retrieval(
                    id="ret-b-ok",
                    source_id="src-yayasan-khazanah",
                    url=url_b,
                    status="success",
                    http_status_code=200,
                    retrieved_at=datetime(2026, 12, 2, 2, 0, tzinfo=UTC),
                ),
                Retrieval(
                    id="ret-a-fail",
                    source_id="src-yayasan-khazanah",
                    url=url_a,
                    status="failed",
                    error="TimeoutError",
                    retrieved_at=datetime(2026, 12, 3, 2, 0, tzinfo=UTC),
                ),
            ]
        )
        await db.commit()

    marked = await audit_freshness_job(session_factory=async_db)
    assert marked == ["sch-a"]

    async with async_db() as db:
        sch_a = await db.get(Scholarship, "sch-a")
        sch_b = await db.get(Scholarship, "sch-b")
        assert sch_a is not None and sch_b is not None
        assert sch_a.freshness == FreshnessStatus.UNCERTAIN.value
        assert sch_a.status == ScholarshipStatus.OPEN.value
        assert sch_b.freshness == FreshnessStatus.FRESH.value


@pytest.mark.asyncio
async def test_audit_freshness_job_marks_overdue_scholarships_uncertain(async_db):
    assert (
        stale_verification_cutoff(
            "invalid cron",
            datetime(2026, 12, 3, 3, 0, tzinfo=UTC),
        )
        is None
    )

    listing_url = "https://www.yayasankhazanah.com.my/scholarship-programmes"
    async with async_db() as db:
        db.add(
            Source(
                id="src-yayasan-khazanah",
                name="Yayasan Khazanah",
                base_url="https://www.yayasankhazanah.com.my",
                config={"spider_name": "yayasan_khazanah", "listing_url": listing_url},
                schedule="0 2 * * *",
                is_active=True,
                last_retrieved_at=datetime(2026, 12, 2, 2, 5, tzinfo=UTC),
            )
        )
        db.add_all(
            [
                Scholarship(
                    id="sch-overdue",
                    source_id="src-yayasan-khazanah",
                    title="Overdue Programme",
                    provider="Yayasan Khazanah",
                    programme_key="overdue-programme",
                    official_portal_url=f"{listing_url}/overdue",
                    status=ScholarshipStatus.OPEN.value,
                    freshness=FreshnessStatus.FRESH.value,
                    last_verified_at=datetime(2026, 12, 1, 2, 0, tzinfo=UTC),
                ),
                Scholarship(
                    id="sch-recent",
                    source_id="src-yayasan-khazanah",
                    title="Recent Programme",
                    provider="Yayasan Khazanah",
                    programme_key="recent-programme",
                    official_portal_url=f"{listing_url}/recent",
                    status=ScholarshipStatus.OPEN.value,
                    freshness=FreshnessStatus.FRESH.value,
                    last_verified_at=datetime(2026, 12, 2, 2, 5, tzinfo=UTC),
                ),
            ]
        )
        await db.commit()

    # After 1 scheduled slot (Dec 2 10:00), neither has missed 2 runs yet
    early_marked = await audit_freshness_job(
        session_factory=async_db,
        now=datetime(2026, 12, 2, 10, 0, tzinfo=UTC),
    )
    assert early_marked == []

    # After Dec 3 02:00 passes without verification (Dec 3 03:00), Dec 1 record is overdue
    overdue_marked = await audit_freshness_job(
        session_factory=async_db,
        now=datetime(2026, 12, 3, 3, 0, tzinfo=UTC),
    )
    assert overdue_marked == ["sch-overdue"]

    async with async_db() as db:
        sch_overdue = await db.get(Scholarship, "sch-overdue")
        sch_recent = await db.get(Scholarship, "sch-recent")
        assert sch_overdue is not None and sch_recent is not None
        assert sch_overdue.freshness == FreshnessStatus.UNCERTAIN.value
        assert sch_overdue.status == ScholarshipStatus.OPEN.value
        assert sch_recent.freshness == FreshnessStatus.FRESH.value
