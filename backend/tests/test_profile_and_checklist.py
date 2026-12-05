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

    chk_resp = await async_client.get(
        f"/api/v1/applications/{app_id}/checklist", headers=headers_a
    )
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
    resp_b_get = await async_client.get(
        f"/api/v1/applications/{reapply_id}", headers=headers_b
    )
    assert resp_b_get.status_code == 404
    resp_b_del = await async_client.delete(
        f"/api/v1/applications/{reapply_id}", headers=headers_b
    )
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
