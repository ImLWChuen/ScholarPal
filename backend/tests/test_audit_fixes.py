"""Targeted regression tests for audit fixes across offers, tasks, what-if, chat, and reviews."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.security import create_access_token
from app.domain.applications_interviews.models import Application, AwardOffer, Interview
from app.domain.audit_notifications.models import Reminder
from app.domain.eligibility_impact.registry import ProfileView
from app.domain.eligibility_impact.schemas import SimulationOverrides
from app.domain.eligibility_impact.whatif import apply_overrides
from app.domain.extraction_review.models import ExtractionReview
from app.domain.profile_preparation.models import User
from app.domain.scholarship_discovery.models import (
    Retrieval,
    Scholarship,
    ScholarshipVersion,
    Source,
)
from app.domain.shared_enums import UserRole, VersionStatus
from app.services.chat.renderer import result_from_proposal_result


def _auth(user_id: str, role: str = UserRole.STUDENT.value) -> dict[str, str]:
    token = create_access_token(user_id, role=role)
    return {"Authorization": f"Bearer {token}"}


async def test_offer_coverage_terms_duplicate_409_and_comparison_duration_renewal(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
) -> None:
    async with async_db() as db:
        db.add(User(id="stu-off-1", email="stu-off@test.my", full_name="Offer Student"))
        db.add(
            Scholarship(
                id="sch-off-1",
                title="Merit Scholarship",
                provider="Merit Foundation",
                official_portal_url="https://merit.example.my",
                is_demo=False,
            )
        )
        db.add(
            ScholarshipVersion(
                id="ver-off-1",
                scholarship_id="sch-off-1",
                application_cycle="2026",
                version_number=1,
                title="Merit Scholarship 2026",
                status=VersionStatus.APPROVED.value,
                coverage_details={
                    "currency": "MYR",
                    "tuition": "Full tuition",
                    "monthly_allowance": 1500,
                    "duration": "4 years",
                    "renewal_terms": "Maintain CGPA >= 3.50",
                    "bond_years": 3,
                },
            )
        )
        await db.flush()
        db.add(Application(id="app-off-1", student_id="stu-off-1", scholarship_id="sch-off-1"))
        await db.commit()

    headers = _auth("stu-off-1")
    create_resp = await async_client.post(
        "/api/v1/offers",
        headers=headers,
        json={
            "application_id": "app-off-1",
            "offer_amount": 36000,
            "currency": "myr",
            "bond_duration_years": 2,
            "decision": "accepted",
            "coverage_terms": {
                "tuition": "Full tuition waiver",
                "monthly_allowance": 2000,
                "duration": "3 years",
                "renewal_terms": "CGPA 3.40 minimum",
                "notes": "2-year service bond in Malaysia",
                "other_benefits": ["Laptop grant"],
                "summary": "Personal offer package",
            },
        },
    )
    assert create_resp.status_code == 201, create_resp.text
    created = create_resp.json()
    assert created["currency"] == "MYR"
    assert created["decided_at"] is not None
    assert created["coverage_terms"]["duration"] == "3 years"
    assert created["coverage_terms"]["renewal_terms"] == "CGPA 3.40 minimum"

    # Duplicate offer for same application returns 409 instead of 500
    dup_resp = await async_client.post(
        "/api/v1/offers",
        headers=headers,
        json={"application_id": "app-off-1", "offer_amount": 10000, "currency": "MYR"},
    )
    assert dup_resp.status_code == 409

    # Comparison matrix returns duration, renewal_terms, and personal coverage terms
    matrix_resp = await async_client.post(
        "/api/v1/comparisons/matrix",
        headers=headers,
        json={
            "items": [
                {"item_type": "scholarship", "item_id": "sch-off-1"},
                {"item_type": "award_offer", "item_id": created["id"]},
            ],
            "estimated_annual_cost": 40000,
            "cost_currency": "MYR",
        },
    )
    assert matrix_resp.status_code == 200, matrix_resp.text
    opts = matrix_resp.json()["options"]
    assert opts[0]["funding_duration"] == "4 years"
    assert opts[0]["renewal_terms"] == "Maintain CGPA >= 3.50"
    assert opts[1]["tuition_coverage"] == "Full tuition waiver"
    assert opts[1]["funding_duration"] == "3 years"
    assert opts[1]["renewal_terms"] == "CGPA 3.40 minimum"
    assert opts[1]["estimated_funding_gap"] == 4000.0


async def test_tasks_filter_completed_at_and_duplicate_key_409(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
) -> None:
    async with async_db() as db:
        db.add(User(id="stu-tsk-1", email="stu-tsk@test.my", full_name="Task Student"))
        db.add(
            Scholarship(
                id="sch-tsk-1",
                title="Task Sch",
                provider="Prov",
                official_portal_url="https://t.my",
            )
        )
        await db.flush()
        db.add(Application(id="app-tsk-1", student_id="stu-tsk-1", scholarship_id="sch-tsk-1"))
        await db.commit()

    headers = _auth("stu-tsk-1")
    r1 = await async_client.post(
        "/api/v1/tasks",
        headers=headers,
        json={"application_id": "app-tsk-1", "title": "Prepare essay", "task_key": "essay-1"},
    )
    assert r1.status_code == 201
    task_id = r1.json()["id"]
    assert r1.json()["completed_at"] is None

    # Duplicate task_key returns 409
    r_dup = await async_client.post(
        "/api/v1/tasks",
        headers=headers,
        json={"application_id": "app-tsk-1", "title": "Prepare essay", "task_key": "essay-1"},
    )
    assert r_dup.status_code == 409

    # Filtering by application_id works
    r_list = await async_client.get("/api/v1/tasks?application_id=app-tsk-1", headers=headers)
    assert r_list.status_code == 200
    assert len(r_list.json()) == 1

    # Completing task sets completed_at, uncompleting clears it
    r_done = await async_client.patch(
        f"/api/v1/tasks/{task_id}",
        headers=headers,
        json={"is_completed": True},
    )
    assert r_done.status_code == 200
    assert r_done.json()["completed_at"] is not None

    r_undo = await async_client.patch(
        f"/api/v1/tasks/{task_id}",
        headers=headers,
        json={"is_completed": False},
    )
    assert r_undo.status_code == 200
    assert r_undo.json()["completed_at"] is None


def test_whatif_clears_aliased_fields_and_chat_show_impact_renders() -> None:
    profile = ProfileView(
        field_of_study="Computer Science",
        intended_field="Computer Science",
        study_level="Undergraduate",
        education_level="Undergraduate",
        nationality="Malaysian",
        citizenship="Malaysian",
    )
    cleared = apply_overrides(
        profile,
        SimulationOverrides(field_of_study=None, study_level=None, nationality=None),
    )
    assert cleared.field_of_study is None
    assert cleared.intended_field is None
    assert cleared.study_level is None
    assert cleared.education_level is None
    assert cleared.nationality is None
    assert cleared.citizenship is None

    blocks = result_from_proposal_result(
        {
            "proposal_id": "prop-1",
            "applied_changes": [],
            "impact": {
                "scope": "saved",
                "items": [],
                "unchanged": [],
                "evaluated_count": 0,
                "changed_count": 0,
                "unchanged_count": 0,
                "evaluated_at": datetime.now(UTC).isoformat(),
                "truncated": False,
            },
        }
    )
    assert len(blocks) == 1
    assert blocks[0].type == "whatif_diff"


async def test_admin_dismiss_versionless_clarification_and_interview_reminder_cleanup(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
) -> None:
    now = datetime.now(UTC)
    async with async_db() as db:
        db.add(
            User(
                id="adm-clar-1",
                email="adm-clar@test.my",
                full_name="Admin",
                role=UserRole.ADMINISTRATOR.value,
            )
        )
        db.add(User(id="stu-int-1", email="stu-int@test.my", full_name="Student"))
        db.add(Source(id="src-clar-1", name="Test Src", base_url="https://src.my"))
        db.add(
            Scholarship(
                id="sch-int-1", title="Int Sch", provider="Prov", official_portal_url="https://i.my"
            )
        )
        await db.flush()
        db.add(
            Retrieval(
                id="ret-clar-1",
                source_id="src-clar-1",
                url="https://src.my/sch-1",
                content_hash="abc123",
                http_status_code=200,
                status="success",
            )
        )
        await db.flush()
        db.add(
            ExtractionReview(
                id="clar-verless-1",
                scholarship_id="sch-int-1",
                source_url="https://src.my/sch-1",
                review_status="needs_clarification",
                extracted_data={
                    "retrieval_id": "ret-clar-1",
                    "reason": "application_cycle_missing",
                },
            )
        )
        db.add(Application(id="app-int-1", student_id="stu-int-1", scholarship_id="sch-int-1"))
        await db.flush()
        db.add(
            Interview(
                id="int-clean-1",
                application_id="app-int-1",
                round_name="Panel",
                scheduled_at=now + timedelta(days=3),
                duration_minutes=60,
                status="scheduled",
            )
        )
        await db.flush()
        db.add(
            Reminder(
                id="rem-int-1",
                user_id="stu-int-1",
                application_id="app-int-1",
                interview_id="int-clean-1",
                reminder_key="interview:int-clean-1:1d",
                reminder_type="interview",
                remind_at=now + timedelta(days=2),
                message="Old reminder",
                is_sent=False,
            )
        )
        await db.commit()

    # Admin can dismiss versionless clarification cleanly
    admin_headers = _auth("adm-clar-1", UserRole.ADMINISTRATOR.value)
    dismiss_resp = await async_client.post(
        "/api/v1/admin/reviews/clarifications/clar-verless-1/dismiss?notes=No+active+cycle",
        headers=admin_headers,
    )
    assert dismiss_resp.status_code == 200, dismiss_resp.text
    assert dismiss_resp.json()["review_status"] == "rejected"

    # Second dismiss returns 409
    dup_dismiss = await async_client.post(
        "/api/v1/admin/reviews/clarifications/clar-verless-1/dismiss",
        headers=admin_headers,
    )
    assert dup_dismiss.status_code == 409

    # Rescheduling interview clears stale unsent reminders
    stu_headers = _auth("stu-int-1")
    resched = await async_client.patch(
        "/api/v1/interviews/int-clean-1",
        headers=stu_headers,
        json={"scheduled_at": (now + timedelta(days=5)).isoformat()},
    )
    assert resched.status_code == 200
    rem_list = await async_client.get("/api/v1/reminders", headers=stu_headers)
    assert rem_list.status_code == 200
    assert rem_list.json() == []


async def test_legacy_currency_decision_date_and_reminder_cancel_tombstone(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
) -> None:
    from app.services.reminder_service import _create_reminder_idempotent

    now = datetime.now(UTC)
    original_decided = now - timedelta(days=2)
    async with async_db() as db:
        db.add(User(id="stu-cr-1", email="stu-cr@test.my", full_name="CR Student"))
        db.add(
            Scholarship(
                id="sch-cr-1",
                title="CR Scholarship",
                provider="CR Prov",
                official_portal_url="https://cr.example.my",
            )
        )
        await db.flush()
        db.add(Application(id="app-cr-1", student_id="stu-cr-1", scholarship_id="sch-cr-1"))
        await db.flush()
        db.add(
            AwardOffer(
                id="off-cr-legacy",
                application_id="app-cr-1",
                offer_amount=20000,
                currency="RM",
                decision="accepted",
                decision_date=original_decided,
            )
        )
        db.add(
            Reminder(
                id="rem-cr-1",
                user_id="stu-cr-1",
                application_id="app-cr-1",
                reminder_key="deadline:app-cr-1:3d",
                reminder_type="deadline",
                remind_at=now + timedelta(days=3),
                message="Deadline in 3 days",
                is_sent=False,
            )
        )
        await db.commit()

    headers = _auth("stu-cr-1")
    # Legacy "RM" offer stays readable in list and detail endpoints
    list_r = await async_client.get("/api/v1/offers", headers=headers)
    assert list_r.status_code == 200, list_r.text
    assert list_r.json()[0]["currency"] == "RM"

    # Amount-only edit sending unchanged decision preserves original decision_date
    patch_r = await async_client.patch(
        "/api/v1/offers/off-cr-legacy",
        headers=headers,
        json={"offer_amount": 25000, "decision": "accepted"},
    )
    assert patch_r.status_code == 200, patch_r.text
    returned_decided = datetime.fromisoformat(patch_r.json()["decided_at"].replace("Z", "+00:00"))
    if returned_decided.tzinfo is None:
        returned_decided = returned_decided.replace(tzinfo=UTC)
    assert abs((returned_decided - original_decided).total_seconds()) < 2

    # Cancelling a default reminder prevents scheduler regeneration
    del_r = await async_client.delete("/api/v1/reminders/rem-cr-1", headers=headers)
    assert del_r.status_code == 200, del_r.text
    async with async_db() as db:
        recreated = await _create_reminder_idempotent(
            db,
            user_id="stu-cr-1",
            reminder_key="deadline:app-cr-1:3d",
            reminder_type="deadline",
            remind_at=now + timedelta(days=3),
            message="Deadline in 3 days",
            application_id="app-cr-1",
        )
        assert recreated is False
