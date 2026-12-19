"""
Profile and Preparation Domain Module.
Covers student profile (academic records, income, co-curriculars, citizenship, state).
Non-negotiable rule 5: Unknown values stay unknown (None/null), never zero.
Non-negotiable rule 8: Strict data segregation by student_id.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator

from app.domain.academic_results import AcademicResults
from app.domain.common_validators import (
    normalize_and_validate_study_level,
    validate_academic_results_dict,
    validate_cgpa_range,
    validate_non_negative_income,
)
from app.domain.shared_enums import UserRole


# ---------------------------------------------------------------------------
# User Models
# ---------------------------------------------------------------------------
class UserBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    email: str = Field(..., max_length=255, description="User email address")
    full_name: str = Field(..., min_length=1, max_length=255)
    role: UserRole = UserRole.STUDENT
    is_active: bool = True
    is_verified: bool = False


class UserCreate(UserBase):
    id: str | None = None
    password: str = Field(default="", min_length=0)


class UserUpdate(BaseModel):
    email: str | None = Field(default=None, max_length=255)
    full_name: str | None = Field(default=None, min_length=1, max_length=255)
    role: UserRole | None = None
    is_active: bool | None = None
    is_verified: bool | None = None


class UserRead(UserBase):
    id: str
    terms_accepted_version: str | None = None
    terms_accepted_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


# ---------------------------------------------------------------------------
# Student Profile Models
# ---------------------------------------------------------------------------
class StudentProfileBase(BaseModel):
    """
    Student academic and demographic profile.
    Rule 5: household_income stays None when unknown; never default to 0.
    """

    model_config = ConfigDict(from_attributes=True)

    user_id: str
    study_level: str | None = Field(
        default=None,
        description="Standard study level (Secondary, Pre-University, Undergraduate, Postgraduate)",
    )
    education_level: str | None = Field(
        default=None,
        description="Legacy alias for study level",
    )
    nationality: str | None = Field(default=None, max_length=100)
    citizenship: str | None = Field(default=None, max_length=100)
    state_of_origin: str | None = Field(default=None, max_length=100)
    field_of_study: str | None = Field(default=None, max_length=200)
    intended_field: str | None = Field(default=None, max_length=200)
    academic_results: dict[str, Any] | AcademicResults | None = Field(
        default=None,
        description="Grades mapping (e.g. {'BM': 'A+', 'Math': 'A'})",
    )
    household_income: float | None = Field(
        default=None,
        ge=0.0,
        description="Gross monthly household income in MYR. None when unknown.",
    )
    cgpa: float | None = Field(
        default=None,
        ge=0.0,
        le=4.0,
        description="Cumulative Grade Point Average (0.00 to 4.00 inclusive)",
    )
    supplementary_data: dict[str, Any] | None = Field(
        default=None,
        description=("Supplementary profile details (avatar, contact, disability, qualifications)"),
    )

    @field_validator("cgpa", mode="before")
    @classmethod
    def check_cgpa(cls, v: Any) -> float | None:
        return validate_cgpa_range(v)

    @field_validator("household_income", mode="before")
    @classmethod
    def check_income(cls, v: Any) -> float | None:
        return validate_non_negative_income(v)

    @field_validator("study_level", "education_level", mode="before")
    @classmethod
    def check_study_level(cls, v: Any) -> str | None:
        return normalize_and_validate_study_level(v)

    @field_validator("academic_results", mode="before")
    @classmethod
    def check_results(cls, v: Any) -> dict[str, Any] | None:
        return validate_academic_results_dict(v)


_MAX_SUPPLEMENTARY_BYTES = 512 * 1024


def compute_supplementary_hash(data: dict[str, Any] | None) -> str:
    """Deterministic SHA-256 hash of supplementary_data for optimistic concurrency."""
    canonical = json.dumps(data or {}, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _validate_supplementary_data(v: Any, *, allow_none: bool) -> dict[str, Any] | None:
    if v is None:
        if allow_none:
            return None
        raise ValueError("supplementary_data must be a JSON object")
    if not isinstance(v, dict):
        raise ValueError("supplementary_data must be a JSON object")
    if len(json.dumps(v, ensure_ascii=False).encode("utf-8")) > _MAX_SUPPLEMENTARY_BYTES:
        raise ValueError("supplementary_data exceeds maximum allowed size (512 KB)")
    return v


class StudentProfileCreate(StudentProfileBase):
    id: str | None = None


class StudentProfileCreateRequest(BaseModel):
    """Request schema for creating a student profile (user_id derived from auth token)."""

    id: str | None = None
    study_level: str | None = None
    education_level: str | None = None
    nationality: str | None = None
    citizenship: str | None = None
    state_of_origin: str | None = None
    field_of_study: str | None = None
    intended_field: str | None = None
    academic_results: dict[str, Any] | AcademicResults | None = None
    household_income: float | None = Field(default=None, ge=0.0)
    cgpa: float | None = Field(default=None, ge=0.0, le=4.0)
    supplementary_data: dict[str, Any] | None = Field(default=None)

    @field_validator("supplementary_data", mode="before")
    @classmethod
    def check_supplementary_size(cls, v: Any) -> dict[str, Any] | None:
        return _validate_supplementary_data(v, allow_none=True)

    @field_validator("cgpa", mode="before")
    @classmethod
    def check_cgpa(cls, v: Any) -> float | None:
        return validate_cgpa_range(v)

    @field_validator("household_income", mode="before")
    @classmethod
    def check_income(cls, v: Any) -> float | None:
        return validate_non_negative_income(v)

    @field_validator("study_level", "education_level", mode="before")
    @classmethod
    def check_study_level(cls, v: Any) -> str | None:
        return normalize_and_validate_study_level(v)

    @field_validator("academic_results", mode="before")
    @classmethod
    def check_results(cls, v: Any) -> dict[str, Any] | None:
        return validate_academic_results_dict(v)


class StudentProfileUpdate(BaseModel):
    study_level: str | None = None
    education_level: str | None = None
    nationality: str | None = None
    citizenship: str | None = None
    state_of_origin: str | None = None
    field_of_study: str | None = None
    intended_field: str | None = None
    academic_results: dict[str, Any] | AcademicResults | None = None
    household_income: float | None = Field(default=None, ge=0.0)
    cgpa: float | None = Field(default=None, ge=0.0, le=4.0)
    supplementary_data: dict[str, Any] | None = Field(default=None)

    @field_validator("supplementary_data", mode="before")
    @classmethod
    def check_supplementary_size(cls, v: Any) -> dict[str, Any] | None:
        return _validate_supplementary_data(v, allow_none=True)

    @field_validator("cgpa", mode="before")
    @classmethod
    def check_cgpa(cls, v: Any) -> float | None:
        return validate_cgpa_range(v)

    @field_validator("household_income", mode="before")
    @classmethod
    def check_income(cls, v: Any) -> float | None:
        return validate_non_negative_income(v)

    @field_validator("study_level", "education_level", mode="before")
    @classmethod
    def check_study_level(cls, v: Any) -> str | None:
        return normalize_and_validate_study_level(v)

    @field_validator("academic_results", mode="before")
    @classmethod
    def check_results(cls, v: Any) -> dict[str, Any] | None:
        return validate_academic_results_dict(v)


class StudentProfileSupplementaryUpdate(BaseModel):
    """Request schema for persisting non-eligibility supplementary profile data."""

    supplementary_data: dict[str, Any] = Field(
        default_factory=dict,
        description="Supplementary profile details (avatar, contact, disability, qualifications)",
    )
    merge: bool = Field(
        default=False,
        description="When true, shallow-merge supplied keys into existing supplementary_data.",
    )
    expected_user_id: str | None = Field(
        default=None,
        description="Optional owning user_id guard to block cross-account replay.",
    )
    expected_profile_id: str | None = Field(
        default=None,
        description="Optional profile_id guard to prevent writing into a replaced profile.",
    )
    expected_supplementary_hash: str | None = Field(
        default=None,
        description="Optional SHA-256 concurrency token of the server supplementary_data.",
    )

    @field_validator("supplementary_data", mode="before")
    @classmethod
    def check_supplementary_size(cls, v: Any) -> dict[str, Any]:
        validated = _validate_supplementary_data(v, allow_none=False)
        assert validated is not None
        return validated


class StudentProfileRead(StudentProfileBase):
    id: str
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def supplementary_hash(self) -> str:
        return compute_supplementary_hash(self.supplementary_data)
