"""Tests for Phase 7 administrator review queue, detail, decisions, publication, and audit."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import pytest
from httpx import AsyncClient
from sqlalchemy import select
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

    # Crawl v1 and set its extracted deadline to 2026-03-31
    await async_client.post(
        "/api/v1/ingestion/retrievals",
        headers=ctx["service_headers"],
        json={
            "source_id": "src-yayasan-khazanah",
            "url": ctx["detail_url"],
            "status": "success",
            "http_status_code": 200,
            "cleaned_snapshot": "# Khazanah Global\n\n2026 intake closing date: 31 March 2026.",
            "title": "Khazanah Global Scholarship Programme",
            "programme_key": "khazanah-global-scholarship-programme",
            "application_cycle": "2026",
            "retrieved_at": "2026-12-01T02:00:00+00:00",
        },
    )
    v1_deadline = datetime(2026, 3, 31, 23, 59, tzinfo=UTC)
    v2_deadline = datetime(2026, 4, 30, 23, 59, tzinfo=UTC)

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
            "cleaned_snapshot": "# Khazanah Global\n\n2026 intake closing date: 30 April 2026.",
            "title": "Khazanah Global Scholarship Programme",
            "programme_key": "khazanah-global-scholarship-programme",
            "application_cycle": "2026",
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
            "cleaned_snapshot": "# Khazanah Global\n\n2026 intake closing date: 31 March 2026.",
            "title": "Khazanah Global Scholarship Programme",
            "programme_key": "khazanah-global-scholarship-programme",
            "application_cycle": "2026",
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
            "cleaned_snapshot": "# Khazanah Global\n\n2026 intake closing date: 15 May 2026.",
            "title": "Khazanah Global Updated Title",
            "programme_key": "khazanah-global-scholarship-programme",
            "application_cycle": "2026",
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
            "cleaned_snapshot": "# Khazanah Global\n\n2026 intake closing date: 20 May 2026.",
            "title": "Khazanah Global Rollback Title",
            "programme_key": "khazanah-global-scholarship-programme",
            "application_cycle": "2026",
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
