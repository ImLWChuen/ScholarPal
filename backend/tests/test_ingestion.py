"""Tests for Phase 4 duplicate detection, claim retryability, and application cycles."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from alembic import command
from app.clients.llm.client import LLMClient, LLMExtractionError
from app.core.db import Base
from app.core.security import create_access_token
from app.domain.eligibility_impact.models import Requirement
from app.domain.extraction_review.models import EvidenceCheck, ExtractionReview, RequiredDocument
from app.domain.extraction_review.schemas import StructuredScholarshipExtraction
from app.domain.profile_preparation.models import User
from app.domain.scholarship_discovery.models import (
    Retrieval,
    RetrievalProcessingClaim,
    Scholarship,
    ScholarshipVersion,
    Source,
    VersionStatus,
)
from app.domain.scholarship_discovery.schemas import RetrievalIngestRequest, RetrievalStatus
from app.domain.shared_enums import FreshnessStatus, ScholarshipStatus, UserRole
from app.repositories.retrieval_repository import ClaimLostError, retrieval_repository
from app.services.ingestion import (
    ExtractedProgrammeCandidate,
    compute_content_hash,
    extract_application_cycle,
    ingestion_service,
)


async def _seed_khazanah_source(async_db, *, include_admin: bool = False) -> None:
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
        if include_admin:
            db.add(
                User(
                    id="usr-admin-1",
                    email="admin1@scholarpal.my",
                    full_name="Admin One",
                    role=UserRole.ADMINISTRATOR.value,
                    is_active=True,
                    is_verified=True,
                )
            )
        await db.commit()


@pytest.mark.parametrize("outage", [False, True])
async def test_scrapy_extraction_duplicate_and_outage(async_db, outage):
    await _seed_khazanah_source(async_db)
    quote = "Minimum CGPA 3.50"
    payload = RetrievalIngestRequest(
        source_id="src-yayasan-khazanah",
        url="https://example.test/global",
        status="success",
        title="Global award",
        cleaned_snapshot=f"Global award, 2027 intake. {quote}.",
    )
    client = AsyncMock(spec=LLMClient)
    if outage:
        client.extract_structured.side_effect = LLMExtractionError("provider unavailable")
    else:
        client.extract_structured.return_value = StructuredScholarshipExtraction(
            title="Global award",
            provider="Foundation",
            application_cycle="2027",
            requirements=[
                {"type": "academic_cgpa", "operator": "gte", "value": 3.5, "source_excerpt": quote}
            ],
            required_documents=[{"name": "Transcript"}],
        )
    async with async_db() as db:
        retrieval, first = await ingestion_service.ingest_and_process_retrieval(
            db, payload, llm_client=client
        )
        assert retrieval.cleaned_snapshot == payload.cleaned_snapshot
        assert len(first.created_versions) == 1
        _, second = await ingestion_service.ingest_and_process_retrieval(
            db, payload, llm_client=client
        )
        assert second.claim_status == "duplicate_skipped"
        (version,) = (await db.scalars(select(ScholarshipVersion))).all()
        assert version.status == "draft"
        for model in (Requirement, RequiredDocument, EvidenceCheck):
            rows = (await db.scalars(select(model))).all()
            assert len(rows) == int(not outage)
            assert all(row.scholarship_version_id == version.id for row in rows)
        client.extract_structured.assert_awaited_once()


def test_compute_content_hash_and_extract_application_cycle():
    h1 = compute_content_hash("Line 1  \r\n\r\n\r\nLine 2")
    h2 = compute_content_hash("Line 1\n\nLine 2")
    assert h1 == h2

    h_pdf_a = compute_content_hash("Programme text", attachment_texts=["PDF checklist v1"])
    h_pdf_b = compute_content_hash("Programme text", attachment_texts=["PDF checklist v2"])
    assert h_pdf_a != h_pdf_b

    assert extract_application_cycle("Applications open for 2027 intake.") == "2027"
    assert extract_application_cycle("Session: 2026 / 2027 intake") == "2026/2027"
    assert extract_application_cycle("Apply for the 2027 entry.") == "2027"
    assert extract_application_cycle("In March / April, yearly") == "Annual: March/April"
    assert (
        extract_application_cycle(
            "Application Cycle\nIn March / April, yearly\n"
            "(for Foundation / A-Level studies)\nIn June, yearly\n(for Undergraduate studies)"
        )
        == "Annual: March/April (Foundation/A-Level), June (Undergraduate)"
    )
    assert extract_application_cycle("dates announced yearly") is None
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
    await _seed_khazanah_source(async_db, include_admin=True)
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

    # Verify recurring annual cycle creates a draft version with a non-blocking warning
    # instead of hard-failing, while never inventing a calendar year or closing date.
    await _seed_khazanah_source(async_db)
    khazanah_url = (
        "https://www.yayasankhazanah.com.my/scholarship-programmes/"
        "khazanah-global-scholarship-programme"
    )
    async with async_db() as db:
        ret_recurring = await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-yayasan-khazanah",
                url=khazanah_url,
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot="## Khazanah Global\nApplication Cycle: In March / April, yearly.",
            ),
        )
        res_recurring = await ingestion_service.process_retrieval(db, ret_recurring.id)
        assert len(res_recurring.created_versions) == 1
        assert res_recurring.created_versions[0].application_cycle == "Annual: March/April"
        assert res_recurring.created_versions[0].deadline is None
        assert len(res_recurring.clarifications) == 1
        assert res_recurring.clarifications[0].review_status == "needs_clarification"
        assert (
            res_recurring.clarifications[0].extracted_data["clarification_reason"]
            == "exact_deadline_unconfirmed"
        )
        assert (
            res_recurring.clarifications[0].extracted_data["scholarship_version_id"]
            == res_recurring.created_versions[0].id
        )

        # Verify truly unspecified cycle (no year or recurring month) still routes to clarification
        ret_unclear = await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-yayasan-khazanah",
                url="https://www.yayasankhazanah.com.my/scholarship-programmes/other-award",
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot="## Other Award\nDates will be announced on the portal.",
            ),
        )
        res_unclear = await ingestion_service.process_retrieval(db, ret_unclear.id)
        assert res_unclear.created_versions == []
        assert len(res_unclear.clarifications) == 1
        assert (
            res_unclear.clarifications[0].extracted_data["clarification_reason"]
            == "application_cycle_missing"
        )

        reviews = (await db.execute(select(ExtractionReview))).scalars().all()
        assert len(reviews) == 3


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


def test_extract_application_cycle_disambiguation_and_closed_filtering():
    assert (
        extract_application_cycle(
            "Application for 2026 Intake is now closed. 2027 Intake is open until March 2027."
        )
        == "2027"
    )
    assert (
        extract_application_cycle("Permohonan sesi 2025/2026 ditutup. Sesi 2026/2027 kini dibuka.")
        == "2026/2027"
    )
    assert extract_application_cycle("2025 intake is closed.") is None
    assert extract_application_cycle("2026 intake for diploma and 2027 intake for degree.") is None


@pytest.mark.asyncio
async def test_stale_lease_rejected_and_release_preserves_reclaimed_claim(async_db):
    await _seed_khazanah_source(async_db)
    detail_url = (
        "https://www.yayasankhazanah.com.my/scholarship-programmes/"
        "khazanah-global-scholarship-programme"
    )
    digest = compute_content_hash("# Global\n\n2027 intake")

    async with async_db() as db:
        claim_one, acquired_one = await retrieval_repository.try_acquire_claim(
            db,
            source_id="src-yayasan-khazanah",
            url=detail_url,
            content_hash=digest,
        )
        assert acquired_one is True
        assert claim_one is not None
        lease_one = claim_one.claimed_at

        # Backdate lease_one slightly so lease_two gets a strictly newer claimed_at timestamp
        claim_one.claimed_at = lease_one - timedelta(minutes=10)
        await db.commit()
        stale_lease = claim_one.claimed_at

        claim_two, acquired_two = await retrieval_repository.try_acquire_claim(
            db,
            source_id="src-yayasan-khazanah",
            url=detail_url,
            content_hash=digest,
            stale_after_seconds=0,
        )
        assert acquired_two is True
        assert claim_two is not None
        lease_two = claim_two.claimed_at
        assert lease_two != stale_lease

        with pytest.raises(ClaimLostError):
            await retrieval_repository.mark_claim_processed(
                db,
                claim_two.id,
                expected_claimed_at=stale_lease,
            )

        await retrieval_repository.release_unfinished_claim(
            db,
            claim_two.id,
            expected_claimed_at=stale_lease,
        )
        reloaded = await db.get(RetrievalProcessingClaim, claim_two.id)
        assert reloaded is not None
        assert reloaded.processed_at is None

        await retrieval_repository.mark_claim_processed(
            db,
            claim_two.id,
            expected_claimed_at=lease_two,
        )
        await db.commit()
        final_row = await db.get(RetrievalProcessingClaim, claim_two.id)
        assert final_row is not None
        assert final_row.processed_at is not None


@pytest.mark.asyncio
async def test_legacy_unkeyed_scholarship_not_adopted_on_title_mismatch(async_db):
    await _seed_khazanah_source(async_db)
    shared_url = "https://www.yayasankhazanah.com.my/scholarship-programmes/portal"

    async with async_db() as db:
        legacy = Scholarship(
            id="sch-legacy-unkeyed",
            source_id="src-yayasan-khazanah",
            title="Legacy Fund",
            provider="Yayasan Khazanah",
            programme_key=None,
            official_portal_url=shared_url,
            status="open",
            freshness="fresh",
        )
        db.add(legacy)
        await db.commit()

        ret = await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-yayasan-khazanah",
                url=shared_url,
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot="# Different Programme\n\n2027 intake is open.",
            ),
        )
        res = await ingestion_service.process_retrieval(
            db,
            ret.id,
            programmes=[
                ExtractedProgrammeCandidate(
                    title="Different Programme",
                    provider="Yayasan Khazanah",
                    official_portal_url=shared_url,
                    programme_key="different-programme",
                    application_cycle="2027",
                )
            ],
        )
        assert len(res.created_versions) == 1
        assert res.created_versions[0].scholarship_id != "sch-legacy-unkeyed"

        legacy_after = await db.get(Scholarship, "sch-legacy-unkeyed")
        assert legacy_after is not None
        assert legacy_after.programme_key is None


@pytest.mark.asyncio
async def test_shared_page_requires_section_cycle_and_serializes_concurrent_versions(
    async_db,
    tmp_path: Path,
):
    await _seed_khazanah_source(async_db)
    portal_url = "https://www.yayasankhazanah.com.my/scholarship-programmes"
    async with async_db() as db:
        ret = await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-yayasan-khazanah",
                url=portal_url,
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot="2027 intake open for Programme Alpha only.",
            ),
        )
        res = await ingestion_service.process_retrieval(
            db,
            ret.id,
            programmes=[
                ExtractedProgrammeCandidate(
                    title="Programme Alpha",
                    provider="Yayasan Khazanah",
                    official_portal_url=portal_url,
                    programme_key="programme-alpha",
                    section_text="Programme Alpha: 2027 intake open.",
                ),
                ExtractedProgrammeCandidate(
                    title="Programme Beta",
                    provider="Yayasan Khazanah",
                    official_portal_url=portal_url,
                    programme_key="programme-beta",
                    section_text=None,
                    application_cycle=None,
                ),
            ],
        )
        assert len(res.created_versions) == 1
        assert res.created_versions[0].title == "Programme Alpha"
        assert len(res.clarifications) == 1
        assert res.clarifications[0].extracted_data["title"] == "Programme Beta"

    # Verify concurrent version allocation across two independent DB sessions
    db_file = tmp_path / "concurrent_versions.db"
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{db_file.as_posix()}",
        connect_args={"timeout": 30},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )

    try:
        async with session_factory() as db:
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
            db.add(
                Scholarship(
                    id="sch-concurrent",
                    source_id="src-yayasan-khazanah",
                    title="Concurrent Programme",
                    provider="Yayasan Khazanah",
                    programme_key="concurrent-programme",
                    official_portal_url=f"{portal_url}/concurrent",
                    status="open",
                    freshness="fresh",
                )
            )
            r1 = Retrieval(
                id="ret-c1",
                source_id="src-yayasan-khazanah",
                url=f"{portal_url}/concurrent",
                status=RetrievalStatus.SUCCESS.value,
                cleaned_snapshot="Snapshot 1 - 2027 intake",
                content_hash=compute_content_hash("Snapshot 1 - 2027 intake"),
            )
            r2 = Retrieval(
                id="ret-c2",
                source_id="src-yayasan-khazanah",
                url=f"{portal_url}/concurrent",
                status=RetrievalStatus.SUCCESS.value,
                cleaned_snapshot="Snapshot 2 - 2027 intake",
                content_hash=compute_content_hash("Snapshot 2 - 2027 intake"),
            )
            db.add_all([r1, r2])
            await db.commit()

        async def allocate_worker(ret_id: str) -> int:
            async with session_factory() as session:
                ver = await retrieval_repository.create_next_version(
                    session,
                    scholarship_id="sch-concurrent",
                    retrieval_id=ret_id,
                    application_cycle="2027",
                    title="Concurrent Programme",
                    description=None,
                    coverage_details=None,
                    deadline=None,
                    raw_extracted_data=None,
                )
                await session.commit()
                return ver.version_number

        v1, v2 = await asyncio.gather(allocate_worker("ret-c1"), allocate_worker("ret-c2"))
        assert sorted([v1, v2]) == [1, 2]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_phase5_completion_check_timeout_preserves_approved_and_changed_page_creates_draft(
    async_db,
):
    """
    Phase 5 completion check:
    1. Start with an approved scholarship.
    2. Simulate a timeout -> preserves approved record/status and marks freshness uncertain.
    3. Supply a changed deadline -> creates a draft while approved deadline remains student-facing.
    """
    await _seed_khazanah_source(async_db, include_admin=True)
    detail_url = (
        "https://www.yayasankhazanah.com.my/scholarship-programmes/"
        "khazanah-global-scholarship-programme"
    )
    approved_deadline = datetime(2026, 3, 31, 23, 59, tzinfo=UTC)
    changed_deadline = datetime(2026, 4, 30, 23, 59, tzinfo=UTC)

    async with async_db() as db:
        ret_initial = await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-yayasan-khazanah",
                url=detail_url,
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot="# Khazanah Global\n\n2026 intake. Deadline: 31 March 2026.",
                retrieved_at=datetime(2026, 12, 1, 2, 0, tzinfo=UTC),
            ),
        )
        res_initial = await ingestion_service.process_retrieval(
            db,
            ret_initial.id,
            programmes=[
                ExtractedProgrammeCandidate(
                    title="Khazanah Global Scholarship Programme",
                    provider="Yayasan Khazanah",
                    official_portal_url=detail_url,
                    programme_key="khazanah-global-scholarship-programme",
                    application_cycle="2026",
                    deadline=approved_deadline,
                )
            ],
        )
        v1 = res_initial.created_versions[0]
        v1.status = VersionStatus.APPROVED.value
        v1.approved_by = "usr-admin-1"
        v1.approved_at = datetime(2026, 12, 1, 3, 0, tzinfo=UTC)
        await db.commit()
        scholarship_id = v1.scholarship_id

        # Simulate timeout retrieval failure (Rule 4)
        await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-yayasan-khazanah",
                url=detail_url,
                status=RetrievalStatus.FAILED,
                error="TimeoutError: Request timed out after 15s",
                retrieved_at=datetime(2026, 12, 2, 2, 0, tzinfo=UTC),
            ),
        )
        sch_after_timeout = await db.get(Scholarship, scholarship_id)
        assert sch_after_timeout is not None
        assert sch_after_timeout.freshness == FreshnessStatus.UNCERTAIN.value
        assert sch_after_timeout.status == ScholarshipStatus.OPEN.value
        assert sch_after_timeout.deadline == approved_deadline.replace(tzinfo=None)

        # Supply page with a changed deadline
        ret_changed = await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-yayasan-khazanah",
                url=detail_url,
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot="# Khazanah Global\n\n2026 intake. Deadline: 30 April 2026.",
                retrieved_at=datetime(2026, 12, 3, 2, 0, tzinfo=UTC),
            ),
        )
        res_changed = await ingestion_service.process_retrieval(
            db,
            ret_changed.id,
            programmes=[
                ExtractedProgrammeCandidate(
                    title="Khazanah Global Scholarship Programme",
                    provider="Yayasan Khazanah",
                    official_portal_url=detail_url,
                    programme_key="khazanah-global-scholarship-programme",
                    application_cycle="2026",
                    deadline=changed_deadline,
                )
            ],
        )
        assert res_changed.claim_status == "processed"
        assert len(res_changed.created_versions) == 1
        draft_v2 = res_changed.created_versions[0]
        assert draft_v2.version_number == 2
        assert draft_v2.status == VersionStatus.DRAFT.value
        assert draft_v2.deadline == changed_deadline.replace(tzinfo=None)

        # Approved version and student-facing deadline stay preserved; unapproved diff stays
        # uncertain.
        latest_approved = await retrieval_repository.get_latest_approved_version(db, scholarship_id)
        assert latest_approved is not None
        assert latest_approved.id == v1.id
        assert latest_approved.deadline == approved_deadline.replace(tzinfo=None)

        await db.refresh(sch_after_timeout)
        assert sch_after_timeout.deadline == approved_deadline.replace(tzinfo=None)
        assert sch_after_timeout.freshness == FreshnessStatus.UNCERTAIN.value


@pytest.mark.asyncio
async def test_phase5_matching_recovery_restores_freshness_and_whitespace_skips_draft(async_db):
    await _seed_khazanah_source(async_db, include_admin=True)
    detail_url = (
        "https://www.yayasankhazanah.com.my/scholarship-programmes/"
        "khazanah-watan-scholarship-programme"
    )
    t1 = datetime(2026, 12, 1, 2, 0, tzinfo=UTC)
    t2 = datetime(2026, 12, 2, 2, 0, tzinfo=UTC)
    t3 = datetime(2026, 12, 3, 2, 0, tzinfo=UTC)

    async with async_db() as db:
        ret1 = await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-yayasan-khazanah",
                url=detail_url,
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot="# Khazanah Watan\n\n2027 intake.\nMinimum CGPA 3.50.",
                retrieved_at=t1,
            ),
        )
        res1 = await ingestion_service.process_retrieval(
            db,
            ret1.id,
            programmes=[
                ExtractedProgrammeCandidate(
                    title="Khazanah Watan Scholarship Programme",
                    provider="Yayasan Khazanah",
                    official_portal_url=detail_url,
                    programme_key="khazanah-watan-scholarship-programme",
                    application_cycle="2027",
                )
            ],
        )
        approved_v1 = res1.created_versions[0]
        approved_v1.status = VersionStatus.APPROVED.value
        approved_v1.approved_by = "usr-admin-1"
        approved_v1.approved_at = t1
        await db.commit()
        scholarship_id = approved_v1.scholarship_id

        # Simulate lost page structure (empty/menu-only snapshot treated as failed)
        await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-yayasan-khazanah",
                url=detail_url,
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot="   \n\t ",
                retrieved_at=t2,
            ),
        )
        sch = await db.get(Scholarship, scholarship_id)
        assert sch is not None
        assert sch.freshness == FreshnessStatus.UNCERTAIN.value

        # Later crawl succeeds with whitespace-only differences matching approved content
        ret3 = await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-yayasan-khazanah",
                url=detail_url,
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot=(
                    "# Khazanah Watan  \r\n\r\n\r\n2027 intake.\r\nMinimum CGPA 3.50.  "
                ),
                retrieved_at=t3,
            ),
        )
        res3 = await ingestion_service.process_retrieval(db, ret3.id)
        assert res3.claim_status == "duplicate_skipped"
        assert res3.created_versions == []

        await db.refresh(sch)
        assert sch.freshness == FreshnessStatus.FRESH.value
        assert sch.last_verified_at == t3.replace(tzinfo=None)


@pytest.mark.asyncio
async def test_pr22_failed_idempotent_replay_and_provenance_recovery(async_db):
    await _seed_khazanah_source(async_db, include_admin=True)
    listing_url = "https://www.yayasankhazanah.com.my/scholarship-programmes"
    apply_url = "https://apply.yayasankhazanah.com.my/apply-global"
    t1 = datetime(2026, 12, 1, 2, 0, tzinfo=UTC)
    t2 = datetime(2026, 12, 2, 2, 0, tzinfo=UTC)
    t3 = datetime(2026, 12, 3, 2, 0, tzinfo=UTC)
    listing_snapshot = "# Yayasan Programmes\n\n2027 intake open."
    listing_hash = compute_content_hash(listing_snapshot)

    async with async_db() as db:
        source = await db.get(Source, "src-yayasan-khazanah")
        assert source is not None
        source.config = {"spider_name": "yayasan_khazanah", "listing_url": listing_url}
        await db.commit()

        ret1 = await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-yayasan-khazanah",
                url=listing_url,
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot=listing_snapshot,
                retrieved_at=t1,
            ),
        )
        res1 = await ingestion_service.process_retrieval(
            db,
            ret1.id,
            programmes=[
                ExtractedProgrammeCandidate(
                    title="Khazanah Apply Link Programme",
                    provider="Yayasan Khazanah",
                    official_portal_url=apply_url,
                    programme_key="khazanah-apply-link",
                    application_cycle="2027",
                )
            ],
        )
        ver1 = res1.created_versions[0]
        ver1.status = VersionStatus.APPROVED.value
        ver1.approved_by = "usr-admin-1"
        ver1.approved_at = t1
        await db.commit()
        sch_id = ver1.scholarship_id

        # Record a failed listing retrieval -> marks scholarship uncertain
        await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-yayasan-khazanah",
                url=listing_url,
                status=RetrievalStatus.FAILED,
                http_status_code=503,
                error="Upstream timeout",
                retrieved_at=t2,
                idempotency_key="fail-listing-t2",
            ),
        )
        sch = await db.get(Scholarship, sch_id)
        assert sch is not None
        assert sch.freshness == FreshnessStatus.UNCERTAIN.value

        # Replaying an older timestamped success MUST NOT clear uncertainty past t2 failure
        refreshed_old = await retrieval_repository.refresh_verified_scholarships(
            db,
            source_id="src-yayasan-khazanah",
            url=listing_url,
            content_hash=listing_hash,
            verified_at=t1,
        )
        assert refreshed_old == []
        await db.refresh(sch)
        assert sch.freshness == FreshnessStatus.UNCERTAIN.value

        # Newer listing crawl (t3 > t2) restores freshness via retrieval URL provenance
        ret3 = await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-yayasan-khazanah",
                url=listing_url,
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot=listing_snapshot,
                retrieved_at=t3,
            ),
        )
        res3 = await ingestion_service.process_retrieval(db, ret3.id)
        assert res3.claim_status == "duplicate_skipped"
        await db.refresh(sch)
        assert sch.freshness == FreshnessStatus.FRESH.value
        assert sch.last_verified_at == t3.replace(tzinfo=None)

        # Replaying an existing failed idempotent key keeps the scholarship uncertain
        sch.freshness = FreshnessStatus.FRESH.value
        await db.commit()
        await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-yayasan-khazanah",
                url=listing_url,
                status=RetrievalStatus.FAILED,
                http_status_code=503,
                error="Upstream timeout",
                retrieved_at=t2,
                idempotency_key="fail-listing-t2",
            ),
        )
        await db.refresh(sch)
        assert sch.freshness == FreshnessStatus.UNCERTAIN.value


@pytest.mark.asyncio
async def test_jpa_unreadable_pdf_attachment_flags_version_clarification(async_db):
    async with async_db() as db:
        db.add(
            Source(
                id="src-jpa-penajaan",
                name="JPA Penajaan (eSila)",
                base_url="https://penajaan.jpa.gov.my",
                config={
                    "spider_name": "jpa",
                    "listing_url": "https://penajaan.jpa.gov.my",
                },
                schedule="0 3 * * *",
                is_active=True,
            )
        )
        await db.commit()

        jpa_url = (
            "https://penajaan.jpa.gov.my/info-penajaan/latihan-sebelum-perkhidmatan/"
            "program-pelajar/program-penajaan-nasional-ppn.html"
        )
        pdf_url = "https://penajaan.jpa.gov.my/images/PDF/scan-ppn.pdf"
        snapshot = (
            "# Program Penajaan Nasional (PPN)\n\n"
            "2027 intake open for Malaysian SPM leavers.\n"
            "Minimum 9A+ in SPM."
        )
        ret, res = await ingestion_service.ingest_and_process_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-jpa-penajaan",
                url=jpa_url,
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot=snapshot,
                title="Program Penajaan Nasional (PPN)",
                programme_key="program-penajaan-nasional-ppn",
                attachment_urls=[pdf_url],
                attachment_warnings=[f"Unreadable PDF ({pdf_url}): scanned or image-only PDF"],
            ),
        )
        assert ret.status == RetrievalStatus.SUCCESS.value
        assert res is not None
        assert len(res.created_versions) == 1
        version = res.created_versions[0]
        assert version.application_cycle == "2027"
        assert len(res.clarifications) == 1
        pdf_review = res.clarifications[0]
        assert pdf_review.review_status == "needs_clarification"
        assert pdf_review.extracted_data["clarification_reason"] == "unreadable_pdf_attachment"
        assert pdf_review.extracted_data["scholarship_version_id"] == version.id
        assert pdf_review.extracted_data["attachment_urls"] == [pdf_url]

        # Repeat crawl with identical readable snapshot but a new warning:
        # creates NO duplicate draft version, but DOES record the new warning clarification.
        ret2, res2 = await ingestion_service.ingest_and_process_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-jpa-penajaan",
                url=jpa_url,
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot=snapshot,
                title="Program Penajaan Nasional (PPN)",
                programme_key="program-penajaan-nasional-ppn",
                attachment_urls=[pdf_url],
                attachment_warnings=[f"Failed to download PDF ({pdf_url}): HTTP 404 error"],
            ),
        )
        assert ret2.status == RetrievalStatus.SUCCESS.value
        assert res2 is not None
        assert res2.claim_status == "duplicate_skipped"
        assert res2.created_versions == []
        assert len(res2.clarifications) == 1
        assert res2.clarifications[0].extracted_data["scholarship_version_id"] == version.id
        assert "HTTP 404 error" in res2.clarifications[0].admin_notes

        # Legacy .html programme_key resolves existing row without creating duplicate Scholarship
        legacy_url = "https://penajaan.jpa.gov.my/info-penajaan/legacy-programme.html"
        legacy_sch = Scholarship(
            id="sch-legacy-html",
            source_id="src-jpa-penajaan",
            title="Legacy HTML Programme",
            provider="JPA Penajaan (eSila)",
            programme_key="legacy-programme.html",
            official_portal_url=legacy_url,
            status="open",
            freshness=FreshnessStatus.FRESH.value,
        )
        db.add(legacy_sch)
        await db.commit()

        matched = await retrieval_repository.find_scholarship(
            db,
            provider="JPA Penajaan (eSila)",
            programme_key="legacy-programme",
            official_portal_url=legacy_url,
            title="Legacy HTML Programme",
        )
        assert matched is not None
        assert matched.id == "sch-legacy-html"

        # Matching by source_id + programme_key bridges provider display-name variants
        seeded_alias = Scholarship(
            id="sch-jpa-provider-alias",
            source_id="src-jpa-penajaan",
            title="JPA Alias Programme",
            provider="Jabatan Perkhidmatan Awam (JPA)",
            programme_key="jpa-alias-programme",
            official_portal_url="https://penajaan.jpa.gov.my/alias.html",
            status="open",
            freshness=FreshnessStatus.FRESH.value,
        )
        db.add(seeded_alias)
        await db.commit()

        alias_match = await retrieval_repository.find_scholarship(
            db,
            provider="JPA Penajaan (eSila)",
            programme_key="jpa-alias-programme",
            official_portal_url="https://penajaan.jpa.gov.my/alias.html",
            title="JPA Alias Programme",
            source_id="src-jpa-penajaan",
        )
        assert alias_match is not None
        assert alias_match.id == "sch-jpa-provider-alias"

        # Ambiguous source_id + programme_key across multiple provider strings raises explicitly
        from app.repositories.retrieval_repository import AmbiguousScholarshipMatchError

        second_alias = Scholarship(
            id="sch-jpa-provider-alias-2",
            source_id="src-jpa-penajaan",
            title="JPA Alias Programme Duplicate",
            provider="JPA Legacy Display Name",
            programme_key="jpa-alias-programme",
            official_portal_url="https://penajaan.jpa.gov.my/alias.html",
            status="open",
            freshness=FreshnessStatus.FRESH.value,
        )
        db.add(second_alias)
        await db.commit()

        with pytest.raises(AmbiguousScholarshipMatchError):
            await retrieval_repository.find_scholarship(
                db,
                provider="JPA Penajaan (eSila)",
                programme_key="jpa-alias-programme",
                official_portal_url="https://penajaan.jpa.gov.my/alias.html",
                title="JPA Alias Programme",
                source_id="src-jpa-penajaan",
            )

        # Replaying an older snapshot (R1 -> V1) after a newer snapshot (R2 -> V2)
        # attaches the new PDF warning to V1, not V2.
        v2_snapshot = (
            "# Program Penajaan Nasional (PPN)\n\n"
            "2027 intake updated for Malaysian SPM leavers.\n"
            "Minimum 10A+ in SPM."
        )
        _, res_v2 = await ingestion_service.ingest_and_process_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-jpa-penajaan",
                url=jpa_url,
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot=v2_snapshot,
                title="Program Penajaan Nasional (PPN)",
                programme_key="program-penajaan-nasional-ppn",
            ),
        )
        assert res_v2 is not None and len(res_v2.created_versions) == 1
        version_v2 = res_v2.created_versions[0]
        assert version_v2.id != version.id

        _, replay_r1 = await ingestion_service.ingest_and_process_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-jpa-penajaan",
                url=jpa_url,
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot=snapshot,
                title="Program Penajaan Nasional (PPN)",
                programme_key="program-penajaan-nasional-ppn",
                attachment_urls=[pdf_url],
                attachment_warnings=[f"Failed to download PDF ({pdf_url}): HTTP 502 error"],
            ),
        )
        assert replay_r1 is not None and replay_r1.claim_status == "duplicate_skipped"
        assert len(replay_r1.clarifications) == 1
        assert replay_r1.clarifications[0].extracted_data["scholarship_version_id"] == version.id


@pytest.mark.asyncio
async def test_list_retrieval_sources_and_filter_history_by_source(async_db, async_client):
    await _seed_khazanah_source(async_db, include_admin=True)
    async with async_db() as db:
        db.add_all(
            [
                Source(
                    id="src-jpa-penajaan",
                    name="JPA Penajaan (eSila)",
                    base_url="https://penajaan.jpa.gov.my",
                    config={"spider_name": "jpa"},
                    schedule="0 3 * * *",
                    is_active=True,
                ),
                Source(
                    id="src-bnm",
                    name="Bank Negara Malaysia",
                    base_url="https://www.bnm.gov.my",
                    config={"spider_name": "bnm"},
                    schedule="0 4 * * *",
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
            ]
        )
        await db.commit()

        await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-yayasan-khazanah",
                url="https://www.yayasankhazanah.com.my/scholarship-programmes/global",
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot="Khazanah Global 2027 intake.",
                retrieved_at=datetime(2026, 12, 6, 8, 0, tzinfo=UTC),
            ),
        )
        await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-jpa-penajaan",
                url="https://penajaan.jpa.gov.my/program-pelajar/ppn.html",
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot="JPA PPN 2027 intake.",
                retrieved_at=datetime(2026, 12, 6, 9, 0, tzinfo=UTC),
            ),
        )
        await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-jpa-penajaan",
                url="https://penajaan.jpa.gov.my/program-pelajar/broken.html",
                status=RetrievalStatus.FAILED,
                http_status_code=500,
                error="HTTP 500 error",
                retrieved_at=datetime(2026, 12, 6, 9, 5, tzinfo=UTC),
            ),
        )

    student_token = create_access_token(subject="usr-student-1", role=UserRole.STUDENT.value)
    admin_token = create_access_token(subject="usr-admin-1", role=UserRole.ADMINISTRATOR.value)
    student_headers = {"Authorization": f"Bearer {student_token}"}
    admin_headers = {"Authorization": f"Bearer {admin_token}"}

    assert (await async_client.get("/api/v1/ingestion/sources")).status_code == 401
    assert (
        await async_client.get("/api/v1/ingestion/sources", headers=student_headers)
    ).status_code == 403

    sources_resp = await async_client.get("/api/v1/ingestion/sources", headers=admin_headers)
    assert sources_resp.status_code == 200
    sources_data = sources_resp.json()
    assert [s["source_id"] for s in sources_data] == [
        "src-jpa-penajaan",
        "src-yayasan-khazanah",
        "src-bnm",
    ]
    assert sources_data[0]["total_retrievals"] == 2
    assert sources_data[0]["success_count"] == 1
    assert sources_data[0]["failed_count"] == 1
    assert sources_data[1]["total_retrievals"] == 1
    assert sources_data[2]["total_retrievals"] == 0
    assert sources_data[2]["latest_retrieved_at"] is None

    khazanah_resp = await async_client.get(
        "/api/v1/ingestion/retrievals?source_id=src-yayasan-khazanah&limit=15",
        headers=admin_headers,
    )
    assert khazanah_resp.status_code == 200
    khazanah_rows = khazanah_resp.json()
    assert len(khazanah_rows) == 1
    assert khazanah_rows[0]["source_id"] == "src-yayasan-khazanah"


@pytest.mark.asyncio
async def test_find_scholarship_prefers_exact_source_key_over_legacy_variant(async_db):
    async with async_db() as db:
        db.add_all(
            [
                Source(
                    id="src-exact",
                    name="Exact Source",
                    base_url="https://exact.example.my",
                    config={"spider_name": "exact"},
                    schedule="0 2 * * *",
                    is_active=True,
                ),
                Source(
                    id="src-other",
                    name="Other Source",
                    base_url="https://other.example.my",
                    config={"spider_name": "other"},
                    schedule="0 2 * * *",
                    is_active=True,
                ),
            ]
        )
        db.add_all(
            [
                Scholarship(
                    id="sch-exact-source-alias",
                    source_id="src-exact",
                    title="Exact Source Programme",
                    provider="Alias Provider Name",
                    programme_key="shared-programme",
                    official_portal_url="https://exact.example.my/shared-programme",
                    status="open",
                    freshness=FreshnessStatus.FRESH.value,
                ),
                Scholarship(
                    id="sch-other-legacy-html",
                    source_id="src-other",
                    title="Other Legacy HTML Programme",
                    provider="Current Provider Name",
                    programme_key="shared-programme.html",
                    official_portal_url="https://other.example.my/shared-programme.html",
                    status="open",
                    freshness=FreshnessStatus.FRESH.value,
                ),
            ]
        )
        await db.commit()

        matched = await retrieval_repository.find_scholarship(
            db,
            provider="Current Provider Name",
            programme_key="shared-programme",
            official_portal_url="https://exact.example.my/shared-programme",
            title="Exact Source Programme",
            source_id="src-exact",
        )
        assert matched is not None
        assert matched.id == "sch-exact-source-alias"


@pytest.mark.asyncio
async def test_ingestion_endpoint_returns_409_on_ambiguous_scholarship_match(
    async_db, async_client
):
    from app.core.config import settings

    await _seed_khazanah_source(async_db)
    async with async_db() as db:
        db.add_all(
            [
                Scholarship(
                    id="sch-ambig-1",
                    source_id="src-yayasan-khazanah",
                    title="Global Ambiguous One",
                    provider="Alias One",
                    programme_key="ambiguous-global",
                    official_portal_url="https://www.yayasankhazanah.com.my/ambiguous-global",
                    status="open",
                    freshness=FreshnessStatus.FRESH.value,
                ),
                Scholarship(
                    id="sch-ambig-2",
                    source_id="src-yayasan-khazanah",
                    title="Global Ambiguous Two",
                    provider="Alias Two",
                    programme_key="ambiguous-global",
                    official_portal_url="https://www.yayasankhazanah.com.my/ambiguous-global",
                    status="open",
                    freshness=FreshnessStatus.FRESH.value,
                ),
            ]
        )
        await db.commit()

    resp = await async_client.post(
        "/api/v1/ingestion/retrievals",
        headers={"X-Ingestion-Token": settings.INGESTION_API_KEY},
        json={
            "source_id": "src-yayasan-khazanah",
            "url": "https://www.yayasankhazanah.com.my/ambiguous-global",
            "status": "success",
            "http_status_code": 200,
            "title": "Global Ambiguous",
            "programme_key": "ambiguous-global",
            "cleaned_snapshot": "Global Ambiguous 2027 intake.",
        },
    )
    assert resp.status_code == 409
    assert "Multiple scholarships share" in resp.json()["detail"]

    # The failed claim must be released so subsequent replays are not stuck pending.
    async with async_db() as db:
        claims = (await db.scalars(select(RetrievalProcessingClaim))).all()
        assert claims == []


@pytest.mark.asyncio
async def test_versionless_duplicate_attachment_warnings_dedupe_by_snapshot_provenance(async_db):
    await _seed_khazanah_source(async_db)
    pdf_url = "https://www.yayasankhazanah.com.my/files/brochure.pdf"
    warning_text = f"Unreadable PDF ({pdf_url}): scanned or image-only PDF"
    url_a = "https://www.yayasankhazanah.com.my/programmes/versionless-a"
    url_b = "https://www.yayasankhazanah.com.my/programmes/versionless-b"

    async with async_db() as db:
        scholarship = Scholarship(
            id="sch-versionless",
            source_id="src-yayasan-khazanah",
            title="Versionless Programme",
            provider="Yayasan Khazanah",
            programme_key="versionless-programme",
            official_portal_url=url_a,
            status="open",
            freshness=FreshnessStatus.FRESH.value,
        )
        ret_a1 = Retrieval(
            id="ret-vl-a1",
            source_id="src-yayasan-khazanah",
            url=url_a,
            status=RetrievalStatus.SUCCESS.value,
            http_status_code=200,
            cleaned_snapshot="Snapshot A content without cycle.",
            content_hash=compute_content_hash("Snapshot A content without cycle."),
        )
        ret_a2_dup = Retrieval(
            id="ret-vl-a2",
            source_id="src-yayasan-khazanah",
            url=url_a,
            status=RetrievalStatus.SUCCESS.value,
            http_status_code=200,
            cleaned_snapshot="Snapshot A content without cycle.",
            content_hash=compute_content_hash("Snapshot A content without cycle."),
        )
        ret_a3_new_hash = Retrieval(
            id="ret-vl-a3",
            source_id="src-yayasan-khazanah",
            url=url_a,
            status=RetrievalStatus.SUCCESS.value,
            http_status_code=200,
            cleaned_snapshot="Snapshot A revised content without cycle.",
            content_hash=compute_content_hash("Snapshot A revised content without cycle."),
        )
        ret_b_new_url = Retrieval(
            id="ret-vl-b1",
            source_id="src-yayasan-khazanah",
            url=url_b,
            status=RetrievalStatus.SUCCESS.value,
            http_status_code=200,
            cleaned_snapshot="Snapshot A revised content without cycle.",
            content_hash=compute_content_hash("Snapshot A revised content without cycle."),
        )
        db.add_all([scholarship, ret_a1, ret_a2_dup, ret_a3_new_hash, ret_b_new_url])
        await db.commit()

        created_1 = await ingestion_service._record_duplicate_attachment_warnings(
            db,
            retrieval=ret_a1,
            default_title="Versionless Programme",
            default_programme_key="versionless-programme",
            attachment_urls=[pdf_url],
            attachment_warnings=[warning_text],
        )
        assert len(created_1) == 1
        assert created_1[0].extracted_data["scholarship_version_id"] is None
        assert created_1[0].extracted_data["content_hash"] == ret_a1.content_hash

        # Same (url, content_hash) and same warning deduplicates.
        created_dup = await ingestion_service._record_duplicate_attachment_warnings(
            db,
            retrieval=ret_a2_dup,
            default_title="Versionless Programme",
            default_programme_key="versionless-programme",
            attachment_urls=[pdf_url],
            attachment_warnings=[warning_text],
        )
        assert created_dup == []

        # Different content_hash with identical warning creates a new review.
        created_new_hash = await ingestion_service._record_duplicate_attachment_warnings(
            db,
            retrieval=ret_a3_new_hash,
            default_title="Versionless Programme",
            default_programme_key="versionless-programme",
            attachment_urls=[pdf_url],
            attachment_warnings=[warning_text],
        )
        assert len(created_new_hash) == 1
        assert created_new_hash[0].extracted_data["content_hash"] == ret_a3_new_hash.content_hash

        # Different source_url with same content_hash and warning creates a new review.
        created_new_url = await ingestion_service._record_duplicate_attachment_warnings(
            db,
            retrieval=ret_b_new_url,
            default_title="Versionless Programme",
            default_programme_key="versionless-programme",
            attachment_urls=[pdf_url],
            attachment_warnings=[warning_text],
        )
        assert len(created_new_url) == 1
        assert created_new_url[0].source_url == url_b
