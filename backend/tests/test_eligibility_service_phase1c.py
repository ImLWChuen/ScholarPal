"""Database and endpoint tests for Phase 1c.

These need the project's async test fixtures (``async_db`` / ``async_client``) and the seed
helper from ``test_eligibility_impact.py``. They have NOT been run: run them in the backend
environment (``pytest backend/tests/test_eligibility_service_phase1c.py``) before merging.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.services.eligibility_service as eligibility_service
from app.core.security import create_access_token
from app.domain.applications_interviews.models import Application, ApplicationStage
from app.domain.eligibility_impact.models import Requirement
from app.domain.eligibility_impact.schemas import (
    EligibilityEvaluationResult,
    EligibilityWhatIfRequest,
    SimulationOverrides,
)
from app.domain.eligibility_impact.whatif import apply_overrides
from app.domain.profile_preparation.models import StudentProfile, User
from app.domain.scholarship_discovery.models import Scholarship, ScholarshipVersion, VersionStatus
from app.domain.shared_enums import OverallEligibility
from app.services.eligibility_service import (
    detect_version_drift,
    evaluate_many,
    evaluate_scholarship,
    get_profile_view,
    what_if,
)

try:  # tests/ may or may not be a package
    from tests.test_eligibility_impact import (
        JPA_ID,
        KHAZANAH_ID,
        PETRONAS_ID,
        STUDENT_ID,
        _seed_sample_database,
    )
except ImportError:
    from test_eligibility_impact import (  # type: ignore[no-redef]
        JPA_ID,
        KHAZANAH_ID,
        PETRONAS_ID,
        STUDENT_ID,
        _seed_sample_database,
    )

KHAZANAH_V1 = "ver-khazanah-global-2026-v1"
ADMIN_ID = "admin-demo-001"
MEETS = OverallEligibility.MEETS_REQUIREMENTS
NEEDS_CLARIFICATION = OverallEligibility.NEEDS_CLARIFICATION
DOES_NOT_MEET = OverallEligibility.DOES_NOT_MEET


@pytest.fixture
async def seeded_db(async_db: async_sessionmaker[AsyncSession]):
    async with async_db() as session:
        await _seed_sample_database(session)
    return async_db


async def _add_version(
    db: AsyncSession,
    scholarship_id: str,
    version_number: int,
    status: str,
    requirements: list[tuple[str, str, Any]],
    *,
    created_at: datetime | None = None,
) -> str:
    version_id = f"ver-{scholarship_id}-v{version_number}"
    fields: dict[str, Any] = {
        "id": version_id,
        "scholarship_id": scholarship_id,
        "application_cycle": "2026",
        "version_number": version_number,
        "title": f"{scholarship_id} v{version_number}",
        "status": status,
        "approved_by": ADMIN_ID if status == VersionStatus.APPROVED.value else None,
    }
    if created_at is not None:
        fields["created_at"] = created_at
    db.add(ScholarshipVersion(**fields))
    await db.flush()
    for index, (type_, operator, value) in enumerate(requirements):
        db.add(
            Requirement(
                id=f"req-{version_id}-{index}",
                scholarship_version_id=version_id,
                type=type_,
                operator=operator,
                value=value,
                is_mandatory=True,
                is_subjective=False,
            )
        )
    await db.commit()
    return version_id


async def _add_scholarship(db: AsyncSession, scholarship_id: str) -> None:
    db.add(
        Scholarship(
            id=scholarship_id,
            source_id="src-yayasan-khazanah",
            title=f"Test scholarship {scholarship_id}",
            provider="Test provider",
            official_portal_url="https://test.invalid",
            deadline=datetime(2026, 12, 31, tzinfo=UTC),
            status="open",
            freshness="fresh",
        )
    )
    await db.commit()


async def _add_student(db: AsyncSession, user_id: str, *, cgpa: float | None = None) -> None:
    db.add(
        User(
            id=user_id,
            email=f"{user_id}@example.test",
            full_name=user_id,
            hashed_password="",
            role="student",
            is_active=True,
            is_verified=True,
        )
    )
    db.add(StudentProfile(id=f"profile-{user_id}", user_id=user_id, cgpa=cgpa))
    await db.commit()


# --------------------------------------------------------------------------------------
# Approved-version selection (Rule 3) and following crawler-driven updates
# --------------------------------------------------------------------------------------
async def test_unapproved_versions_never_replace_the_latest_approved_version(
    seeded_db: async_sessionmaker[AsyncSession],
) -> None:
    async with seeded_db() as db:
        for number, status in enumerate(["draft", "pending", "rejected", "deferred"], start=2):
            await _add_version(db, KHAZANAH_ID, number, status, [("academic_cgpa", "gte", 3.99)])
        profile = await get_profile_view(db, STUDENT_ID)
        assert profile is not None

        result = await evaluate_scholarship(
            db, user_id=STUDENT_ID, profile=profile, scholarship_id=KHAZANAH_ID
        )

        assert result is not None
        assert result.version_id == KHAZANAH_V1
        assert result.overall_result == MEETS


async def test_newly_approved_version_is_used_on_the_next_evaluation(
    seeded_db: async_sessionmaker[AsyncSession],
) -> None:
    """A version approved after a crawler update is picked up with no restart or cache flush."""

    async with seeded_db() as db:
        profile = await get_profile_view(db, STUDENT_ID)
        assert profile is not None
        first = await evaluate_scholarship(
            db, user_id=STUDENT_ID, profile=profile, scholarship_id=KHAZANAH_ID
        )
        assert first is not None and first.version_id == KHAZANAH_V1
        assert first.overall_result == MEETS

        new_version = await _add_version(
            db,
            KHAZANAH_ID,
            2,
            VersionStatus.APPROVED.value,
            [("academic_cgpa", "gte", 3.9)],
        )
        second = await evaluate_scholarship(
            db, user_id=STUDENT_ID, profile=profile, scholarship_id=KHAZANAH_ID
        )

        assert second is not None
        assert second.version_id == new_version
        assert second.overall_result == DOES_NOT_MEET
        drift = detect_version_drift({KHAZANAH_ID: first.version_id}, [second])
        assert [(d.scholarship_id, d.previous_version_id, d.current_version_id) for d in drift] == [
            (KHAZANAH_ID, KHAZANAH_V1, new_version)
        ]


async def test_higher_version_number_wins_over_a_newer_created_at(
    seeded_db: async_sessionmaker[AsyncSession],
) -> None:
    async with seeded_db() as db:
        v2 = await _add_version(
            db,
            KHAZANAH_ID,
            2,
            VersionStatus.APPROVED.value,
            [("academic_cgpa", "gte", 3.99)],
            created_at=datetime(2020, 1, 1, tzinfo=UTC),
        )
        profile = await get_profile_view(db, STUDENT_ID)
        assert profile is not None

        result = await evaluate_scholarship(
            db, user_id=STUDENT_ID, profile=profile, scholarship_id=KHAZANAH_ID
        )

        assert result is not None
        assert result.version_id == v2
        assert result.overall_result == DOES_NOT_MEET


def test_detect_version_drift_ignores_unchanged_and_unseen_scholarships() -> None:
    def result(scholarship_id: str, version_id: str | None) -> EligibilityEvaluationResult:
        return EligibilityEvaluationResult(
            scholarship_id=scholarship_id,
            student_id=STUDENT_ID,
            overall_result=MEETS,
            evaluations=[],
            version_id=version_id,
        )

    drift = detect_version_drift(
        {"a": "v1", "b": "v1", "c": None},
        [result("a", "v1"), result("b", "v2"), result("c", "v9"), result("d", "v1")],
    )

    assert [(item.scholarship_id, item.current_version_id) for item in drift] == [
        ("b", "v2"),
        ("c", "v9"),
    ]


# --------------------------------------------------------------------------------------
# Saved-scope ownership
# --------------------------------------------------------------------------------------
async def test_saved_scope_only_contains_the_students_own_active_applications(
    seeded_db: async_sessionmaker[AsyncSession],
) -> None:
    async with seeded_db() as db:
        await _add_student(db, "student-other", cgpa=2.5)
        for scholarship_id in ("sch-other-only", "sch-ahmad-withdrawn"):
            await _add_scholarship(db, scholarship_id)
            await _add_version(
                db, scholarship_id, 1, VersionStatus.APPROVED.value, [("academic_cgpa", "gte", 2.0)]
            )
        db.add_all(
            [
                Application(
                    id="app-other",
                    student_id="student-other",
                    scholarship_id="sch-other-only",
                    stage=ApplicationStage.SAVED.value,
                ),
                Application(
                    id="app-ahmad-withdrawn",
                    student_id=STUDENT_ID,
                    scholarship_id="sch-ahmad-withdrawn",
                    stage=ApplicationStage.WITHDRAWN.value,
                ),
            ]
        )
        await db.commit()

        ahmad = await get_profile_view(db, STUDENT_ID)
        other = await get_profile_view(db, "student-other")
        assert ahmad is not None and other is not None

        ahmad_batch = await evaluate_many(db, STUDENT_ID, ahmad, "saved")
        other_batch = await evaluate_many(db, "student-other", other, "saved")
        other_what_if = await what_if(
            db,
            user_id="student-other",
            profile=other,
            request=EligibilityWhatIfRequest(
                scope="saved", overrides=SimulationOverrides(cgpa=3.9)
            ),
        )

        assert {item.scholarship_id for item in ahmad_batch.items} == {KHAZANAH_ID, JPA_ID}
        assert {item.scholarship_id for item in other_batch.items} == {"sch-other-only"}
        assert all(item.student_id == "student-other" for item in other_batch.items)
        assert other_what_if.evaluated_count == 1
        assert [item.scholarship_id for item in other_what_if.items] == []
        assert [item.scholarship_id for item in other_what_if.unchanged] == ["sch-other-only"]


# --------------------------------------------------------------------------------------
# What-if: unchanged summary
# --------------------------------------------------------------------------------------
async def test_saved_what_if_summarises_unchanged_scholarships(
    seeded_db: async_sessionmaker[AsyncSession],
) -> None:
    async with seeded_db() as db:
        profile = await get_profile_view(db, STUDENT_ID)
        assert profile is not None
        clock = datetime(2026, 6, 1, tzinfo=UTC)

        response = await what_if(
            db,
            user_id=STUDENT_ID,
            profile=profile,
            request=EligibilityWhatIfRequest(
                scope="saved", overrides=SimulationOverrides(cgpa=3.78)
            ),
            now=clock,
        )

        assert [item.scholarship_id for item in response.items] == [JPA_ID]
        assert [(u.scholarship_id, u.overall_result) for u in response.unchanged] == [
            (KHAZANAH_ID, MEETS)
        ]
        assert response.unchanged[0].version_id == KHAZANAH_V1
        assert response.evaluated_count == 2
        assert response.changed_count == 1
        assert response.unchanged_count == 1
        assert response.evaluated_count == response.changed_count + response.unchanged_count
        assert response.unchanged_truncated is False
        assert response.evaluated_at == clock


async def test_named_what_if_keeps_unchanged_results_in_items_only(
    seeded_db: async_sessionmaker[AsyncSession],
) -> None:
    async with seeded_db() as db:
        profile = await get_profile_view(db, STUDENT_ID)
        assert profile is not None

        response = await what_if(
            db,
            user_id=STUDENT_ID,
            profile=profile,
            request=EligibilityWhatIfRequest(
                scholarship_ids=[KHAZANAH_ID], overrides=SimulationOverrides(cgpa=3.78)
            ),
        )

        assert [item.changed for item in response.items] == [False]
        assert response.unchanged == []
        assert response.unchanged_count == 0
        assert response.changed_count == 0


async def test_unchanged_summary_is_capped_but_counted(
    seeded_db: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(eligibility_service, "WHAT_IF_UNCHANGED_LIMIT", 0)
    async with seeded_db() as db:
        profile = await get_profile_view(db, STUDENT_ID)
        assert profile is not None

        response = await eligibility_service.what_if(
            db,
            user_id=STUDENT_ID,
            profile=profile,
            request=EligibilityWhatIfRequest(
                scope="saved", overrides=SimulationOverrides(cgpa=3.78)
            ),
        )

        assert response.unchanged == []
        assert response.unchanged_count == 1
        assert response.unchanged_truncated is True


# --------------------------------------------------------------------------------------
# evaluate_many ordering and fixed clock
# --------------------------------------------------------------------------------------
async def test_evaluate_many_ranks_positive_results_first(
    seeded_db: async_sessionmaker[AsyncSession],
) -> None:
    async with seeded_db() as db:
        db.add(
            Application(
                id="app-ahmad-petronas",
                student_id=STUDENT_ID,
                scholarship_id=PETRONAS_ID,
                stage=ApplicationStage.PREPARING.value,
            )
        )
        await db.commit()
        profile = await get_profile_view(db, STUDENT_ID)
        assert profile is not None
        lowered = apply_overrides(profile, SimulationOverrides(cgpa=3.78))

        batch = await evaluate_many(
            db, STUDENT_ID, lowered, "saved", now=datetime(2026, 7, 1, tzinfo=UTC)
        )

        assert [(item.scholarship_id, item.overall_result) for item in batch.items] == [
            (KHAZANAH_ID, MEETS),
            (PETRONAS_ID, NEEDS_CLARIFICATION),
            (JPA_ID, DOES_NOT_MEET),
        ]


async def test_evaluate_many_orders_equal_verdicts_by_deadline_using_the_given_clock(
    seeded_db: async_sessionmaker[AsyncSession],
) -> None:
    """Seed deadlines: Khazanah 30 Jun 2026, JPA 15 Jul 2026; both Meets for the demo profile."""

    async with seeded_db() as db:
        profile = await get_profile_view(db, STUDENT_ID)
        assert profile is not None

        before_both = await evaluate_many(
            db, STUDENT_ID, profile, "saved", now=datetime(2026, 6, 1, tzinfo=UTC)
        )
        after_khazanah = await evaluate_many(
            db, STUDENT_ID, profile, "saved", now=datetime(2026, 7, 1, tzinfo=UTC)
        )

        assert [item.scholarship_id for item in before_both.items] == [KHAZANAH_ID, JPA_ID]
        assert [item.scholarship_id for item in after_khazanah.items] == [JPA_ID, KHAZANAH_ID]


# --------------------------------------------------------------------------------------
# Endpoint access control
# --------------------------------------------------------------------------------------
def _auth(user_id: str, role: str = "student") -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user_id, role=role)}"}


EVALUATE_BODY = {"scholarship_id": JPA_ID}
WHAT_IF_BODY = {"scope": "named", "scholarship_ids": [JPA_ID], "overrides": {"cgpa": 3.78}}


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/api/v1/eligibility/evaluate", EVALUATE_BODY),
        ("/api/v1/eligibility/what-if", WHAT_IF_BODY),
    ],
)
async def test_eligibility_endpoints_enforce_authentication_and_roles(
    path: str,
    body: dict[str, Any],
    async_db: async_sessionmaker[AsyncSession],
    async_client: AsyncClient,
) -> None:
    async with async_db() as db:
        await _seed_sample_database(db)
        db.add_all(
            [
                User(
                    id="student-no-profile",
                    email="no.profile@example.test",
                    full_name="No Profile",
                    hashed_password="",
                    role="student",
                    is_active=True,
                    is_verified=True,
                ),
                User(
                    id="student-inactive",
                    email="inactive@example.test",
                    full_name="Inactive Student",
                    hashed_password="",
                    role="student",
                    is_active=False,
                    is_verified=True,
                ),
            ]
        )
        await db.commit()

    assert (await async_client.post(path, json=body)).status_code == 401
    garbage = {"Authorization": "Bearer not-a-real-token"}
    assert (await async_client.post(path, json=body, headers=garbage)).status_code == 401
    admin = _auth(ADMIN_ID, "administrator")
    assert (await async_client.post(path, json=body, headers=admin)).status_code == 403
    inactive = _auth("student-inactive")
    assert (await async_client.post(path, json=body, headers=inactive)).status_code == 403
    no_profile = _auth("student-no-profile")
    response = await async_client.post(path, json=body, headers=no_profile)
    assert response.status_code == 404
    assert response.json()["detail"] == "Profile not found"
    assert (await async_client.post(path, json=body, headers=_auth(STUDENT_ID))).status_code == 200


async def test_what_if_endpoint_validation_and_summary_fields(
    async_db: async_sessionmaker[AsyncSession],
    async_client: AsyncClient,
) -> None:
    async with async_db() as db:
        await _seed_sample_database(db)
    headers = _auth(STUDENT_ID)
    path = "/api/v1/eligibility/what-if"

    invalid_bodies = [
        {"scope": "named", "scholarship_ids": [JPA_ID], "overrides": {"cgpa": 5}},
        {"scope": "named", "scholarship_ids": [JPA_ID], "overrides": {"household_income": -1}},
        {"scope": "named", "scholarship_ids": [JPA_ID], "overrides": {}},
        {"scope": "named", "scholarship_ids": [JPA_ID], "overrides": {"student_id": "x"}},
        {"scope": "saved", "scholarship_ids": [JPA_ID], "overrides": {"cgpa": 3.5}},
        {"scope": "named", "scholarship_ids": [], "overrides": {"cgpa": 3.5}},
        {
            "scope": "named",
            "student_id": "x",
            "scholarship_ids": [JPA_ID],
            "overrides": {"cgpa": 3.5},
        },
    ]
    for body in invalid_bodies:
        assert (await async_client.post(path, json=body, headers=headers)).status_code == 422

    missing = {
        "scope": "named",
        "scholarship_ids": ["no-such-scholarship"],
        "overrides": {"cgpa": 3.5},
    }
    assert (await async_client.post(path, json=missing, headers=headers)).status_code == 404

    response = await async_client.post(
        path,
        json={"scope": "saved", "overrides": {"cgpa": 3.78}},
        headers=headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert [item["scholarship_id"] for item in body["items"]] == [JPA_ID]
    assert [item["scholarship_id"] for item in body["unchanged"]] == [KHAZANAH_ID]
    assert body["evaluated_count"] == body["changed_count"] + body["unchanged_count"] == 2
    assert body["evaluated_at"]
