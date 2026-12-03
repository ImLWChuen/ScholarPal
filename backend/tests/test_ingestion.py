"""Tests for Phase 4 duplicate detection, claim retryability, and application cycles."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from alembic import command
from app.core.db import Base
from app.domain.extraction_review.models import ExtractionReview
from app.domain.scholarship_discovery.models import (
    Retrieval,
    RetrievalProcessingClaim,
    Scholarship,
    ScholarshipVersion,
    Source,
    VersionStatus,
)
from app.domain.scholarship_discovery.schemas import RetrievalIngestRequest, RetrievalStatus
from app.services.ingestion import (
    ExtractedProgrammeCandidate,
    compute_content_hash,
    extract_application_cycle,
    ingestion_service,
)


async def _seed_khazanah_source(async_db) -> None:
    async with async_db() as db:
        db.add(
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
            )
        )
        await db.commit()


def test_compute_content_hash_and_extract_application_cycle():
    h1 = compute_content_hash("Line 1  \r\n\r\n\r\nLine 2")
    h2 = compute_content_hash("Line 1\n\nLine 2")
    assert h1 == h2

    h_pdf_a = compute_content_hash("Programme text", attachment_texts=["PDF checklist v1"])
    h_pdf_b = compute_content_hash("Programme text", attachment_texts=["PDF checklist v2"])
    assert h_pdf_a != h_pdf_b

    assert extract_application_cycle("Applications open for 2027 intake.") == "2027"
    assert extract_application_cycle("Session: 2026 / 2027 intake") == "2026/2027"
    assert extract_application_cycle("In March / April, yearly") is None
    assert extract_application_cycle("yearly", explicit_cycle="TBD") is None
    assert extract_application_cycle("yearly", explicit_cycle="2027") == "2027"


@pytest.mark.asyncio
async def test_completion_check_repeat_revision_and_new_cycle(async_db):
    """
    Phase 4 completion check:
    1. Unchanged repeat -> 2 retrieval records, processed once.
    2. Revised deadline for same intake -> same scholarship & cycle, version_number=2.
    3. New intake -> same scholarship, new application_cycle with version_number=1.
    """
    await _seed_khazanah_source(async_db)
    detail_url = (
        "https://www.yayasankhazanah.com.my/scholarship-programmes/"
        "khazanah-global-scholarship-programme"
    )
    snapshot_v1 = (
        "# Khazanah Global Scholarship Programme\n\n"
        "2026 intake closing date: 31 March 2026.\n"
        "Minimum CGPA 3.50."
    )
    snapshot_v2_revised = (
        "# Khazanah Global Scholarship Programme\n\n"
        "2026 intake closing date: 30 April 2026.\n"
        "Minimum CGPA 3.50."
    )
    snapshot_2027 = (
        "# Khazanah Global Scholarship Programme\n\n"
        "2027 intake closing date: 31 March 2027.\n"
        "Minimum CGPA 3.50."
    )

    async with async_db() as db:
        ret1 = await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-yayasan-khazanah",
                url=detail_url,
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot=snapshot_v1,
            ),
        )
        res1 = await ingestion_service.process_retrieval(
            db,
            ret1.id,
            programmes=[
                ExtractedProgrammeCandidate(
                    title="Khazanah Global Scholarship Programme",
                    provider="Yayasan Khazanah",
                    official_portal_url=detail_url,
                    programme_key="khazanah-global-scholarship-programme",
                    application_cycle="2026",
                    deadline=datetime(2026, 3, 31, 23, 59, tzinfo=UTC),
                )
            ],
        )
        assert res1.claim_status == "processed"
        assert len(res1.created_versions) == 1
        assert res1.created_versions[0].application_cycle == "2026"
        assert res1.created_versions[0].version_number == 1

        # 1. Unchanged repeat crawl
        ret2 = await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-yayasan-khazanah",
                url=detail_url,
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot=snapshot_v1,
            ),
        )
        res2 = await ingestion_service.process_retrieval(db, ret2.id)
        assert res2.claim_status == "duplicate_skipped"
        assert res2.created_versions == []

        # 2. Revised closing date for same 2026 intake
        ret3 = await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-yayasan-khazanah",
                url=detail_url,
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot=snapshot_v2_revised,
            ),
        )
        res3 = await ingestion_service.process_retrieval(
            db,
            ret3.id,
            programmes=[
                ExtractedProgrammeCandidate(
                    title="Khazanah Global Scholarship Programme",
                    provider="Yayasan Khazanah",
                    official_portal_url=detail_url,
                    programme_key="khazanah-global-scholarship-programme",
                    application_cycle="2026",
                    deadline=datetime(2026, 4, 30, 23, 59, tzinfo=UTC),
                )
            ],
        )
        assert res3.claim_status == "processed"
        assert len(res3.created_versions) == 1
        assert res3.created_versions[0].scholarship_id == res1.created_versions[0].scholarship_id
        assert res3.created_versions[0].application_cycle == "2026"
        assert res3.created_versions[0].version_number == 2
        assert res3.created_versions[0].status == VersionStatus.DRAFT.value

        # 3. New 2027 intake
        ret4 = await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-yayasan-khazanah",
                url=detail_url,
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot=snapshot_2027,
            ),
        )
        res4 = await ingestion_service.process_retrieval(
            db,
            ret4.id,
            programmes=[
                ExtractedProgrammeCandidate(
                    title="Khazanah Global Scholarship Programme",
                    provider="Yayasan Khazanah",
                    official_portal_url=detail_url,
                    programme_key="khazanah-global-scholarship-programme",
                    deadline=datetime(2027, 3, 31, 23, 59, tzinfo=UTC),
                )
            ],
        )
        assert res4.claim_status == "processed"
        assert len(res4.created_versions) == 1
        assert res4.created_versions[0].scholarship_id == res1.created_versions[0].scholarship_id
        assert res4.created_versions[0].application_cycle == "2027"
        assert res4.created_versions[0].version_number == 1

        # Verify database state
        retrievals = (await db.execute(select(Retrieval))).scalars().all()
        scholarships = (await db.execute(select(Scholarship))).scalars().all()
        versions = (
            (
                await db.execute(
                    select(ScholarshipVersion).order_by(
                        ScholarshipVersion.application_cycle.asc(),
                        ScholarshipVersion.version_number.asc(),
                    )
                )
            )
            .scalars()
            .all()
        )

        assert len(retrievals) == 4
        assert len(scholarships) == 1
        assert [(v.application_cycle, v.version_number) for v in versions] == [
            ("2026", 1),
            ("2026", 2),
            ("2027", 1),
        ]


@pytest.mark.asyncio
async def test_shared_url_keeps_separate_programmes_and_missing_cycle_needs_clarification(async_db):
    async with async_db() as db:
        db.add(
            Source(
                id="src-bank-negara-malaysia",
                name="Bank Negara Malaysia",
                base_url="https://www.bnm.gov.my",
                config={"spider_name": "bnm"},
                schedule="0 4 * * *",
                is_active=True,
            )
        )
        await db.commit()

    shared_url = "https://www.bnm.gov.my/careers/scholarships"
    shared_snapshot = (
        "# BNM Scholarships\n"
        "## Kijang Pre-University\nFor SPM leavers (2027 intake).\n"
        "## Kijang Undergraduate\nFor university students (dates announced yearly)."
    )

    async with async_db() as db:
        ret = await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-bank-negara-malaysia",
                url=shared_url,
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot=shared_snapshot,
            ),
        )
        result = await ingestion_service.process_retrieval(
            db,
            ret.id,
            programmes=[
                ExtractedProgrammeCandidate(
                    title="BNM Kijang Pre-University Scholarship",
                    provider="Bank Negara Malaysia",
                    official_portal_url=shared_url,
                    programme_key="bnm-kijang-preu",
                    application_cycle="2027",
                    section_text="For SPM leavers (2027 intake).",
                ),
                ExtractedProgrammeCandidate(
                    title="BNM Kijang Undergraduate Scholarship",
                    provider="Bank Negara Malaysia",
                    official_portal_url=shared_url,
                    programme_key="bnm-kijang-undergraduate",
                    application_cycle=None,
                    section_text="For university students (dates announced yearly).",
                ),
            ],
        )

        assert len(result.created_versions) == 1
        assert result.created_versions[0].application_cycle == "2027"
        assert len(result.clarifications) == 1
        assert result.clarifications[0].review_status == "needs_clarification"

        scholarships = (await db.execute(select(Scholarship))).scalars().all()
        assert len(scholarships) == 2
        assert {s.programme_key for s in scholarships} == {
            "bnm-kijang-preu",
            "bnm-kijang-undergraduate",
        }

    # Verify missing cycle without any year text routes to ExtractionReview (no invented year)
    await _seed_khazanah_source(async_db)
    khazanah_url = (
        "https://www.yayasankhazanah.com.my/scholarship-programmes/"
        "khazanah-global-scholarship-programme"
    )
    async with async_db() as db:
        ret_unclear = await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-yayasan-khazanah",
                url=khazanah_url,
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot="## Khazanah Global\nApplication Cycle: In March / April, yearly.",
            ),
        )
        res_unclear = await ingestion_service.process_retrieval(db, ret_unclear.id)
        assert res_unclear.created_versions == []
        assert len(res_unclear.clarifications) == 1
        assert res_unclear.clarifications[0].review_status == "needs_clarification"
        assert (
            res_unclear.clarifications[0].extracted_data["clarification_reason"]
            == "application_cycle_missing"
        )

        reviews = (await db.execute(select(ExtractionReview))).scalars().all()
        assert len(reviews) == 2


@pytest.mark.asyncio
async def test_concurrent_claims_and_interrupted_processing_retryability(async_db, tmp_path: Path):
    # Use a file-backed async SQLite DB so each concurrent worker gets an isolated connection
    concurrent_db_path = tmp_path / "concurrent_claims.db"
    concurrent_engine = create_async_engine(
        f"sqlite+aiosqlite:///{concurrent_db_path.as_posix()}",
        connect_args={"timeout": 30},
    )
    async with concurrent_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    concurrent_session_factory = async_sessionmaker(
        bind=concurrent_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )

    url = (
        "https://www.yayasankhazanah.com.my/scholarship-programmes/"
        "khazanah-global-scholarship-programme"
    )
    snapshot = "# Khazanah Global\n\n2027 intake. Minimum CGPA 3.50."

    try:
        async with concurrent_session_factory() as db:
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
            ret = await ingestion_service.record_retrieval(
                db,
                RetrievalIngestRequest(
                    source_id="src-yayasan-khazanah",
                    url=url,
                    status=RetrievalStatus.SUCCESS,
                    http_status_code=200,
                    cleaned_snapshot=snapshot,
                ),
            )
            ret_id = ret.id

        async def worker_run():
            async with concurrent_session_factory() as session:
                return await ingestion_service.process_retrieval(session, ret_id)

        res_a, res_b = await asyncio.gather(worker_run(), worker_run())
        statuses = sorted([res_a.claim_status, res_b.claim_status])
        assert statuses == ["duplicate_skipped", "processed"]
    finally:
        await concurrent_engine.dispose()

    # Simulate an interrupted/crashed claim left with processed_at=None
    await _seed_khazanah_source(async_db)
    stale_url = (
        "https://www.yayasankhazanah.com.my/scholarship-programmes/"
        "khazanah-watan-scholarship-programme"
    )
    stale_snapshot = "# Khazanah Watan\n\n2027 intake. Minimum CGPA 3.50."
    stale_hash = compute_content_hash(stale_snapshot)

    async with async_db() as db:
        ret_stale = await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-yayasan-khazanah",
                url=stale_url,
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot=stale_snapshot,
                content_hash=stale_hash,
            ),
        )
        db.add(
            RetrievalProcessingClaim(
                id="clm-interrupted",
                source_id="src-yayasan-khazanah",
                url=stale_url,
                content_hash=stale_hash,
                claimed_at=datetime.now(UTC) - timedelta(minutes=10),
                processed_at=None,
            )
        )
        await db.commit()

        retried = await ingestion_service.process_retrieval(db, ret_stale.id)
        assert retried.claim_status == "processed"
        assert len(retried.created_versions) == 1

        claim_row = await db.get(RetrievalProcessingClaim, "clm-interrupted")
        assert claim_row is not None
        assert claim_row.processed_at is not None


def test_alembic_0006_scholarship_programme_key_migration(tmp_path: Path):
    backend_root = Path(__file__).resolve().parent.parent
    db_file = tmp_path / "mig0006.db"
    cfg = Config(str(backend_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_root / "alembic"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_file.as_posix()}")

    command.upgrade(cfg, "head")
    engine = create_engine(f"sqlite:///{db_file.as_posix()}")
    cols = {col["name"] for col in inspect(engine).get_columns("scholarships")}
    assert "programme_key" in cols

    command.downgrade(cfg, "0005_retrieval_cleaned_snapshot")
    cols_after = {col["name"] for col in inspect(engine).get_columns("scholarships")}
    assert "programme_key" not in cols_after
