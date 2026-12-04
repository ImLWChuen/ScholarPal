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
