"""Phase 4: Portal Registry DB Sync, Outcome Taxonomy, MYT Locks, Admin Controls & Manual Import."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.v1.endpoints.admin_sources import get_crawl_session_factory, get_spider_launcher
from app.core.security import create_access_token, get_password_hash
from app.core.url_safety import canonicalize_url
from app.domain.audit_notifications.models import AuditLog
from app.domain.profile_preparation.models import User
from app.domain.scholarship_discovery.models import (
    Retrieval,
    Scholarship,
    ScholarshipVersion,
    Source,
)
from app.domain.scholarship_discovery.schemas import RetrievalIngestRequest
from app.domain.shared_enums import (
    CrawlMode,
    CrawlOutcome,
    FreshnessStatus,
    RetrievalStatus,
    UserRole,
    VersionStatus,
)
from app.jobs.scheduler import (
    CrawlLaunchResult,
    CrawlNotAllowedError,
    build_scrapy_argv,
    is_source_due,
    latest_scheduled_slot,
)
from app.main import app
from app.repositories.retrieval_repository import retrieval_repository
from app.services.ingestion import ingestion_service
from app.services.manual_import import ManualImportError, fetch_public_url_safely
from app.services.portal_registry import sync_portal_registry_to_db


def _build_minimal_valid_pdf(text: str) -> bytes:
    """Build a tiny, valid single-page PDF containing selectable ASCII text for pypdf."""
    safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({safe}) Tj ET".encode("latin-1")
    objects = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >> endobj\n",
        b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        (
            f"5 0 obj << /Length {len(stream)} >> stream\n".encode("latin-1")
            + stream
            + b"\nendstream endobj\n"
        ),
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets:
        out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    trailer = f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n"
    out.extend(trailer.encode("latin-1"))
    return bytes(out)


async def _seed_admin_and_student(db: AsyncSession) -> tuple[str, str]:
    db.add_all(
        [
            User(
                id="adm-p4",
                email="adm.p4@example.test",
                hashed_password=get_password_hash("StrongPass123!"),
                full_name="Phase 4 Admin",
                role=UserRole.ADMINISTRATOR.value,
                is_active=True,
                is_verified=True,
            ),
            User(
                id="stu-p4",
                email="stu.p4@example.test",
                hashed_password=get_password_hash("StrongPass123!"),
                full_name="Phase 4 Student",
                role=UserRole.STUDENT.value,
                is_active=True,
                is_verified=True,
            ),
        ]
    )
    await db.commit()
    return (
        create_access_token("adm-p4", role=UserRole.ADMINISTRATOR.value),
        create_access_token("stu-p4", role=UserRole.STUDENT.value),
    )


# ---------------------------------------------------------------------------
# 1. DB Override Persistence Across YAML Sync / Restart
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_portal_registry_sync_preserves_admin_db_overrides(
    async_db: async_sessionmaker[AsyncSession],
) -> None:
    async with async_db() as db:
        first = await sync_portal_registry_to_db(db)
        assert first["inserted"] >= 9

        # Verify blocked portals (BNM & Sin Chew) are seeded as manual_import_only & inactive
        bnm = await retrieval_repository.get_source_by_portal_key(db, "bnm")
        sin_chew = await retrieval_repository.get_source_by_portal_key(db, "sin_chew_edu_fund")
        assert bnm is not None and bnm.crawl_mode == CrawlMode.MANUAL_IMPORT_ONLY.value
        assert bnm.is_active is False
        assert sin_chew is not None and sin_chew.crawl_mode == CrawlMode.MANUAL_IMPORT_ONLY.value
        assert sin_chew.is_active is False

        # Admin edits Kuok Foundation (pause + custom schedule + custom notes)
        kuok = await retrieval_repository.get_source_by_portal_key(db, "kuok_foundation")
        assert kuok is not None
        kuok.is_active = False
        kuok.schedule = "30 9 * * *"
        kuok.admin_notes = "Admin paused during portal migration"
        await db.commit()

        # Re-running sync (e.g. after container restart) must NOT overwrite admin DB edits
        second = await sync_portal_registry_to_db(db)
        assert second["inserted"] == 0
        assert second["preserved"] >= 9

        refreshed = await retrieval_repository.get_source_by_portal_key(db, "kuok_foundation")
        assert refreshed is not None
        assert refreshed.is_active is False
        assert refreshed.schedule == "30 9 * * *"
        assert refreshed.admin_notes == "Admin paused during portal migration"


# ---------------------------------------------------------------------------
# 2. Structured Outcome Taxonomy, No-Change LLM Skip & Freshness Transitions
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_outcome_taxonomy_no_change_skip_and_freshness_recovery(
    async_db: async_sessionmaker[AsyncSession],
) -> None:
    url = "https://www.yayasankhazanah.com.my/scholarship-programmes/khazanah-global?utm_source=fb&fbclid=abc"
    canon = canonicalize_url(url)
    assert canon == "https://www.yayasankhazanah.com.my/scholarship-programmes/khazanah-global"

    snapshot = (
        "Khazanah Global Scholarship Programme 2027 Intake\n"
        "Eligibility: Malaysian citizens with minimum CGPA 3.50 for Undergraduate studies.\n"
        "Required Documents: Official Academic Transcript and Identity Card."
    )
    t1 = datetime(2026, 12, 20, 2, 0, tzinfo=UTC)
    t2 = datetime(2026, 12, 20, 6, 0, tzinfo=UTC)
    t3 = datetime(2026, 12, 20, 10, 0, tzinfo=UTC)
    t4 = datetime(2026, 12, 20, 14, 0, tzinfo=UTC)

    class _SpyLLM:
        is_configured = True

        def __init__(self) -> None:
            self.calls = 0

        async def extract_scholarship(self, *_args, **_kwargs):
            self.calls += 1
            raise AssertionError("Should not invoke LLM on unchanged snapshot!")

    async with async_db() as db:
        src = Source(
            id="src-yk-p4",
            portal_key="yk_p4",
            name="Yayasan Khazanah",
            base_url="https://www.yayasankhazanah.com.my",
            spider_name="yayasan_khazanah",
            crawl_mode=CrawlMode.AUTOMATED.value,
            schedule="0 2 * * *",
            is_active=True,
        )
        db.add(src)
        await db.commit()

        # 1. First successful crawl -> success_with_items
        ret1, res1 = await ingestion_service.ingest_and_process_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-yk-p4",
                url=url,
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot=snapshot,
                retrieved_at=t1,
            ),
        )
        assert ret1.url == canon
        assert ret1.outcome == CrawlOutcome.SUCCESS_WITH_ITEMS.value
        assert res1 is not None and len(res1.created_versions) == 1
        sch = await db.scalar(select(Scholarship).where(Scholarship.source_id == "src-yk-p4"))
        assert sch is not None
        assert sch.status == "open"
        assert sch.freshness == FreshnessStatus.FRESH.value

        # 2. Failure outcomes (blocked_403, timeout, empty_unexpected) increment streak
        #    and mark scholarship uncertain WITHOUT closing it
        for fail_idx, (http_code, err_msg, expected_outcome) in enumerate(
            [
                (403, "Cloudflare WAF forbidden", CrawlOutcome.BLOCKED_403.value),
                (None, "TimeoutError: read timed out", CrawlOutcome.TIMEOUT.value),
                (200, "Zero items yielded on listing page", CrawlOutcome.EMPTY_UNEXPECTED.value),
                (500, "Parse error: malformed HTML structure", CrawlOutcome.PARSE_ERROR.value),
                (None, "Connection reset by peer", CrawlOutcome.NETWORK_ERROR.value),
            ],
            start=1,
        ):
            f_ret = await ingestion_service.record_retrieval(
                db,
                RetrievalIngestRequest(
                    source_id="src-yk-p4",
                    url=canon,
                    status=RetrievalStatus.FAILED,
                    http_status_code=http_code,
                    error=err_msg,
                    retrieved_at=t2 + timedelta(minutes=fail_idx),
                ),
            )
            assert f_ret.outcome == expected_outcome

        await db.refresh(src)
        await db.refresh(sch)
        assert src.consecutive_failures == 5
        assert sch.freshness == FreshnessStatus.UNCERTAIN.value
        assert sch.status == "open"  # Rule 4: never auto-close!

        # 3. Unchanged content hash on next crawl -> success_no_change, skips LLM,
        #    updates last_successful_check_at, resets consecutive_failures=0, restores fresh!
        spy_llm = _SpyLLM()
        ret_same, res_same = await ingestion_service.ingest_and_process_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-yk-p4",
                url=url,
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot=snapshot,
                retrieved_at=t3,
            ),
            llm_client=spy_llm,  # type: ignore[arg-type]
        )
        assert spy_llm.calls == 0
        assert ret_same.outcome == CrawlOutcome.SUCCESS_NO_CHANGE.value
        assert res_same is not None and res_same.claim_status == "duplicate_skipped"

        await db.refresh(src)
        await db.refresh(sch)
        assert src.consecutive_failures == 0
        assert sch.freshness == FreshnessStatus.FRESH.value
        assert sch.last_successful_check_at is not None

        # 4. Explicit empty_unexpected with HTTP 200 & item_count=0 on productive source -> failed
        src.last_item_count = 10
        await db.commit()
        ret_empty = await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-yk-p4",
                url=canon,
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                item_count=0,
                retrieved_at=t4,
            ),
        )
        assert ret_empty.status == RetrievalStatus.FAILED.value
        assert ret_empty.outcome == CrawlOutcome.EMPTY_UNEXPECTED.value
        await db.refresh(src)
        assert src.consecutive_failures == 1


# ---------------------------------------------------------------------------
# 3. Cross-Portal Duplicate Flagging & Cycle Separation
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_cross_portal_duplicate_flagging_and_cycle_separation(
    async_db: async_sessionmaker[AsyncSession],
) -> None:
    shared_url = "https://official.example.my/awards/merit-award"
    async with async_db() as db:
        db.add_all(
            [
                Source(
                    id="src-portal-a",
                    portal_key="portal_a",
                    name="Portal A",
                    base_url="https://official.example.my",
                    is_active=True,
                ),
                Source(
                    id="src-portal-b",
                    portal_key="portal_b",
                    name="Portal B",
                    base_url="https://official.example.my",
                    is_active=True,
                ),
            ]
        )
        await db.commit()

        # Portal A ingests 2026 cycle and approves it
        _r1, res1 = await ingestion_service.ingest_and_process_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-portal-a",
                url=shared_url,
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot=(
                    "Merit Award 2026 Intake. Open to Malaysian undergraduates with CGPA 3.50."
                ),
                title="Merit Award",
                application_cycle="2026",
            ),
        )
        assert res1 and len(res1.created_versions) == 1
        v2026 = res1.created_versions[0]
        v2026.status = VersionStatus.APPROVED.value
        await db.commit()

        # Portal A ingests 2027 cycle -> creates distinct 2027 draft, never clobbers approved 2026!
        _r2, res2 = await ingestion_service.ingest_and_process_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-portal-a",
                url=shared_url,
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot=(
                    "Merit Award 2027 Intake. Open to Malaysian undergraduates with CGPA 3.60."
                ),
                title="Merit Award",
                application_cycle="2027",
            ),
        )
        assert res2 and len(res2.created_versions) == 1
        v2027 = res2.created_versions[0]
        assert v2027.application_cycle == "2027"
        assert v2027.status == VersionStatus.DRAFT.value

        v2026_reload = await db.get(ScholarshipVersion, v2026.id)
        assert v2026_reload is not None
        assert v2026_reload.application_cycle == "2026"
        assert v2026_reload.status == VersionStatus.APPROVED.value

        # Portal B ingests same URL -> flagged CROSS_PORTAL_DUPLICATE (does not overwrite A)
        _r3, res3 = await ingestion_service.ingest_and_process_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-portal-b",
                url=shared_url + "/?utm_campaign=test",
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot=(
                    "Merit Award 2027 Intake mirrored on Portal B. CGPA 3.60 required."
                ),
                title="Merit Award",
                application_cycle="2027",
            ),
        )
        assert res3 and len(res3.created_versions) == 1
        dup_ver = res3.created_versions[0]
        warning_codes = {w.get("code") for w in (dup_ver.extraction_warnings or [])}
        assert "CROSS_PORTAL_DUPLICATE" in warning_codes
        assert dup_ver.scholarship_id != v2026.scholarship_id


# ---------------------------------------------------------------------------
# 4. MYT Cron Evaluation & Subprocess Allowlist Safety
# ---------------------------------------------------------------------------
def test_myt_cron_alignment_and_scrapy_argv_safety() -> None:
    # 02:00 MYT on 21 Dec 2026 == 18:00 UTC on 20 Dec 2026
    now_utc = datetime(2026, 12, 20, 18, 5, tzinfo=UTC)
    slot = latest_scheduled_slot("0 2 * * *", now_utc)
    assert slot == datetime(2026, 12, 20, 18, 0, tzinfo=UTC)

    src = Source(
        id="src-myt",
        portal_key="kuok_foundation",
        name="Kuok Foundation",
        base_url="https://kuokfoundation.com",
        seed_urls=["https://kuokfoundation.com/study-awards/"],
        spider_name="generic_malaysia",
        crawl_mode=CrawlMode.AUTOMATED.value,
        schedule="0 2 * * *",
        is_active=True,
        last_retrieved_at=datetime(2026, 12, 20, 17, 55, tzinfo=UTC),
    )
    assert is_source_due(src, now_utc) is True

    # Already ran at 18:01 UTC (02:01 MYT) -> not due again at 18:05 UTC
    src.last_retrieved_at = datetime(2026, 12, 20, 18, 1, tzinfo=UTC)
    assert is_source_due(src, now_utc) is False

    # Structured argv list with no shell interpolation
    argv = build_scrapy_argv(src, allowed_spiders={"generic_malaysia", "yayasan_khazanah"})
    assert argv[1:5] == ["-m", "scrapy", "crawl", "generic_malaysia"]
    assert "portal_key=kuok_foundation" in argv

    bad_src = Source(
        id="src-bad",
        name="Bad",
        base_url="https://example.org",
        spider_name="evil; rm -rf /",
        is_active=True,
    )
    with pytest.raises(CrawlNotAllowedError):
        build_scrapy_argv(bad_src, allowed_spiders={"generic_malaysia"})


# ---------------------------------------------------------------------------
# 5. Admin Source Health API, Single-Run Lock (409), RBAC & Manual Import Guards
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_admin_sources_api_rbac_locking_and_audit_logs(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
) -> None:
    async with async_db() as db:
        admin_tok, student_tok = await _seed_admin_and_student(db)
        db.add(
            Source(
                id="src-yk-api",
                portal_key="yayasan_khazanah",
                name="Yayasan Khazanah",
                base_url="https://www.yayasankhazanah.com.my",
                seed_urls=["https://www.yayasankhazanah.com.my/scholarship-programmes"],
                spider_name="yayasan_khazanah",
                crawl_mode=CrawlMode.AUTOMATED.value,
                schedule="0 2 * * *",
                is_active=True,
            )
        )
        await db.commit()

    admin_headers = {"Authorization": f"Bearer {admin_tok}"}
    student_headers = {"Authorization": f"Bearer {student_tok}"}

    # RBAC checks
    assert (await async_client.get("/api/v1/admin/sources")).status_code == 401
    assert (
        await async_client.get("/api/v1/admin/sources", headers=student_headers)
    ).status_code == 403
    assert (
        await async_client.patch(
            "/api/v1/admin/sources/src-yk-api",
            json={"is_active": False},
            headers=student_headers,
        )
    ).status_code == 403

    # Admin PATCH updates schedule & notes + writes AuditLog; rejects SSRF seed_url
    bad_seed = await async_client.patch(
        "/api/v1/admin/sources/src-yk-api",
        json={"seed_urls": ["http://127.0.0.1/internal"]},
        headers=admin_headers,
    )
    assert bad_seed.status_code == 422

    patch_res = await async_client.patch(
        "/api/v1/admin/sources/src-yk-api",
        json={"schedule": "15 3 * * *", "admin_notes": "Checked MYT schedule"},
        headers=admin_headers,
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["schedule"] == "15 3 * * *"

    # Concurrent single-run lock check via mocked launcher
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_launcher(_src: Source) -> CrawlLaunchResult:
        started.set()
        await release.wait()
        return CrawlLaunchResult(exit_code=0)

    app.dependency_overrides[get_crawl_session_factory] = lambda: async_db
    app.dependency_overrides[get_spider_launcher] = lambda: slow_launcher
    try:
        r1 = await async_client.post(
            "/api/v1/admin/sources/src-yk-api/crawl", headers=admin_headers
        )
        assert r1.status_code == 202
        run_id = r1.json()["run_id"]
        await started.wait()

        # Second concurrent crawl trigger -> 409 Conflict
        r2 = await async_client.post(
            "/api/v1/admin/sources/src-yk-api/crawl", headers=admin_headers
        )
        assert r2.status_code == 409

        # Poll live status while running
        poll_running = await async_client.get(
            f"/api/v1/admin/sources/src-yk-api/runs/{run_id}",
            headers=admin_headers,
        )
        assert poll_running.status_code == 200
        assert poll_running.json()["status"] == "running"

        release.set()
        await asyncio.sleep(0.05)

        poll_done = await async_client.get(
            f"/api/v1/admin/sources/src-yk-api/runs/{run_id}",
            headers=admin_headers,
        )
        assert poll_done.status_code == 200
        assert poll_done.json()["status"] == "completed"
    finally:
        app.dependency_overrides.pop(get_crawl_session_factory, None)
        app.dependency_overrides.pop(get_spider_launcher, None)

    async with async_db() as db:
        actions = set(
            (await db.scalars(select(AuditLog.action).where(AuditLog.actor_id == "adm-p4"))).all()
        )
        assert {"admin_update_source", "admin_trigger_crawl"}.issubset(actions)


@pytest.mark.asyncio
async def test_manual_import_ssrf_redirect_size_and_pdf_guards(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
) -> None:
    async with async_db() as db:
        admin_tok, _stu_tok = await _seed_admin_and_student(db)
        db.add(
            Source(
                id="src-bnm-manual",
                portal_key="bnm_manual",
                name="Bank Negara Malaysia (BNM)",
                base_url="https://www.bnm.gov.my/careers/scholarships",
                crawl_mode=CrawlMode.MANUAL_IMPORT_ONLY.value,
                is_active=False,
            )
        )
        await db.commit()

    admin_headers = {"Authorization": f"Bearer {admin_tok}"}

    # 1. SSRF redirect hop (302 -> http://127.0.0.1/secret) MUST be blocked
    def _redirect_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "http://127.0.0.1/internal-secret"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_redirect_handler)) as mock_client:
        with pytest.raises(ManualImportError) as exc_info:
            await fetch_public_url_safely(
                "https://www.bnm.gov.my/careers/scholarships",
                http_client=mock_client,
                resolve_dns=False,
            )
        assert exc_info.value.status_code == 400
        assert "unsafe redirect" in str(exc_info.value).lower()

    # 2. Body size cap -> 413
    def _oversized_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "text/html"},
            content=b"x" * 2048,
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_oversized_handler)) as mock_client:
        with pytest.raises(ManualImportError) as size_exc:
            await fetch_public_url_safely(
                "https://www.bnm.gov.my/careers/scholarships",
                http_client=mock_client,
                resolve_dns=False,
                max_bytes=1024,
            )
        assert size_exc.value.status_code == 413

    # 3. Unsupported MIME type -> 415
    def _binary_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "application/octet-stream"},
            content=b"\x00\x01\x02",
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_binary_handler)) as mock_client:
        with pytest.raises(ManualImportError) as mime_exc:
            await fetch_public_url_safely(
                "https://www.bnm.gov.my/careers/scholarships",
                http_client=mock_client,
                resolve_dns=False,
            )
        assert mime_exc.value.status_code == 415

    # 4. Manual snapshot HTML import -> creates DRAFT version (never auto-published) + AuditLog
    snap_res = await async_client.post(
        "/api/v1/admin/sources/src-bnm-manual/import/snapshot",
        json={
            "url": "https://www.bnm.gov.my/careers/scholarships",
            "content": (
                "<html><body><main><h1>BNM Kijang Scholarship 2027 Intake</h1>"
                "<p>Open to Malaysian citizens with CGPA 3.50 and above.</p></main></body></html>"
            ),
            "content_format": "html",
            "title": "BNM Kijang Scholarship",
            "application_cycle": "2027",
        },
        headers=admin_headers,
    )
    assert snap_res.status_code == 201
    snap_body = snap_res.json()
    assert len(snap_body["created_version_ids"]) == 1

    async with async_db() as db:
        ver = await db.get(ScholarshipVersion, snap_body["created_version_ids"][0])
        ret = await db.get(Retrieval, snap_body["retrieval_id"])
        assert ver is not None and ver.status == VersionStatus.DRAFT.value
        assert ret is not None and ret.retrieval_origin == "manual_import"

    # 5. PDF upload: bad magic bytes -> 422; corrupt PDF -> 422; valid PDF -> 201 draft
    bad_magic = await async_client.post(
        "/api/v1/admin/sources/src-bnm-manual/import/pdf",
        data={"url": "https://www.bnm.gov.my/kijang-2027.pdf"},
        files={"file": ("kijang.pdf", b"NOT A REAL PDF", "application/pdf")},
        headers=admin_headers,
    )
    assert bad_magic.status_code == 422

    corrupt_pdf = await async_client.post(
        "/api/v1/admin/sources/src-bnm-manual/import/pdf",
        data={"url": "https://www.bnm.gov.my/kijang-2027.pdf"},
        files={"file": ("kijang.pdf", b"%PDF-1.4\ncorrupted garbage", "application/pdf")},
        headers=admin_headers,
    )
    assert corrupt_pdf.status_code == 422

    valid_pdf_bytes = _build_minimal_valid_pdf(
        "BNM Kijang Scholarship 2027 Intake Malaysian Citizen Minimum CGPA 3.50"
    )
    ok_pdf = await async_client.post(
        "/api/v1/admin/sources/src-bnm-manual/import/pdf",
        data={
            "url": "https://www.bnm.gov.my/kijang-brochure-2027.pdf",
            "title": "BNM Kijang Brochure",
            "application_cycle": "2027",
        },
        files={"file": ("kijang-brochure.pdf", valid_pdf_bytes, "application/pdf")},
        headers=admin_headers,
    )
    assert ok_pdf.status_code == 201
    assert ok_pdf.json()["extracted_chars"] >= 25
