"""Attribute registry and controlled vocabularies for safe eligibility comparisons."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.domain.common_validators import normalize_and_validate_study_level


@dataclass(frozen=True)
class AttributeSpec:
    profile_fields: tuple[str, ...]
    label: str
    value_kind: str
    unit: str | None = None


ATTRIBUTE_REGISTRY: dict[str, AttributeSpec] = {
    "academic_cgpa": AttributeSpec(("cgpa",), "CGPA", "decimal"),
    "academic_spm": AttributeSpec(("spm_a_count",), "SPM A's", "decimal", "As"),
    "academic_cgpa_or_spm": AttributeSpec(
        ("cgpa", "spm_a_count"), "CGPA or SPM A's", "compound:cgpa_or_spm"
    ),
    "household_income": AttributeSpec(
        ("household_income",), "Household income", "decimal", "RM/month"
    ),
    "household_income_max": AttributeSpec(
        ("household_income",), "Household income", "decimal", "RM/month"
    ),
    "field_of_study": AttributeSpec(
        ("intended_field", "field_of_study"), "Field of study", "free_text"
    ),
    "study_level": AttributeSpec(
        ("study_level", "education_level"), "Study level", "controlled:study_level"
    ),
    "nationality": AttributeSpec(
        ("nationality", "citizenship"), "Nationality", "controlled:nationality"
    ),
    "state_of_origin": AttributeSpec(
        ("state_of_origin",), "State of origin", "controlled:state_of_origin"
    ),
    "age_max": AttributeSpec(("age",), "Age", "decimal", "years"),
    "work_experience_years": AttributeSpec(
        ("work_experience_years",), "Work experience", "decimal", "years"
    ),
}

_NATIONALITY_ALIASES = {
    "malaysia": "malaysian",
    "malaysian citizen": "malaysian",
    "warganegara malaysia": "malaysian",
    "non malaysian": "non-malaysian",
    "non-malaysian citizen": "non-malaysian",
    "bukan warganegara malaysia": "non-malaysian",
    "singapore": "singaporean",
    "brunei": "bruneian",
    "indonesia": "indonesian",
    "thailand": "thai",
    "philippines": "filipino",
    "china": "chinese",
    "india": "indian",
    "united kingdom": "british",
    "united states": "american",
    "usa": "american",
    "bangladesh": "bangladeshi",
    "pakistan": "pakistani",
}
_KNOWN_NATIONALITIES = {
    "malaysian",
    "non-malaysian",
    "singaporean",
    "bruneian",
    "indonesian",
    "thai",
    "filipino",
    "chinese",
    "indian",
    "british",
    "american",
    "bangladeshi",
    "pakistani",
}

_STATE_ALIASES = {
    "perlis": "perlis",
    "kedah": "kedah",
    "penang": "pulau pinang",
    "pulau pinang": "pulau pinang",
    "perak": "perak",
    "selangor": "selangor",
    "negeri sembilan": "negeri sembilan",
    "melaka": "melaka",
    "malacca": "melaka",
    "johor": "johor",
    "pahang": "pahang",
    "terengganu": "terengganu",
    "kelantan": "kelantan",
    "sabah": "sabah",
    "sarawak": "sarawak",
    "kuala lumpur": "kuala lumpur",
    "wilayah persekutuan kuala lumpur": "kuala lumpur",
    "wp kuala lumpur": "kuala lumpur",
    "putrajaya": "putrajaya",
    "wilayah persekutuan putrajaya": "putrajaya",
    "labuan": "labuan",
    "wilayah persekutuan labuan": "labuan",
}


_SPM_TOKEN_RE = re.compile(r"\bspm\b", re.IGNORECASE)
_SPM_COUNT_TOKEN_RE = re.compile(
    r"(?<!\d)(\d{1,2})\s*A(\+|-(?![a-zA-Z])|s)?(?![a-zA-Z]|-[a-zA-Z])", re.IGNORECASE
)
_SPM_AGGREGATE_KEYS = frozenset(
    {
        "spm",
        "spm_a_count",
        "spm_as",
        "spm_result",
        "spm_results",
        "spm_grade",
        "spm_grades",
    }
)


def _is_spm_label(raw: Any) -> bool:
    return isinstance(raw, str) and bool(_SPM_TOKEN_RE.search(raw))


def _coerce_non_neg_int_20(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        n = int(value)
        return n if float(value) == float(n) and 0 <= n <= 20 else None
    if isinstance(value, str) and re.fullmatch(r"\d{1,2}", value.strip()):
        n = int(value.strip())
        return n if 0 <= n <= 20 else None
    return None


def _coerce_spm_breakdown_dict(raw: Any) -> dict[str, int] | None:
    if not isinstance(raw, dict):
        return None
    keys = ("a_plus", "a", "a_minus")
    if not any(k in raw and raw[k] is not None for k in keys):
        return None
    parsed: dict[str, int] = {}
    for k in keys:
        val = raw.get(k)
        if val is None:
            parsed[k] = 0
        else:
            n = _coerce_non_neg_int_20(val)
            if n is None:
                return None
            parsed[k] = n
    if parsed["a_plus"] + parsed["a"] + parsed["a_minus"] > 20:
        return None
    return parsed


def _parse_spm_breakdown_text(raw: str) -> dict[str, int] | None:
    """Parse explicit grade-tier strings (e.g. '5A+ 3A 1A-' or '9A+') into a tier breakdown.

    Generic plural totals like '9As' or plain '9' do not specify A+/A/A- split and return None.
    """
    cleaned = raw.strip()
    if not cleaned:
        return None
    tokens = _SPM_COUNT_TOKEN_RE.findall(cleaned)
    if not tokens:
        return None
    # Reject generic plural totals like "9As" or single ambiguous "9A" (without + or -).
    if any((suffix or "").lower() == "s" for _, suffix in tokens):
        return None
    if len(tokens) == 1 and not tokens[0][1]:
        return None
    a_plus = a_solid = a_minus = 0
    for count_str, suffix in tokens:
        n = int(count_str)
        if suffix == "+":
            a_plus += n
        elif suffix == "-":
            a_minus += n
        else:
            a_solid += n
    if a_plus + a_solid + a_minus > 20:
        return None
    return {"a_plus": a_plus, "a": a_solid, "a_minus": a_minus}


def _count_spm_grade_breakdown(subjects: Any) -> dict[str, int] | None:
    if not isinstance(subjects, list) or not subjects:
        return None
    grade_values = [
        str(item.get("grade") or "").strip().upper()
        for item in subjects
        if isinstance(item, dict) and item.get("grade") is not None
    ]
    if not grade_values:
        return None
    a_plus = sum(1 for g in grade_values if g == "A+")
    a_solid = sum(1 for g in grade_values if g == "A")
    a_minus = sum(1 for g in grade_values if g == "A-")
    return {"a_plus": a_plus, "a": a_solid, "a_minus": a_minus}


def _parse_spm_a_count_text(raw: str) -> int | None:
    cleaned = raw.strip()
    if not cleaned:
        return None
    if re.fullmatch(r"\d{1,2}", cleaned):
        n = int(cleaned)
        return n if 0 <= n <= 20 else None
    matches = _SPM_COUNT_TOKEN_RE.findall(cleaned)
    if matches:
        total = sum(int(count_str) for count_str, _ in matches)
        return total if 0 <= total <= 20 else None
    return None


def _coerce_spm_a_count(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        n = int(value)
        return n if float(value) == float(n) and 0 <= n <= 20 else None
    if isinstance(value, str):
        return _parse_spm_a_count_text(value)
    return None


def _count_spm_a_grades(subjects: Any) -> int | None:
    breakdown = _count_spm_grade_breakdown(subjects)
    if breakdown is None:
        return None
    return breakdown["a_plus"] + breakdown["a"] + breakdown["a_minus"]


def _is_explicit_spm_clear(data: dict[str, Any]) -> bool:
    """Return True when the record deliberately cleared SPM count rather than a legacy null default.

    Older versions of `validate_academic_results_dict` serialized `spm_a_count: None` on typed
    `{exam, subjects}` records when the field was omitted. Those legacy defaults must still derive
    from `subjects` unless `spm_a_count_cleared: True` was explicitly recorded.
    """
    if data.get("spm_a_count_cleared") is True:
        return True
    if "spm_a_count" in data and data.get("spm_a_count") is None:
        is_legacy_typed_record = isinstance(data.get("exam"), str) and isinstance(
            data.get("subjects"), list
        )
        return not is_legacy_typed_record
    return False


def extract_spm_grade_breakdown(
    academic_results: dict[str, Any] | None,
    supplementary_data: dict[str, Any] | None = None,
) -> dict[str, int] | None:
    """Derive per-tier SPM A breakdown (`a_plus`, `a`, `a_minus`) when known."""
    if isinstance(academic_results, dict):
        if _is_explicit_spm_clear(academic_results):
            return None
        explicit_bd = _coerce_spm_breakdown_dict(academic_results.get("spm_grade_breakdown"))
        if explicit_bd is not None:
            return explicit_bd
        if "spm_a_count" in academic_results and academic_results.get("spm_a_count") is not None:
            raw_count = academic_results.get("spm_a_count")
            if isinstance(raw_count, str):
                parsed_bd = _parse_spm_breakdown_text(raw_count)
                if parsed_bd is not None:
                    return parsed_bd
            # Explicit unbroken spm_a_count suppresses stale supplementary breakdown.
            return None

        exam = str(academic_results.get("exam") or "").strip()
        if _is_spm_label(exam):
            counted = _count_spm_grade_breakdown(academic_results.get("subjects"))
            if counted is not None:
                return counted

        for k, v in academic_results.items():
            key_norm = str(k).strip().lower()
            if key_norm in _SPM_AGGREGATE_KEYS and isinstance(v, str):
                parsed_bd = _parse_spm_breakdown_text(v)
                if parsed_bd is not None:
                    return parsed_bd

    if isinstance(supplementary_data, dict):
        if "spm_a_count" in supplementary_data and supplementary_data.get("spm_a_count") is None:
            return None
        explicit_supp = _coerce_spm_breakdown_dict(supplementary_data.get("spm_grade_breakdown"))
        if explicit_supp is not None:
            return explicit_supp
        if "spm_a_count" in supplementary_data:
            raw_supp_count = supplementary_data.get("spm_a_count")
            if isinstance(raw_supp_count, str):
                parsed_bd = _parse_spm_breakdown_text(raw_supp_count)
                if parsed_bd is not None:
                    return parsed_bd
            return None
        qual_lists: list[Any] = []
        for field_name in ("academicQualifications", "qualifications"):
            raw_list = supplementary_data.get(field_name)
            if isinstance(raw_list, list):
                qual_lists.extend(raw_list)
        for qual in qual_lists:
            if not isinstance(qual, dict):
                continue
            label = (
                f"{qual.get('examType') or ''} {qual.get('level') or ''} "
                f"{qual.get('program') or ''}"
            )
            if not _is_spm_label(label):
                continue
            counted = _count_spm_grade_breakdown(qual.get("subjects"))
            if counted is not None:
                return counted
            if isinstance(qual.get("gradeOrCgpa"), str):
                parsed_bd = _parse_spm_breakdown_text(qual["gradeOrCgpa"])
                if parsed_bd is not None:
                    return parsed_bd

    return None


def extract_spm_a_count(
    academic_results: dict[str, Any] | None,
    supplementary_data: dict[str, Any] | None = None,
) -> int | None:
    """Derive SPM A-count from structured academic_results or supplementary qualifications."""
    if isinstance(academic_results, dict):
        if _is_explicit_spm_clear(academic_results):
            return None
        if "spm_a_count" in academic_results and academic_results.get("spm_a_count") is not None:
            parsed = _coerce_spm_a_count(academic_results.get("spm_a_count"))
            if parsed is not None:
                return parsed

        explicit_bd = _coerce_spm_breakdown_dict(academic_results.get("spm_grade_breakdown"))
        if explicit_bd is not None:
            return explicit_bd["a_plus"] + explicit_bd["a"] + explicit_bd["a_minus"]

        exam = str(academic_results.get("exam") or "").strip()
        if _is_spm_label(exam):
            counted = _count_spm_a_grades(academic_results.get("subjects"))
            if counted is not None:
                return counted

        for k, v in academic_results.items():
            key_norm = str(k).strip().lower()
            if key_norm in _SPM_AGGREGATE_KEYS:
                parsed = _coerce_spm_a_count(v)
                if parsed is not None:
                    return parsed

    if isinstance(supplementary_data, dict):
        if "spm_a_count" in supplementary_data and supplementary_data.get("spm_a_count") is None:
            return None
        parsed = _coerce_spm_a_count(supplementary_data.get("spm_a_count"))
        if parsed is not None:
            return parsed
        explicit_supp = _coerce_spm_breakdown_dict(supplementary_data.get("spm_grade_breakdown"))
        if explicit_supp is not None:
            return explicit_supp["a_plus"] + explicit_supp["a"] + explicit_supp["a_minus"]
        qual_lists: list[Any] = []
        for field_name in ("academicQualifications", "qualifications"):
            raw_list = supplementary_data.get(field_name)
            if isinstance(raw_list, list):
                qual_lists.extend(raw_list)
        for qual in qual_lists:
            if not isinstance(qual, dict):
                continue
            label = (
                f"{qual.get('examType') or ''} {qual.get('level') or ''} "
                f"{qual.get('program') or ''}"
            )
            if not _is_spm_label(label):
                continue
            counted = _count_spm_a_grades(qual.get("subjects"))
            if counted is not None:
                return counted
            parsed = _coerce_spm_a_count(qual.get("gradeOrCgpa"))
            if parsed is not None:
                return parsed

    return None


class ProfileView(BaseModel):
    """Immutable detached profile values consumed by the pure eligibility engine."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    cgpa: float | None = None
    spm_a_count: int | None = None
    supplementary_spm_a_count: int | None = None
    spm_grade_breakdown: dict[str, int] | None = None
    supplementary_spm_grade_breakdown: dict[str, int] | None = None
    household_income: float | None = None
    intended_field: str | None = None
    field_of_study: str | None = None
    study_level: str | None = None
    education_level: str | None = None
    nationality: str | None = None
    citizenship: str | None = None
    state_of_origin: str | None = None
    academic_results: dict[str, Any] | None = None
    age: int | None = None
    work_experience_years: float | None = None

    @classmethod
    def from_profile(cls, profile: Any) -> ProfileView:
        data: dict[str, Any] = {name: getattr(profile, name, None) for name in cls.model_fields}
        supp = getattr(profile, "supplementary_data", None)
        supp_dict = supp if isinstance(supp, dict) else None
        data["supplementary_spm_a_count"] = extract_spm_a_count(None, supp_dict)
        data["supplementary_spm_grade_breakdown"] = extract_spm_grade_breakdown(None, supp_dict)
        if data["spm_a_count"] is None:
            data["spm_a_count"] = extract_spm_a_count(data.get("academic_results"), supp_dict)
        if data["spm_grade_breakdown"] is None:
            data["spm_grade_breakdown"] = extract_spm_grade_breakdown(
                data.get("academic_results"), supp_dict
            )
        if isinstance(supp, dict):
            raw_dob = supp.get("dateOfBirth") or supp.get("date_of_birth")
            if data["age"] is None and isinstance(raw_dob, str) and raw_dob.strip():
                try:
                    dob = date.fromisoformat(raw_dob.strip()[:10])
                    today = date.today()
                    before_bday = (today.month, today.day) < (dob.month, dob.day)
                    years = today.year - dob.year - int(before_bday)
                    if 0 <= years <= 120:
                        data["age"] = years
                except ValueError:
                    pass
            if data["work_experience_years"] is None and isinstance(
                supp.get("work_experience_years"), (int, float)
            ):
                data["work_experience_years"] = float(supp["work_experience_years"])
        return cls.model_validate(data)


class RequirementView(BaseModel):
    """Detached immutable requirement record consumed by the pure engine."""

    model_config = ConfigDict(frozen=True, from_attributes=True, extra="ignore")

    id: str
    type: str
    operator: str
    value: Any
    is_mandatory: bool = True
    source_excerpt: str | None = None
    is_subjective: bool = False
    study_level_scope: list[str] | None = None


def get_profile_value(profile: ProfileView, requirement_type: str) -> Any:
    """Use a canonical profile field and fall through blank values to legacy aliases."""

    spec = ATTRIBUTE_REGISTRY.get(requirement_type)
    if spec is None:
        return None
    for name in spec.profile_fields:
        value = getattr(profile, name)
        if value is None:
            continue
        if isinstance(value, str):
            value = value.strip()
            if not value:
                continue
        return value
    return None


def normalize_controlled_value(vocabulary: str, value: Any) -> str | None:
    """Return a canonical value only when the input belongs to a known vocabulary."""

    if not isinstance(value, str) or not value.strip():
        return None
    key = re.sub(r"\s+", " ", value.strip().casefold().replace(".", ""))
    if vocabulary == "study_level":
        try:
            return normalize_and_validate_study_level(value)
        except ValueError:
            return None
    if vocabulary == "nationality":
        canonical = _NATIONALITY_ALIASES.get(key, key)
        return canonical if canonical in _KNOWN_NATIONALITIES else None
    if vocabulary == "state_of_origin":
        return _STATE_ALIASES.get(key)
    return None


def canonical_value(requirement_type: str, value: Any) -> Any:
    spec = ATTRIBUTE_REGISTRY.get(requirement_type)
    if spec is None or not spec.value_kind.startswith("controlled:"):
        return value
    vocabulary = spec.value_kind.split(":", maxsplit=1)[1]
    return normalize_controlled_value(vocabulary, value)


def as_decimal(value: Any) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return parsed if parsed.is_finite() else None
