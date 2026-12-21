from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.security import create_access_token
from app.core.seed import (
    DEMO_STUDENT_PROFILE,
    SAMPLE_REQUIREMENTS,
    SAMPLE_SCHOLARSHIPS,
    SAMPLE_SOURCES,
    SAMPLE_VERSIONS,
)
from app.domain.applications_interviews.models import (
    Application,
    ApplicationStage,
    ApplicationTask,
)
from app.domain.audit_notifications.models import AuditLog, Notification, Reminder
from app.domain.eligibility_impact.engine import evaluate_requirement, evaluate_requirements
from app.domain.eligibility_impact.models import Requirement
from app.domain.eligibility_impact.registry import ProfileView, RequirementView
from app.domain.eligibility_impact.schemas import (
    EligibilityWhatIfRequest,
    SimulationOverrides,
)
from app.domain.eligibility_impact.whatif import apply_overrides
from app.domain.profile_preparation.models import StudentProfile, User
from app.domain.scholarship_discovery.models import (
    Scholarship,
    ScholarshipVersion,
    Source,
    VersionStatus,
)
from app.domain.shared_enums import OverallEligibility, RequirementOutcome, UnresolvedReason
from app.services.eligibility_service import (
    evaluate_many,
    evaluate_scholarship,
    get_profile_view,
    load_scholarship_contexts,
    what_if,
)

STUDENT_ID = "student-demo-123"
KHAZANAH_ID = "sch-khazanah-global-2026"
JPA_ID = "sch-jpa-ppn-2026"
PETRONAS_ID = "sch-petronas-pesp-2026"


def _make_query_counter(sink: list[str]):
    def count_query(
        connection: Any,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: Any,
        executemany: bool,
    ) -> None:
        sink.append(statement)

    return count_query


def _requirement(
    type_: str,
    operator: str,
    value: Any,
    *,
    mandatory: bool = True,
    subjective: bool = False,
) -> RequirementView:
    return RequirementView(
        id="req-test",
        type=type_,
        operator=operator,
        value=value,
        is_mandatory=mandatory,
        is_subjective=subjective,
    )


def _seed_profile(**overrides: Any) -> ProfileView:
    data = {
        "cgpa": 3.82,
        "household_income": None,
        "intended_field": "Computer Science",
        "field_of_study": "Software Engineering",
        "study_level": "Undergraduate",
        "education_level": "Undergraduate",
        "nationality": "Malaysian",
        "citizenship": "Malaysian",
        "state_of_origin": "Penang",
    }
    data.update(overrides)
    return ProfileView(**data)


def test_free_text_mismatch_is_unresolved_but_clear_contains_match_satisfies() -> None:
    profile = _seed_profile(intended_field="Software Engineering")
    allowed_list = evaluate_requirement(
        profile,
        _requirement("field_of_study", "in", ["Engineering", "Computer Science"]),
    )
    contains = evaluate_requirement(
        profile,
        _requirement("field_of_study", "contains", "Engineering"),
    )

    assert allowed_list.state == RequirementOutcome.UNRESOLVED
    assert allowed_list.reason_code == UnresolvedReason.NOT_COMPARABLE
    assert contains.state == RequirementOutcome.SATISFIED


def test_controlled_vocabularies_compare_aliases_and_definite_mismatches() -> None:
    profile = _seed_profile()
    state_alias = evaluate_requirement(
        profile,
        _requirement("state_of_origin", "eq", "Pulau Pinang"),
    )
    nationality_mismatch = evaluate_requirement(
        profile,
        _requirement("nationality", "eq", "Non-Malaysian"),
    )
    unknown_state = evaluate_requirement(
        _seed_profile(state_of_origin="Atlantis"),
        _requirement("state_of_origin", "eq", "Selangor"),
    )

    assert state_alias.state == RequirementOutcome.SATISFIED
    assert nationality_mismatch.state == RequirementOutcome.UNMET
    assert unknown_state.state == RequirementOutcome.UNRESOLVED
    assert unknown_state.reason_code == UnresolvedReason.NOT_COMPARABLE


def test_blank_canonical_string_falls_back_to_legacy_value() -> None:
    profile = _seed_profile(intended_field="   ", field_of_study="Software Engineering")
    evaluation = evaluate_requirement(
        profile,
        _requirement("field_of_study", "contains", "Engineering"),
    )

    assert evaluation.student_value == "Software Engineering"
    assert evaluation.state == RequirementOutcome.SATISFIED


@pytest.mark.parametrize(
    ("profile", "requirement", "reason_code"),
    [
        (
            _seed_profile(household_income=None),
            _requirement("household_income", "lte", 5000),
            UnresolvedReason.MISSING_STUDENT_DATA,
        ),
        (
            _seed_profile(),
            _requirement("leadership_assessment", "eq", True, subjective=True),
            UnresolvedReason.SUBJECTIVE,
        ),
        (
            _seed_profile(),
            _requirement("stem_field", "in", ["Engineering"]),
            UnresolvedReason.UNSUPPORTED_REQUIREMENT,
        ),
        (
            _seed_profile(),
            _requirement("academic_cgpa", "gte", {"minimum": 3.8}),
            UnresolvedReason.MALFORMED_REQUIREMENT,
        ),
        (
            _seed_profile(state_of_origin="   "),
            _requirement("state_of_origin", "eq", "Pulau Pinang"),
            UnresolvedReason.MISSING_STUDENT_DATA,
        ),
    ],
)
def test_unresolved_requirement_reason_codes(
    profile: ProfileView,
    requirement: RequirementView,
    reason_code: UnresolvedReason,
) -> None:
    result = evaluate_requirement(profile, requirement)
    assert result.state == RequirementOutcome.UNRESOLVED
    assert result.reason_code == reason_code


def test_rule_two_precedence_and_empty_requirement_reason() -> None:
    optional_unknown = _requirement("household_income", "lte", 5000, mandatory=False)
    overall, evaluations, _, overall_reason = evaluate_requirements(
        _seed_profile(), [optional_unknown]
    )
    assert evaluations[0].reason_code == UnresolvedReason.MISSING_STUDENT_DATA
    assert overall == OverallEligibility.NEEDS_CLARIFICATION
    assert overall_reason is None

    empty_overall, empty_items, _, empty_reason = evaluate_requirements(_seed_profile(), [])
    assert empty_overall == OverallEligibility.NEEDS_CLARIFICATION
    assert empty_items == []
    assert empty_reason == UnresolvedReason.NO_REQUIREMENTS


def test_explicit_null_override_clears_value_without_mutating_profile() -> None:
    profile = _seed_profile(household_income=4200)
    overrides = SimulationOverrides.model_validate({"household_income": None})
    simulated = apply_overrides(profile, overrides)

    assert simulated.household_income is None
    assert profile.household_income == 4200
    assert overrides.model_fields_set == {"household_income"}


async def _seed_sample_database(db: AsyncSession) -> None:
    source_rows = [Source(**row) for row in SAMPLE_SOURCES]
    user_rows = [
        User(
            id=STUDENT_ID,
            email="ahmad.student@scholarpal.my",
            full_name="Ahmad bin Abdullah",
            hashed_password="",
            role="student",
            is_active=True,
            is_verified=True,
        ),
        User(
            id="admin-demo-001",
            email="admin.siti@scholarpal.my",
            full_name="Siti Aminah",
            hashed_password="",
            role="administrator",
            is_active=True,
            is_verified=True,
        ),
        User(
            id="student-no-saved-apps",
            email="no.saved@example.test",
            full_name="No Saved Applications",
            hashed_password="",
            role="student",
            is_active=True,
            is_verified=True,
        ),
    ]
    profile = StudentProfile(**DEMO_STUDENT_PROFILE)
    empty_profile = StudentProfile(id="profile-no-saved-apps", user_id="student-no-saved-apps")
    scholarship_rows = [Scholarship(**row) for row in SAMPLE_SCHOLARSHIPS]
    version_rows = [ScholarshipVersion(**row) for row in SAMPLE_VERSIONS]
    requirement_rows = [Requirement(**row) for row in SAMPLE_REQUIREMENTS]
    applications = [
        Application(
            id="app-ahmad-khazanah",
            student_id=STUDENT_ID,
            scholarship_id=KHAZANAH_ID,
            stage=ApplicationStage.PREPARING.value,
        ),
        Application(
            id="app-ahmad-jpa",
            student_id=STUDENT_ID,
            scholarship_id=JPA_ID,
            stage=ApplicationStage.SAVED.value,
        ),
    ]
    demo_scholarship = Scholarship(
        id="sch-demo-hidden",
        source_id="src-yayasan-khazanah",
        title="[DEMO] Hidden scholarship",
        provider="Demo provider",
        official_portal_url="https://demo.invalid",
        status="demo",
        freshness="demo_fixture",
    )
    demo_version = ScholarshipVersion(
        id="ver-demo-hidden-v1",
        scholarship_id=demo_scholarship.id,
        application_cycle="demo",
        version_number=1,
        title="[DEMO] Hidden scholarship",
        status=VersionStatus.APPROVED.value,
        approved_by="admin-demo-001",
    )
    db.add_all(
        [
            *source_rows,
            *user_rows,
            profile,
            empty_profile,
            *scholarship_rows,
            *version_rows,
            *requirement_rows,
            *applications,
            demo_scholarship,
            demo_version,
        ]
    )
    await db.commit()


@pytest.fixture
async def seeded_eligibility_db(async_db: async_sessionmaker[AsyncSession]):
    async with async_db() as session:
        await _seed_sample_database(session)
    return async_db


async def test_seed_golden_evaluations_and_what_if(
    seeded_eligibility_db: async_sessionmaker[AsyncSession],
) -> None:
    async with seeded_eligibility_db() as db:
        profile = await get_profile_view(db, STUDENT_ID)
        assert profile is not None

        khazanah = await evaluate_scholarship(
            db, user_id=STUDENT_ID, profile=profile, scholarship_id=KHAZANAH_ID
        )
        jpa = await evaluate_scholarship(
            db, user_id=STUDENT_ID, profile=profile, scholarship_id=JPA_ID
        )
        petronas = await evaluate_scholarship(
            db, user_id=STUDENT_ID, profile=profile, scholarship_id=PETRONAS_ID
        )
        assert khazanah is not None
        assert khazanah.overall_result == OverallEligibility.MEETS_REQUIREMENTS
        assert jpa is not None and jpa.overall_result == OverallEligibility.MEETS_REQUIREMENTS
        assert petronas is not None
        assert petronas.overall_result == OverallEligibility.NEEDS_CLARIFICATION
        assert petronas.overall_reason_code == UnresolvedReason.NO_REQUIREMENTS
        assert petronas.evaluations == []

        jpa_what_if = await what_if(
            db,
            user_id=STUDENT_ID,
            profile=profile,
            request=EligibilityWhatIfRequest(
                scholarship_ids=[JPA_ID],
                overrides=SimulationOverrides(cgpa=3.78),
            ),
        )
        assert jpa_what_if.evaluated_count == 1
        assert len(jpa_what_if.items) == 1
        assert jpa_what_if.items[0].before.overall_result == OverallEligibility.MEETS_REQUIREMENTS
        assert jpa_what_if.items[0].after.overall_result == OverallEligibility.DOES_NOT_MEET
        assert jpa_what_if.items[0].before.version_id == jpa_what_if.items[0].after.version_id

        saved_what_if = await what_if(
            db,
            user_id=STUDENT_ID,
            profile=profile,
            request=EligibilityWhatIfRequest(
                scope="saved",
                overrides=SimulationOverrides(cgpa=3.78),
            ),
        )
        assert saved_what_if.evaluated_count == 2
        assert [item.scholarship_id for item in saved_what_if.items] == [JPA_ID]
        assert saved_what_if.items[0].after.overall_result == OverallEligibility.DOES_NOT_MEET
        khazanah_saved_what_if = await what_if(
            db,
            user_id=STUDENT_ID,
            profile=profile,
            request=EligibilityWhatIfRequest(
                scholarship_ids=[KHAZANAH_ID],
                overrides=SimulationOverrides(cgpa=3.78),
            ),
        )
        assert khazanah_saved_what_if.items[0].changed is False
        assert (
            khazanah_saved_what_if.items[0].after.overall_result
            == OverallEligibility.MEETS_REQUIREMENTS
        )

        khazanah_boundary = await what_if(
            db,
            user_id=STUDENT_ID,
            profile=profile,
            request=EligibilityWhatIfRequest(
                scholarship_ids=[KHAZANAH_ID],
                overrides=SimulationOverrides(cgpa=3.75),
            ),
        )
        assert (
            khazanah_boundary.items[0].after.overall_result == OverallEligibility.MEETS_REQUIREMENTS
        )


async def test_what_if_counts_empty_unchanged_and_excludes_demo_but_includes_open_samples(
    seeded_eligibility_db: async_sessionmaker[AsyncSession],
) -> None:
    async with seeded_eligibility_db() as db:
        empty_profile = await get_profile_view(db, "student-no-saved-apps")
        assert empty_profile is not None
        no_saved = await what_if(
            db,
            user_id="student-no-saved-apps",
            profile=empty_profile,
            request=EligibilityWhatIfRequest(
                scope="saved",
                overrides=SimulationOverrides(cgpa=None),
            ),
        )
        assert no_saved.evaluated_count == 0
        assert no_saved.items == []
        assert no_saved.truncated is False

        profile = await get_profile_view(db, STUDENT_ID)
        assert profile is not None
        no_change = await what_if(
            db,
            user_id=STUDENT_ID,
            profile=profile,
            request=EligibilityWhatIfRequest(
                scope="saved",
                overrides=SimulationOverrides(field_of_study="Physics"),
            ),
        )
        assert no_change.evaluated_count == 2
        assert no_change.items == []

        saved_batch = await evaluate_many(db, STUDENT_ID, profile, "saved")
        assert saved_batch.evaluated_count == 2
        assert {item.scholarship_id for item in saved_batch.items} == {KHAZANAH_ID, JPA_ID}

        all_results = await evaluate_many(db, STUDENT_ID, profile, "all")
        ids = {item.scholarship_id for item in all_results.items}
        assert "sch-demo-hidden" not in ids
        # Historical / expired seeded 2026 samples are excluded by default discovery
        assert PETRONAS_ID not in ids

        all_with_closed = await evaluate_many(db, STUDENT_ID, profile, "all", include_closed=True)
        closed_ids = {item.scholarship_id for item in all_with_closed.items}
        assert "sch-demo-hidden" not in closed_ids
        assert PETRONAS_ID in closed_ids

        empty_version = await evaluate_scholarship(
            db,
            user_id=STUDENT_ID,
            profile=profile,
            scholarship_id="sch-demo-hidden",
        )
        assert empty_version is not None
        assert empty_version.version_id == "ver-demo-hidden-v1"
        assert empty_version.overall_result == OverallEligibility.NEEDS_CLARIFICATION
        assert empty_version.overall_reason_code == UnresolvedReason.NO_REQUIREMENTS
        assert empty_version.evaluations == []


async def test_what_if_does_not_write_and_batches_database_reads(
    seeded_eligibility_db: async_sessionmaker[AsyncSession],
) -> None:
    async with seeded_eligibility_db() as db:
        profile = await get_profile_view(db, STUDENT_ID)
        assert profile is not None
        watched_models = [
            StudentProfile,
            Application,
            ApplicationTask,
            Reminder,
            Notification,
            AuditLog,
        ]

        async def snapshot() -> dict[str, list[tuple[Any, ...]]]:
            result: dict[str, list[tuple[Any, ...]]] = {}
            for model in watched_models:
                rows = list((await db.scalars(select(model).order_by(model.id))).all())
                result[model.__tablename__] = [
                    tuple(getattr(row, column.key) for column in model.__table__.columns)
                    for row in rows
                ]
            return result

        before_snapshot = await snapshot()
        for scope_ids in ([KHAZANAH_ID], [KHAZANAH_ID, JPA_ID]):
            statements: list[str] = []
            sync_engine = db.bind.sync_engine
            count_query = _make_query_counter(statements)
            event.listen(sync_engine, "before_cursor_execute", count_query)
            try:
                contexts = await load_scholarship_contexts(db, list(scope_ids))
            finally:
                event.remove(sync_engine, "before_cursor_execute", count_query)
            assert len(contexts) == len(scope_ids)
            assert len(statements) == 3

        response = await what_if(
            db,
            user_id=STUDENT_ID,
            profile=profile,
            request=EligibilityWhatIfRequest(
                scope="saved",
                overrides=SimulationOverrides(cgpa=3.78, household_income=None),
            ),
        )
        assert response.items
        assert (await snapshot()) == before_snapshot


async def test_what_if_sorts_regressions_before_improvements_and_truncates(
    seeded_eligibility_db: async_sessionmaker[AsyncSession],
) -> None:
    async with seeded_eligibility_db() as db:
        for number in range(12):
            scholarship_id = f"sch-sort-{number:02d}"
            version_id = f"ver-sort-{number:02d}"
            # At CGPA 3.82 the lte rows meet and gte rows do not; raising to 4.0
            # regresses the lte rows and improves the gte rows.
            operator = "lte" if number < 6 else "gte"
            deadline = datetime(2026, 4, 2, tzinfo=UTC) + timedelta(days=number)
            scholarship = Scholarship(
                id=scholarship_id,
                source_id="src-yayasan-khazanah",
                title=f"Sort test scholarship {number:02d}",
                provider="Test provider",
                official_portal_url="https://test.invalid",
                deadline=deadline,
                status="open",
                freshness="fresh",
            )
            version = ScholarshipVersion(
                id=version_id,
                scholarship_id=scholarship_id,
                application_cycle="test",
                version_number=1,
                title=scholarship.title,
                deadline=deadline,
                status=VersionStatus.APPROVED.value,
                approved_by="admin-demo-001",
            )
            requirement = Requirement(
                id=f"req-sort-{number:02d}",
                scholarship_version_id=version_id,
                type="academic_cgpa",
                operator=operator,
                value=3.9,
                is_mandatory=True,
                is_subjective=False,
            )
            db.add_all([scholarship, version, requirement])
        await db.commit()

        profile = await get_profile_view(db, STUDENT_ID)
        assert profile is not None
        response = await what_if(
            db,
            user_id=STUDENT_ID,
            profile=profile,
            request=EligibilityWhatIfRequest(
                scope="all",
                overrides=SimulationOverrides(cgpa=4.0),
            ),
            now=datetime(2026, 4, 1, tzinfo=UTC),
        )

        assert response.evaluated_count == 15
        assert response.truncated is True
        assert len(response.items) == 10
        assert [item.scholarship_id for item in response.items[:6]] == [
            f"sch-sort-{number:02d}" for number in range(6)
        ]
        assert all(
            item.before.overall_result == OverallEligibility.MEETS_REQUIREMENTS
            and item.after.overall_result == OverallEligibility.DOES_NOT_MEET
            for item in response.items[:6]
        )
        assert all(
            item.before.overall_result == OverallEligibility.DOES_NOT_MEET
            and item.after.overall_result == OverallEligibility.MEETS_REQUIREMENTS
            for item in response.items[6:]
        )


async def test_evaluate_endpoint_uses_jwt_identity_and_rejects_extra_fields(
    async_db: async_sessionmaker[AsyncSession],
    async_client: AsyncClient,
) -> None:
    async with async_db() as db:
        await _seed_sample_database(db)
    headers = {"Authorization": f"Bearer {create_access_token(STUDENT_ID, role='student')}"}

    response = await async_client.post(
        "/api/v1/eligibility/evaluate",
        json={"scholarship_id": JPA_ID},
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json()["student_id"] == STUDENT_ID

    response = await async_client.post(
        "/api/v1/eligibility/evaluate",
        json={"scholarship_id": JPA_ID, "student_id": "another-student"},
        headers=headers,
    )
    assert response.status_code == 422

    response = await async_client.post(
        "/api/v1/eligibility/evaluate",
        json={"scholarship_id": "missing-scholarship"},
        headers=headers,
    )
    assert response.status_code == 404

    response = await async_client.post(
        "/api/v1/eligibility/what-if",
        json={
            "scope": "named",
            "scholarship_ids": [JPA_ID],
            "overrides": {"cgpa": 3.78},
        },
        headers=headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["evaluated_count"] == 1
    assert body["truncated"] is False
    assert body["items"][0]["after"]["is_simulation"] is True


def test_tier_scoped_requirements_and_excluded_fields_eligibility() -> None:
    """
    Tier-scoped requirements must only apply to students in the matching study_level:
    - UG student (age 20, CGPA 3.78, Computer Science) passes without failing Foundation
      age<=18 or Master's work_experience>=2.
    - UG Medicine student is flagged as DOES_NOT_MEET via excluded_fields with exception_note.
    - Postgraduate Medicine student is NOT falsely rejected by UG-only excluded_fields.
    """
    from app.domain.eligibility_impact.engine import evaluate_requirements
    from app.domain.eligibility_impact.registry import ProfileView, RequirementView

    requirements = [
        RequirementView(
            id="r-nat", type="nationality", operator="eq", value="Malaysian", study_level_scope=None
        ),
        RequirementView(
            id="r-lvl",
            type="study_level",
            operator="in",
            value=["Pre-University", "Undergraduate", "Postgraduate"],
            study_level_scope=None,
        ),
        RequirementView(
            id="r-preu-age",
            type="age_max",
            operator="lte",
            value=18,
            study_level_scope=["Pre-University"],
        ),
        RequirementView(
            id="r-ug-age",
            type="age_max",
            operator="lte",
            value=21,
            study_level_scope=["Undergraduate"],
        ),
        RequirementView(
            id="r-ug-cgpa",
            type="academic_cgpa",
            operator="gte",
            value=3.5,
            study_level_scope=["Undergraduate"],
        ),
        RequirementView(
            id="r-pg-age",
            type="age_max",
            operator="lte",
            value=40,
            study_level_scope=["Postgraduate"],
        ),
        RequirementView(
            id="r-pg-work",
            type="work_experience_years",
            operator="gte",
            value=2,
            study_level_scope=["Postgraduate"],
        ),
    ]
    field_restrictions = {
        "excluded_fields": ["Medicine", "Dentistry", "Veterinary Science", "Architecture"],
        "excluded_applies_to_levels": ["Undergraduate"],
        "exception_note": "However, Postgraduate studies in these fields may be considered.",
        "source_excerpt": (
            "We do not sponsor degree programmes in Medicine, Dentistry, "
            "Veterinary Science or Architecture."
        ),
    }

    # 1. UG Computer Science student (age 20, CGPA 3.78) -> MEETS_REQUIREMENTS
    ug_cs = ProfileView(
        nationality="Malaysian",
        study_level="Undergraduate",
        age=20,
        cgpa=3.78,
        intended_field="Computer Science",
    )
    overall_cs, evals_cs, _, _ = evaluate_requirements(
        ug_cs, requirements, field_restrictions=field_restrictions
    )
    assert overall_cs == OverallEligibility.MEETS_REQUIREMENTS
    evaluated_ids = {ev.requirement_id for ev in evals_cs}
    assert {"r-nat", "r-lvl", "r-ug-age", "r-ug-cgpa"} == evaluated_ids
    assert "r-preu-age" not in evaluated_ids
    assert "r-pg-work" not in evaluated_ids

    # 2. UG Medicine student (age 20, CGPA 3.85) -> DOES_NOT_MEET via excluded_fields
    ug_med = ProfileView(
        nationality="Malaysian",
        study_level="Undergraduate",
        age=20,
        cgpa=3.85,
        intended_field="Bachelor of Medicine",
    )
    overall_med, evals_med, _, _ = evaluate_requirements(
        ug_med, requirements, field_restrictions=field_restrictions
    )
    assert overall_med == OverallEligibility.DOES_NOT_MEET
    excl_eval = next(e for e in evals_med if e.requirement_id == "field_restriction_excluded")
    assert excl_eval.state == RequirementOutcome.UNMET
    assert "Medicine" in excl_eval.reason
    assert "Postgraduate studies" in excl_eval.reason

    # 3. Postgraduate Medicine student (age 28, work_experience=3) -> MEETS_REQUIREMENTS
    pg_med = ProfileView(
        nationality="Malaysian",
        study_level="Postgraduate",
        age=28,
        cgpa=3.80,
        work_experience_years=3,
        intended_field="Medicine",
    )
    overall_pg, evals_pg, _, _ = evaluate_requirements(
        pg_med, requirements, field_restrictions=field_restrictions
    )
    assert overall_pg == OverallEligibility.MEETS_REQUIREMENTS
    assert not any(e.requirement_id == "field_restriction_excluded" for e in evals_pg)

    # 4. Missing study_level with scoped requirements -> UNRESOLVED (never silently dropped)
    missing_level = ProfileView(
        nationality="Malaysian",
        study_level=None,
        age=20,
        cgpa=3.78,
        intended_field="Computer Science",
    )
    overall_ml, evals_ml, _, _ = evaluate_requirements(
        missing_level, requirements, field_restrictions=field_restrictions
    )
    assert overall_ml == OverallEligibility.NEEDS_CLARIFICATION
    assert any(
        e.requirement_id == "r-ug-age" and e.state == RequirementOutcome.UNRESOLVED
        for e in evals_ml
    )

    # 5. Missing field_of_study with excluded_fields -> UNRESOLVED (never silently passed)
    missing_field = ProfileView(
        nationality="Malaysian",
        study_level="Undergraduate",
        age=20,
        cgpa=3.80,
        intended_field=None,
    )
    overall_mf, evals_mf, _, _ = evaluate_requirements(
        missing_field, requirements, field_restrictions=field_restrictions
    )
    assert overall_mf == OverallEligibility.NEEDS_CLARIFICATION
    assert any(
        e.requirement_id == "field_restriction_excluded"
        and e.state == RequirementOutcome.UNRESOLVED
        for e in evals_mf
    )

    # 6. ProfileView supports camelCase dateOfBirth in supplementary_data
    sp = StudentProfile(
        id="prof-dob-camel",
        user_id="usr-dob-camel",
        supplementary_data={"dateOfBirth": "2005-01-15"},
    )
    pv = ProfileView.from_profile(sp)
    assert isinstance(pv.age, int) and pv.age >= 20
