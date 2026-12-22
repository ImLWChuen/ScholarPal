"""
Reusable validation logic for ScholarPal Pydantic models.
Enforces non-negative income, CGPA ranges, recognized academic grades, and valid study levels.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any

from app.domain.shared_enums import StudyLevel

VALID_STUDY_LEVEL_NAMES = {s.value.lower(): s.value for s in StudyLevel}

STUDY_LEVEL_ALIASES: dict[str, str] = {
    "secondary": StudyLevel.SECONDARY.value,
    "spm": StudyLevel.SECONDARY.value,
    "o-level": StudyLevel.SECONDARY.value,
    "o levels": StudyLevel.SECONDARY.value,
    "pre-u": StudyLevel.PRE_UNIVERSITY.value,
    "pre-university": StudyLevel.PRE_UNIVERSITY.value,
    "stpm": StudyLevel.PRE_UNIVERSITY.value,
    "matriculation": StudyLevel.PRE_UNIVERSITY.value,
    "matrikulasi": StudyLevel.PRE_UNIVERSITY.value,
    "foundation": StudyLevel.PRE_UNIVERSITY.value,
    "a-level": StudyLevel.PRE_UNIVERSITY.value,
    "a-levels": StudyLevel.PRE_UNIVERSITY.value,
    "diploma": StudyLevel.PRE_UNIVERSITY.value,
    "undergraduate": StudyLevel.UNDERGRADUATE.value,
    "undergrad": StudyLevel.UNDERGRADUATE.value,
    "degree": StudyLevel.UNDERGRADUATE.value,
    "bachelor": StudyLevel.UNDERGRADUATE.value,
    "bachelors": StudyLevel.UNDERGRADUATE.value,
    "postgraduate": StudyLevel.POSTGRADUATE.value,
    "postgrad": StudyLevel.POSTGRADUATE.value,
    "master": StudyLevel.POSTGRADUATE.value,
    "masters": StudyLevel.POSTGRADUATE.value,
    "phd": StudyLevel.POSTGRADUATE.value,
    "doctorate": StudyLevel.POSTGRADUATE.value,
}

# Recognized Malaysian and International academic grades
VALID_LETTER_GRADES = {
    # SPM / SPMV
    "A+",
    "A",
    "A-",
    "B+",
    "B",
    "C+",
    "C",
    "D",
    "E",
    "G",
    "TH",
    # STPM / Pre-U / Matriculation
    "B-",
    "C-",
    "D+",
    "F",
    # A-Level
    "A*",
    "U",
}


def normalize_and_validate_study_level(val: Any) -> str | None:
    """
    Validates and normalizes study level strings to one of StudyLevel enum values.
    Raises ValueError for unrecognized study levels.
    """
    if val is None:
        return None
    raw = str(val).strip()
    if not raw:
        return None

    cleaned = raw.lower()
    if cleaned in STUDY_LEVEL_ALIASES:
        return STUDY_LEVEL_ALIASES[cleaned]
    if cleaned in VALID_STUDY_LEVEL_NAMES:
        return VALID_STUDY_LEVEL_NAMES[cleaned]

    allowed = [s.value for s in StudyLevel]
    raise ValueError(f"Invalid study level '{raw}'. Must be one of: {', '.join(allowed)}")


def to_finite_float(val: Any, label: str = "Value") -> float:
    """Parse val into a finite float, rejecting booleans and NaN/Inf values."""
    if isinstance(val, bool):
        raise ValueError(f"{label} must be a finite number, got '{val}'")
    try:
        f_val = float(val)
    except (TypeError, ValueError) as err:
        raise ValueError(f"{label} must be a valid number, got '{val}'") from err
    if not math.isfinite(f_val):
        raise ValueError(f"{label} must be a finite number, got '{val}'")
    return f_val


def validate_cgpa_range(val: Any) -> float | None:
    """
    Validates that CGPA is between 0.00 and 4.00 inclusive.
    """
    if val is None:
        return None
    f_val = to_finite_float(val, "CGPA")

    if f_val < 0.0 or f_val > 4.0:
        raise ValueError(f"CGPA must be between 0.00 and 4.00 inclusive, got {f_val}")
    return round(f_val, 2)


def validate_non_negative_income(val: Any) -> float | None:
    """
    Validates that household income is non-negative.
    Preserves None when unknown (Rule 5: Unknown values stay unknown, never 0).
    """
    if val is None:
        return None
    f_val = to_finite_float(val, "Household income")

    if f_val < 0.0:
        raise ValueError(f"Household income cannot be negative, got {f_val}")
    return round(f_val, 2)


def validate_grade_value(grade: Any) -> str | float:
    """
    Validates a single grade value (letter grade e.g. 'A+', 'B' or percentage score 0-100).
    """
    if grade is None:
        raise ValueError("Grade value cannot be null.")

    # Check if numeric score
    if isinstance(grade, (int, float)):
        if 0 <= grade <= 100:
            return float(grade)
        if 0.0 <= grade <= 4.0:
            return float(grade)
        raise ValueError(f"Numeric grade score must be 0-100 or 0.0-4.0, got {grade}")

    raw = str(grade).strip().upper()
    if raw in VALID_LETTER_GRADES:
        return raw

    # Check numeric string (e.g. "85" or "3.8")
    if re.match(r"^\d+(\.\d+)?$", raw):
        num = float(raw)
        if 0 <= num <= 100:
            return num
        raise ValueError(f"Numeric grade score must be between 0 and 100, got {num}")

    raise ValueError(
        f"Invalid grade value '{grade}'. Must be a recognized letter grade "
        "(e.g. A+, A, A-, B) or score 0-100."
    )


MAX_ACADEMIC_RESULTS_BYTES = 8192
MAX_ACADEMIC_RESULTS_DEPTH = 4
MAX_LEGACY_ACADEMIC_RESULT_ENTRIES = 100


def validate_academic_results_dict(results: Any) -> dict[str, Any] | None:
    """
    Validates size and depth, and supports typed exam records plus legacy grade mappings.
    """
    if results is None:
        return None
    if not isinstance(results, dict):
        raise ValueError("academic_results must be a JSON object / dictionary.")

    try:
        encoded = json.dumps(results, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("academic_results must contain only JSON values.") from exc
    if len(encoded.encode("utf-8")) > MAX_ACADEMIC_RESULTS_BYTES:
        raise ValueError("Academic results are too large; the limit is 8 KB.")

    if "exam" in results or "subjects" in results:
        from app.domain.academic_results import AcademicResults

        return AcademicResults.model_validate(results).model_dump(mode="json", exclude_unset=True)

    entry_count = 0

    def validate_legacy(value: Any, depth: int) -> None:
        nonlocal entry_count
        if depth > MAX_ACADEMIC_RESULTS_DEPTH:
            raise ValueError("Academic results are nested too deeply; use at most 4 levels.")
        if isinstance(value, dict):
            for key, item in value.items():
                if not isinstance(key, str) or not key.strip() or len(key) > 100:
                    raise ValueError(
                        "Academic result names must be non-empty strings up to 100 characters."
                    )
                entry_count += 1
                if entry_count > MAX_LEGACY_ACADEMIC_RESULT_ENTRIES:
                    raise ValueError("Academic results contain too many entries; the limit is 100.")
                if key == "spm_a_count_cleared":
                    if item is not None and not isinstance(item, bool):
                        raise ValueError("spm_a_count_cleared must be a boolean.")
                    continue
                validate_legacy(item, depth + 1)
        elif isinstance(value, list):
            for item in value:
                entry_count += 1
                if entry_count > MAX_LEGACY_ACADEMIC_RESULT_ENTRIES:
                    raise ValueError("Academic results contain too many entries; the limit is 100.")
                validate_legacy(item, depth + 1)
        elif value is not None:
            validate_grade_value(value)

    validate_legacy(results, 1)

    return results


def reject_explicit_nulls(model: Any, non_nullable_fields: tuple[str, ...]) -> Any:
    """Reject explicitly supplied null values for non-nullable update schema fields."""
    for field in non_nullable_fields:
        if field in model.model_fields_set and getattr(model, field) is None:
            raise ValueError(f"'{field}' cannot be null.")
    return model
