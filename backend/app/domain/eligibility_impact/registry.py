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


class ProfileView(BaseModel):
    """Immutable detached profile values consumed by the pure eligibility engine."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    cgpa: float | None = None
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
