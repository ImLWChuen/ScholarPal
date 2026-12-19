from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from app.services.numeric_verifier import verify_numeric_claim
from app.services.source_excerpt import locate_excerpt

FIXTURE = (
    Path(__file__).resolve().parents[2]
    / "crawler/tests/fixtures/yayasan_khazanah_global_cleaned.txt"
)
SOURCE = FIXTURE.read_text(encoding="utf-8")
AGE = "Not exceeding 21 years of age as at the enrolment date for the Bachelor’s Degree Programme."
WORK = "The applicant must have at least two years of working experience"


def check(kind, op, value, text, source=None):
    loc = locate_excerpt(source if source is not None else text or "", text)
    return verify_numeric_claim(
        req_type=kind, operator=op, value=value, source_excerpt=text, excerpt_location=loc
    )


def test_khazanah():
    loc = locate_excerpt(SOURCE, AGE, context_chars=8)
    assert loc["match_type"] == "exact"
    assert loc["context"] == SOURCE[loc["start"] - 8 : loc["end"] + 8]
    r = check("age_max", "lte", 21, AGE, SOURCE)
    assert r.verdict == "supported" and len(r.qualifiers) == 2
    assert check("age_max", "lte", 18, AGE, SOURCE).reason_code == "numeric_value_contradiction"
    assert check("work_experience_years", "gte", 2, WORK, SOURCE).reason_code == "excerpt_ambiguous"
    assert check("work_experience_years", "gte", 2, WORK).verdict == "supported"
    assert check("work_experience_years", "gte", 3, WORK).verdict == "contradicted"


@pytest.mark.parametrize(
    ("source", "quote", "kind"),
    [
        (SOURCE, AGE.replace("’", "'"), "normalized_exact"),
        ("stu\u00addent", "student", "normalized_exact"),
        ("ﬁeld", "field", "normalized_exact"),
        ("under-\ngraduate", "undergraduate", "normalized_exact"),
        ("full-time", "full-time", "exact"),
        ("FULL-\nTIME", "full-time", "fuzzy"),
        ("in  \n June", "in June", "normalized_exact"),
        ("minimum academic achievement", "minimum acadmic achievement", "fuzzy"),
    ],
)
def test_offsets(source, quote, kind):
    result = locate_excerpt(source, quote)
    assert result["match_type"] == kind
    assert result["score"] >= 88
    assert source[result["start"] : result["end"]] == result["matched_text"]


def test_numeric_guard():
    loc = locate_excerpt(SOURCE, AGE.replace("21", "18").replace("’", "'"))
    assert loc["status"] == "not_found" and loc["warnings"] == ["numeric_mismatch"]
    r = verify_numeric_claim(
        req_type="age_max", operator="lte", value=18, source_excerpt=AGE, excerpt_location=loc
    )
    assert r.verdict == "unclear" and "numeric_mismatch" in r.explanation


@pytest.mark.parametrize("quote", [None, "  "])
def test_missing(quote):
    assert locate_excerpt(SOURCE, quote)["status"] == "missing_excerpt"
    assert check("age_max", "lte", 21, quote, SOURCE).verdict == "unclear"


@pytest.mark.parametrize(
    ("kind", "op", "value", "text", "reason"),
    [
        ("academic_cgpa", "gte", "3.50", "minimum CGPA of 3.50", "numeric_match"),
        (
            "academic_cgpa",
            "gte",
            "3.50",
            "CGPA sekurang-kurangnya 3.75",
            "numeric_value_contradiction",
        ),
        (
            "household_income_max",
            "lte",
            5000,
            "pendapatan isi rumah tidak melebihi RM5,000 sebulan",
            "numeric_match",
        ),
        (
            "household_income_max",
            "lte",
            5000,
            "tidak melebihi RM 4,000",
            "numeric_value_contradiction",
        ),
        ("academic_cgpa", "lte", 3.5, "minimum CGPA of 3.50", "operator_contradiction"),
        ("deadline", "eq", "2027-08-31", "Tarikh tutup 31 Ogos 2027", "numeric_match"),
        ("age_max", "lte", 21, "maximum 18 or 21", "requires_semantic_verification"),
        (
            "leadership_assessment",
            "eq",
            True,
            "good leadership at enrolment",
            "requires_semantic_verification",
        ),
    ],
)
def test_precheck(kind, op, value, text, reason):
    assert check(kind, op, value, text).reason_code == reason


@pytest.mark.parametrize(
    ("value", "verdict", "reason"),
    [
        (datetime(2027, 8, 31, 23, 59, 59, tzinfo=UTC), "supported", "numeric_match"),
        (date(2027, 8, 31), "supported", "numeric_match"),
        ("2027-08-31T23:59:59Z", "supported", "numeric_match"),
        ("2027-08-31T23:59:59+00:00", "supported", "numeric_match"),
        ("2027-08-31 23:59:59+00:00", "supported", "numeric_match"),
        ("31/08/2027", "supported", "numeric_match"),
        ("31 August 2027", "supported", "numeric_match"),
        ("31 Ogos 2027", "supported", "numeric_match"),
        (
            datetime(2027, 9, 1, 23, 59, 59, tzinfo=UTC),
            "contradicted",
            "numeric_value_contradiction",
        ),
    ],
)
def test_deadline_claim_formats(value, verdict, reason):
    result = check("deadline", "eq", value, "Tarikh tutup 31 Ogos 2027")
    assert result.verdict == verdict
    assert result.reason_code == reason
    assert result.extracted_value == "2027-08-31"


@pytest.mark.parametrize(
    ("kind", "op", "value", "text", "verdict", "reason"),
    [
        ("academic_cgpa", "gte", 3.5, "Minimum PNGK 3.50", "supported", "numeric_match"),
        ("academic_cgpa", "gte", 3.5, "Minimum CGPA: 3.50", "supported", "numeric_match"),
        ("academic_cgpa", "gte", 3.5, "Min. CGPA 3.50", "supported", "numeric_match"),
        (
            "household_income_max",
            "lte",
            5000,
            "Maksimum pendapatan isi rumah RM5,000",
            "supported",
            "numeric_match",
        ),
        (
            "age_max",
            "lte",
            21,
            "Maksimum usia sebanyak 21 tahun",
            "supported",
            "numeric_match",
        ),
        (
            "academic_cgpa",
            "gte",
            3.5,
            "Minimum CGPA is set by the faculty. An example transcript shows 3.50.",
            None,
            "requires_semantic_verification",
        ),
    ],
)
def test_comparator_to_threshold(kind, op, value, text, verdict, reason):
    result = check(kind, op, value, text)
    assert result.verdict == verdict
    assert result.reason_code == reason


@pytest.mark.parametrize("value", [60000, 5000])
@pytest.mark.parametrize("period", ["per annum", "yearly", "setahun", "p.a.", "/yr"])
def test_annual_period_defers(value, period):
    result = verify_numeric_claim(
        req_type="household_income_max",
        operator="lte",
        value=value,
        source_excerpt=f"Household income not exceeding RM60,000 {period}.",
    )
    assert result.verdict is None
    assert result.reason_code == "annual_income_unit_requires_review"
    assert period in result.qualifiers
