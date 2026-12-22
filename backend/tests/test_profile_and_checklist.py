"""
Tests for Reusable Student Profile CRUD with Audit Logging,
Document Checklist Items per Saved Application, and Document Readiness Calculation.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.security import create_access_token
from app.domain.audit_notifications.models import AuditLog
from app.domain.extraction_review.models import RequiredDocument
from app.domain.profile_preparation.models import User
from app.domain.scholarship_discovery.models import (
    Scholarship,
    ScholarshipVersion,
    VersionStatus,
)
from app.domain.shared_enums import UserRole
from app.services.readiness import calculate_document_readiness


# ---------------------------------------------------------------------------
# 1. Pure Unit Tests for Document Readiness Calculation
# ---------------------------------------------------------------------------
def test_readiness_unknown_required_documents_returns_not_available() -> None:
    result = calculate_document_readiness(None, [])
    assert result.status == "not_available"
    assert result.readiness_percentage is None
    assert result.total_required is None
    assert result.ready_count == 0
    assert result.display == "Not available"


def test_readiness_empty_required_documents_returns_not_available() -> None:
    result = calculate_document_readiness([], [])
    assert result.status == "not_available"
    assert result.readiness_percentage is None
    assert result.total_required == 0
    assert result.ready_count == 0
    assert result.display == "Not available"


def test_readiness_partial_list() -> None:
    required_ids = ["doc-1", "doc-2", "doc-3"]
    items = [
        SimpleNamespace(required_document_id="doc-1", is_ready=True),
        SimpleNamespace(required_document_id="doc-2", is_ready=False),
        SimpleNamespace(required_document_id="doc-3", is_ready=False),
    ]
    result = calculate_document_readiness(required_ids, items)
    assert result.status == "partial"
    assert result.ready_count == 1
    assert result.total_required == 3
    assert result.readiness_percentage == 33.33
    assert result.display == "33.33%"


def test_readiness_not_started_list() -> None:
    required_ids = ["doc-1", "doc-2"]
    items = [
        SimpleNamespace(required_document_id="doc-1", is_ready=False),
        SimpleNamespace(required_document_id="doc-2", is_ready=False),
    ]
    result = calculate_document_readiness(required_ids, items)
    assert result.status == "not_started"
    assert result.ready_count == 0
    assert result.total_required == 2
    assert result.readiness_percentage == 0.0
    assert result.display == "0.00%"


def test_readiness_complete_list() -> None:
    required_ids = ["doc-1", "doc-2", "doc-3"]
    items = [
        SimpleNamespace(required_document_id="doc-1", is_ready=True),
        SimpleNamespace(required_document_id="doc-2", is_ready=True),
        SimpleNamespace(required_document_id="doc-3", is_ready=True),
    ]
    result = calculate_document_readiness(required_ids, items)
    assert result.status == "complete"
    assert result.ready_count == 3
    assert result.total_required == 3
    assert result.readiness_percentage == 100.0
    assert result.display == "100.00%"


# ---------------------------------------------------------------------------
# 2. Student Profile CRUD + Validation + Audit Log Tests
# ---------------------------------------------------------------------------
@pytest.fixture
async def seeded_student(async_db: async_sessionmaker[AsyncSession]) -> dict[str, str]:
    async with async_db() as session:
        user_a = User(
            id="usr-prof-a",
            email="profile.a@example.com",
            full_name="Profile Student A",
            role=UserRole.STUDENT.value,
            is_active=True,
        )
        user_b = User(
            id="usr-prof-b",
            email="profile.b@example.com",
            full_name="Profile Student B",
            role=UserRole.STUDENT.value,
            is_active=True,
        )
        session.add_all([user_a, user_b])
        await session.commit()

    return {
        "user_a_id": "usr-prof-a",
        "user_b_id": "usr-prof-b",
        "token_a": create_access_token("usr-prof-a", role="student"),
        "token_b": create_access_token("usr-prof-b", role="student"),
    }


async def test_profile_crud_lifecycle_with_audit_logs(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
    seeded_student: dict[str, str],
) -> None:
    headers = {"Authorization": f"Bearer {seeded_student['token_a']}"}

    # 1. Create profile (Rule 5: household_income omitted stays None)
    create_payload = {
        "study_level": "Undergraduate",
        "citizenship": "Malaysian",
        "state_of_origin": "Penang",
        "cgpa": 3.75,
        "academic_results": {"SPM": {"BM": "A+", "Math": "A"}},
    }
    resp_create = await async_client.post("/api/v1/profiles", json=create_payload, headers=headers)
    assert resp_create.status_code == 201
    created = resp_create.json()
    profile_id = created["id"]
    assert created["user_id"] == seeded_student["user_a_id"]
    assert created["household_income"] is None
    assert created["cgpa"] == 3.75

    # Duplicate create must be rejected (409)
    resp_dup = await async_client.post("/api/v1/profiles", json=create_payload, headers=headers)
    assert resp_dup.status_code == 409

    # 2. Read via /me and /{id}
    resp_me = await async_client.get("/api/v1/profiles/me", headers=headers)
    assert resp_me.status_code == 200
    assert resp_me.json()["id"] == profile_id

    # 3. Direct profile mutation is blocked; changes must be proposed and confirmed.
    resp_direct_update = await async_client.patch(
        "/api/v1/profiles/me",
        json={"cgpa": 3.9, "household_income": 4500.0},
        headers=headers,
    )
    assert resp_direct_update.status_code == 409
    assert resp_direct_update.json()["detail"]["code"] == "profile_change_proposal_required"

    resp_proposal = await async_client.post(
        "/api/v1/eligibility/profile-changes",
        json={"overrides": {"cgpa": 3.9, "household_income": 4500.0}},
        headers=headers,
    )
    assert resp_proposal.status_code == 201
    assert resp_proposal.json()["status"] == "pending"
    assert resp_proposal.json()["changes"]

    # Preview has no side effect; confirmation is the profile write path.
    resp_before_confirm = await async_client.get("/api/v1/profiles/me", headers=headers)
    assert resp_before_confirm.json()["cgpa"] == 3.75
    assert resp_before_confirm.json()["household_income"] is None
    resp_update = await async_client.post(
        f"/api/v1/eligibility/profile-changes/{resp_proposal.json()['proposal_id']}/confirm",
        headers=headers,
    )
    assert resp_update.status_code == 200
    resp_after_confirm = await async_client.get("/api/v1/profiles/me", headers=headers)
    assert resp_after_confirm.json()["cgpa"] == 3.9
    assert resp_after_confirm.json()["household_income"] == 4500.0

    # 4. Delete via DELETE /me
    resp_delete = await async_client.delete("/api/v1/profiles/me", headers=headers)
    assert resp_delete.status_code == 200

    resp_after_del = await async_client.get("/api/v1/profiles/me", headers=headers)
    assert resp_after_del.status_code == 404

    # 5. Verify AuditLog entries were recorded for create, update, and delete
    async with async_db() as session:
        logs = list(
            (
                await session.execute(
                    select(AuditLog)
                    .where(AuditLog.entity_id == profile_id)
                    .order_by(AuditLog.timestamp.asc())
                )
            )
            .scalars()
            .all()
        )
    actions = [log.action for log in logs]
    assert actions == ["profile_created", "profile_updated", "profile_deleted"]
    assert all(log.actor_id == seeded_student["user_a_id"] for log in logs)
    assert logs[1].changes["before"]["cgpa"] == 3.75
    assert logs[1].changes["after"]["cgpa"] == 3.9


@pytest.mark.parametrize(
    "invalid_payload",
    [
        {"cgpa": 4.5},
        {"cgpa": -0.1},
        {"household_income": -100.0},
        {"study_level": "InvalidDegreeLevel"},
        {"academic_results": {"BM": "Z99"}},
    ],
)
async def test_profile_server_side_validation_rejects_invalid_inputs(
    async_client: AsyncClient,
    seeded_student: dict[str, str],
    invalid_payload: dict[str, object],
) -> None:
    headers = {"Authorization": f"Bearer {seeded_student['token_a']}"}
    resp = await async_client.post("/api/v1/profiles", json=invalid_payload, headers=headers)
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# 3. Checklist & Readiness API Integration Tests
# ---------------------------------------------------------------------------
@pytest.fixture
async def seeded_scholarships(async_db: async_sessionmaker[AsyncSession]) -> dict[str, str]:
    async with async_db() as session:
        # Scholarship 1: Approved version with 3 required documents
        sch_full = Scholarship(
            id="sch-chk-full",
            title="Full Checklist Scholarship",
            provider="Yayasan Full",
            official_portal_url="https://full.example.org",
        )
        ver_full = ScholarshipVersion(
            id="ver-chk-full",
            scholarship_id="sch-chk-full",
            application_cycle="2026",
            version_number=1,
            title="Full Checklist Scholarship 2026",
            status=VersionStatus.APPROVED.value,
        )
        docs_full = [
            RequiredDocument(
                id="req-doc-1",
                scholarship_version_id="ver-chk-full",
                name="Academic Transcript",
            ),
            RequiredDocument(
                id="req-doc-2",
                scholarship_version_id="ver-chk-full",
                name="NRIC Copy",
            ),
            RequiredDocument(
                id="req-doc-3",
                scholarship_version_id="ver-chk-full",
                name="Income Statement",
            ),
        ]

        # Scholarship 2: Approved version with 0 required documents (empty)
        sch_empty = Scholarship(
            id="sch-chk-empty",
            title="Empty Docs Scholarship",
            provider="Yayasan Empty",
            official_portal_url="https://empty.example.org",
        )
        ver_empty = ScholarshipVersion(
            id="ver-chk-empty",
            scholarship_id="sch-chk-empty",
            application_cycle="2026",
            version_number=1,
            title="Empty Docs Scholarship 2026",
            status=VersionStatus.APPROVED.value,
        )

        # Scholarship 3: No approved version (unknown)
        sch_unknown = Scholarship(
            id="sch-chk-unknown",
            title="Unknown Docs Scholarship",
            provider="Yayasan Unknown",
            official_portal_url="https://unknown.example.org",
        )

        session.add_all([sch_full, ver_full, *docs_full, sch_empty, ver_empty, sch_unknown])
        await session.commit()

    return {
        "full": "sch-chk-full",
        "empty": "sch-chk-empty",
        "unknown": "sch-chk-unknown",
    }


async def test_application_checklist_and_readiness_flow(
    async_client: AsyncClient,
    seeded_student: dict[str, str],
    seeded_scholarships: dict[str, str],
) -> None:
    headers_a = {"Authorization": f"Bearer {seeded_student['token_a']}"}
    headers_b = {"Authorization": f"Bearer {seeded_student['token_b']}"}

    # 1. Unknown required documents -> not_available
    resp_app_unk = await async_client.post(
        "/api/v1/applications",
        json={
            "student_id": seeded_student["user_a_id"],
            "scholarship_id": seeded_scholarships["unknown"],
        },
        headers=headers_a,
    )
    assert resp_app_unk.status_code == 201
    app_unk_id = resp_app_unk.json()["id"]
    resp_read_unk = await async_client.get(
        f"/api/v1/applications/{app_unk_id}/readiness", headers=headers_a
    )
    assert resp_read_unk.status_code == 200
    assert resp_read_unk.json()["status"] == "not_available"
    assert resp_read_unk.json()["readiness_percentage"] is None

    # 2. Empty required documents -> not_available
    resp_app_emp = await async_client.post(
        "/api/v1/applications",
        json={
            "student_id": seeded_student["user_a_id"],
            "scholarship_id": seeded_scholarships["empty"],
        },
        headers=headers_a,
    )
    assert resp_app_emp.status_code == 201
    app_emp_id = resp_app_emp.json()["id"]
    resp_read_emp = await async_client.get(
        f"/api/v1/applications/{app_emp_id}/readiness", headers=headers_a
    )
    assert resp_read_emp.status_code == 200
    assert resp_read_emp.json()["status"] == "not_available"
    assert resp_read_emp.json()["readiness_percentage"] is None

    # 3. Full scholarship (3 required docs) -> auto-seeded as not_ready (0%)
    resp_app_full = await async_client.post(
        "/api/v1/applications",
        json={
            "student_id": seeded_student["user_a_id"],
            "scholarship_id": seeded_scholarships["full"],
        },
        headers=headers_a,
    )
    assert resp_app_full.status_code == 201
    app_full_id = resp_app_full.json()["id"]

    resp_chk = await async_client.get(
        f"/api/v1/applications/{app_full_id}/checklist", headers=headers_a
    )
    assert resp_chk.status_code == 200
    data = resp_chk.json()
    assert len(data["items"]) == 3
    assert all(item["is_ready"] is False for item in data["items"])
    assert data["readiness"]["readiness_percentage"] == 0.0
    assert data["readiness"]["status"] == "not_started"

    # Mark 1 item ready -> partial (33.33%)
    item_1_id = data["items"][0]["id"]
    resp_patch_1 = await async_client.patch(
        f"/api/v1/applications/{app_full_id}/checklist/{item_1_id}",
        json={"is_ready": True, "file_name": "transcript.pdf"},
        headers=headers_a,
    )
    assert resp_patch_1.status_code == 200
    assert resp_patch_1.json()["is_ready"] is True

    resp_read_partial = await async_client.get(
        f"/api/v1/applications/{app_full_id}/readiness", headers=headers_a
    )
    assert resp_read_partial.json()["status"] == "partial"
    assert resp_read_partial.json()["readiness_percentage"] == 33.33

    # Mark remaining 2 items ready -> complete (100%)
    for item in data["items"][1:]:
        resp_p = await async_client.patch(
            f"/api/v1/applications/{app_full_id}/checklist/{item['id']}",
            json={"is_ready": True},
            headers=headers_a,
        )
        assert resp_p.status_code == 200

    resp_read_complete = await async_client.get(
        f"/api/v1/applications/{app_full_id}/readiness", headers=headers_a
    )
    assert resp_read_complete.json()["status"] == "complete"
    assert resp_read_complete.json()["readiness_percentage"] == 100.0

    # Student B accessing Student A's checklist or readiness -> 404
    assert (
        await async_client.get(f"/api/v1/applications/{app_full_id}/checklist", headers=headers_b)
    ).status_code == 404
    assert (
        await async_client.get(f"/api/v1/applications/{app_full_id}/readiness", headers=headers_b)
    ).status_code == 404
    assert (
        await async_client.patch(
            f"/api/v1/applications/{app_full_id}/checklist/{item_1_id}",
            json={"is_ready": False},
            headers=headers_b,
        )
    ).status_code == 404


async def test_checklist_optional_docs_integrity_and_version_revision(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
    seeded_student: dict[str, str],
) -> None:
    headers_a = {"Authorization": f"Bearer {seeded_student['token_a']}"}

    async with async_db() as session:
        sch_a = Scholarship(
            id="sch-opt-rev",
            title="Optional & Revised Scholarship",
            provider="Yayasan Test",
            official_portal_url="https://rev.example.org",
        )
        ver_1 = ScholarshipVersion(
            id="ver-opt-rev-1",
            scholarship_id="sch-opt-rev",
            application_cycle="2026",
            version_number=1,
            title="Optional & Revised Scholarship v1",
            status=VersionStatus.APPROVED.value,
        )
        doc_req = RequiredDocument(
            id="doc-rev-req-1",
            scholarship_version_id="ver-opt-rev-1",
            name="Certified Transcript",
            is_mandatory=True,
            format_instructions="PDF signed by registrar",
        )
        doc_opt = RequiredDocument(
            id="doc-rev-opt-1",
            scholarship_version_id="ver-opt-rev-1",
            name="Recommendation Letter",
            is_mandatory=False,
        )

        # Cross-scholarship document
        sch_other = Scholarship(
            id="sch-other-cross",
            title="Other Scholarship",
            provider="Other Provider",
            official_portal_url="https://other.example.org",
        )
        ver_other = ScholarshipVersion(
            id="ver-other-cross-1",
            scholarship_id="sch-other-cross",
            application_cycle="2026",
            version_number=1,
            title="Other Scholarship v1",
            status=VersionStatus.APPROVED.value,
        )
        doc_other = RequiredDocument(
            id="doc-other-1",
            scholarship_version_id="ver-other-cross-1",
            name="Foreign Doc",
            is_mandatory=True,
        )
        session.add_all([sch_a, ver_1, doc_req, doc_opt, sch_other, ver_other, doc_other])
        await session.commit()

    # Create application -> seeds both mandatory and optional docs
    resp_app = await async_client.post(
        "/api/v1/applications",
        json={"scholarship_id": "sch-opt-rev"},
        headers=headers_a,
    )
    assert resp_app.status_code == 201
    app_id = resp_app.json()["id"]

    chk_resp = await async_client.get(f"/api/v1/applications/{app_id}/checklist", headers=headers_a)
    chk = chk_resp.json()
    assert len(chk["items"]) == 2
    opt_item = next(i for i in chk["items"] if i["required_document_id"] == "doc-rev-opt-1")
    req_item = next(i for i in chk["items"] if i["required_document_id"] == "doc-rev-req-1")
    assert req_item["document_name"] == "Certified Transcript"
    assert req_item["format_instructions"] == "PDF signed by registrar"
    assert req_item["is_mandatory"] is True
    assert opt_item["is_mandatory"] is False

    # Marking ONLY the optional document ready must NOT change mandatory readiness (stays 0%)
    await async_client.patch(
        f"/api/v1/applications/{app_id}/checklist/{opt_item['id']}",
        json={"is_ready": True},
        headers=headers_a,
    )
    read_after_opt = (
        await async_client.get(f"/api/v1/applications/{app_id}/readiness", headers=headers_a)
    ).json()
    assert read_after_opt["ready_count"] == 0
    assert read_after_opt["total_required"] == 1
    assert read_after_opt["readiness_percentage"] == 0.0
    assert read_after_opt["status"] == "not_started"

    # Duplicate checklist item must return 409
    dup_resp = await async_client.post(
        f"/api/v1/applications/{app_id}/checklist",
        json={"required_document_id": "doc-rev-req-1", "is_ready": False},
        headers=headers_a,
    )
    assert dup_resp.status_code == 409

    # Cross-scholarship document must return 422
    cross_resp = await async_client.post(
        f"/api/v1/applications/{app_id}/checklist",
        json={"required_document_id": "doc-other-1", "is_ready": False},
        headers=headers_a,
    )
    assert cross_resp.status_code == 422

    # Mark v1 mandatory doc ready
    await async_client.patch(
        f"/api/v1/applications/{app_id}/checklist/{req_item['id']}",
        json={"is_ready": True, "notes": "Verified by faculty"},
        headers=headers_a,
    )

    # Approve a revised ScholarshipVersion v2 with a new mandatory requirement
    async with async_db() as session:
        ver_2 = ScholarshipVersion(
            id="ver-opt-rev-2",
            scholarship_id="sch-opt-rev",
            application_cycle="2026",
            version_number=2,
            title="Optional & Revised Scholarship v2",
            status=VersionStatus.APPROVED.value,
        )
        doc_v2 = RequiredDocument(
            id="doc-rev-req-v2",
            scholarship_version_id="ver-opt-rev-2",
            name="SPM Certificate",
            is_mandatory=True,
        )
        session.add_all([ver_2, doc_v2])
        await session.commit()

    # Existing progress is preserved, missing doc is flagged, and has_version_updates is True
    chk_v2 = (
        await async_client.get(f"/api/v1/applications/{app_id}/checklist", headers=headers_a)
    ).json()
    assert chk_v2["has_version_updates"] is True
    assert len(chk_v2["missing_documents"]) == 1
    assert chk_v2["missing_documents"][0]["required_document_id"] == "doc-rev-req-v2"
    preserved_req = next(i for i in chk_v2["items"] if i["id"] == req_item["id"])
    assert preserved_req["is_ready"] is True
    assert preserved_req["notes"] == "Verified by faculty"
    assert preserved_req["is_current_version"] is False

    # Sync adds only the missing slot without deleting existing items
    synced = (
        await async_client.post(f"/api/v1/applications/{app_id}/checklist/sync", headers=headers_a)
    ).json()
    assert len(synced["missing_documents"]) == 0
    assert len(synced["items"]) == 3
    assert any(
        i["required_document_id"] == "doc-rev-req-v2" and i["is_ready"] is False
        for i in synced["items"]
    )
    assert any(i["id"] == req_item["id"] and i["is_ready"] is True for i in synced["items"])


async def test_application_lifecycle_uniqueness_and_metadata(
    async_client: AsyncClient,
    seeded_student: dict[str, str],
    seeded_scholarships: dict[str, str],
) -> None:
    headers_a = {"Authorization": f"Bearer {seeded_student['token_a']}"}
    headers_b = {"Authorization": f"Bearer {seeded_student['token_b']}"}
    sch_id = seeded_scholarships["full"]

    # 0. Non-existent scholarship returns 404 (never creates orphan or false 409)
    resp_missing_sch = await async_client.post(
        "/api/v1/applications",
        json={"scholarship_id": "sch-does-not-exist"},
        headers=headers_a,
    )
    assert resp_missing_sch.status_code == 404

    # 1. Create without student_id (or even with spoofed student_id) -> derived from auth token
    resp_create = await async_client.post(
        "/api/v1/applications",
        json={"scholarship_id": sch_id, "student_id": seeded_student["user_b_id"]},
        headers=headers_a,
    )
    assert resp_create.status_code == 201
    created = resp_create.json()
    app_id = created["id"]
    assert created["student_id"] == seeded_student["user_a_id"]
    assert created["stage"] == "Saved"
    assert created["scholarship_title"] == "Full Checklist Scholarship 2026"
    assert created["scholarship_provider"] == "Yayasan Full"
    assert created["application_cycle"] == "2026"
    assert created["official_portal_url"] == "https://full.example.org"
    assert created["readiness"]["status"] == "not_started"

    # 2. Duplicate active application -> 409 Conflict
    resp_dup = await async_client.post(
        "/api/v1/applications",
        json={"scholarship_id": sch_id},
        headers=headers_a,
    )
    assert resp_dup.status_code == 409

    # 3. Transition through stages including Submitted with reference
    stages_to_test = [
        "Preparing",
        "Submitted",
        "Interview",
        "Offered",
        "Unsuccessful",
        "Withdrawn",
    ]
    for next_stage in stages_to_test:
        payload: dict[str, object] = {"stage": next_stage}
        if next_stage == "Submitted":
            payload["submitted_at"] = "2026-12-05T12:00:00Z"
            payload["submission_reference"] = "FULL-2026-991"
        resp_upd = await async_client.patch(
            f"/api/v1/applications/{app_id}",
            json=payload,
            headers=headers_a,
        )
        assert resp_upd.status_code == 200
        assert resp_upd.json()["stage"] == next_stage
        if next_stage == "Submitted":
            assert resp_upd.json()["submission_reference"] == "FULL-2026-991"

    # 4. Reapplication after Withdrawn is allowed by partial unique index
    resp_reapply = await async_client.post(
        "/api/v1/applications",
        json={"scholarship_id": sch_id},
        headers=headers_a,
    )
    assert resp_reapply.status_code == 201
    reapply_id = resp_reapply.json()["id"]
    assert reapply_id != app_id

    # 5. Student B cannot read, update, or delete Student A's application
    resp_b_get = await async_client.get(f"/api/v1/applications/{reapply_id}", headers=headers_b)
    assert resp_b_get.status_code == 404
    resp_b_del = await async_client.delete(f"/api/v1/applications/{reapply_id}", headers=headers_b)
    assert resp_b_del.status_code == 404

    # 6. Student A can delete their application
    resp_del = await async_client.delete(f"/api/v1/applications/{reapply_id}", headers=headers_a)
    assert resp_del.status_code == 200


async def test_interview_crud_timezone_overlap_and_audit(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
    seeded_student: dict[str, str],
    seeded_scholarships: dict[str, str],
) -> None:
    headers_a = {"Authorization": f"Bearer {seeded_student['token_a']}"}
    headers_b = {"Authorization": f"Bearer {seeded_student['token_b']}"}

    # Create two applications for Student A and one for Student B
    app1_resp = await async_client.post(
        "/api/v1/applications",
        json={"scholarship_id": seeded_scholarships["full"]},
        headers=headers_a,
    )
    app2_resp = await async_client.post(
        "/api/v1/applications",
        json={"scholarship_id": seeded_scholarships["empty"]},
        headers=headers_a,
    )
    app_b_resp = await async_client.post(
        "/api/v1/applications",
        json={"scholarship_id": seeded_scholarships["full"]},
        headers=headers_b,
    )
    assert app1_resp.status_code == 201
    assert app2_resp.status_code == 201
    assert app_b_resp.status_code == 201
    app1_id = app1_resp.json()["id"]
    app2_id = app2_resp.json()["id"]
    app_b_id = app_b_resp.json()["id"]

    # Invalid duration (< 15) must fail validation (422)
    bad_dur = await async_client.post(
        "/api/v1/interviews",
        json={
            "application_id": app1_id,
            "round_name": "Short",
            "scheduled_at": "2026-12-20T10:00:00",
            "duration_minutes": 5,
        },
        headers=headers_a,
    )
    assert bad_dur.status_code == 422

    # Student A cannot create an interview on Student B's application (404)
    cross_app = await async_client.post(
        "/api/v1/interviews",
        json={
            "application_id": app_b_id,
            "round_name": "Unauthorized",
            "scheduled_at": "2026-12-20T10:00:00",
            "duration_minutes": 60,
        },
        headers=headers_a,
    )
    assert cross_app.status_code == 404

    # 1. Create Interview 1 at 10:00 MYT (02:00 UTC) for 60 mins
    int1_resp = await async_client.post(
        "/api/v1/interviews",
        json={
            "application_id": app1_id,
            "round_name": "Round 1",
            "scheduled_at": "2026-12-20T10:00:00",
            "duration_minutes": 60,
            "format": "online",
            "location_or_link": "Teams",
        },
        headers=headers_a,
    )
    assert int1_resp.status_code == 201
    int1 = int1_resp.json()
    assert int1["scheduled_at"].startswith("2026-12-20T02:00:00")
    assert int1["end_at"].startswith("2026-12-20T03:00:00")
    assert int1["scholarship_title"] == "Full Checklist Scholarship"
    assert int1["has_conflict"] is False

    # 2. Student B scheduling at the exact same time must NOT conflict with Student A
    int_b_resp = await async_client.post(
        "/api/v1/interviews",
        json={
            "application_id": app_b_id,
            "round_name": "Student B Round",
            "scheduled_at": "2026-12-20T10:30:00+08:00",
            "duration_minutes": 60,
        },
        headers=headers_b,
    )
    assert int_b_resp.status_code == 201
    assert int_b_resp.json()["has_conflict"] is False

    # 3. Back-to-back interview for Student A at 11:00 MYT (03:00 UTC) must NOT conflict
    int2_resp = await async_client.post(
        "/api/v1/interviews",
        json={
            "application_id": app2_id,
            "round_name": "Back-to-back",
            "scheduled_at": "2026-12-20T11:00:00+08:00",
            "duration_minutes": 45,
        },
        headers=headers_a,
    )
    assert int2_resp.status_code == 201
    assert int2_resp.json()["has_conflict"] is False

    # 4. Reschedule Interview 2 to 10:30 MYT -> overlaps Interview 1 (10:00-11:00 MYT)
    resched_resp = await async_client.patch(
        f"/api/v1/interviews/{int2_resp.json()['id']}",
        json={
            "scheduled_at": "2026-12-20T10:30:00+08:00",
            "status": "rescheduled",
        },
        headers=headers_a,
    )
    assert resched_resp.status_code == 200
    resched = resched_resp.json()
    assert resched["has_conflict"] is True
    assert int1["id"] in resched["conflicting_interview_ids"]

    # Verify audit log recorded reschedule
    async with async_db() as session:
        audit_row = (
            await session.execute(
                select(AuditLog).where(
                    AuditLog.entity_type == "interview",
                    AuditLog.entity_id == resched["id"],
                    AuditLog.action == "interview_rescheduled",
                )
            )
        ).scalar_one_or_none()
        assert audit_row is not None

    # 5. Delete Interview 2
    del_resp = await async_client.delete(
        f"/api/v1/interviews/{resched['id']}",
        headers=headers_a,
    )
    assert del_resp.status_code == 200


async def test_notifications_and_reminders_idempotency_and_delivery(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
    seeded_student: dict[str, str],
) -> None:
    from datetime import UTC, datetime, timedelta

    from app.services.reminder_service import generate_and_dispatch_due_reminders

    headers_a = {"Authorization": f"Bearer {seeded_student['token_a']}"}
    headers_b = {"Authorization": f"Bearer {seeded_student['token_b']}"}
    now = datetime(2026, 12, 10, 4, 0, tzinfo=UTC)

    async with async_db() as session:
        sch_with_deadline = Scholarship(
            id="sch-rem-dead",
            title="Deadline Scholarship",
            provider="Yayasan Deadline",
            official_portal_url="https://deadline.example.org",
            deadline=now + timedelta(days=2),
        )
        ver_dead = ScholarshipVersion(
            id="ver-rem-dead-1",
            scholarship_id="sch-rem-dead",
            application_cycle="2026",
            version_number=1,
            title="Deadline Scholarship 2026",
            deadline=now + timedelta(days=2),
            status=VersionStatus.APPROVED.value,
        )
        sch_no_deadline = Scholarship(
            id="sch-rem-nodead",
            title="No Deadline Scholarship",
            provider="Yayasan Open",
            official_portal_url="https://open.example.org",
            deadline=None,
        )
        session.add_all([sch_with_deadline, ver_dead, sch_no_deadline])
        await session.commit()

    app_dead_resp = await async_client.post(
        "/api/v1/applications",
        json={"scholarship_id": "sch-rem-dead"},
        headers=headers_a,
    )
    app_nodead_resp = await async_client.post(
        "/api/v1/applications",
        json={"scholarship_id": "sch-rem-nodead"},
        headers=headers_a,
    )
    assert app_dead_resp.status_code == 201
    assert app_nodead_resp.status_code == 201
    app_dead_id = app_dead_resp.json()["id"]
    app_nodead_id = app_nodead_resp.json()["id"]

    # Missing deadline with days_before must return 422
    missing_dead_rem = await async_client.post(
        "/api/v1/reminders",
        json={"application_id": app_nodead_id, "days_before": 3},
        headers=headers_a,
    )
    assert missing_dead_rem.status_code == 422

    # Schedule manual 1-day deadline reminder -> 201, duplicate -> 409
    rem_create = await async_client.post(
        "/api/v1/reminders",
        json={"application_id": app_dead_id, "days_before": 1},
        headers=headers_a,
    )
    assert rem_create.status_code == 201
    rem_dup = await async_client.post(
        "/api/v1/reminders",
        json={"application_id": app_dead_id, "days_before": 1},
        headers=headers_a,
    )
    assert rem_dup.status_code == 409

    # Schedule an interview 12 hours from `now`
    int_resp = await async_client.post(
        "/api/v1/interviews",
        json={
            "application_id": app_dead_id,
            "round_name": "Panel Interview",
            "scheduled_at": (now + timedelta(hours=12)).isoformat(),
            "duration_minutes": 45,
        },
        headers=headers_a,
    )
    assert int_resp.status_code == 201

    # Run scheduler reminder generation + delivery TWICE -> 2nd run creates 0 duplicates
    async with async_db() as session:
        run1 = await generate_and_dispatch_due_reminders(
            session, now=now, intervals_days=(7, 3, 1, 0)
        )
        run2 = await generate_and_dispatch_due_reminders(
            session, now=now, intervals_days=(7, 3, 1, 0)
        )

    assert run1["notifications_delivered"] >= 2
    assert run2["deadline_reminders_created"] == 0
    assert run2["interview_reminders_created"] == 0
    assert run2["notifications_delivered"] == 0

    # Student A sees delivered notifications; Student B sees none
    notifs_a = (await async_client.get("/api/v1/notifications", headers=headers_a)).json()
    notifs_b = (await async_client.get("/api/v1/notifications", headers=headers_b)).json()
    assert len(notifs_a) >= 2
    assert len(notifs_b) == 0
    assert all(n["is_read"] is False for n in notifs_a)

    # Mark notification read -> sets read_at; Student B gets 404
    first_notif_id = notifs_a[0]["id"]
    resp_b_patch = await async_client.patch(
        f"/api/v1/notifications/{first_notif_id}",
        json={"is_read": True},
        headers=headers_b,
    )
    assert resp_b_patch.status_code == 404

    resp_a_patch = await async_client.patch(
        f"/api/v1/notifications/{first_notif_id}",
        json={"is_read": True},
        headers=headers_a,
    )
    assert resp_a_patch.status_code == 200
    assert resp_a_patch.json()["is_read"] is True
    assert resp_a_patch.json()["read_at"] is not None

    # Delete notification & cancel reminder
    del_notif = await async_client.delete(
        f"/api/v1/notifications/{first_notif_id}", headers=headers_a
    )
    assert del_notif.status_code == 200

    del_rem = await async_client.delete(
        f"/api/v1/reminders/{rem_create.json()['id']}", headers=headers_a
    )
    assert del_rem.status_code == 200


async def test_complete_student_workspace_end_to_end_journey(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
    seeded_scholarships: dict[str, str],
) -> None:
    from datetime import UTC, datetime, timedelta

    from app.services.reminder_service import generate_and_dispatch_due_reminders

    # 1. Register & login
    reg = await async_client.post(
        "/api/v1/auth/register",
        json={
            "email": "e2e.student@example.com",
            "password": "StrongPassword123!",
            "full_name": "E2E Student",
            "accept_terms": True,
        },
    )
    assert reg.status_code == 201

    login1 = await async_client.post(
        "/api/v1/auth/login",
        json={"email": "e2e.student@example.com", "password": "StrongPassword123!"},
    )
    assert login1.status_code == 200
    headers = {"Authorization": f"Bearer {login1.json()['access_token']}"}

    # 2. Registration creates a blank profile shell (household_income=None); also test POST create
    initial_get = await async_client.get("/api/v1/profiles/me", headers=headers)
    assert initial_get.status_code == 200
    assert initial_get.json()["household_income"] is None

    del_shell = await async_client.delete("/api/v1/profiles/me", headers=headers)
    assert del_shell.status_code == 200
    assert (await async_client.get("/api/v1/profiles/me", headers=headers)).status_code == 404

    prof_resp = await async_client.post(
        "/api/v1/profiles",
        json={
            "study_level": "Undergraduate",
            "nationality": "Malaysian",
            "citizenship": "Malaysian",
            "state_of_origin": "Selangor",
            "cgpa": 3.6,
            "field_of_study": "Computer Science",
            "household_income": None,
            "academic_results": {"BM": "A", "Math": "A+"},
        },
        headers=headers,
    )
    assert prof_resp.status_code == 201
    assert prof_resp.json()["household_income"] is None

    # 3-5. Edit profile via proposal -> preview -> cancel -> new proposal -> confirm
    prop_cancel_resp = await async_client.post(
        "/api/v1/eligibility/profile-changes",
        json={"overrides": {"cgpa": 3.7}},
        headers=headers,
    )
    assert prop_cancel_resp.status_code == 201
    cancel_id = prop_cancel_resp.json()["proposal_id"]
    cancelled = await async_client.post(
        f"/api/v1/eligibility/profile-changes/{cancel_id}/cancel",
        headers=headers,
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"

    prop_resp = await async_client.post(
        "/api/v1/eligibility/profile-changes",
        json={"overrides": {"cgpa": 3.88, "household_income": 4500.0}},
        headers=headers,
    )
    assert prop_resp.status_code == 201
    proposal_id = prop_resp.json()["proposal_id"]
    assert len(prop_resp.json()["changes"]) == 2

    conf_resp = await async_client.post(
        f"/api/v1/eligibility/profile-changes/{proposal_id}/confirm",
        headers=headers,
    )
    assert conf_resp.status_code == 200

    # 7-10. Create application -> checklist seeded -> mark all ready -> 100%
    app_resp = await async_client.post(
        "/api/v1/applications",
        json={"scholarship_id": seeded_scholarships["full"]},
        headers=headers,
    )
    assert app_resp.status_code == 201
    app_id = app_resp.json()["id"]

    chk = (
        await async_client.get(f"/api/v1/applications/{app_id}/checklist", headers=headers)
    ).json()
    assert len(chk["items"]) == 3
    for item in chk["items"]:
        upd_chk = await async_client.patch(
            f"/api/v1/applications/{app_id}/checklist/{item['id']}",
            json={"is_ready": True, "notes": "Checked"},
            headers=headers,
        )
        assert upd_chk.status_code == 200

    readiness = (
        await async_client.get(f"/api/v1/applications/{app_id}/readiness", headers=headers)
    ).json()
    assert readiness["status"] == "complete"
    assert readiness["readiness_percentage"] == 100.0

    # 11-12. Move through stages & confirm portal submission
    sub_resp = await async_client.patch(
        f"/api/v1/applications/{app_id}",
        json={
            "stage": "Submitted",
            "submitted_at": "2026-12-05T14:00:00Z",
            "submission_reference": "PORTAL-E2E-001",
        },
        headers=headers,
    )
    assert sub_resp.status_code == 200
    assert sub_resp.json()["submission_reference"] == "PORTAL-E2E-001"

    # 13-16. Record interview, reschedule, overlap check, and reminder notification
    now = datetime(2026, 12, 12, 2, 0, tzinfo=UTC)
    int1 = await async_client.post(
        "/api/v1/interviews",
        json={
            "application_id": app_id,
            "round_name": "Round 1",
            "scheduled_at": (now + timedelta(hours=3)).isoformat(),
            "duration_minutes": 60,
        },
        headers=headers,
    )
    assert int1.status_code == 201
    int1_id = int1.json()["id"]

    int1_resched = await async_client.patch(
        f"/api/v1/interviews/{int1_id}",
        json={
            "scheduled_at": (now + timedelta(hours=4)).isoformat(),
            "status": "rescheduled",
        },
        headers=headers,
    )
    assert int1_resched.status_code == 200

    int2 = await async_client.post(
        "/api/v1/interviews",
        json={
            "application_id": app_id,
            "round_name": "Overlapping Assessment",
            "scheduled_at": (now + timedelta(hours=4, minutes=30)).isoformat(),
            "duration_minutes": 60,
        },
        headers=headers,
    )
    assert int2.status_code == 201
    assert int2.json()["has_conflict"] is True

    async with async_db() as session:
        await generate_and_dispatch_due_reminders(session, now=now, intervals_days=(1, 0))

    # 17. Re-login and verify full persistence across profile, apps, interviews, notifications
    login2 = await async_client.post(
        "/api/v1/auth/login",
        json={"email": "e2e.student@example.com", "password": "StrongPassword123!"},
    )
    assert login2.status_code == 200
    headers2 = {"Authorization": f"Bearer {login2.json()['access_token']}"}

    prof_after = (await async_client.get("/api/v1/profiles/me", headers=headers2)).json()
    assert prof_after["cgpa"] == 3.88
    assert prof_after["household_income"] == 4500.0

    apps_after = (await async_client.get("/api/v1/applications", headers=headers2)).json()
    assert len(apps_after) == 1
    assert apps_after[0]["stage"] == "Submitted"
    assert apps_after[0]["readiness"]["readiness_percentage"] == 100.0

    ints_after = (await async_client.get("/api/v1/interviews", headers=headers2)).json()
    assert len(ints_after) == 2
    assert any(i["has_conflict"] is True for i in ints_after)

    notifs_after = (await async_client.get("/api/v1/notifications", headers=headers2)).json()
    assert len(notifs_after) >= 1


@pytest.mark.asyncio
async def test_supplementary_profile_persistence_and_rule6_guard(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
    seeded_student: dict[str, str],
) -> None:
    headers = {"Authorization": f"Bearer {seeded_student['token_a']}"}
    initial_supp = {
        "displayNameOverride": "LOH WEI CHUEN",
        "phoneCountryCode": "+60",
        "phone": "17-519 2880",
        "disabilityStatus": "Yes",
        "disabilityType": "Visual Impairment",
        "disabilitySeverity": "Mild",
        "disabilityNotes": "JKM OKU registered",
        "leadershipItems": [{"id": "l1", "title": "Creative Lead", "organization": "CSS USM"}],
        "academicQualifications": [{"id": "q1", "level": "Degree", "institution": "USM"}],
    }

    # Supplementary PUT must NOT silently recreate a nonexistent/deleted profile
    missing_res = await async_client.put(
        "/api/v1/profiles/me/supplementary",
        json={"supplementary_data": initial_supp},
        headers=headers,
    )
    assert missing_res.status_code == 404

    create_res = await async_client.post(
        "/api/v1/profiles",
        json={
            "study_level": "Undergraduate",
            "cgpa": 3.74,
            "household_income": 10000,
            "supplementary_data": initial_supp,
        },
        headers=headers,
    )
    assert create_res.status_code == 201
    created_body = create_res.json()
    assert created_body["supplementary_data"] == initial_supp
    profile_id = created_body["id"]
    initial_hash = created_body["supplementary_hash"]

    # Cross-account guard rejects mismatched expected_user_id
    acct_err = await async_client.put(
        "/api/v1/profiles/me/supplementary",
        json={
            "supplementary_data": initial_supp,
            "expected_user_id": seeded_student["user_b_id"],
        },
        headers=headers,
    )
    assert acct_err.status_code == 409
    assert acct_err.json()["detail"]["code"] == "account_mismatch"

    # Profile-instance guard rejects mismatched expected_profile_id
    inst_err = await async_client.put(
        "/api/v1/profiles/me/supplementary",
        json={
            "supplementary_data": initial_supp,
            "expected_profile_id": "prof_replaced_other",
        },
        headers=headers,
    )
    assert inst_err.status_code == 409
    assert inst_err.json()["detail"]["code"] == "profile_instance_mismatch"

    # Photo-only merge updates avatarDataUrl without disturbing existing fields
    merge_res = await async_client.put(
        "/api/v1/profiles/me/supplementary",
        json={
            "supplementary_data": {"avatarDataUrl": "data:image/jpeg;base64,/9j/4AAQSkZJRg=="},
            "merge": True,
            "expected_user_id": seeded_student["user_a_id"],
            "expected_profile_id": profile_id,
            "expected_supplementary_hash": initial_hash,
        },
        headers=headers,
    )
    assert merge_res.status_code == 200
    merged_body = merge_res.json()
    assert merged_body["supplementary_data"]["avatarDataUrl"] == (
        "data:image/jpeg;base64,/9j/4AAQSkZJRg=="
    )
    assert merged_body["supplementary_data"]["disabilityNotes"] == "JKM OKU registered"
    merged_hash = merged_body["supplementary_hash"]
    assert merged_hash != initial_hash

    # Optimistic concurrency rejects stale hash
    stale_err = await async_client.put(
        "/api/v1/profiles/me/supplementary",
        json={
            "supplementary_data": initial_supp,
            "expected_supplementary_hash": initial_hash,
        },
        headers=headers,
    )
    assert stale_err.status_code == 409
    assert stale_err.json()["detail"]["code"] == "supplementary_conflict"

    # Supplementary save does NOT invalidate a pending eligibility change proposal
    prop_res = await async_client.post(
        "/api/v1/eligibility/profile-changes",
        json={"overrides": {"cgpa": 3.85}},
        headers=headers,
    )
    assert prop_res.status_code == 201
    proposal_id = prop_res.json()["proposal_id"]

    updated_supp = {
        **merged_body["supplementary_data"],
        "residentialAddress": "86, Tingkat Kikik 2, 13600 Perai, Pulau Pinang",
    }
    put_res = await async_client.put(
        "/api/v1/profiles/me/supplementary",
        json={
            "supplementary_data": updated_supp,
            "expected_user_id": seeded_student["user_a_id"],
            "expected_profile_id": profile_id,
            "expected_supplementary_hash": merged_hash,
        },
        headers=headers,
    )
    assert put_res.status_code == 200
    body = put_res.json()
    assert body["cgpa"] == 3.74
    assert body["household_income"] == 10000.0
    assert body["supplementary_data"] == updated_supp

    confirm_res = await async_client.post(
        f"/api/v1/eligibility/profile-changes/{proposal_id}/confirm",
        headers=headers,
    )
    assert confirm_res.status_code == 200

    # Verify reload from DB via GET /profiles/me
    get_res = await async_client.get("/api/v1/profiles/me", headers=headers)
    assert get_res.status_code == 200
    assert get_res.json()["cgpa"] == 3.85
    assert get_res.json()["supplementary_data"] == updated_supp

    # Rule 6 still enforced for direct eligibility mutations on PUT /profiles/me
    blocked_res = await async_client.put("/api/v1/profiles/me", headers=headers)
    assert blocked_res.status_code == 409

    # Reject oversized supplementary payloads (> 512 KB)
    oversized_res = await async_client.put(
        "/api/v1/profiles/me/supplementary",
        json={"supplementary_data": {"avatarDataUrl": "a" * (520 * 1024)}},
        headers=headers,
    )
    assert oversized_res.status_code == 422

    # Confirm audit log recorded both supplementary updates atomically
    async with async_db() as session:
        logs = (
            await session.scalars(
                select(AuditLog).where(
                    AuditLog.actor_id == seeded_student["user_a_id"],
                    AuditLog.action == "profile_supplementary_updated",
                )
            )
        ).all()
        assert len(logs) == 2


@pytest.mark.asyncio
async def test_supplementary_edit_reassesses_before_commit(
    async_client, seeded_student, monkeypatch
):
    headers = {"Authorization": f"Bearer {seeded_student['token_a']}"}
    created = await async_client.post(
        "/api/v1/profiles", headers=headers, json={"study_level": "Undergraduate", "cgpa": 3.7}
    )
    assert created.status_code == 201
    calls = []

    async def record_reassessment(db, *, user_id, proposal_id, before_profile, after_profile):
        assert db.in_transaction()
        assert user_id == seeded_student["user_a_id"]
        assert proposal_id.startswith("supplementary_")
        calls.append((before_profile.spm_a_count, after_profile.spm_a_count))

    monkeypatch.setattr(
        "app.services.reassessment_service.reassess_after_profile_change", record_reassessment
    )
    response = await async_client.put(
        "/api/v1/profiles/me/supplementary",
        headers=headers,
        json={"supplementary_data": {"spm_a_count": 7}},
    )
    assert response.status_code == 200, response.text
    assert calls == [(None, 7)]
