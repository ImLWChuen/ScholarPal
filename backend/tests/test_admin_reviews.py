"""Tests for Phase 7 administrator review queue, detail, decisions, publication, and audit."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import settings
from app.core.db import Base
from app.core.security import create_access_token
from app.domain.audit_notifications.models import AuditLog
from app.domain.eligibility_impact.models import Requirement
from app.domain.extraction_review.models import EvidenceCheck, ExtractionReview, RequiredDocument
from app.domain.profile_preparation.models import User
from app.domain.scholarship_discovery.models import (
    Retrieval,
    Scholarship,
    ScholarshipVersion,
    Source,
    VersionStatus,
)
from app.domain.shared_enums import EvidenceLabel, FreshnessStatus, RetrievalStatus, UserRole
from app.repositories.review_repository import StaleReviewDecisionError, review_repository


async def _seed_admin_review_fixtures(async_db) -> dict[str, str]:
    detail_url = (
        "https://www.yayasankhazanah.com.my/scholarship-programmes/"
        "khazanah-global-scholarship-programme"
    )
    async with async_db() as db:
        db.add_all(
            [
                User(
                    id="usr-student-rev",
                    email="student.rev@scholarpal.my",
                    full_name="Student Reviewer",
                    role=UserRole.STUDENT.value,
                    is_active=True,
                    is_verified=True,
                ),
                User(
                    id="usr-admin-1",
                    email="admin1.rev@scholarpal.my",
                    full_name="Admin One",
                    role=UserRole.ADMINISTRATOR.value,
                    is_active=True,
                    is_verified=True,
                ),
                User(
                    id="usr-admin-2",
                    email="admin2.rev@scholarpal.my",
                    full_name="Admin Two",
                    role=UserRole.ADMINISTRATOR.value,
                    is_active=True,
                    is_verified=True,
                ),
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
                ),
            ]
        )
        await db.commit()

    return {
        "detail_url": detail_url,
        "student_token": create_access_token(
            subject="usr-student-rev", role=UserRole.STUDENT.value
        ),
        "admin1_token": create_access_token(
            subject="usr-admin-1", role=UserRole.ADMINISTRATOR.value
        ),
        "admin2_token": create_access_token(
            subject="usr-admin-2", role=UserRole.ADMINISTRATOR.value
        ),
        "service_headers": {"X-Ingestion-Token": settings.INGESTION_API_KEY},
    }


@pytest.mark.asyncio
async def test_clarification_dismissal_and_promotion(async_client, async_db):
    ctx = await _seed_admin_review_fixtures(async_db)
    headers = {"Authorization": f"Bearer {ctx['admin1_token']}"}
    student_headers = {"Authorization": f"Bearer {ctx['student_token']}"}
    queue_url = "/api/v1/admin/reviews"
    async with async_db() as db:
        for key in ("dismiss", "promote"):
            scholarship = Scholarship(
                id=f"sch-{key}",
                source_id="src-yayasan-khazanah",
                title=f"Scholarship {key}",
                provider="Yayasan Khazanah",
                official_portal_url=f"{ctx['detail_url']}/{key}",
                freshness=FreshnessStatus.UNCERTAIN.value,
                deadline=datetime(2020, 1, 1, tzinfo=UTC) if key == "dismiss" else None,
            )
            db.add(scholarship)
            await db.flush()
            db.add(
                ExtractionReview(
                    id=key,
                    scholarship_id=scholarship.id,
                    source_url=scholarship.official_portal_url,
                    review_status="needs_clarification",
                    extracted_data={
                        "retrieval_id": None,
                        "clarification_reason": "application_cycle_missing",
                    },
                )
            )
        await db.commit()

    dismiss_url = f"{queue_url}/clarifications/dismiss/dismiss"
    assert (
        await async_client.post(dismiss_url, headers=headers, params={"notes": "Outdated"})
    ).status_code == 200
    assert (await async_client.post(dismiss_url, headers=headers)).status_code == 409
    for status in (
        "pending_review",
        "needs_clarification",
        "freshness_uncertain",
        "deadline_passed",
    ):
        response = await async_client.get(queue_url, headers=headers, params={"status": status})
        assert response.status_code == 200
        assert all(item["id"] != "dismiss" for item in response.json())
    for status in ("rejected", "all"):
        response = await async_client.get(queue_url, headers=headers, params={"status": status})
        item = next(item for item in response.json() if item["id"] == "dismiss")
        assert item["review_status"] == "rejected"
        assert item["admin_notes"] == "Outdated"
        assert item["clarification_reason"] == "application_cycle_missing"
    detail = (await async_client.get(f"{queue_url}/dismiss", headers=headers)).json()
    assert any(
        entry["action"] == "admin_dismiss_clarification" for entry in detail["audit_history"]
    )

    promote_url = f"{queue_url}/clarifications/promote/promote"
    for payload in ({}, {"application_cycle": "TBD"}, {"application_cycle": ""}):
        assert (
            await async_client.post(promote_url, headers=headers, json=payload)
        ).status_code == 422
    payload = {
        "application_cycle": "2099",
        "title": "Reviewed Scholarship",
        "deadline": "2099-05-31",
        "requirements": [{"type": "study_level", "operator": "eq", "value": "Undergraduate"}],
        "required_documents": [{"name": "Transcript"}],
        "notes": "Cycle verified against provider.",
    }
    assert (
        await async_client.post(promote_url, headers=student_headers, json=payload)
    ).status_code == 403
    assert (
        await async_client.post(
            f"{queue_url}/clarifications/unknown/promote", headers=headers, json=payload
        )
    ).status_code == 404
    response = await async_client.post(promote_url, headers=headers, json=payload)
    assert response.status_code == 201, response.text
    created = response.json()
    version_id = created["version_id"]
    assert created["review_status"] == "draft"
    assert created["retrieval_id"] is None
    assert created["application_cycle"] == "2099"
    assert len(created["requirements"]) == len(created["required_documents"]) == 1
    assert any(
        entry["action"] == "clarification_promoted_to_draft" for entry in created["audit_history"]
    )
    async with async_db() as db:
        clarification = await db.get(ExtractionReview, "promote")
        assert clarification.review_status == "resolved"
        assert clarification.extracted_data["scholarship_version_id"] == version_id
        assert await review_repository.get_published_scholarship(db, "sch-promote") is None
    assert (await async_client.post(promote_url, headers=headers, json=payload)).status_code == 409
    for status in ("needs_clarification", "all"):
        response = await async_client.get(queue_url, headers=headers, params={"status": status})
        assert all(item["id"] != "promote" for item in response.json())
    decision = await async_client.post(
        f"{queue_url}/{version_id}/decision",
        headers=headers,
        json={"decision": "approve", "expected_status": "draft"},
    )
    assert decision.status_code == 200, decision.text
    async with async_db() as db:
        published = await review_repository.get_published_scholarship(db, "sch-promote")
        assert published is not None
        assert published[1].id == version_id

    # Competing administrators must review a replacement against the current publication.
    other_headers = {"Authorization": f"Bearer {ctx['admin2_token']}"}
    clone_url = f"{queue_url}/{version_id}/clone-draft"
    first = await async_client.post(clone_url, headers=headers, json={})
    second = await async_client.post(clone_url, headers=other_headers, json={})
    assert first.status_code == second.status_code == 201
    assert first.json()["id"] != second.json()["id"]
    for draft, actor, expected in [
        (first.json(), headers, 200),
        (second.json(), other_headers, 409),
    ]:
        response = await async_client.post(
            f"{queue_url}/{draft['id']}/decision",
            headers=actor,
            json={"decision": "approve", "expected_revision": draft["content_revision"]},
        )
        assert response.status_code == expected, response.text

    # Clearing stale pre-filled deadline & description during promotion must not revert to old data
    async with async_db() as db:
        stale_sch = Scholarship(
            id="sch-promote-clear",
            source_id="src-yayasan-khazanah",
            title="Stale Clarification Scholarship",
            provider="Yayasan Khazanah",
            official_portal_url=f"{ctx['detail_url']}/clear",
            freshness=FreshnessStatus.UNCERTAIN.value,
            deadline=datetime(2020, 1, 1, tzinfo=UTC),
        )
        db.add(stale_sch)
        await db.flush()
        db.add(
            ExtractionReview(
                id="promote-clear",
                scholarship_id=stale_sch.id,
                source_url=stale_sch.official_portal_url,
                review_status="needs_clarification",
                extracted_data={
                    "retrieval_id": None,
                    "cleaned_snapshot": "Huge snapshot text should not bloat raw_extracted_data",
                    "clarification_reason": "application_cycle_missing",
                    "raw_extracted_data": {"description": "Old stale description"},
                },
            )
        )
        await db.commit()

    clear_url = f"{queue_url}/clarifications/promote-clear/promote"
    assert (
        await async_client.post(
            clear_url,
            headers=headers,
            json={"application_cycle": "2099", "deadline": "2099-05-31", "clear_deadline": True},
        )
    ).status_code == 422
    clear_resp = await async_client.post(
        clear_url,
        headers=headers,
        json={"application_cycle": "2099", "description": "", "clear_deadline": True},
    )
    assert clear_resp.status_code == 201, clear_resp.text
    cleared = clear_resp.json()
    assert cleared["deadline"] is None
    assert cleared["description"] is None
    assert "cleaned_snapshot" not in (cleared.get("raw_extracted_data") or {})


@pytest.mark.asyncio
async def test_admin_extract_file_preview_and_provenance_attachment(async_client, async_db):
    ctx = await _seed_admin_review_fixtures(async_db)
    headers = {"Authorization": f"Bearer {ctx['admin1_token']}"}
    student_headers = {"Authorization": f"Bearer {ctx['student_token']}"}
    extract_url = "/api/v1/admin/reviews/extract-file"

    brochure_text = (
        b"Khazanah Global Scholarship Programme 2027 Intake\n\n"
        b"Scholarship Coverage\nFull\n"
        b"The scholarship covers full tuition fees, monthly living allowance, and return airfare.\n"
        b"Service bond: 5-year service bond upon graduation.\n\n"
        b"Eligibility Requirements:\n"
        b"- Malaysian citizen\n"
        b"- Minimum CGPA of 3.50 for Undergraduate study\n"
        b"- Must submit Official Academic Transcript and MyKad copy\n"
    )

    # RBAC and file-type validation
    assert (
        await async_client.post(
            extract_url,
            headers=student_headers,
            files={"file": ("brochure.txt", brochure_text, "text/plain")},
            data={"provider": "offline"},
        )
    ).status_code == 403
    assert (
        await async_client.post(
            extract_url,
            headers=headers,
            files={"file": ("payload.exe", b"not allowed", "application/octet-stream")},
            data={"provider": "offline"},
        )
    ).status_code == 422
    assert (
        await async_client.post(
            extract_url,
            headers=headers,
            files={"file": ("fake.pdf", b"not a real pdf header", "application/pdf")},
            data={"provider": "offline"},
        )
    ).status_code == 422

    # Seed an initial draft version so we can test provenance attachment after preview
    ingest_resp = await async_client.post(
        "/api/v1/ingestion/retrievals",
        headers=ctx["service_headers"],
        json={
            "source_id": "src-yayasan-khazanah",
            "url": ctx["detail_url"],
            "status": "success",
            "http_status_code": 200,
            "cleaned_snapshot": (
                "# Khazanah Global Scholarship Programme\n\n"
                "2027 intake closing date: 31 March 2027.\n"
                "Minimum CGPA 3.50. See brochure PDF for full coverage details."
            ),
            "title": "Khazanah Global Scholarship Programme",
            "programme_key": "khazanah-global-scholarship-programme",
            "application_cycle": "2027",
            "retrieved_at": "2026-12-01T02:00:00+00:00",
        },
    )
    assert ingest_resp.status_code == 201, ingest_resp.text

    # Valid file returns complete preview (cycle, requirements, financial value) without writing DB
    async with async_db() as db:
        versions = (await db.scalars(select(ScholarshipVersion))).all()
        versions_before = len(versions)
        draft_version_id = versions[0].id
        original_retrieval_id = versions[0].retrieval_id

    resp = await async_client.post(
        extract_url,
        headers=headers,
        files={"file": ("khazanah-2027.txt", brochure_text, "text/plain")},
        data={"provider": "offline", "default_provider": "Yayasan Khazanah"},
    )
    assert resp.status_code == 200, resp.text
    preview = resp.json()
    assert preview["filename"] == "khazanah-2027.txt"
    assert preview["provider_used"] == "offline"
    assert preview["application_cycle"] == "2027"
    assert preview["coverage_details"] is not None
    assert preview["coverage_details"]["bond_years"] == 5
    assert preview["requirements"]
    assert len(preview["content_hash"]) == 64

    async with async_db() as db:
        versions_after = len((await db.scalars(select(ScholarshipVersion))).all())
        assert versions_after == versions_before

    # Saving draft with attached_document creates an immutable retrieval containing the file text
    patch_resp = await async_client.patch(
        f"/api/v1/admin/reviews/{draft_version_id}",
        headers=headers,
        json={
            "expected_status": "draft",
            "coverage_details": {
                "tuition": "Full tuition fees",
                "monthly_allowance": 2500,
                "currency": "RM",
                "bond_required": True,
                "bond_years": 5,
            },
            "attached_document": {
                "filename": preview["filename"],
                "source_type": preview["source_type"],
                "content_hash": preview["content_hash"],
                "cleaned_text": preview["cleaned_text"],
            },
        },
    )
    assert patch_resp.status_code == 200, patch_resp.text
    patched = patch_resp.json()
    assert patched["coverage_details"]["monthly_allowance"] == 2500
    assert patched["coverage_details"]["bond_years"] == 5
    assert patched["retrieval_id"] != original_retrieval_id
    assert "Khazanah Global Scholarship Programme 2027 Intake" in (
        patched["cleaned_snapshot"] or ""
    )
    assert any(doc["title"] == "khazanah-2027.txt" for doc in patched["source_documents"])


@pytest.mark.asyncio
async def test_admin_reviews_rbac_and_detail_with_jev_evidence(
    async_client: AsyncClient,
    async_db,
):
    ctx = await _seed_admin_review_fixtures(async_db)

    ingest_resp = await async_client.post(
        "/api/v1/ingestion/retrievals",
        headers=ctx["service_headers"],
        json={
            "source_id": "src-yayasan-khazanah",
            "url": ctx["detail_url"],
            "status": "success",
            "http_status_code": 200,
            "cleaned_snapshot": (
                "# Khazanah Global Scholarship Programme\n\n"
                "2026 intake closing date: 31 March 2026.\n"
                "Minimum CGPA 3.50."
            ),
            "title": "Khazanah Global Scholarship Programme",
            "programme_key": "khazanah-global-scholarship-programme",
            "application_cycle": "2026",
            "retrieved_at": "2026-12-01T02:00:00+00:00",
        },
    )
    assert ingest_resp.status_code == 201
    retrieval_id = ingest_resp.json()["id"]

    async with async_db() as db:
        version = (await db.execute(select(ScholarshipVersion))).scalars().one()
        # Replace any deterministically auto-extracted rows with controlled fixture rows.
        await db.execute(
            delete(EvidenceCheck).where(EvidenceCheck.scholarship_version_id == version.id)
        )
        await db.execute(
            delete(Requirement).where(Requirement.scholarship_version_id == version.id)
        )
        req = Requirement(
            id="req-cgpa-1",
            scholarship_version_id=version.id,
            type="academic_cgpa",
            operator="gte",
            value=3.5,
            is_mandatory=True,
            source_excerpt="Minimum CGPA 3.50.",
            is_subjective=False,
        )
        doc = RequiredDocument(
            id="doc-trans-1",
            scholarship_version_id=version.id,
            name="Academic Transcript",
            description="Latest official transcript",
            is_mandatory=True,
            format_instructions="PDF under 5MB",
        )
        jev = EvidenceCheck(
            id="ev-jev-1",
            scholarship_version_id=version.id,
            requirement_id=req.id,
            retrieval_id=retrieval_id,
            jev_label=EvidenceLabel.SUPPORTED.value,
            probabilities={"supported": 0.94, "unclear": 0.04, "contradicted": 0.02},
            confidence=0.94,
            evidence_excerpt="Minimum CGPA 3.50.",
        )
        clarify = ExtractionReview(
            id="rev-note-1",
            scholarship_id=version.scholarship_id,
            source_url=ctx["detail_url"],
            extracted_data={
                "scholarship_version_id": version.id,
                "retrieval_id": retrieval_id,
            },
            review_status="needs_clarification",
            admin_notes="Confirm bond tenure wording.",
        )
        db.add_all([req, doc, jev, clarify])
        await db.commit()
        version_id = version.id

    # RBAC checks: unauthenticated -> 401, student -> 403
    assert (await async_client.get("/api/v1/admin/reviews")).status_code == 401
    assert (await async_client.get(f"/api/v1/admin/reviews/{version_id}")).status_code == 401
    assert (
        await async_client.post(
            f"/api/v1/admin/reviews/{version_id}/decision",
            json={"decision": "approve"},
        )
    ).status_code == 401

    student_headers = {"Authorization": f"Bearer {ctx['student_token']}"}
    assert (
        await async_client.get("/api/v1/admin/reviews", headers=student_headers)
    ).status_code == 403
    assert (
        await async_client.get(f"/api/v1/admin/reviews/{version_id}", headers=student_headers)
    ).status_code == 403
    assert (
        await async_client.post(
            f"/api/v1/admin/reviews/{version_id}/decision",
            headers=student_headers,
            json={"decision": "approve"},
        )
    ).status_code == 403

    url = f"/api/v1/admin/reviews/{version_id}"
    for headers, expected in (({}, 401), (student_headers, 403)):
        assert (
            await async_client.patch(url, headers=headers, json={"title": "Edit"})
        ).status_code == expected
        assert (await async_client.post(url + "/reverify", headers=headers)).status_code == expected

    # Admin queue & detail inspection
    admin_headers = {"Authorization": f"Bearer {ctx['admin1_token']}"}
    queue_resp = await async_client.get("/api/v1/admin/reviews", headers=admin_headers)
    assert queue_resp.status_code == 200
    queue = queue_resp.json()
    assert len(queue) == 1
    assert queue[0]["version_id"] == version_id
    assert queue[0]["title"] == "Khazanah Global Scholarship Programme"
    assert queue[0]["provider"] == "Yayasan Khazanah"
    assert queue[0]["application_cycle"] == "2026"
    assert queue[0]["retrieved_at"] is not None
    assert queue[0]["review_status"] == "draft"
    assert queue[0]["evidence_check_count"] == 1
    assert queue[0]["latest_jev_verdict"] == "supported"

    detail_resp = await async_client.get(
        f"/api/v1/admin/reviews/{version_id}",
        headers=admin_headers,
    )
    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    assert detail["official_portal_url"] == ctx["detail_url"]
    assert "Minimum CGPA 3.50." in detail["cleaned_snapshot"]
    assert len(detail["requirements"]) == 1
    assert detail["requirements"][0]["type"] == "academic_cgpa"
    assert len(detail["required_documents"]) == 1
    assert detail["required_documents"][0]["name"] == "Academic Transcript"
    assert len(detail["evidence_checks"]) == 1
    assert detail["evidence_checks"][0]["jev_label"] == "supported"
    (insight,) = detail["requirement_verifications"]
    loc = insight["excerpt_location"]
    assert detail["cleaned_snapshot"][loc["start"] : loc["end"]] == loc["matched_text"]
    assert loc["status"] == "located" and loc["matched_text"] in loc["context"]
    assert insight["numeric_precheck"]["verdict"] == "supported"

    assert detail["clarification_notes"] == ["Confirm bond tenure wording."]

    assert (
        await async_client.get("/api/v1/admin/reviews/ver-nonexistent", headers=admin_headers)
    ).status_code == 404


@pytest.mark.asyncio
async def test_correct_and_reverify_draft(async_client, async_db, monkeypatch):
    ctx = await _seed_admin_review_fixtures(async_db)
    headers = {"Authorization": f"Bearer {ctx['admin1_token']}"}
    quote = "Maximum age of 21 years as at the enrolment date."
    async with async_db() as db:
        scholarship = Scholarship(
            id="sch-edit",
            source_id="src-yayasan-khazanah",
            title="Published",
            official_portal_url=ctx["detail_url"],
            provider="Foundation",
        )
        retrieval = Retrieval(
            id="ret-edit",
            source_id=scholarship.source_id,
            url=ctx["detail_url"],
            status="success",
            cleaned_snapshot=quote,
        )
        draft = ScholarshipVersion(
            id="edit",
            scholarship_id=scholarship.id,
            title="Original",
            application_cycle="2026",
            retrieval_id=retrieval.id,
            status="draft",
        )
        db.add_all([scholarship, retrieval, draft])
        await db.commit()
    url = "/api/v1/admin/reviews/edit"

    async def patch(payload):
        return await async_client.patch(url, json=payload, headers=headers)

    async def verify():
        return await async_client.post(url + "/reverify", headers=headers)

    rule = {"type": "age_max", "operator": "lte", "value": 21, "source_excerpt": quote}
    for bad in (
        {},
        {"expected_status": "draft"},
        {"expected_revision": "alone"},
        {"clear_deadline": True, "deadline": "2027-08-01"},
        {"requirements": [{**rule, "id": "a"}, {**rule, "id": "a"}]},
    ):
        assert (await patch(bad)).status_code == 422
    assert (await patch({"title": "X", "expected_status": "deferred"})).status_code == 409
    saved = await patch(
        {
            "title": "Revised",
            "application_cycle": "2027",
            "description": "Edited",
            "deadline": "2027-09-01T00:00:00Z",
            "coverage_details": {"summary": "Tuition"},
            "requirements": [rule, rule, rule],
            "required_documents": [{"name": "Transcript"}],
            "notes": "Review",
        }
    )
    assert saved.status_code == 200, saved.text
    data = saved.json()
    assert data["deadline"].startswith("2027-09-01") and data["application_cycle"] == "2027"
    assert data["description"] == "Edited" and data["coverage_details"]["summary"] == "Tuition"
    event = data["audit_history"][-1]
    assert event["action"] == "version_corrected" and event["changes"]["notes"] == "Review"
    assert (
        event["changes"]["before"]["title"] == "Original"
        and event["changes"]["after"]["title"] == "Revised"
    )
    from app.repositories.audit_repository import audit_log_repository

    async def check_atomic(db, **kwargs):
        assert kwargs["commit"] is False
        raise RuntimeError("Simulated audit failure")

    with monkeypatch.context() as patcher:
        patcher.setattr(audit_log_repository, "record_event", check_atomic)
        with pytest.raises(RuntimeError, match="Simulated audit failure"):
            await verify()
    assert (await async_client.get(url, headers=headers)).json()["evidence_checks"] == []
    verified = await verify()
    assert verified.status_code == 200, verified.text
    data = verified.json()
    assert len(data["evidence_checks"]) == 3
    assert "enrolment date" in " ".join(
        data["requirement_verifications"][0]["numeric_precheck"]["qualifiers"]
    )
    keep, edit, remove = [r["id"] for r in data["requirements"]]
    document = data["required_documents"][0]["id"]
    saved = await patch(
        {
            "clear_deadline": True,
            "requirements": [{**rule, "id": keep}, {**rule, "id": edit, "value": 18}],
            "required_documents": [{"id": document, "name": "Certified transcript"}],
        }
    )
    assert saved.status_code == 200, saved.text
    data = saved.json()
    assert (
        data["deadline"] is None and data["required_documents"][0]["name"] == "Certified transcript"
    )
    assert [c["requirement_id"] for c in data["evidence_checks"]] == [keep]
    assert remove not in {r["id"] for r in data["requirements"]}
    data = (await verify()).json()
    assert (
        data["review_status"] == "draft"
        and data["approved_at"] is None
        and data["approved_by"] is None
    )
    assert {c["requirement_id"]: c["jev_label"] for c in data["evidence_checks"]} == {
        keep: "supported",
        edit: "contradicted",
    }
    assert data["audit_history"][-1]["changes"] == {"checked_count": 2, "skipped_stale_count": 0}
    assert data["audit_history"][-1]["action"] == "evidence_reverified"
    async with async_db() as db:
        db.add(
            ScholarshipVersion(
                id="newer",
                scholarship_id="sch-edit",
                title="Newer",
                application_cycle="2028",
                version_number=2,
                status="approved",
            )
        )
        await db.commit()
        parent = await db.get(Scholarship, "sch-edit")
        assert parent.title == "Published" and parent.deadline is None and parent.status == "open"
    assert (await patch({"application_cycle": "2028"})).status_code == 409
    token = data["content_revision"]
    assert len(token) == 64
    changed = await patch(
        {"expected_revision": token, "requirements": [{**rule, "id": keep, "is_mandatory": False}]}
    )
    assert changed.status_code == 200
    assert changed.json()["evidence_checks"] == []
    assert (await patch({"expected_revision": token, "title": "Stale"})).status_code == 409
    decision = {"decision": "reject", "expected_revision": token}
    assert (
        await async_client.post(url + "/decision", headers=headers, json=decision)
    ).status_code == 409
    decision["expected_revision"] = changed.json()["content_revision"]
    assert (
        await async_client.post(url + "/decision", headers=headers, json=decision)
    ).status_code == 200
    assert (await patch({"title": "Another edit"})).status_code == 409
    assert (await verify()).status_code == 409


@pytest.mark.asyncio
async def test_phase7_completion_check_approve_defer_publish_and_audit_trail(
    async_client: AsyncClient,
    async_db,
):
    """
    Phase 7 completion check:
    1. Approve initial version (v1).
    2. Crawl revised deadline (v2) and defer it -> students still see v1's deadline;
       deferred item remains discoverable via `?status=deferred`.
    3. Approve v2 -> student discovery shows new deadline and audit history records both decisions.
    """
    ctx = await _seed_admin_review_fixtures(async_db)
    admin1_headers = {"Authorization": f"Bearer {ctx['admin1_token']}"}
    admin2_headers = {"Authorization": f"Bearer {ctx['admin2_token']}"}

    # Crawl v1 and set its extracted deadline to 2027-03-31
    await async_client.post(
        "/api/v1/ingestion/retrievals",
        headers=ctx["service_headers"],
        json={
            "source_id": "src-yayasan-khazanah",
            "url": ctx["detail_url"],
            "status": "success",
            "http_status_code": 200,
            "cleaned_snapshot": (
                "# Khazanah Global\n\n2027 intake closing date: 31 March 2027. "
                "Full tuition coverage."
            ),
            "title": "Khazanah Global Scholarship Programme",
            "programme_key": "khazanah-global-scholarship-programme",
            "application_cycle": "2027",
            "retrieved_at": "2026-12-01T02:00:00+00:00",
        },
    )
    v1_deadline = datetime(2027, 3, 31, 23, 59, tzinfo=UTC)
    v2_deadline = datetime(2027, 4, 30, 23, 59, tzinfo=UTC)

    async with async_db() as db:
        v1 = (await db.execute(select(ScholarshipVersion))).scalars().one()
        v1.deadline = v1_deadline
        sch = await db.get(Scholarship, v1.scholarship_id)
        assert sch is not None
        sch.deadline = None
        await db.commit()
        sch_id = sch.id
        v1_id = v1.id

        # Unapproved scholarship is not published for students yet
        assert await review_repository.get_published_scholarship(db, sch_id) is None

    # 1. Admin 1 approves initial version (v1)
    app_v1 = await async_client.post(
        f"/api/v1/admin/reviews/{v1_id}/decision",
        headers=admin1_headers,
        json={"decision": "approve", "notes": "Verified against official portal."},
    )
    assert app_v1.status_code == 200
    assert app_v1.json()["review_status"] == "approved"
    assert app_v1.json()["approved_by"] == "usr-admin-1"

    async with async_db() as db:
        published_after_v1 = await review_repository.get_published_scholarship(db, sch_id)
        assert published_after_v1 is not None
        pub_sch, pub_ver = published_after_v1
        assert pub_ver.id == v1_id
        assert pub_sch.deadline == v1_deadline.replace(tzinfo=None)

    # 2. Crawl revised deadline -> creates v2 draft
    await async_client.post(
        "/api/v1/ingestion/retrievals",
        headers=ctx["service_headers"],
        json={
            "source_id": "src-yayasan-khazanah",
            "url": ctx["detail_url"],
            "status": "success",
            "http_status_code": 200,
            "cleaned_snapshot": (
                "# Khazanah Global\n\n2027 intake closing date: 30 April 2027. "
                "Full tuition coverage."
            ),
            "title": "Khazanah Global Scholarship Programme",
            "programme_key": "khazanah-global-scholarship-programme",
            "application_cycle": "2027",
            "retrieved_at": "2026-12-02T02:00:00+00:00",
        },
    )
    async with async_db() as db:
        v2 = (
            (
                await db.execute(
                    select(ScholarshipVersion)
                    .where(ScholarshipVersion.version_number == 2)
                    .order_by(ScholarshipVersion.created_at.desc())
                )
            )
            .scalars()
            .one()
        )
        v2.deadline = v2_deadline
        await db.commit()
        v2_id = v2.id

    # Admin 1 defers v2
    defer_v2 = await async_client.post(
        f"/api/v1/admin/reviews/{v2_id}/decision",
        headers=admin1_headers,
        json={"decision": "defer", "notes": "Waiting for sponsor confirmation notice."},
    )
    assert defer_v2.status_code == 200
    assert defer_v2.json()["previous_status"] == "draft"
    assert defer_v2.json()["review_status"] == "deferred"

    # Deferred item can be filtered cleanly
    deferred_queue = await async_client.get(
        "/api/v1/admin/reviews",
        params={"status": "deferred"},
        headers=admin2_headers,
    )
    assert deferred_queue.status_code == 200
    assert [item["version_id"] for item in deferred_queue.json()] == [v2_id]

    # Students still see v1's original approved deadline (2026-03-31)
    async with async_db() as db:
        published_while_deferred = await review_repository.get_published_scholarship(db, sch_id)
        assert published_while_deferred is not None
        assert published_while_deferred[1].id == v1_id
        assert published_while_deferred[1].deadline == v1_deadline.replace(tzinfo=None)
        assert published_while_deferred[0].deadline == v1_deadline.replace(tzinfo=None)

    # 3. Admin 2 approves the deferred revision (v2)
    app_v2 = await async_client.post(
        f"/api/v1/admin/reviews/{v2_id}/decision",
        headers=admin2_headers,
        json={
            "decision": "approve",
            "notes": "Confirmed extended deadline on portal.",
            "expected_status": "deferred",
        },
    )
    assert app_v2.status_code == 200
    assert app_v2.json()["previous_status"] == "deferred"
    assert app_v2.json()["review_status"] == "approved"
    assert app_v2.json()["approved_by"] == "usr-admin-2"

    # Student-facing discovery now shows v2's new deadline (2026-04-30)
    async with async_db() as db:
        published_after_v2 = await review_repository.get_published_scholarship(db, sch_id)
        assert published_after_v2 is not None
        assert published_after_v2[1].id == v2_id
        assert published_after_v2[1].deadline == v2_deadline.replace(tzinfo=None)
        assert published_after_v2[0].deadline == v2_deadline.replace(tzinfo=None)

    # Audit history identifies both decisions and the successful reassessment on v2.
    v2_detail = await async_client.get(
        f"/api/v1/admin/reviews/{v2_id}",
        headers=admin1_headers,
    )
    assert v2_detail.status_code == 200
    history = v2_detail.json()["audit_history"]
    assert len(history) == 3
    assert history[0]["action"] == "review_defer"
    assert history[0]["actor_id"] == "usr-admin-1"
    assert history[0]["changes"]["notes"] == "Waiting for sponsor confirmation notice."
    assert history[1]["action"] == "review_approve"
    assert history[1]["actor_id"] == "usr-admin-2"
    assert history[1]["changes"]["notes"] == "Confirmed extended deadline on portal."
    assert history[2]["action"] == "version_reassessed"
    assert history[2]["entity_id"] == v2_id


@pytest.mark.asyncio
async def test_reject_stale_decision_concurrency_and_atomic_rollback(
    async_client: AsyncClient,
    async_db,
    tmp_path: Path,
):
    ctx = await _seed_admin_review_fixtures(async_db)
    admin1_headers = {"Authorization": f"Bearer {ctx['admin1_token']}"}
    admin2_headers = {"Authorization": f"Bearer {ctx['admin2_token']}"}

    # Crawl v1 and approve it
    await async_client.post(
        "/api/v1/ingestion/retrievals",
        headers=ctx["service_headers"],
        json={
            "source_id": "src-yayasan-khazanah",
            "url": ctx["detail_url"],
            "status": "success",
            "http_status_code": 200,
            "cleaned_snapshot": (
                "# Khazanah Global\n\n2027 intake closing date: 31 March 2027. "
                "Full tuition coverage."
            ),
            "title": "Khazanah Global Scholarship Programme",
            "programme_key": "khazanah-global-scholarship-programme",
            "application_cycle": "2027",
        },
    )
    async with async_db() as db:
        v1 = (await db.execute(select(ScholarshipVersion))).scalars().one()
        v1_id = v1.id
        sch_id = v1.scholarship_id

    assert (
        await async_client.post(
            f"/api/v1/admin/reviews/{v1_id}/decision",
            headers=admin1_headers,
            json={"decision": "approve"},
        )
    ).status_code == 200

    # Stale decision from admin 2 on already-approved v1 -> 409 Conflict
    stale_resp = await async_client.post(
        f"/api/v1/admin/reviews/{v1_id}/decision",
        headers=admin2_headers,
        json={"decision": "reject", "notes": "Stale screen reject"},
    )
    assert stale_resp.status_code == 409

    # Crawl v2 and reject it -> keeps v1 published and prevents re-approval
    await async_client.post(
        "/api/v1/ingestion/retrievals",
        headers=ctx["service_headers"],
        json={
            "source_id": "src-yayasan-khazanah",
            "url": ctx["detail_url"],
            "status": "success",
            "http_status_code": 200,
            "cleaned_snapshot": "# Khazanah Global\n\n2027 intake closing date: 15 May 2027.",
            "title": "Khazanah Global Updated Title",
            "programme_key": "khazanah-global-scholarship-programme",
            "application_cycle": "2027",
        },
    )
    async with async_db() as db:
        v2 = (
            (
                await db.execute(
                    select(ScholarshipVersion).where(ScholarshipVersion.version_number == 2)
                )
            )
            .scalars()
            .one()
        )
        v2_id = v2.id

    rej_v2 = await async_client.post(
        f"/api/v1/admin/reviews/{v2_id}/decision",
        headers=admin1_headers,
        json={"decision": "reject", "notes": "Unverified mirror"},
    )
    assert rej_v2.status_code == 200
    assert rej_v2.json()["review_status"] == "rejected"

    # Attempt to overwrite rejected decision or mismatch expected_status -> 409 Conflict
    assert (
        await async_client.post(
            f"/api/v1/admin/reviews/{v2_id}/decision",
            headers=admin2_headers,
            json={"decision": "approve"},
        )
    ).status_code == 409

    async with async_db() as db:
        pub = await review_repository.get_published_scholarship(db, sch_id)
        assert pub is not None
        assert pub[1].id == v1_id

    # Atomic rollback if audit log insertion fails during transition
    await async_client.post(
        "/api/v1/ingestion/retrievals",
        headers=ctx["service_headers"],
        json={
            "source_id": "src-yayasan-khazanah",
            "url": ctx["detail_url"],
            "status": "success",
            "http_status_code": 200,
            "cleaned_snapshot": (
                "# Khazanah Global\n\n2027 intake closing date: 20 May 2027. Full tuition coverage."
            ),
            "title": "Khazanah Global Rollback Title",
            "programme_key": "khazanah-global-scholarship-programme",
            "application_cycle": "2027",
        },
    )
    async with async_db() as db:
        v3 = (
            (
                await db.execute(
                    select(ScholarshipVersion).where(ScholarshipVersion.version_number == 3)
                )
            )
            .scalars()
            .one()
        )
        v3_id = v3.id

    with patch(
        "app.repositories.review_repository.audit_log_repository.record_event",
        side_effect=RuntimeError("Audit log failure"),
    ):
        with pytest.raises(RuntimeError, match="Audit log failure"):
            async with async_db() as db:
                await review_repository.apply_decision(
                    db,
                    version_id=v3_id,
                    admin_id="usr-admin-1",
                    decision="approve",
                )

    async with async_db() as db:
        v3_reloaded = await db.get(ScholarshipVersion, v3_id)
        assert v3_reloaded is not None
        assert v3_reloaded.status == VersionStatus.DRAFT.value

    # Concurrent decision race on file-backed SQLite: exactly one admin wins, other gets stale error
    db_file = tmp_path / "concurrent_review.db"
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
            db.add_all(
                [
                    User(
                        id="admin-race-1",
                        email="race1@scholarpal.my",
                        full_name="Race Admin 1",
                        role=UserRole.ADMINISTRATOR.value,
                        is_active=True,
                        is_verified=True,
                    ),
                    User(
                        id="admin-race-2",
                        email="race2@scholarpal.my",
                        full_name="Race Admin 2",
                        role=UserRole.ADMINISTRATOR.value,
                        is_active=True,
                        is_verified=True,
                    ),
                    Source(
                        id="src-race",
                        name="Yayasan Khazanah",
                        base_url="https://www.yayasankhazanah.com.my",
                        config={},
                        schedule="0 2 * * *",
                        is_active=True,
                    ),
                    Scholarship(
                        id="sch-race",
                        source_id="src-race",
                        title="Race Scholarship",
                        provider="Yayasan Khazanah",
                        programme_key="race-scholarship",
                        official_portal_url="https://example.my/race",
                        status="open",
                        freshness="fresh",
                    ),
                    ScholarshipVersion(
                        id="ver-race",
                        scholarship_id="sch-race",
                        application_cycle="2027",
                        version_number=1,
                        title="Race Scholarship",
                        status=VersionStatus.DRAFT.value,
                    ),
                ]
            )
            await db.commit()

        async def decide_worker(admin_id: str, action: str) -> str:
            async with session_factory() as session:
                try:
                    resp = await review_repository.apply_decision(
                        session,
                        version_id="ver-race",
                        admin_id=admin_id,
                        decision=action,
                    )
                    return f"ok:{resp.review_status.value}"
                except StaleReviewDecisionError:
                    return "conflict"

        res_a, res_b = await asyncio.gather(
            decide_worker("admin-race-1", "approve"),
            decide_worker("admin-race-2", "reject"),
        )
        assert sorted([res_a, res_b]) in (
            ["conflict", "ok:approved"],
            ["conflict", "ok:rejected"],
        )
        async with session_factory() as db:
            audits = list(
                (await db.execute(select(AuditLog).where(AuditLog.entity_id == "ver-race")))
                .scalars()
                .all()
            )
            assert len(audits) == 1
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_pr22_clarification_queue_superseded_approval_and_freshness_provenance(
    async_client: AsyncClient,
    async_db,
):
    ctx = await _seed_admin_review_fixtures(async_db)
    admin_headers = {"Authorization": f"Bearer {ctx['admin1_token']}"}

    # 1. Missing-cycle crawl creates versionless clarification visible in queue & detail
    await async_client.post(
        "/api/v1/ingestion/retrievals",
        headers=ctx["service_headers"],
        json={
            "source_id": "src-yayasan-khazanah",
            "url": "https://www.yayasankhazanah.com.my/scholarship-programmes/clarify-me",
            "status": "success",
            "http_status_code": 200,
            "cleaned_snapshot": (
                "# Clarify Programme\n\nApplications open yearly without year label."
            ),
            "title": "Clarify Programme",
            "programme_key": "clarify-me",
        },
    )

    queue_resp = await async_client.get(
        "/api/v1/admin/reviews",
        params={"status": "needs_clarification"},
        headers=admin_headers,
    )
    assert queue_resp.status_code == 200
    clar_items = queue_resp.json()
    assert len(clar_items) == 1
    clar_item = clar_items[0]
    assert clar_item["version_id"] is None
    assert clar_item["clarification_id"] == clar_item["id"]
    assert clar_item["application_cycle"] is None
    assert clar_item["review_status"] == "needs_clarification"

    detail_resp = await async_client.get(
        f"/api/v1/admin/reviews/{clar_item['id']}",
        headers=admin_headers,
    )
    assert detail_resp.status_code == 200
    assert detail_resp.json()["application_cycle"] is None
    assert detail_resp.json()["cleaned_snapshot"].startswith("# Clarify Programme")

    url = f"/api/v1/admin/reviews/{clar_item['id']}"
    assert detail_resp.json()["requirement_verifications"] == []
    assert (
        await async_client.patch(url, headers=admin_headers, json={"title": "Change"})
    ).status_code == 409
    assert (await async_client.post(url + "/reverify", headers=admin_headers)).status_code == 409

    # Cannot directly decide on a versionless clarification -> 409 Conflict
    decide_clar_resp = await async_client.post(
        f"/api/v1/admin/reviews/{clar_item['id']}/decision",
        headers=admin_headers,
        json={"decision": "approve"},
    )
    assert decide_clar_resp.status_code == 409

    # 2. Superseded lower version approval returns 409 Conflict after newer version approved
    t_old = datetime(2026, 12, 1, 2, 0, tzinfo=UTC)
    t_fail = datetime(2026, 12, 2, 2, 0, tzinfo=UTC)
    async with async_db() as db:
        sch = Scholarship(
            id="sch-superseded",
            source_id="src-yayasan-khazanah",
            title="Superseded Scholarship",
            provider="Yayasan Khazanah",
            programme_key="superseded-scholarship",
            official_portal_url="https://www.yayasankhazanah.com.my/superseded",
            status="open",
            freshness=FreshnessStatus.UNCERTAIN.value,
            last_verified_at=t_old,
        )
        ret_ok = Retrieval(
            id="ret-old-ok",
            source_id="src-yayasan-khazanah",
            url=sch.official_portal_url,
            status=RetrievalStatus.SUCCESS.value,
            http_status_code=200,
            retrieved_at=t_old,
        )
        ret_newer_fail = Retrieval(
            id="ret-newer-fail",
            source_id="src-yayasan-khazanah",
            url=sch.official_portal_url,
            status=RetrievalStatus.FAILED.value,
            http_status_code=503,
            error="Portal down",
            retrieved_at=t_fail,
        )
        v1 = ScholarshipVersion(
            id="ver-sup-1",
            scholarship_id=sch.id,
            retrieval_id=ret_ok.id,
            application_cycle="2027",
            version_number=1,
            title="Superseded Scholarship v1",
            status=VersionStatus.DRAFT.value,
        )
        v2 = ScholarshipVersion(
            id="ver-sup-2",
            scholarship_id=sch.id,
            retrieval_id=ret_ok.id,
            application_cycle="2027",
            version_number=2,
            title="Superseded Scholarship v2",
            status=VersionStatus.DRAFT.value,
        )
        db.add_all([sch, ret_ok, ret_newer_fail, v1, v2])
        await db.commit()

    # Approve v2 while ret_newer_fail is newer -> approves v2 but MUST preserve UNCERTAIN & t_old
    approve_v2 = await async_client.post(
        "/api/v1/admin/reviews/ver-sup-2/decision",
        headers=admin_headers,
        json={"decision": "approve"},
    )
    for guarded in ("ver-sup-1", "ver-sup-2"):
        url = f"/api/v1/admin/reviews/{guarded}"
        assert (
            await async_client.patch(url, headers=admin_headers, json={"title": "Change"})
        ).status_code == 409
        assert (
            await async_client.post(url + "/reverify", headers=admin_headers)
        ).status_code == 409
    assert approve_v2.status_code == 200
    async with async_db() as db:
        sch_reloaded = await db.get(Scholarship, "sch-superseded")
        assert sch_reloaded is not None
        assert sch_reloaded.title == "Superseded Scholarship v2"
        assert sch_reloaded.freshness == FreshnessStatus.UNCERTAIN.value
        assert sch_reloaded.last_verified_at == t_old.replace(tzinfo=None)

    # Attempt to approve older v1 for the same cycle -> 409 Conflict
    approve_v1 = await async_client.post(
        "/api/v1/admin/reviews/ver-sup-1/decision",
        headers=admin_headers,
        json={"decision": "approve"},
    )
    assert approve_v1.status_code == 409


@pytest.mark.asyncio
async def test_admin_reextract_retrieval_endpoint_repopulates_khazanah_snapshot(
    async_client: AsyncClient,
    async_db,
):
    """
    POST /api/v1/admin/retrievals/{retrieval_id}/reextract enforces admin RBAC,
    rejects force=False when a version already exists, and with force=True re-runs
    extraction + evidence verification on an existing stored Yayasan Khazanah snapshot
    while superseding prior empty versionless clarifications.
    """
    ctx = await _seed_admin_review_fixtures(async_db)
    fixture_path = (
        Path(__file__).resolve().parents[2]
        / "crawler/tests/fixtures/yayasan_khazanah_global_cleaned.txt"
    )
    snapshot = fixture_path.read_text(encoding="utf-8").replace(
        "## Subject Areas",
        "## Subject Areas\n"
        "Note: **We do not sponsor degree programmes in Medicine, Dentistry, "
        "Veterinary Science or Architecture. However, Postgraduate studies in "
        "these fields may be considered.**",
    )

    async with async_db() as db:
        ret = Retrieval(
            id="ret-khazanah-reextract",
            source_id="src-yayasan-khazanah",
            url=ctx["detail_url"],
            status=RetrievalStatus.SUCCESS.value,
            http_status_code=200,
            content_hash="389f93d0" * 8,
            cleaned_snapshot=snapshot,
        )
        sch = Scholarship(
            id="sch-khazanah-reextract",
            source_id="src-yayasan-khazanah",
            title="Khazanah Global Scholarship Programme",
            provider="Yayasan Khazanah",
            programme_key="khazanah-global-scholarship-programme",
            official_portal_url=ctx["detail_url"],
            status="open",
            freshness=FreshnessStatus.FRESH.value,
        )
        stale_rev = ExtractionReview(
            id="rev-stale-empty",
            scholarship_id=sch.id,
            source_url=ctx["detail_url"],
            extracted_data={
                "retrieval_id": ret.id,
                "clarification_reason": "application_cycle_missing",
            },
            review_status="needs_clarification",
            admin_notes="Legacy empty clarification before parser upgrade.",
        )
        db.add_all([ret, sch, stale_rev])
        await db.commit()

    endpoint = "/api/v1/admin/retrievals/ret-khazanah-reextract/reextract"
    student_headers = {"Authorization": f"Bearer {ctx['student_token']}"}
    admin_headers = {"Authorization": f"Bearer {ctx['admin1_token']}"}

    # RBAC checks
    assert (await async_client.post(endpoint)).status_code == 401
    assert (await async_client.post(endpoint, headers=student_headers)).status_code == 403
    assert (
        await async_client.post(
            "/api/v1/admin/retrievals/ret-nonexistent/reextract", headers=admin_headers
        )
    ).status_code == 404

    # First re-extraction creates draft version + criteria + docs + verified checks
    resp = await async_client.post(endpoint, headers=admin_headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["retrieval_id"] == "ret-khazanah-reextract"
    assert body["status"] == "draft_created"
    assert body["version_id"] is not None
    assert body["application_cycle"].startswith("Annual: March/April")
    assert body["cycle_status"] == "RECURRING_NO_EXACT_DATE"
    assert body["requirements_count"] >= 6
    assert body["required_documents_count"] >= 2
    assert body["evidence_checks_count"] == body["requirements_count"]
    assert body["supported_checks_count"] >= 5

    # force=False rejects duplicate re-extraction with 409 Conflict
    conflict = await async_client.post(f"{endpoint}?force=false", headers=admin_headers)
    assert conflict.status_code == 409

    # Prior stale empty clarification was automatically dismissed and audit log recorded
    async with async_db() as db:
        refreshed_stale = await db.get(ExtractionReview, "rev-stale-empty")
        assert refreshed_stale is not None
        assert refreshed_stale.review_status == "dismissed"
        assert refreshed_stale.reviewed_by == "usr-admin-1"
        ver = await db.get(ScholarshipVersion, body["version_id"])
        assert ver is not None and ver.status == VersionStatus.DRAFT.value
        audits = (
            await db.scalars(
                select(AuditLog).where(
                    AuditLog.entity_type == "retrieval",
                    AuditLog.entity_id == "ret-khazanah-reextract",
                    AuditLog.action == "retrieval_reextracted",
                )
            )
        ).all()
        assert len(audits) == 1


@pytest.mark.asyncio
async def test_step2_tier_scoped_khazanah_extraction_and_publish_gate_blockers(
    async_client: AsyncClient,
    async_db,
):
    """
    1. Khazanah Global extraction produces tier-scoped requirements (Pre-University age<=18/SPM 8As,
       Undergraduate age<=21/CGPA 3.50, Postgraduate age<=40) and structured excluded_fields.
    2. Publish gate allows soft warnings (RECURRING_NO_EXACT_DATE), while hard-blocking:
       - cycle_status == CLOSED
       - un-overridden contradicted EvidenceCheck (unblocked once admin supplies verdict+notes)
       - empty extraction (0 requirements, 0 documents, 0 coverage).
    """
    ctx = await _seed_admin_review_fixtures(async_db)
    admin_headers = {"Authorization": f"Bearer {ctx['admin1_token']}"}
    fixture_path = (
        Path(__file__).resolve().parents[2]
        / "crawler/tests/fixtures/yayasan_khazanah_global_cleaned.txt"
    )
    snapshot = fixture_path.read_text(encoding="utf-8").replace(
        "## Subject Areas",
        "## Subject Areas\n"
        "Note: **We do not sponsor degree programmes in Medicine, Dentistry, "
        "Veterinary Science or Architecture. However, Postgraduate studies in "
        "these fields may be considered.**",
    )

    async with async_db() as db:
        ret = Retrieval(
            id="ret-global-step2",
            source_id="src-yayasan-khazanah",
            url=ctx["detail_url"],
            status=RetrievalStatus.SUCCESS.value,
            http_status_code=200,
            content_hash="abcd1234" * 8,
            cleaned_snapshot=snapshot,
        )
        db.add(ret)
        await db.commit()

    # Re-extract Khazanah Global via admin endpoint
    re_resp = await async_client.post(
        "/api/v1/admin/retrievals/ret-global-step2/reextract",
        headers=admin_headers,
    )
    assert re_resp.status_code == 200
    version_id = re_resp.json()["version_id"]
    assert version_id is not None

    detail_resp = await async_client.get(
        f"/api/v1/admin/reviews/{version_id}",
        headers=admin_headers,
    )
    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    assert detail["cycle_status"] == "RECURRING_NO_EXACT_DATE"
    assert len(detail["extraction_warnings"]) >= 1
    assert any(w["code"] == "EXACT_DEADLINE_UNCONFIRMED" for w in detail["extraction_warnings"])

    fr = detail["field_restrictions"]
    assert fr is not None
    assert set(fr["excluded_fields"]) == {
        "Medicine",
        "Dentistry",
        "Veterinary Science",
        "Architecture",
    }
    assert fr["excluded_applies_to_levels"] == ["Undergraduate"]

    reqs = detail["requirements"]
    preu_ages = [
        r["value"]
        for r in reqs
        if r["type"] == "age_max" and r["study_level_scope"] == ["Pre-University"]
    ]
    ug_ages = [
        r["value"]
        for r in reqs
        if r["type"] == "age_max" and r["study_level_scope"] == ["Undergraduate"]
    ]
    pg_ages = [
        r["value"]
        for r in reqs
        if r["type"] == "age_max" and r["study_level_scope"] == ["Postgraduate"]
    ]
    assert 18 in preu_ages
    assert 21 in ug_ages
    assert 40 in pg_ages
    assert any(
        r["type"] == "academic_spm"
        and r["value"] == 8
        and r["study_level_scope"] == ["Pre-University"]
        for r in reqs
    )
    assert any(
        r["type"] == "academic_cgpa"
        and r["value"] == 3.5
        and r["study_level_scope"] == ["Undergraduate"]
        for r in reqs
    )
    assert any(
        r["type"] == "work_experience_years"
        and r["value"] == 2
        and r["study_level_scope"] == ["Postgraduate"]
        for r in reqs
    )

    # Soft warning (RECURRING_NO_EXACT_DATE) MUST allow admin approval
    approve_soft = await async_client.post(
        f"/api/v1/admin/reviews/{version_id}/decision",
        headers=admin_headers,
        json={"decision": "approve", "notes": "Recurring window verified."},
    )
    assert approve_soft.status_code == 200
    assert approve_soft.json()["review_status"] == "approved"

    # Hard blockers on publish transition
    async with async_db() as db:
        sch = Scholarship(
            id="sch-gate-test",
            source_id="src-yayasan-khazanah",
            title="Publish Gate Programme",
            provider="Yayasan Khazanah",
            programme_key="publish-gate-programme",
            official_portal_url=ctx["detail_url"],
        )
        v_closed = ScholarshipVersion(
            id="ver-gate-closed",
            scholarship_id=sch.id,
            application_cycle="2025",
            cycle_status="CLOSED",
            version_number=1,
            title="Closed Programme",
            coverage_details={"summary": "Full"},
            status=VersionStatus.DRAFT.value,
        )
        v_empty = ScholarshipVersion(
            id="ver-gate-empty",
            scholarship_id=sch.id,
            application_cycle="2027",
            cycle_status="EXPLICIT",
            version_number=1,
            title="Empty Extraction",
            coverage_details=None,
            raw_extracted_data={"requirements": [], "required_documents": []},
            status=VersionStatus.DRAFT.value,
        )
        v_contra = ScholarshipVersion(
            id="ver-gate-contra",
            scholarship_id=sch.id,
            application_cycle="2028",
            cycle_status="EXPLICIT",
            version_number=1,
            title="Contradicted Check Programme",
            coverage_details={"summary": "Full"},
            status=VersionStatus.DRAFT.value,
        )
        req_contra = Requirement(
            id="req-gate-contra",
            scholarship_version_id=v_contra.id,
            type="academic_cgpa",
            operator="gte",
            value=3.9,
            source_excerpt="Minimum CGPA 3.50.",
        )
        ev_contra = EvidenceCheck(
            id="ev-gate-contra",
            scholarship_version_id=v_contra.id,
            requirement_id=req_contra.id,
            jev_label=EvidenceLabel.CONTRADICTED.value,
            probabilities={"supported": 0.01, "contradicted": 0.98, "unclear": 0.01},
            confidence=0.98,
            evidence_excerpt="Minimum CGPA 3.50.",
        )
        db.add_all([sch, v_closed, v_empty, v_contra, req_contra, ev_contra])
        await db.commit()

    # 1. CLOSED cycle blocked
    r_closed = await async_client.post(
        "/api/v1/admin/reviews/ver-gate-closed/decision",
        headers=admin_headers,
        json={"decision": "approve"},
    )
    assert r_closed.status_code == 409
    assert "CLOSED" in r_closed.json()["detail"]

    # 2. Empty extraction blocked
    r_empty = await async_client.post(
        "/api/v1/admin/reviews/ver-gate-empty/decision",
        headers=admin_headers,
        json={"decision": "approve"},
    )
    assert r_empty.status_code == 409
    assert "empty" in r_empty.json()["detail"].lower()

    # 3. Un-overridden contradicted check blocked
    r_contra = await async_client.post(
        "/api/v1/admin/reviews/ver-gate-contra/decision",
        headers=admin_headers,
        json={"decision": "approve"},
    )
    assert r_contra.status_code == 409
    assert "contradicted" in r_contra.json()["detail"].lower()

    # Once admin records explicit override verdict + notes, approval succeeds
    async with async_db() as db:
        ev = await db.get(EvidenceCheck, "ev-gate-contra")
        assert ev is not None
        ev.admin_verdict = "supported"
        ev.admin_notes = "Confirmed revised CGPA 3.90 on official circular."
        await db.commit()

    r_contra_ok = await async_client.post(
        "/api/v1/admin/reviews/ver-gate-contra/decision",
        headers=admin_headers,
        json={"decision": "approve"},
    )
    assert r_contra_ok.status_code == 200
    assert r_contra_ok.json()["review_status"] == "approved"


@pytest.mark.asyncio
async def test_step3_cross_source_conflict_provenance_and_publish_blocker(
    async_client: AsyncClient,
    async_db,
):
    """
    Multi-document bundle with a genuine cross-source conflict (main_html CGPA 3.50 vs
    faq_html CGPA 3.30 for the same Khazanah Global programme):
    1. Retains the higher-precedence main_html value (3.50).
    2. Emits a structured CROSS_SOURCE_CONFLICT warning containing both quotes and URLs.
    3. Exposes source_documents and per-check/per-requirement provenance in AdminReviewDetail.
    4. Blocks publish (409) until acknowledge_conflicts=True AND non-empty notes are provided.
    """
    from app.services.ingestion import compute_bundle_content_hash, compute_content_hash

    ctx = await _seed_admin_review_fixtures(async_db)
    admin_headers = {"Authorization": f"Bearer {ctx['admin1_token']}"}
    main_url = ctx["detail_url"]
    faq_url = "https://www.yayasankhazanah.com.my/faq"

    main_text = (
        "# Khazanah Global Scholarship Programme\n\n"
        "2027 intake closing date: 15 July 2027.\n"
        "Full scholarship coverage.\n\n"
        "Undergraduate (Bachelor's Degree)\n"
        "Obtained a minimum CGPA of 3.50 / 4.00 for Undergraduate admission."
    )
    faq_text = (
        "Q: What is the CGPA requirement for Khazanah Global Scholarship Programme?\n"
        "Undergraduate (Bachelor's Degree)\n"
        "Khazanah Global applicants need a minimum CGPA of 3.30 / 4.00 to apply.\n\n"
        "Q: Who is eligible?\n"
        "Applicants must be a Malaysian citizen."
    )
    main_hash = compute_content_hash(main_text)
    faq_hash = compute_content_hash(faq_text)
    hdr_main = (
        f'<<<SOURCE_DOC hash="{main_hash}" id="doc_main" type="main_html" url="{main_url}">>>\n'
    )
    hdr_faq = f'<<<SOURCE_DOC hash="{faq_hash}" id="doc_faq_1" type="faq_html" url="{faq_url}">>>\n'
    bundled = f"{hdr_main}{main_text}\n\n{hdr_faq}{faq_text}"
    m_start = bundled.index(main_text)
    f_start = bundled.index(faq_text)
    source_docs = [
        {
            "doc_id": "doc_main",
            "source_type": "main_html",
            "url": main_url,
            "title": "Khazanah Global Scholarship Programme",
            "http_status": 200,
            "content_hash": main_hash,
            "char_start": m_start,
            "char_end": m_start + len(main_text),
            "warnings": [],
        },
        {
            "doc_id": "doc_faq_1",
            "source_type": "faq_html",
            "url": faq_url,
            "title": "FAQ",
            "http_status": 200,
            "content_hash": faq_hash,
            "char_start": f_start,
            "char_end": f_start + len(faq_text),
            "warnings": [],
        },
    ]
    bundle_hash = compute_bundle_content_hash(source_docs)

    ingest_resp = await async_client.post(
        "/api/v1/ingestion/retrievals",
        headers=ctx["service_headers"],
        json={
            "source_id": "src-yayasan-khazanah",
            "url": main_url,
            "status": "success",
            "http_status_code": 200,
            "content_hash": bundle_hash,
            "cleaned_snapshot": bundled,
            "source_documents": source_docs,
            "title": "Khazanah Global Scholarship Programme",
            "programme_key": "khazanah-global-scholarship-programme",
        },
    )
    assert ingest_resp.status_code == 201
    retrieval_id = ingest_resp.json()["id"]

    # Re-extract explicitly via deterministic extractor (in case AUTO_EXTRACT_ON_INGEST was off)
    re_resp = await async_client.post(
        f"/api/v1/admin/retrievals/{retrieval_id}/reextract?force=true",
        headers=admin_headers,
    )
    assert re_resp.status_code == 200
    version_id = re_resp.json()["version_id"]
    assert version_id is not None

    detail_resp = await async_client.get(
        f"/api/v1/admin/reviews/{version_id}",
        headers=admin_headers,
    )
    assert detail_resp.status_code == 200
    detail = detail_resp.json()

    # 1. Source documents manifest exposed
    assert len(detail["source_documents"]) == 2
    assert {d["source_type"] for d in detail["source_documents"]} == {"main_html", "faq_html"}

    # 2. Higher-precedence main_html value (3.5) retained and attributed to main_html;
    #    FAQ nationality rule attributed to faq_html
    cgpa_reqs = [r for r in detail["requirements"] if r["type"] == "academic_cgpa"]
    assert len(cgpa_reqs) == 1
    assert cgpa_reqs[0]["value"] == 3.5

    verifs_by_req = {v["requirement_id"]: v for v in detail["requirement_verifications"]}
    assert verifs_by_req[cgpa_reqs[0]["id"]]["source_type"] == "main_html"
    assert verifs_by_req[cgpa_reqs[0]["id"]]["source_url"] == main_url
    assert verifs_by_req[cgpa_reqs[0]["id"]]["source_doc_hash"] == main_hash

    nat_reqs = [r for r in detail["requirements"] if r["type"] == "nationality"]
    assert len(nat_reqs) == 1
    assert verifs_by_req[nat_reqs[0]["id"]]["source_type"] == "faq_html"
    assert verifs_by_req[nat_reqs[0]["id"]]["source_url"] == faq_url
    assert verifs_by_req[nat_reqs[0]["id"]]["source_doc_hash"] == faq_hash

    # 3. CROSS_SOURCE_CONFLICT warning emitted with both quotes & URLs
    conflicts = [
        w for w in (detail["extraction_warnings"] or []) if w["code"] == "CROSS_SOURCE_CONFLICT"
    ]
    assert len(conflicts) == 1
    conflict = conflicts[0]
    assert conflict["field"] == "academic_cgpa"
    assert conflict["details"]["higher_precedence"]["value"] == 3.5
    assert conflict["details"]["higher_precedence"]["url"] == main_url
    assert conflict["details"]["lower_precedence"]["value"] == 3.3
    assert conflict["details"]["lower_precedence"]["url"] == faq_url
    assert "3.50" in conflict["details"]["higher_precedence"]["source_excerpt"]
    assert "3.30" in conflict["details"]["lower_precedence"]["source_excerpt"]

    # 4. Publish gate blocks approval without explicit conflict acknowledgment + notes
    blocked_default = await async_client.post(
        f"/api/v1/admin/reviews/{version_id}/decision",
        headers=admin_headers,
        json={"decision": "approve", "notes": "Looks good"},
    )
    assert blocked_default.status_code == 409
    assert "CROSS_SOURCE_CONFLICT" in blocked_default.json()["detail"]

    blocked_no_notes = await async_client.post(
        f"/api/v1/admin/reviews/{version_id}/decision",
        headers=admin_headers,
        json={"decision": "approve", "acknowledge_conflicts": True},
    )
    assert blocked_no_notes.status_code == 409

    # Explicit acknowledge_conflicts=True + admin notes succeeds
    approved = await async_client.post(
        f"/api/v1/admin/reviews/{version_id}/decision",
        headers=admin_headers,
        json={
            "decision": "approve",
            "acknowledge_conflicts": True,
            "notes": "Verified with Yayasan Khazanah: main page 3.50 overrides outdated FAQ 3.30.",
        },
    )
    assert approved.status_code == 200
    assert approved.json()["review_status"] == "approved"
