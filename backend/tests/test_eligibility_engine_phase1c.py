"""Pure (no database) tests for Phase 1c: whole-word matching, strict operators, income bands."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from app.domain.eligibility_impact.engine import evaluate_requirement, evaluate_requirements
from app.domain.eligibility_impact.income_bands import (
    CURRENT_NATIONAL_TABLE,
    NATIONAL_HIES_2024,
    classify_household_income,
)
from app.domain.eligibility_impact.registry import ProfileView, RequirementView
from app.domain.eligibility_impact.schemas import SimulationOverrides
from app.domain.eligibility_impact.whatif import apply_overrides
from app.domain.shared_enums import OverallEligibility, RequirementOutcome, UnresolvedReason

# National gross monthly household income groups, DOSM Household Income Survey 2024.
B40_CEILING = 5860  # B40 is strictly below this amount
T20_FLOOR = 12680  # T20 starts at this amount; M40 is [5860, 12680)

SATISFIED = RequirementOutcome.SATISFIED
UNMET = RequirementOutcome.UNMET
UNRESOLVED = RequirementOutcome.UNRESOLVED


def _requirement(
    type_: str,
    operator: str,
    value: Any,
    *,
    id_: str = "req-test",
    mandatory: bool = True,
) -> RequirementView:
    return RequirementView(
        id=id_, type=type_, operator=operator, value=value, is_mandatory=mandatory
    )


def _profile(**overrides: Any) -> ProfileView:
    data: dict[str, Any] = {
        "cgpa": 3.82,
        "household_income": None,
        "intended_field": "Computer Science",
        "study_level": "Undergraduate",
        "nationality": "Malaysian",
        "state_of_origin": "Penang",
    }
    data.update(overrides)
    return ProfileView(**data)


# --------------------------------------------------------------------------------------
# contains / eq / in on free text must match whole words only
# --------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("student_field", "required", "expected_state"),
    [
        ("Software Engineering", "engineering", SATISFIED),
        ("Bachelor of Computer Science (Hons)", "computer science", SATISFIED),
        ("Computer-Science", "computer science", SATISFIED),
        ("  Computer   Science  ", "Computer Science", SATISFIED),
        ("Fine Art", "art", SATISFIED),
        # Substrings that are not whole words must NOT match.
        ("Smart Systems", "art", UNRESOLVED),
        ("Outlawed Studies", "law", UNRESOLVED),
        ("Mechanical Engineering", "mechanic", UNRESOLVED),
        ("Arts", "art", UNRESOLVED),
        ("Fruit Technology", "it", UNRESOLVED),
        ("Computer Science", "science computer", UNRESOLVED),  # word order matters
        ("Computer Science", "computer science and engineering", UNRESOLVED),
    ],
)
def test_free_text_contains_matches_whole_words_only(
    student_field: str, required: str, expected_state: RequirementOutcome
) -> None:
    result = evaluate_requirement(
        _profile(intended_field=student_field),
        _requirement("field_of_study", "contains", required),
    )
    assert result.state == expected_state
    if expected_state == UNRESOLVED:
        assert result.reason_code == UnresolvedReason.NOT_COMPARABLE


def test_free_text_never_returns_unmet() -> None:
    for operator, value in [
        ("eq", "Physics"),
        ("in", ["Physics", "Chemistry"]),
        ("contains", "Physics"),
    ]:
        result = evaluate_requirement(
            _profile(intended_field="Computer Science"),
            _requirement("field_of_study", operator, value),
        )
        assert result.state == UNRESOLVED


def test_free_text_eq_and_in_use_whole_phrase_tokens() -> None:
    profile = _profile(intended_field="Computer Science")
    assert (
        evaluate_requirement(
            profile, _requirement("field_of_study", "eq", "computer science")
        ).state
        == SATISFIED
    )
    assert (
        evaluate_requirement(
            profile, _requirement("field_of_study", "in", ["Engineering", "Computer Science"])
        ).state
        == SATISFIED
    )
    assert (
        evaluate_requirement(profile, _requirement("field_of_study", "eq", "Computer")).state
        == UNRESOLVED
    )


# --------------------------------------------------------------------------------------
# strict numeric operators
# --------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("operator", "income", "expected"),
    [
        ("lt", 5859.99, SATISFIED),
        ("lt", 5860, UNMET),
        ("lt", 5860.01, UNMET),
        ("gt", 5860, UNMET),
        ("gt", 5860.01, SATISFIED),
        ("gte", 5860, SATISFIED),
        ("lte", 5860, SATISFIED),
        ("lte", 5860.01, UNMET),
    ],
)
def test_strict_and_inclusive_numeric_boundaries(
    operator: str, income: float, expected: RequirementOutcome
) -> None:
    result = evaluate_requirement(
        _profile(household_income=income), _requirement("household_income", operator, 5860)
    )
    assert result.state == expected


def test_strict_operators_are_rejected_for_text_requirements() -> None:
    result = evaluate_requirement(_profile(), _requirement("nationality", "lt", "Malaysian"))
    assert result.state == UNRESOLVED
    assert result.reason_code == UnresolvedReason.UNSUPPORTED_REQUIREMENT


def test_strict_operator_with_malformed_value_is_unresolved() -> None:
    result = evaluate_requirement(
        _profile(household_income=1000), _requirement("household_income", "lt", "abc")
    )
    assert result.state == UNRESOLVED
    assert result.reason_code == UnresolvedReason.MALFORMED_REQUIREMENT


# --------------------------------------------------------------------------------------
# Malaysian household income groups
# --------------------------------------------------------------------------------------
def test_income_band_table_matches_dosm_2024_thresholds() -> None:
    assert CURRENT_NATIONAL_TABLE is NATIONAL_HIES_2024
    assert NATIONAL_HIES_2024.survey_year == 2024
    assert [band.code for band in NATIONAL_HIES_2024.bands] == ["B40", "M40", "T20"]
    assert NATIONAL_HIES_2024.bands[0].maximum_exclusive == Decimal(B40_CEILING)
    assert NATIONAL_HIES_2024.bands[2].minimum_inclusive == Decimal(T20_FLOOR)


@pytest.mark.parametrize(
    ("income", "band"),
    [
        (0, "B40"),  # an explicit zero is a real value, not "unknown"
        (3166, "B40"),
        (5859.99, "B40"),
        (5860, "M40"),
        (7093, "M40"),
        (12679, "M40"),
        (12679.99, "M40"),
        (12680, "T20"),
        (20000, "T20"),
    ],
)
def test_classify_household_income_boundaries(income: float, band: str) -> None:
    assert classify_household_income(income) == band


def test_classify_household_income_unknown_stays_unknown() -> None:
    assert classify_household_income(None) is None
    with pytest.raises(ValueError):
        classify_household_income(-1)
    with pytest.raises(ValueError):
        classify_household_income("abc")


def _band_requirements(band: str) -> list[RequirementView]:
    """How an administrator would record a national band as numeric requirements."""

    if band == "B40":
        return [_requirement("household_income", "lt", B40_CEILING, id_="b40")]
    if band == "M40":
        return [
            _requirement("household_income", "gte", B40_CEILING, id_="m40-floor"),
            _requirement("household_income", "lt", T20_FLOOR, id_="m40-ceiling"),
        ]
    return [_requirement("household_income", "gte", T20_FLOOR, id_="t20")]


@pytest.mark.parametrize(
    ("band", "income", "expected"),
    [
        ("B40", 0, OverallEligibility.MEETS_REQUIREMENTS),
        ("B40", 5859.99, OverallEligibility.MEETS_REQUIREMENTS),
        ("B40", 5860, OverallEligibility.DOES_NOT_MEET),
        ("M40", 5859.99, OverallEligibility.DOES_NOT_MEET),
        ("M40", 5860, OverallEligibility.MEETS_REQUIREMENTS),
        ("M40", 12679.99, OverallEligibility.MEETS_REQUIREMENTS),
        ("M40", 12680, OverallEligibility.DOES_NOT_MEET),
        ("T20", 12679.99, OverallEligibility.DOES_NOT_MEET),
        ("T20", 12680, OverallEligibility.MEETS_REQUIREMENTS),
    ],
)
def test_band_requirements_follow_dosm_boundaries(
    band: str, income: float, expected: OverallEligibility
) -> None:
    overall, _, _, _ = evaluate_requirements(
        _profile(household_income=income), _band_requirements(band)
    )
    assert overall == expected
    # The engine's verdict agrees with the reference classification for the same income.
    assert (classify_household_income(income) == band) == (
        expected == OverallEligibility.MEETS_REQUIREMENTS
    )


@pytest.mark.parametrize("band", ["B40", "M40", "T20"])
def test_unknown_income_is_unresolved_never_zero_for_every_band(band: str) -> None:
    overall, evaluations, _, _ = evaluate_requirements(
        _profile(household_income=None), _band_requirements(band)
    )
    assert overall == OverallEligibility.NEEDS_CLARIFICATION
    assert all(item.reason_code == UnresolvedReason.MISSING_STUDENT_DATA for item in evaluations)
    assert all(item.student_value is None for item in evaluations)


def test_seed_style_inclusive_income_cap_boundary() -> None:
    """The seeded Petronas-style rule: household income not exceeding RM12,000."""

    requirement = _requirement("household_income", "lte", 12000, mandatory=False)
    assert evaluate_requirement(_profile(household_income=12000), requirement).state == SATISFIED
    assert evaluate_requirement(_profile(household_income=12000.01), requirement).state == UNMET


def test_what_if_income_overrides_cross_band_boundaries() -> None:
    saved = _profile(household_income=None)
    requirements = _band_requirements("B40")

    unknown, _, _, _ = evaluate_requirements(saved, requirements)
    assert unknown == OverallEligibility.NEEDS_CLARIFICATION

    def what_if(income: float | None) -> OverallEligibility:
        overrides = SimulationOverrides.model_validate({"household_income": income})
        overall, _, _, _ = evaluate_requirements(apply_overrides(saved, overrides), requirements)
        return overall

    assert what_if(4000) == OverallEligibility.MEETS_REQUIREMENTS
    assert what_if(0) == OverallEligibility.MEETS_REQUIREMENTS
    assert what_if(5860) == OverallEligibility.DOES_NOT_MEET
    assert what_if(None) == OverallEligibility.NEEDS_CLARIFICATION
    assert saved.household_income is None  # the saved view is never mutated


def test_income_override_rejects_negative_values() -> None:
    with pytest.raises(ValueError):
        SimulationOverrides.model_validate({"household_income": -1})


def test_scoped_spm_and_cgpa_allow_blank_irrelevant_academic_field() -> None:
    rules = [
        RequirementView(
            id="req-spm",
            type="academic_spm",
            operator="gte",
            value=8,
            is_mandatory=True,
            study_level_scope=["Pre-University"],
        ),
        RequirementView(
            id="req-cgpa",
            type="academic_cgpa",
            operator="gte",
            value=3.5,
            is_mandatory=True,
            study_level_scope=["Undergraduate"],
        ),
    ]

    # SPM leaver with 9As and blank CGPA passes cleanly without penalty
    spm_leaver = ProfileView(study_level="Pre-University", spm_a_count=9, cgpa=None)
    overall_spm, evals_spm, _, _ = evaluate_requirements(spm_leaver, rules)
    assert overall_spm == OverallEligibility.MEETS_REQUIREMENTS
    assert len(evals_spm) == 1
    assert evals_spm[0].requirement_id == "req-spm"
    assert evals_spm[0].state == SATISFIED

    # Degree student with 3.70 CGPA and blank SPM passes cleanly without penalty
    degree_student = ProfileView(study_level="Undergraduate", cgpa=3.7, spm_a_count=None)
    overall_deg, evals_deg, _, _ = evaluate_requirements(degree_student, rules)
    assert overall_deg == OverallEligibility.MEETS_REQUIREMENTS
    assert len(evals_deg) == 1
    assert evals_deg[0].requirement_id == "req-cgpa"
    assert evals_deg[0].state == SATISFIED

    # SPM leaver with 6As fails the 8A requirement
    spm_below = ProfileView(study_level="Pre-University", spm_a_count=6, cgpa=None)
    overall_below, _, _, _ = evaluate_requirements(spm_below, rules)
    assert overall_below == OverallEligibility.DOES_NOT_MEET

    # SPM leaver with blank SPM gets Needs Clarification (never coerced to 0)
    spm_missing = ProfileView(study_level="Pre-University", spm_a_count=None, cgpa=None)
    overall_missing, evals_missing, _, _ = evaluate_requirements(spm_missing, rules)
    assert overall_missing == OverallEligibility.NEEDS_CLARIFICATION
    assert evals_missing[0].reason_code == UnresolvedReason.MISSING_STUDENT_DATA


def test_academic_cgpa_or_spm_compound_or_evaluation() -> None:
    req = _requirement("academic_cgpa_or_spm", "gte", {"cgpa": 3.5, "spm_a_count": 8})

    assert evaluate_requirement(ProfileView(cgpa=None, spm_a_count=9), req).state == SATISFIED
    assert evaluate_requirement(ProfileView(cgpa=3.6, spm_a_count=None), req).state == SATISFIED
    assert evaluate_requirement(ProfileView(cgpa=3.1, spm_a_count=6), req).state == UNMET

    unresolved = evaluate_requirement(ProfileView(cgpa=3.1, spm_a_count=None), req)
    assert unresolved.state == UNRESOLVED
    assert unresolved.reason_code == UnresolvedReason.MISSING_STUDENT_DATA


def test_extract_spm_a_count_and_markdown_malay_academic_patterns() -> None:
    from app.domain.eligibility_impact.registry import extract_spm_a_count
    from app.services.deterministic_extractor import extract_structured_deterministically

    assert extract_spm_a_count({"spm_a_count": 9}) == 9
    assert (
        extract_spm_a_count(
            {
                "exam": "SPM",
                "subjects": [
                    {"name": "BM", "grade": "A+"},
                    {"name": "Math", "grade": "A"},
                    {"name": "Physics", "grade": "B+"},
                ],
            }
        )
        == 2
    )
    # Legacy typed SPM record with default spm_a_count=None still derives count from subjects
    assert (
        extract_spm_a_count(
            {
                "exam": "SPM",
                "spm_a_count": None,
                "subjects": [
                    {"name": "BM", "grade": "A+"},
                    {"name": "Math", "grade": "A"},
                    {"name": "Physics", "grade": "B+"},
                ],
            },
            {"spm_a_count": 9},
        )
        == 2
    )
    # Deliberate clear marker or untyped spm_a_count=None suppresses fallback
    assert (
        extract_spm_a_count(
            {
                "exam": "SPM",
                "spm_a_count": None,
                "spm_a_count_cleared": True,
                "subjects": [
                    {"name": "BM", "grade": "A+"},
                    {"name": "Math", "grade": "A"},
                    {"name": "Physics", "grade": "B+"},
                ],
            },
            {"spm_a_count": 9},
        )
        is None
    )
    assert extract_spm_a_count({"spm_a_count": None}, {"spm_a_count": 9}) is None
    # Uppercase normalized explicit-count key must still be recognized
    assert extract_spm_a_count({"SPM_A_COUNT": 9}) == 9
    # PSPM (Matriculation) must not be misclassified as SPM; subject score must not be an A-count
    assert (
        extract_spm_a_count(
            {"exam": "PSPM (Matriculation)", "subjects": [{"name": "Math", "grade": "A"}]}
        )
        is None
    )
    assert extract_spm_a_count({"SPM: Mathematics": 9}) is None
    assert extract_spm_a_count({"SPM": 9}) == 9
    assert extract_spm_a_count(None, {"spm_a_count": "9A"}) == 9
    assert (
        extract_spm_a_count(
            None,
            {
                "academicQualifications": [
                    {"level": "High School", "examType": "SPM", "gradeOrCgpa": "9As"}
                ]
            },
        )
        == 9
    )
    assert (
        extract_spm_a_count(
            None,
            {"qualifications": [{"level": "SPM", "gradeOrCgpa": "7A+ 2A"}]},
        )
        == 9
    )

    from app.domain.eligibility_impact.schemas import SimulationOverrides
    from app.domain.eligibility_impact.whatif import apply_overrides

    pv_supp = ProfileView(
        spm_a_count=9, supplementary_spm_a_count=9, academic_results={"Mathematics": "A"}
    )
    assert (
        apply_overrides(pv_supp, SimulationOverrides(academic_results={"Physics": "A"})).spm_a_count
        == 9
    )
    pv_from_res = ProfileView(
        spm_a_count=8, supplementary_spm_a_count=None, academic_results={"SPM": 8}
    )
    assert (
        apply_overrides(
            pv_from_res, SimulationOverrides(academic_results={"Physics": "A"})
        ).spm_a_count
        is None
    )

    from app.services.scholarship_catalogue import _resolve_study_destinations

    assert _resolve_study_destinations(["U.K."], "Award", None, None) == ["United Kingdom"]
    assert _resolve_study_destinations(["Malaysia and Overseas"], "Award", None, None) == [
        "Malaysia",
        "Overseas",
    ]
    assert _resolve_study_destinations(
        None,
        "Global Scholarship",
        "Eligible for top universities in the U.K. and U.S.A.",
        None,
    ) == ["United Kingdom", "United States"]
    assert _resolve_study_destinations(
        None,
        "UK Award",
        None,
        "Where To Study\nUnited Kingdom\nEligibility\nOpen to citizens of Malaysia.",
    ) == ["United Kingdom"]
    # Multiline and inline study-location headings retain following destination values
    assert _resolve_study_destinations(
        None,
        "Global Award",
        None,
        "Study location\nAustralia\nEligibility\nOpen to citizens of Malaysia.",
    ) == ["Australia"]
    assert _resolve_study_destinations(
        None,
        "Global Award",
        None,
        "Study location: Australia\nOpen to citizens of Malaysia.",
    ) == ["Australia"]

    text = (
        "Biasiswa Malaysia 2027\n"
        "| Eligibility | Minimum **CGPA of 3.67** in Foundation/STPM |\n"
        "Calon Sarjana: CGPA minimum 3.75 daripada universiti diiktiraf.\n"
        "Calon lepasan SPM sekurang-kurangnya 8A dalam peperiksaan SPM.\n"
        "SPM applicants must have at least 2 awards and at least 3 A-level subjects.\n"
    )
    extracted = extract_structured_deterministically(text)
    cgpas = sorted(r.value for r in extracted.requirements if r.type.value == "academic_cgpa")
    spms = sorted(r.value for r in extracted.requirements if r.type.value == "academic_spm")
    assert 3.67 in cgpas
    assert 3.75 in cgpas
    assert spms == [8]


def test_tiered_spm_breakdown_validation_and_evaluation() -> None:
    """Option A: tiered SPM A+/A/A- validation, extraction, evaluation, and Rule 5 honesty."""
    import pytest
    from pydantic import ValidationError

    from app.domain.eligibility_impact.registry import (
        extract_spm_a_count,
        extract_spm_grade_breakdown,
    )
    from app.domain.eligibility_impact.schemas import SimulationOverrides
    from app.domain.eligibility_impact.whatif import apply_overrides
    from app.domain.extraction_review.schemas import ExtractedRequirement

    # Schema validation accepts tiered dict for academic_spm and rejects invalid tier/count/bool
    tiered_req = ExtractedRequirement(
        type="academic_spm",
        operator="gte",
        value={"count": 8, "min_grade": "A+"},
        is_mandatory=True,
    )
    assert tiered_req.value == {"count": 8, "min_grade": "A+"}

    for bad_value in [
        {"count": 8, "min_grade": "B+"},
        {"count": 21, "min_grade": "A+"},
        {"count": True, "min_grade": "A"},
        {"count": -1, "min_grade": "A-"},
    ]:
        with pytest.raises(ValidationError):
            ExtractedRequirement(type="academic_spm", operator="gte", value=bad_value)

    # Breakdown extraction from explicit dict, subjects, explicit tier string, and generic string
    assert extract_spm_grade_breakdown(
        {"spm_grade_breakdown": {"a_plus": 6, "a": 2, "a_minus": 1}, "spm_a_count": 9}
    ) == {"a_plus": 6, "a": 2, "a_minus": 1}
    assert extract_spm_a_count({"spm_grade_breakdown": {"a_plus": 6, "a": 2, "a_minus": 1}}) == 9
    assert extract_spm_grade_breakdown(
        {
            "exam": "SPM",
            "subjects": [
                {"name": "BM", "grade": "A+"},
                {"name": "Math", "grade": "A+"},
                {"name": "AddMath", "grade": "A"},
                {"name": "Physics", "grade": "A-"},
                {"name": "History", "grade": "B+"},
            ],
        }
    ) == {"a_plus": 2, "a": 1, "a_minus": 1}
    assert extract_spm_grade_breakdown(
        None, {"qualifications": [{"level": "SPM", "gradeOrCgpa": "5A+ 3A 1A-"}]}
    ) == {"a_plus": 5, "a": 3, "a_minus": 1}
    assert extract_spm_grade_breakdown(
        None, {"qualifications": [{"level": "SPM", "gradeOrCgpa": "9A+"}]}
    ) == {"a_plus": 9, "a": 0, "a_minus": 0}
    # Generic totals ("9As", "9A") must stay None so Rule 5 never guesses tier distribution
    assert (
        extract_spm_grade_breakdown(
            None, {"qualifications": [{"level": "SPM", "gradeOrCgpa": "9As"}]}
        )
        is None
    )
    assert extract_spm_grade_breakdown({"spm_a_count": "9A"}) is None
    # Explicit unbroken spm_a_count in academic_results suppresses stale supplementary breakdown
    assert (
        extract_spm_grade_breakdown(
            {"spm_a_count": 7},
            {"qualifications": [{"level": "SPM", "gradeOrCgpa": "5A+ 4A"}]},
        )
        is None
    )

    # Engine evaluation: A+ only rule
    req_a_plus = RequirementView(
        id="spm-a-plus",
        type="academic_spm",
        operator="gte",
        value={"count": 8, "min_grade": "A+"},
        is_mandatory=True,
    )
    req_a_solid = RequirementView(
        id="spm-a-solid",
        type="academic_spm",
        operator="gte",
        value={"count": 8, "min_grade": "A"},
        is_mandatory=True,
    )
    req_all_a = RequirementView(
        id="spm-all-a",
        type="academic_spm",
        operator="gte",
        value={"count": 8, "min_grade": "A-"},
        is_mandatory=True,
    )

    # Student with 6 A+, 2 A, 1 A- (total 9 As, 8 A+/A, 6 A+)
    student_breakdown = ProfileView(
        spm_a_count=9,
        spm_grade_breakdown={"a_plus": 6, "a": 2, "a_minus": 1},
    )
    res_plus = evaluate_requirement(student_breakdown, req_a_plus)
    assert res_plus.state == RequirementOutcome.UNMET
    assert res_plus.student_value == 6
    assert res_plus.unit == "A+"

    res_solid = evaluate_requirement(student_breakdown, req_a_solid)
    assert res_solid.state == RequirementOutcome.SATISFIED
    assert res_solid.student_value == 8
    assert res_solid.unit == "A+/A"

    res_all = evaluate_requirement(student_breakdown, req_all_a)
    assert res_all.state == RequirementOutcome.SATISFIED
    assert res_all.student_value == 9

    # Student with 9 A+ meets A+ only rule
    student_straight_aplus = ProfileView(
        spm_a_count=9,
        spm_grade_breakdown={"a_plus": 9, "a": 0, "a_minus": 0},
    )
    assert evaluate_requirement(student_straight_aplus, req_a_plus).state == (
        RequirementOutcome.SATISFIED
    )

    # Student with unbroken total 6 As vs 8 A+ -> definitely UNMET
    student_low_total = ProfileView(spm_a_count=6, spm_grade_breakdown=None)
    res_low = evaluate_requirement(student_low_total, req_a_plus)
    assert res_low.state == RequirementOutcome.UNMET
    assert "cannot meet the required 8 A+" in res_low.reason

    # Student with unbroken total 9 As vs 8 A+ -> UNRESOLVED (Rule 5: missing breakdown)
    student_high_total = ProfileView(spm_a_count=9, spm_grade_breakdown=None)
    res_ambig = evaluate_requirement(student_high_total, req_a_plus)
    assert res_ambig.state == RequirementOutcome.UNRESOLVED
    assert res_ambig.reason_code == UnresolvedReason.MISSING_STUDENT_DATA
    # Same unbroken student DOES meet an A- (All A's) rule
    assert evaluate_requirement(student_high_total, req_all_a).state == RequirementOutcome.SATISFIED

    # What-if override on spm_a_count clears stale breakdown so engine does not use old tiers
    overridden = apply_overrides(student_straight_aplus, SimulationOverrides(spm_a_count=8))
    assert overridden.spm_a_count == 8
    assert overridden.spm_grade_breakdown is None
    assert evaluate_requirement(overridden, req_a_plus).state == RequirementOutcome.UNRESOLVED

    # Proposal fingerprint includes supplementary academicQualifications changes
    from types import SimpleNamespace

    from app.services.profile_change_service import _profile_fingerprint

    base_prof = SimpleNamespace(
        id="prof-fp-1",
        study_level="Pre-University",
        education_level="Pre-University",
        nationality="Malaysian",
        citizenship="Malaysian",
        state_of_origin="Selangor",
        field_of_study="Engineering",
        intended_field="Engineering",
        academic_results={},
        cgpa=None,
        household_income=4500.0,
        supplementary_data={
            "academicQualifications": [{"level": "SPM", "gradeOrCgpa": "6As"}],
        },
    )
    updated_prof = SimpleNamespace(
        **{
            **base_prof.__dict__,
            "supplementary_data": {
                "academicQualifications": [{"level": "SPM", "gradeOrCgpa": "9As"}],
            },
        }
    )
    assert _profile_fingerprint(base_prof) != _profile_fingerprint(updated_prof)

    # DraftRequiredDocumentPatch preserves long extracted descriptions (> 2000 chars)
    from app.domain.extraction_review.schemas import DraftRequiredDocumentPatch
    from app.repositories.review_repository import _parse_captured_patches

    long_desc = "D" * 2500
    parsed_docs = _parse_captured_patches(
        {"required_documents": [{"name": "Transcript", "description": long_desc}]},
        "required_documents",
        DraftRequiredDocumentPatch,
        strict=True,
    )
    assert len(parsed_docs) == 1
    assert parsed_docs[0].description == long_desc
    with pytest.raises(ValueError, match="needs correction"):
        _parse_captured_patches(
            {"required_documents": [{"name": ""}]},
            "required_documents",
            DraftRequiredDocumentPatch,
            strict=True,
        )
