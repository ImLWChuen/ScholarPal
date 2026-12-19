"""End-to-end HTTP user journey covering Modules 1 through 6 plus admin verification."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.security import create_access_token
from app.domain.eligibility_impact.models import Requirement
from app.domain.extraction_review.models import ExtractionReview, RequiredDocument
from app.domain.profile_preparation.models import User
from app.domain.scholarship_discovery.models import (
    Retrieval,
    Scholarship,
    ScholarshipVersion,
    Source,
)
from app.domain.shared_enums import UserRole, VersionStatus


def _auth(user_id: str, role: str = UserRole.STUDENT.value) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user_id, role=role)}"}


async def test_full_student_and_admin_lifecycle_e2e(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
) -> None:
    """Exercise registration -> profile -> eligibility -> what-if -> proposal ->
    application -> checklist -> task -> interview -> reminder -> offer ->
    comparison (including 409 replacement & funding gap) -> admin review & reassessment.
    """
    # 1. Seed published scholarships (4 so we can trigger 3-slot comparison 409) + admin user
    now = datetime.now(UTC)
    deadline_v1 = now + timedelta(days=30)
    deadline_v2 = now + timedelta(days=45)

    async with async_db() as db:
        db.add(
            User(
                id="admin-e2e-1",
                email="admin-e2e@scholarpal.test",
                full_name="Admin E2E",
                role=UserRole.ADMINISTRATOR.value,
            )
        )
        db.add(
            Source(
                id="src-e2e-1",
                name="E2E Provider",
                base_url="https://provider.e2e.test",
            )
        )
        await db.flush()
        db.add(
            Retrieval(
                id="ret-e2e-1",
                source_id="src-e2e-1",
                url="https://provider.e2e.test/scholarship-1",
                status="success",
                http_status_code=200,
                content_hash="hash-e2e-1",
                cleaned_snapshot="CGPA >= 3.50 required. Deadline 2026.",
            )
        )
        for idx in range(1, 5):
            sch_id = f"sch-e2e-{idx}"
            ver_id = f"ver-e2e-{idx}-v1"
            db.add(
                Scholarship(
                    id=sch_id,
                    title=f"E2E Scholarship {idx}",
                    provider=f"Provider {idx}",
                    official_portal_url=f"https://provider{idx}.e2e.test",
                    is_demo=False,
                )
            )
            db.add(
                ScholarshipVersion(
                    id=ver_id,
                    scholarship_id=sch_id,
                    application_cycle="2026",
                    version_number=1,
                    title=f"E2E Scholarship {idx} (2026)",
                    status=VersionStatus.APPROVED.value,
                    deadline=deadline_v1,
                    coverage_details={
                        "currency": "MYR",
                        "tuition": "Full tuition",
                        "monthly_allowance": 1500 + idx * 250,
                        "duration": "4 years",
                        "renewal_terms": "Maintain CGPA >= 3.30",
                        "bond_years": idx,
                    },
                )
            )
            await db.flush()
            db.add(
                Requirement(
                    id=f"req-e2e-{idx}-cgpa",
                    scholarship_version_id=ver_id,
                    type="academic_cgpa",
                    operator="gte",
                    value=3.5 if idx == 1 else 3.0,
                    is_mandatory=True,
                    source_excerpt="Applicants must hold CGPA >= 3.50.",
                )
            )
            db.add(
                RequiredDocument(
                    id=f"doc-e2e-{idx}-transcript",
                    scholarship_version_id=ver_id,
                    name="Official Academic Transcript",
                    is_mandatory=True,
                )
            )

        # Also add a pending draft v2 for sch-e2e-1 + a versionless clarification for admin queue
        db.add(
            ScholarshipVersion(
                id="ver-e2e-1-v2",
                scholarship_id="sch-e2e-1",
                retrieval_id="ret-e2e-1",
                application_cycle="2026",
                version_number=2,
                title="E2E Scholarship 1 (2026 Updated)",
                status=VersionStatus.DRAFT.value,
                deadline=deadline_v2,
                coverage_details={
                    "currency": "MYR",
                    "tuition": "Full tuition",
                    "monthly_allowance": 2000,
                    "duration": "4 years",
                    "renewal_terms": "Maintain CGPA >= 3.50",
                    "bond_years": 2,
                },
            )
        )
        await db.flush()
        db.add(
            Requirement(
                id="req-e2e-1-v2-cgpa",
                scholarship_version_id="ver-e2e-1-v2",
                type="academic_cgpa",
                operator="gte",
                value=3.9,
                is_mandatory=True,
                source_excerpt="Minimum CGPA raised to 3.90.",
            )
        )
        db.add(
            ExtractionReview(
                id="rev-e2e-clarify",
                scholarship_id="sch-e2e-1",
                source_url="https://provider.e2e.test/scholarship-1",
                review_status="needs_clarification",
                extracted_data={
                    "retrieval_id": "ret-e2e-1",
                    "reason": "application_cycle_missing",
                },
            )
        )
        await db.commit()

    # 2. Register & login student via real auth endpoints
    reg_resp = await async_client.post(
        "/api/v1/auth/register",
        json={
            "email": "journey-student@test.my",
            "password": "StrongPassword123!",
            "full_name": "Journey Student",
            "accept_terms": True,
        },
    )
    assert reg_resp.status_code == 201, reg_resp.text
    login_resp = await async_client.post(
        "/api/v1/auth/login",
        json={"email": "journey-student@test.my", "password": "StrongPassword123!"},
    )
    assert login_resp.status_code == 200, login_resp.text
    student_headers = {"Authorization": f"Bearer {login_resp.json()['access_token']}"}

    # 3. Registration auto-provisions an empty profile; populate initial values via proposal+confirm
    initial_profile = await async_client.get("/api/v1/profiles/me", headers=student_headers)
    assert initial_profile.status_code == 200, initial_profile.text

    init_prop = await async_client.post(
        "/api/v1/eligibility/profile-changes",
        headers=student_headers,
        json={
            "overrides": {
                "cgpa": 3.30,
                "household_income": 4500,
                "study_level": "Undergraduate",
                "field_of_study": "Computer Science",
                "nationality": "Malaysian",
            }
        },
    )
    assert init_prop.status_code == 201, init_prop.text
    init_confirm = await async_client.post(
        f"/api/v1/eligibility/profile-changes/{init_prop.json()['proposal_id']}/confirm",
        headers=student_headers,
    )
    assert init_confirm.status_code == 200, init_confirm.text

    # 4. Deterministic eligibility check -> Does not meet for sch-e2e-1
    elig_before = await async_client.post(
        "/api/v1/eligibility/evaluate",
        headers=student_headers,
        json={"scholarship_id": "sch-e2e-1"},
    )
    assert elig_before.status_code == 200, elig_before.text
    assert elig_before.json()["overall_result"] == "Does not meet recorded requirements"

    # 5. Ephemeral What-If (Rule 6): simulate CGPA 3.70 -> meets, saved profile remains 3.30
    whatif_resp = await async_client.post(
        "/api/v1/eligibility/what-if",
        headers=student_headers,
        json={"scholarship_ids": ["sch-e2e-1"], "overrides": {"cgpa": 3.70}},
    )
    assert whatif_resp.status_code == 200, whatif_resp.text
    whatif_items = whatif_resp.json()["items"]
    assert whatif_items[0]["after"]["overall_result"] == "Meets recorded requirements"
    saved_still = await async_client.get("/api/v1/profiles/me", headers=student_headers)
    assert saved_still.json()["cgpa"] == 3.3

    # 6. Profile-change proposal -> confirm -> eligibility updates to Meets
    prop_resp = await async_client.post(
        "/api/v1/eligibility/profile-changes",
        headers=student_headers,
        json={"overrides": {"cgpa": 3.75}},
    )
    assert prop_resp.status_code == 201, prop_resp.text
    prop_id = prop_resp.json()["proposal_id"]

    confirm_resp = await async_client.post(
        f"/api/v1/eligibility/profile-changes/{prop_id}/confirm",
        headers=student_headers,
    )
    assert confirm_resp.status_code == 200, confirm_resp.text
    updated_prof = await async_client.get("/api/v1/profiles/me", headers=student_headers)
    assert updated_prof.json()["cgpa"] == 3.75

    elig_after = await async_client.post(
        "/api/v1/eligibility/evaluate",
        headers=student_headers,
        json={"scholarship_id": "sch-e2e-1"},
    )
    assert elig_after.status_code == 200, elig_after.text
    assert elig_after.json()["overall_result"] == "Meets recorded requirements"

    # 7. Track application -> checklist -> task -> interview -> reminder
    app_resp = await async_client.post(
        "/api/v1/applications",
        headers=student_headers,
        json={"scholarship_id": "sch-e2e-1", "stage": "Preparing"},
    )
    assert app_resp.status_code == 201, app_resp.text
    app_id = app_resp.json()["id"]

    cl_resp = await async_client.get(
        f"/api/v1/applications/{app_id}/checklist", headers=student_headers
    )
    assert cl_resp.status_code == 200
    cl_item_id = cl_resp.json()["items"][0]["id"]
    cl_patch = await async_client.patch(
        f"/api/v1/applications/{app_id}/checklist/{cl_item_id}",
        headers=student_headers,
        json={"is_ready": True, "notes": "Certified copy ready"},
    )
    assert cl_patch.status_code == 200
    assert cl_patch.json()["is_ready"] is True

    task_resp = await async_client.post(
        "/api/v1/tasks",
        headers=student_headers,
        json={"application_id": app_id, "title": "Draft personal essay"},
    )
    assert task_resp.status_code == 201
    task_id = task_resp.json()["id"]
    task_done = await async_client.patch(
        f"/api/v1/tasks/{task_id}",
        headers=student_headers,
        json={"is_completed": True},
    )
    assert task_done.status_code == 200
    assert task_done.json()["completed_at"] is not None

    iv_resp = await async_client.post(
        "/api/v1/interviews",
        headers=student_headers,
        json={
            "application_id": app_id,
            "scheduled_at": (now + timedelta(days=5)).isoformat(),
            "duration_minutes": 45,
            "location": "https://meet.e2e.test/panel",
        },
    )
    assert iv_resp.status_code == 201

    rem_resp = await async_client.post(
        "/api/v1/reminders",
        headers=student_headers,
        json={"application_id": app_id, "days_before": 3},
    )
    assert rem_resp.status_code == 201

    # 8. Create Personal Award Offer -> Comparison board 3-slot + 409 replacement + Funding Gap
    offer_resp = await async_client.post(
        "/api/v1/offers",
        headers=student_headers,
        json={
            "application_id": app_id,
            "offer_amount": 48000,
            "currency": "MYR",
            "bond_duration_years": 2,
            "decision": "pending",
            "coverage_terms": {
                "tuition": "Full tuition",
                "monthly_allowance": 2200,
                "duration": "4 years",
                "renewal_terms": "Maintain CGPA >= 3.40",
            },
        },
    )
    assert offer_resp.status_code == 201, offer_resp.text
    offer_id = offer_resp.json()["id"]

    for item in [
        {"item_type": "scholarship", "item_id": "sch-e2e-1"},
        {"item_type": "scholarship", "item_id": "sch-e2e-2"},
        {"item_type": "award_offer", "item_id": offer_id},
    ]:
        add_r = await async_client.post(
            "/api/v1/comparisons/current/items", headers=student_headers, json=item
        )
        assert add_r.status_code == 200, add_r.text

    # 4th item triggers structured 409 comparison_limit_reached
    limit_r = await async_client.post(
        "/api/v1/comparisons/current/items",
        headers=student_headers,
        json={"item_type": "scholarship", "item_id": "sch-e2e-3"},
    )
    assert limit_r.status_code == 409
    assert limit_r.json()["detail"]["code"] == "comparison_limit_reached"

    # Replace sch-e2e-2 with sch-e2e-3 and calculate funding gap
    replace_r = await async_client.post(
        "/api/v1/comparisons/current/items",
        headers=student_headers,
        json={
            "item_type": "scholarship",
            "item_id": "sch-e2e-3",
            "replace_item_type": "scholarship",
            "replace_item_id": "sch-e2e-2",
            "estimated_annual_cost": 45000,
            "cost_currency": "MYR",
        },
    )
    assert replace_r.status_code == 200, replace_r.text
    options = replace_r.json()["matrix"]["options"]
    assert len(options) == 3
    offer_opt = next(o for o in options if o["item_type"] == "award_offer")
    assert offer_opt["funding_duration"] == "4 years"
    assert offer_opt["renewal_terms"] == "Maintain CGPA >= 3.40"
    assert offer_opt["estimated_annual_cost"] == 45000
    assert offer_opt["estimated_funding_gap"] == 0

    # 9. Admin dismisses versionless clarification and approves draft v2 -> triggers reassessment
    admin_headers = _auth("admin-e2e-1", role=UserRole.ADMINISTRATOR.value)
    dismiss_r = await async_client.post(
        "/api/v1/admin/reviews/clarifications/rev-e2e-clarify/dismiss?notes=Duplicate+capture",
        headers=admin_headers,
    )
    assert dismiss_r.status_code == 200, dismiss_r.text

    approve_r = await async_client.post(
        "/api/v1/admin/reviews/ver-e2e-1-v2/decision",
        headers=admin_headers,
        json={"decision": "approve", "notes": "Verified against official 2026 notice"},
    )
    assert approve_r.status_code == 200, approve_r.text

    # Student's eligibility for sch-e2e-1 should now be unmet (CGPA 3.75 < 3.90)
    # and an automated reassessment task/notification should exist
    elig_v2 = await async_client.post(
        "/api/v1/eligibility/evaluate",
        headers=student_headers,
        json={"scholarship_id": "sch-e2e-1"},
    )
    assert elig_v2.status_code == 200, elig_v2.text
    assert elig_v2.json()["overall_result"] == "Does not meet recorded requirements"

    tasks_after = await async_client.get(
        f"/api/v1/tasks?application_id={app_id}", headers=student_headers
    )
    assert tasks_after.status_code == 200
    assert len(tasks_after.json()) >= 2  # Original task + automated reassessment task
