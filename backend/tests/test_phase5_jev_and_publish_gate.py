"""Phase 5 tests: TypeSafe System One (Jev) adapter, AI resilience, publish-gate overrides,
past-deadline guard, copy-on-write lifecycle, triage filters, and idempotent reassessment."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from unittest.mock import patch

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.clients.evidence_verifier.base import EvidenceVerifierUnavailableError
from app.clients.evidence_verifier.jev_adapter import JevEvidenceVerifier
from app.clients.jev.client import (
    JevChoiceQuestion,
    JevClient,
    JevUnavailableError,
    format_template_explanation,
)
from app.core.circuit_breaker import AsyncCircuitBreaker
from app.core.config import settings
from app.core.security import create_access_token
from app.domain.applications_interviews.models import (
    Application,
    ApplicationStage,
    ApplicationTask,
)
from app.domain.audit_notifications.models import AuditLog, Notification, Reminder
from app.domain.eligibility_impact.models import Requirement
from app.domain.extraction_review.models import EvidenceCheck, RequiredDocument
from app.domain.profile_preparation.models import StudentProfile, User
from app.domain.scholarship_discovery.models import (
    Retrieval,
    Scholarship,
    ScholarshipVersion,
    Source,
    VersionStatus,
)
from app.domain.shared_enums import (
    DeadlineType,
    EvidenceLabel,
    FreshnessStatus,
    RecordOrigin,
    RetrievalStatus,
    UserRole,
)
from app.services.evidence_verification import evidence_verification_service
from app.services.reassessment_service import reassess_after_publish


async def _seed_phase5_users_and_source(async_db) -> dict[str, str]:
    async with async_db() as db:
        db.add_all(
            [
                User(
                    id="usr-p5-student",
                    email="p5.student@scholarpal.my",
                    full_name="Phase Five Student",
                    role=UserRole.STUDENT.value,
                    is_active=True,
                    is_verified=True,
                ),
                User(
                    id="usr-p5-admin",
                    email="p5.admin@scholarpal.my",
                    full_name="Phase Five Admin",
                    role=UserRole.ADMINISTRATOR.value,
                    is_active=True,
                    is_verified=True,
                ),
                Source(
                    id="src-p5-yk",
                    name="Yayasan Khazanah",
                    base_url="https://www.yayasankhazanah.com.my",
                    config={"spider_name": "yayasan_khazanah"},
                    schedule="0 2 * * *",
                    is_active=True,
                ),
                Source(
                    id="src-p5-jpa",
                    name="JPA eSila",
                    base_url="https://esilav2.jpa.gov.my",
                    config={"spider_name": "jpa"},
                    schedule="0 3 * * *",
                    is_active=True,
                ),
            ]
        )
        await db.commit()

    return {
        "student_token": create_access_token(subject="usr-p5-student", role=UserRole.STUDENT.value),
        "admin_token": create_access_token(
            subject="usr-p5-admin", role=UserRole.ADMINISTRATOR.value
        ),
        "service_headers": {"X-Ingestion-Token": settings.INGESTION_API_KEY},
    }


@pytest.mark.asyncio
async def test_jev_client_system_one_request_parsing_batching_reuse_and_no_pii():
    captured_requests: list[tuple[str, dict[str, str], dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_requests.append((str(request.url), dict(request.headers), body))
        return httpx.Response(
            200,
            json={
                "model": "system-one-2026-09-v2",
                "results": [
                    {
                        "id": "q1",
                        "choice": "supported",
                        "confidence": 0.94,
                        "probabilities": {
                            "supported": 0.94,
                            "contradicted": 0.02,
                            "unclear": 0.04,
                        },
                    },
                    {
                        "id": "q2",
                        "choice": "contradicted",
                        "confidence": 0.89,
                        "probabilities": {
                            "supported": 0.05,
                            "contradicted": 0.89,
                            "unclear": 0.06,
                        },
                    },
                ],
            },
        )

    transport = httpx.MockTransport(handler)
    shared_http = httpx.AsyncClient(transport=transport)
    breaker = AsyncCircuitBreaker("test-jev", failure_threshold=3, cooldown_seconds=30)
    client = JevClient(
        api_key="ts_live_test_key_12345",
        base_url="https://api.typesafe.ai/v1/systemone",
        model="system-one",
        http_client=shared_http,
        circuit_breaker=breaker,
    )

    try:
        batch = await client.verify_evidence_batch(
            state=(
                "Applicants must be Malaysian citizens with minimum CGPA 3.50 and aged 21 or below."
            ),
            questions=[
                JevChoiceQuestion(
                    question_id="q1",
                    claim_summary="academic_cgpa gte 3.50",
                    instructions="Does the source text support minimum CGPA 3.50?",
                ),
                JevChoiceQuestion(
                    question_id="q2",
                    claim_summary="age_max lte 18",
                    instructions="Does the source text support maximum age 18?",
                ),
            ],
        )

        # Single batched HTTP call against TypeSafe System One
        assert len(captured_requests) == 1
        url, headers, payload = captured_requests[0]
        assert url == "https://api.typesafe.ai/v1/systemone"
        assert headers.get("authorization") == "Bearer ts_live_test_key_12345"
        assert payload["model"] == "system-one"
        assert "state" in payload
        assert len(payload["questions"]) == 2
        assert all(q["type"] == "choice" for q in payload["questions"])
        assert all(len(q["criteria"]) == 3 for q in payload["questions"])
        # Zero student PII in payload
        serialized = json.dumps(payload).lower()
        assert "student_id" not in serialized
        assert "email" not in serialized
        assert "ic_number" not in serialized

        assert batch.model_id == "system-one-2026-09-v2"
        assert batch.results["q1"].verdict == "supported"
        assert batch.results["q1"].confidence_score == pytest.approx(0.94, abs=1e-4)
        assert batch.results["q1"].model_id == "system-one-2026-09-v2"
        assert batch.results["q1"].reasoning == format_template_explanation(
            verdict=EvidenceLabel.SUPPORTED,
            confidence=batch.results["q1"].confidence_score,
            model_id="system-one-2026-09-v2",
            claim_summary="academic_cgpa gte 3.50",
        )
        assert batch.results["q2"].verdict == "contradicted"
        assert batch.results["q2"].probabilities["contradicted"] == pytest.approx(0.89, abs=1e-4)

        # Reuse the same long-lived AsyncClient across subsequent requests
        first_http = client._get_http_client()
        second_http = client._get_http_client()
        assert first_http is second_http is shared_http
    finally:
        await shared_http.aclose()


@pytest.mark.asyncio
async def test_jev_client_retries_circuit_breaker_and_ai_pending_fallback(async_db):
    # 1. Missing API key raises JevUnavailableError cleanly
    unconfigured = JevClient(api_key="", base_url="https://api.typesafe.ai/v1/systemone")
    with pytest.raises(JevUnavailableError):
        await unconfigured.verify_evidence("Minimum CGPA 3.50", "CGPA >= 3.50")

    # 2. Repeated 503 trips circuit breaker and short-circuits subsequent calls
    attempts = 0

    def always_503(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(503, json={"error": "upstream unavailable"})

    http_503 = httpx.AsyncClient(transport=httpx.MockTransport(always_503))
    breaker = AsyncCircuitBreaker("test-503", failure_threshold=2, cooldown_seconds=60)
    failing_client = JevClient(
        api_key="ts_test_key",
        http_client=http_503,
        circuit_breaker=breaker,
        max_retries=0,
    )
    try:
        with pytest.raises(JevUnavailableError):
            await failing_client.verify_evidence("Source text", "Claim 1")
        with pytest.raises(JevUnavailableError):
            await failing_client.verify_evidence("Source text", "Claim 2")
        assert attempts == 2
        assert breaker.is_open() is True

        # Open circuit skips HTTP completely
        with pytest.raises(JevUnavailableError, match=r"Circuit breaker .* is open"):
            await failing_client.verify_evidence("Source text", "Claim 3")
        assert attempts == 2
    finally:
        await http_503.aclose()

    # 3. End-to-end verify_version_evidence sets ai_verification_status='ai_pending'
    #    and never auto-approves the draft when System One is unavailable.
    await _seed_phase5_users_and_source(async_db)
    async with async_db() as db:
        ret = Retrieval(
            id="ret-p5-ai-pending",
            source_id="src-p5-yk",
            url="https://www.yayasankhazanah.com.my/global",
            status=RetrievalStatus.SUCCESS.value,
            http_status_code=200,
            content_hash="hash-p5-ai-pending",
            cleaned_snapshot="Applicants must demonstrate strong leadership qualities.",
        )
        sch = Scholarship(
            id="sch-p5-ai-pending",
            source_id="src-p5-yk",
            title="Khazanah Leadership Award",
            provider="Yayasan Khazanah",
            official_portal_url="https://www.yayasankhazanah.com.my/global",
            status="open",
            freshness=FreshnessStatus.FRESH.value,
        )
        ver = ScholarshipVersion(
            id="ver-p5-ai-pending",
            scholarship_id="sch-p5-ai-pending",
            retrieval_id="ret-p5-ai-pending",
            application_cycle="2027",
            version_number=1,
            title="Khazanah Leadership Award",
            deadline=datetime(2027, 6, 30, 15, 59, 59, tzinfo=UTC),
            deadline_type=DeadlineType.FIXED.value,
            status=VersionStatus.DRAFT.value,
            raw_extracted_data={"extraction_warnings": []},
        )
        req = Requirement(
            id="req-p5-ai-pending",
            scholarship_version_id="ver-p5-ai-pending",
            type="leadership_assessment",
            operator="eq",
            value=True,
            is_mandatory=True,
            is_subjective=True,
            source_excerpt="Applicants must demonstrate strong leadership qualities.",
        )
        db.add_all([ret, sch, ver, req])
        await db.commit()

        class _UnavailableVerifier(JevEvidenceVerifier):
            async def verify_batch(self, *, snapshot: str, claims):  # type: ignore[override]
                raise EvidenceVerifierUnavailableError("TYPESAFE_API_KEY not configured")

        checks = await evidence_verification_service.verify_version(
            db,
            "ver-p5-ai-pending",
            verifier=_UnavailableVerifier(),
        )
        await db.refresh(ver)

        assert len(checks) == 1
        assert checks[0].jev_label == EvidenceLabel.UNCLEAR.value
        assert ver.ai_verification_status == "ai_pending"
        assert ver.status == VersionStatus.DRAFT.value  # Never auto-approved
        warnings = ver.extraction_warnings or []
        assert any(w.get("code") == "AI_UNAVAILABLE_MANUAL_REVIEW" for w in warnings)


@pytest.mark.asyncio
async def test_evidence_check_override_clears_publish_gate_deadlock_and_logs_audit(
    async_client: AsyncClient,
    async_db,
):
    ctx = await _seed_phase5_users_and_source(async_db)

    async with async_db() as db:
        ret = Retrieval(
            id="ret-p5-ovr",
            source_id="src-p5-yk",
            url="https://www.yayasankhazanah.com.my/global-2027",
            status=RetrievalStatus.SUCCESS.value,
            http_status_code=200,
            content_hash="hash-p5-ovr",
            cleaned_snapshot="Minimum CGPA 3.50 for 2027 intake closing 30 June 2027.",
        )
        sch = Scholarship(
            id="sch-p5-ovr",
            source_id="src-p5-yk",
            title="Khazanah Global 2027",
            provider="Yayasan Khazanah",
            official_portal_url="https://www.yayasankhazanah.com.my/global-2027",
            status="open",
            freshness=FreshnessStatus.FRESH.value,
        )
        ver = ScholarshipVersion(
            id="ver-p5-ovr",
            scholarship_id="sch-p5-ovr",
            retrieval_id="ret-p5-ovr",
            application_cycle="2027",
            version_number=1,
            title="Khazanah Global 2027",
            deadline=datetime(2027, 6, 30, 15, 59, 59, tzinfo=UTC),
            deadline_type=DeadlineType.FIXED.value,
            status=VersionStatus.DRAFT.value,
            raw_extracted_data={"extraction_warnings": []},
        )
        req = Requirement(
            id="req-p5-ovr",
            scholarship_version_id="ver-p5-ovr",
            type="academic_cgpa",
            operator="gte",
            value=3.5,
            is_mandatory=True,
            source_excerpt="Minimum CGPA 3.50",
        )
        chk = EvidenceCheck(
            id="chk-p5-ovr",
            scholarship_version_id="ver-p5-ovr",
            requirement_id="req-p5-ovr",
            retrieval_id="ret-p5-ovr",
            jev_label=EvidenceLabel.CONTRADICTED.value,
            probabilities={"supported": 0.1, "contradicted": 0.85, "unclear": 0.05},
            confidence=0.85,
            provider_name="typesafe_system_one",
            model_id="system-one-2026-09",
            explanation="Flagged contradiction during initial check.",
            evidence_excerpt="Minimum CGPA 3.50",
        )
        db.add_all([ret, sch, ver, req, chk])
        await db.commit()

    admin_headers = {"Authorization": f"Bearer {ctx['admin_token']}"}
    student_headers = {"Authorization": f"Bearer {ctx['student_token']}"}

    # Approve is blocked by contradicted check
    blocked = await async_client.post(
        "/api/v1/admin/reviews/ver-p5-ovr/decision",
        headers=admin_headers,
        json={"decision": "approve", "notes": "Trying before override"},
    )
    assert blocked.status_code == 409
    assert "contradicted" in blocked.json()["detail"].lower()

    # Student cannot override evidence checks
    forbidden = await async_client.post(
        "/api/v1/admin/reviews/ver-p5-ovr/evidence-checks/chk-p5-ovr/override",
        headers=student_headers,
        json={"admin_verdict": "supported", "admin_notes": "Student attempt"},
    )
    assert forbidden.status_code == 403

    # Blank notes rejected with 422
    blank = await async_client.post(
        "/api/v1/admin/reviews/ver-p5-ovr/evidence-checks/chk-p5-ovr/override",
        headers=admin_headers,
        json={"admin_verdict": "supported", "admin_notes": "   "},
    )
    assert blank.status_code == 422

    # Valid admin override clears deadlock and records AuditLog
    ovr = await async_client.post(
        "/api/v1/admin/reviews/ver-p5-ovr/evidence-checks/chk-p5-ovr/override",
        headers=admin_headers,
        json={
            "admin_verdict": "supported",
            "admin_notes": "Verified CGPA 3.50 directly on Yayasan Khazanah official brochure.",
        },
    )
    assert ovr.status_code == 200
    detail = ovr.json()
    assert detail["evidence_checks"][0]["admin_verdict"] == "supported"
    assert detail["evidence_checks"][0]["model_id"] == "system-one-2026-09"
    assert any(a["action"] == "evidence_check_overridden" for a in detail["audit_history"])

    # Now approve succeeds cleanly
    approved = await async_client.post(
        "/api/v1/admin/reviews/ver-p5-ovr/decision",
        headers=admin_headers,
        json={"decision": "approve", "notes": "Approved after manual evidence override."},
    )
    assert approved.status_code == 200
    assert approved.json()["review_status"] == VersionStatus.APPROVED.value


@pytest.mark.asyncio
async def test_past_deadline_publish_guard_blocks_blind_approve_and_allows_historical_override(
    async_client: AsyncClient,
    async_db,
):
    ctx = await _seed_phase5_users_and_source(async_db)

    async with async_db() as db:
        ret = Retrieval(
            id="ret-p5-past",
            source_id="src-p5-yk",
            url="https://www.yayasankhazanah.com.my/past-2026",
            status=RetrievalStatus.SUCCESS.value,
            http_status_code=200,
            content_hash="hash-p5-past",
            cleaned_snapshot="2026 intake closed 31 March 2026. Minimum CGPA 3.50.",
        )
        sch = Scholarship(
            id="sch-p5-past",
            source_id="src-p5-yk",
            title="Khazanah Past 2026",
            provider="Yayasan Khazanah",
            official_portal_url="https://www.yayasankhazanah.com.my/past-2026",
            status="open",
            freshness=FreshnessStatus.FRESH.value,
            record_origin=RecordOrigin.LIVE_CRAWL.value,
        )
        ver = ScholarshipVersion(
            id="ver-p5-past",
            scholarship_id="sch-p5-past",
            retrieval_id="ret-p5-past",
            application_cycle="2026",
            version_number=1,
            title="Khazanah Past 2026",
            deadline=datetime(2026, 3, 31, 15, 59, 59, tzinfo=UTC),
            deadline_type=DeadlineType.FIXED.value,
            status=VersionStatus.DRAFT.value,
            raw_extracted_data={"extraction_warnings": []},
        )
        req = Requirement(
            id="req-p5-past",
            scholarship_version_id="ver-p5-past",
            type="academic_cgpa",
            operator="gte",
            value=3.5,
            is_mandatory=True,
            source_excerpt="Minimum CGPA 3.50",
        )
        db.add_all([ret, sch, ver, req])
        await db.commit()

    admin_headers = {"Authorization": f"Bearer {ctx['admin_token']}"}
    student_headers = {"Authorization": f"Bearer {ctx['student_token']}"}

    # 1. Blind approve fails with 409 DEADLINE PASSED
    blind = await async_client.post(
        "/api/v1/admin/reviews/ver-p5-past/decision",
        headers=admin_headers,
        json={"decision": "approve", "notes": "Trying blind approve"},
    )
    assert blind.status_code == 409
    assert "deadline" in blind.json()["detail"].lower()

    # 2. Override flag without non-empty override_reason fails with 409
    no_reason = await async_client.post(
        "/api/v1/admin/reviews/ver-p5-past/decision",
        headers=admin_headers,
        json={
            "decision": "approve",
            "allow_past_deadline_publish": True,
            "override_reason": "   ",
        },
    )
    assert no_reason.status_code == 409

    # 3. Explicit historical override succeeds and publishes as closed
    ok = await async_client.post(
        "/api/v1/admin/reviews/ver-p5-past/decision",
        headers=admin_headers,
        json={
            "decision": "approve",
            "allow_past_deadline_publish": True,
            "override_reason": "Retain 2026 closed cycle as historical benchmark.",
        },
    )
    assert ok.status_code == 200

    async with async_db() as db:
        sch_row = await db.get(Scholarship, "sch-p5-past")
        assert sch_row is not None
        assert sch_row.application_status == "closed"
        assert sch_row.status == "closed"
        audits = list(
            (
                await db.scalars(
                    select(AuditLog).where(
                        AuditLog.entity_id == "ver-p5-past",
                        AuditLog.action == "review_approve",
                    )
                )
            ).all()
        )
        assert len(audits) == 1
        assert audits[0].changes["allow_past_deadline_publish"] is True
        assert "historical benchmark" in audits[0].changes["override_reason"]

    # 4. Default student discovery hides it; include_closed=true surfaces it as closed
    default_list = await async_client.get("/api/v1/scholarships", headers=student_headers)
    assert default_list.status_code == 200
    assert not any(s["id"] == "sch-p5-past" for s in default_list.json())

    closed_list = await async_client.get(
        "/api/v1/scholarships?include_closed=true", headers=student_headers
    )
    assert closed_list.status_code == 200
    matched = [s for s in closed_list.json() if s["id"] == "sch-p5-past"]
    assert len(matched) == 1
    assert matched[0]["application_status"] == "closed"


@pytest.mark.asyncio
async def test_copy_on_write_clone_diff_triage_history_rollback_and_archive(
    async_client: AsyncClient,
    async_db,
):
    ctx = await _seed_phase5_users_and_source(async_db)
    admin_headers = {"Authorization": f"Bearer {ctx['admin_token']}"}
    student_headers = {"Authorization": f"Bearer {ctx['student_token']}"}

    async with async_db() as db:
        ret1 = Retrieval(
            id="ret-p5-lc1",
            source_id="src-p5-yk",
            url="https://www.yayasankhazanah.com.my/watan-2027",
            status=RetrievalStatus.SUCCESS.value,
            http_status_code=200,
            content_hash="hash-p5-lc1",
            cleaned_snapshot="Khazanah Watan 2027. Minimum CGPA 3.50. Transcript required.",
        )
        sch = Scholarship(
            id="sch-p5-lc",
            source_id="src-p5-yk",
            title="Khazanah Watan 2027",
            provider="Yayasan Khazanah",
            official_portal_url="https://www.yayasankhazanah.com.my/watan-2027",
            status="open",
            freshness=FreshnessStatus.FRESH.value,
        )
        v1 = ScholarshipVersion(
            id="ver-p5-lc1",
            scholarship_id="sch-p5-lc",
            retrieval_id="ret-p5-lc1",
            application_cycle="2027",
            version_number=1,
            title="Khazanah Watan 2027",
            deadline=datetime(2027, 8, 31, 15, 59, 59, tzinfo=UTC),
            deadline_type=DeadlineType.FIXED.value,
            status=VersionStatus.DRAFT.value,
            ai_verification_status="ai_pending",
            raw_extracted_data={"extraction_warnings": []},
        )
        req1 = Requirement(
            id="req-p5-lc1",
            scholarship_version_id="ver-p5-lc1",
            type="academic_cgpa",
            operator="gte",
            value=3.5,
            is_mandatory=True,
            source_excerpt="Minimum CGPA 3.50",
        )
        doc1 = RequiredDocument(
            id="doc-p5-lc1",
            scholarship_version_id="ver-p5-lc1",
            name="Academic Transcript",
            is_mandatory=True,
        )
        db.add_all([ret1, sch, v1, req1, doc1])
        await db.commit()

    # Triage filters: ai_pending + q + source_id
    ai_q = await async_client.get(
        "/api/v1/admin/reviews?status=ai_pending&q=Watan&source_id=src-p5-yk",
        headers=admin_headers,
    )
    assert ai_q.status_code == 200
    assert [row["id"] for row in ai_q.json()] == ["ver-p5-lc1"]
    assert ai_q.json()[0]["ai_verification_status"] == "ai_pending"

    # Source filter excludes non-matching source
    other_src = await async_client.get(
        "/api/v1/admin/reviews?status=ai_pending&source_id=src-p5-jpa",
        headers=admin_headers,
    )
    assert other_src.status_code == 200
    assert other_src.json() == []

    # Approve v1
    ap1 = await async_client.post(
        "/api/v1/admin/reviews/ver-p5-lc1/decision",
        headers=admin_headers,
        json={"decision": "approve", "notes": "Publish v1"},
    )
    assert ap1.status_code == 200

    # Editing approved v1 directly fails with 409 (immutability preserved)
    mut_blocked = await async_client.patch(
        "/api/v1/admin/reviews/ver-p5-lc1",
        headers=admin_headers,
        json={"title": "Should Fail"},
    )
    assert mut_blocked.status_code == 409

    # Clone approved v1 to editable draft v2 (copy-on-write)
    cloned = await async_client.post(
        "/api/v1/admin/reviews/ver-p5-lc1/clone-draft",
        headers=admin_headers,
        json={"notes": "Updating CGPA threshold"},
    )
    assert cloned.status_code == 201
    v2_id = cloned.json()["version_id"]
    assert v2_id != "ver-p5-lc1"
    assert cloned.json()["version_number"] == 2
    assert cloned.json()["review_status"] == VersionStatus.DRAFT.value

    # Clicking "Edit Published" again while v2 is still an open draft reuses v2 (no duplicate draft)
    reused = await async_client.post(
        "/api/v1/admin/reviews/ver-p5-lc1/clone-draft",
        headers=admin_headers,
        json={"notes": "Second click"},
    )
    assert reused.status_code == 201
    assert reused.json()["version_id"] == v2_id

    # Edit draft v2 (change CGPA 3.5 -> 3.7 and add Recommendation Letter)
    patched = await async_client.patch(
        f"/api/v1/admin/reviews/{v2_id}",
        headers=admin_headers,
        json={
            "requirements": [
                {
                    "type": "academic_cgpa",
                    "operator": "gte",
                    "value": 3.7,
                    "is_mandatory": True,
                    "source_excerpt": "Minimum CGPA 3.70",
                }
            ],
            "required_documents": [
                {"name": "Academic Transcript", "is_mandatory": True},
                {"name": "Recommendation Letter", "is_mandatory": True},
            ],
            "notes": "Raised CGPA and added reference letter",
        },
    )
    assert patched.status_code == 200

    # Version diff vs live v1 baseline
    diff_resp = await async_client.get(f"/api/v1/admin/reviews/{v2_id}/diff", headers=admin_headers)
    assert diff_resp.status_code == 200
    diff = diff_resp.json()
    assert diff["baseline_version_id"] == "ver-p5-lc1"
    assert len(diff["requirements_changed"]) == 1
    assert diff["requirements_changed"][0]["before"]["value"] == 3.5
    assert diff["requirements_changed"][0]["after"]["value"] == 3.7
    assert any(d["name"] == "Recommendation Letter" for d in diff["documents_added"])

    # Approve v2 — automatically archives superseded v1 so only 1 published row remains
    ap2 = await async_client.post(
        f"/api/v1/admin/reviews/{v2_id}/decision",
        headers=admin_headers,
        json={"decision": "approve", "notes": "Publish v2"},
    )
    assert ap2.status_code == 200

    published_q = await async_client.get(
        "/api/v1/admin/reviews?status=approved", headers=admin_headers
    )
    assert published_q.status_code == 200
    pub_ids = [r["version_id"] for r in published_q.json() if r["scholarship_id"] == "sch-p5-lc"]
    assert pub_ids == [v2_id]

    # Version history lists both v2 (approved) and v1 (auto-archived)
    hist = await async_client.get(
        "/api/v1/admin/reviews/scholarships/sch-p5-lc/versions",
        headers=admin_headers,
    )
    assert hist.status_code == 200
    assert len(hist.json()) == 2
    status_by_id = {item["version_id"]: item["status"] for item in hist.json()}
    assert status_by_id[v2_id] == VersionStatus.APPROVED.value
    assert status_by_id["ver-p5-lc1"] == VersionStatus.ARCHIVED.value

    # Rollback to v1 creates a new draft v3 without mutating v1 or v2
    rb = await async_client.post(
        "/api/v1/admin/reviews/ver-p5-lc1/rollback",
        headers=admin_headers,
        json={"notes": "Revert to v1 criteria"},
    )
    assert rb.status_code == 201
    assert rb.json()["version_number"] == 3

    # A rollback is not an editable clone, even for the same admin and parent.
    fresh = await async_client.post(
        "/api/v1/admin/reviews/ver-p5-lc1/clone-draft", headers=admin_headers, json={}
    )
    assert fresh.status_code == 201
    assert fresh.json()["version_id"] != rb.json()["version_id"]
    assert rb.json()["review_status"] == VersionStatus.DRAFT.value

    # Archiving v2 alone now takes the listing out of active discovery (v1 already auto-archived)
    arch2 = await async_client.post(
        f"/api/v1/admin/reviews/{v2_id}/archive",
        headers=admin_headers,
        json={"notes": "Programme closed early"},
    )
    assert arch2.status_code == 200
    assert arch2.json()["review_status"] == VersionStatus.ARCHIVED.value

    archived_q = await async_client.get(
        "/api/v1/admin/reviews?status=archived", headers=admin_headers
    )
    assert archived_q.status_code == 200
    assert any(r["version_id"] == v2_id for r in archived_q.json())

    # Student RBAC check on new endpoints
    assert (
        await async_client.get(f"/api/v1/admin/reviews/{v2_id}/diff", headers=student_headers)
    ).status_code == 403
    assert (
        await async_client.post(
            f"/api/v1/admin/reviews/{v2_id}/archive",
            headers=student_headers,
            json={"notes": "Nope"},
        )
    ).status_code == 403


@pytest.mark.asyncio
async def test_reextract_provider_selector_and_atomic_publish_idempotent_reassessment(
    async_client: AsyncClient,
    async_db,
):
    ctx = await _seed_phase5_users_and_source(async_db)
    admin_headers = {"Authorization": f"Bearer {ctx['admin_token']}"}
    student_headers = {"Authorization": f"Bearer {ctx['student_token']}"}

    # 1. Seed a retrieval and verify provider=offline re-extraction + AuditLog
    async with async_db() as db:
        ret = Retrieval(
            id="ret-p5-reext",
            source_id="src-p5-yk",
            url="https://www.yayasankhazanah.com.my/global-reext",
            status=RetrievalStatus.SUCCESS.value,
            http_status_code=200,
            content_hash="hash-p5-reext",
            cleaned_snapshot=(
                "# Khazanah Global Scholarship 2027\n"
                "Application closing date: 30 June 2027.\n"
                "Must be a Malaysian citizen with minimum CGPA 3.50.\n"
                "Required documents: Academic Transcript and Offer Letter.\n"
            ),
        )
        db.add(ret)
        await db.commit()

    # Student forbidden
    assert (
        await async_client.post(
            "/api/v1/admin/retrievals/ret-p5-reext/reextract?force=true&provider=offline",
            headers=student_headers,
        )
    ).status_code == 403

    with patch("app.services.evidence_verification.create_evidence_verifier") as mock_ver:
        from app.clients.evidence_verifier.base import EvidenceVerifier, VerificationOutcome

        class _NoopVerifier(EvidenceVerifier):
            provider_name = "deterministic_test"

            async def verify_batch(self, *, snapshot: str, claims):
                return [
                    VerificationOutcome(
                        claim_id=c.claim_id,
                        layer_used="deterministic",
                        label=EvidenceLabel.SUPPORTED,
                        confidence=0.95,
                        provider_name=self.provider_name,
                        probabilities={"supported": 0.95, "contradicted": 0.02, "unclear": 0.03},
                        evidence_excerpt=c.source_excerpt,
                        explanation="Verified by test deterministic verifier.",
                    )
                    for c in claims
                ]

        mock_ver.return_value = _NoopVerifier()
        reext = await async_client.post(
            "/api/v1/admin/retrievals/ret-p5-reext/reextract?force=true&provider=offline",
            headers=admin_headers,
        )
    assert reext.status_code == 200
    reext_body = reext.json()
    assert reext_body["version_id"] is not None
    assert reext_body["requirements_count"] >= 1

    async with async_db() as db:
        reext_audits = list(
            (
                await db.scalars(
                    select(AuditLog).where(
                        AuditLog.action == "admin_reextract_retrieval",
                        AuditLog.entity_id == "ret-p5-reext",
                    )
                )
            ).all()
        )
        assert len(reext_audits) == 1
        assert reext_audits[0].changes["provider"] == "offline"

    # 2. Seed student + saved application + completed task + pending deadline reminder on v1
    async with async_db() as db:
        sch = Scholarship(
            id="sch-p5-reassess",
            source_id="src-p5-yk",
            title="JPA Future Talent 2027",
            provider="JPA",
            official_portal_url="https://esilav2.jpa.gov.my/future-2027",
            status="open",
            freshness=FreshnessStatus.FRESH.value,
        )
        v1 = ScholarshipVersion(
            id="ver-p5-ra1",
            scholarship_id="sch-p5-reassess",
            application_cycle="2027",
            version_number=1,
            title="JPA Future Talent 2027",
            deadline=datetime(2027, 7, 15, 15, 59, 59, tzinfo=UTC),
            deadline_type=DeadlineType.FIXED.value,
            status=VersionStatus.APPROVED.value,
            approved_by="usr-p5-admin",
            approved_at=datetime.now(UTC),
        )
        req1 = Requirement(
            id="req-p5-ra1",
            scholarship_version_id="ver-p5-ra1",
            type="academic_cgpa",
            operator="gte",
            value=3.3,
            is_mandatory=True,
            source_excerpt="Minimum CGPA 3.30",
        )
        doc1 = RequiredDocument(
            id="doc-p5-ra1",
            scholarship_version_id="ver-p5-ra1",
            name="SPM Certificate",
            is_mandatory=True,
        )
        v2 = ScholarshipVersion(
            id="ver-p5-ra2",
            scholarship_id="sch-p5-reassess",
            application_cycle="2027",
            version_number=2,
            title="JPA Future Talent 2027",
            deadline=datetime(2027, 8, 15, 15, 59, 59, tzinfo=UTC),
            deadline_type=DeadlineType.FIXED.value,
            status=VersionStatus.DRAFT.value,
            raw_extracted_data={"extraction_warnings": []},
        )
        req2 = Requirement(
            id="req-p5-ra2",
            scholarship_version_id="ver-p5-ra2",
            type="academic_cgpa",
            operator="gte",
            value=3.8,
            is_mandatory=True,
            source_excerpt="Minimum CGPA 3.80",
        )
        doc2a = RequiredDocument(
            id="doc-p5-ra2a",
            scholarship_version_id="ver-p5-ra2",
            name="SPM Certificate",
            is_mandatory=True,
        )
        doc2b = RequiredDocument(
            id="doc-p5-ra2b",
            scholarship_version_id="ver-p5-ra2",
            name="Personal Essay",
            is_mandatory=True,
        )
        profile = StudentProfile(
            id="prof-p5-student",
            user_id="usr-p5-student",
            cgpa=3.5,
            nationality="Malaysian",
            study_level="Undergraduate",
        )
        app = Application(
            id="app-p5-reassess",
            student_id="usr-p5-student",
            scholarship_id="sch-p5-reassess",
            stage=ApplicationStage.PREPARING.value,
        )
        completed_task = ApplicationTask(
            id="task-p5-done",
            application_id="app-p5-reassess",
            title="Upload SPM Certificate",
            task_key="doc:spm_certificate",
            is_completed=True,
            completed_at=datetime.now(UTC),
        )
        stale_rem = Reminder(
            id="rem-p5-old",
            user_id="usr-p5-student",
            application_id="app-p5-reassess",
            reminder_type="deadline",
            remind_at=datetime(2027, 7, 8, 1, 0, 0, tzinfo=UTC),
            message="7 days left",
            is_sent=False,
            is_cancelled=False,
        )
        db.add_all([sch, profile])
        await db.flush()
        db.add_all([v1, v2, app])
        await db.flush()
        db.add_all([req1, doc1, req2, doc2a, doc2b, completed_task, stale_rem])
        await db.commit()

    # Approve v2 triggers atomic reassessment
    pub = await async_client.post(
        "/api/v1/admin/reviews/ver-p5-ra2/decision",
        headers=admin_headers,
        json={"decision": "approve", "notes": "Updated CGPA and essay requirement"},
    )
    assert pub.status_code == 200

    async with async_db() as db:
        tasks = list(
            (
                await db.scalars(
                    select(ApplicationTask).where(
                        ApplicationTask.application_id == "app-p5-reassess"
                    )
                )
            ).all()
        )
        notifs = list(
            (
                await db.scalars(
                    select(Notification).where(Notification.user_id == "usr-p5-student")
                )
            ).all()
        )
        done_task = await db.get(ApplicationTask, "task-p5-done")
        app_row = await db.get(Application, "app-p5-reassess")
        rem_row = await db.get(Reminder, "rem-p5-old")

        # Completed student task & manual stage preserved
        assert done_task is not None and done_task.is_completed is True
        assert app_row is not None and app_row.stage == ApplicationStage.PREPARING.value
        # New reassessment task + notification created
        assert any(t.task_key == "reassess:version:ver-p5-ra2" for t in tasks)
        assert len(notifs) == 1
        assert "Personal Essay" in (notifs[0].content or "") or "CGPA" in (notifs[0].content or "")
        # Old deadline reminder suppressed due to deadline change
        assert rem_row is not None and rem_row.is_cancelled is True

        # Re-running reassess_after_publish is strictly idempotent (0 duplicates)
        count_tasks_before = len(tasks)
        count_notifs_before = len(notifs)
        again = await reassess_after_publish(
            db,
            scholarship_id="sch-p5-reassess",
            new_version_id="ver-p5-ra2",
        )
        await db.commit()
        assert again is True

        tasks_after = list(
            (
                await db.scalars(
                    select(ApplicationTask).where(
                        ApplicationTask.application_id == "app-p5-reassess"
                    )
                )
            ).all()
        )
        notifs_after = list(
            (
                await db.scalars(
                    select(Notification).where(Notification.user_id == "usr-p5-student")
                )
            ).all()
        )
        assert len(tasks_after) == count_tasks_before
        assert len(notifs_after) == count_notifs_before
