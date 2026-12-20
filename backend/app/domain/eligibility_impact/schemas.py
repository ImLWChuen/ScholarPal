"""
Eligibility and Change Impact Domain Module.
Non-negotiable rule 1: Eligibility results come only from predefined rules, never from an LLM.
Non-negotiable rule 2: Each requirement is satisfied, unmet or unresolved;
overall result is:
- Does not meet recorded requirements (any mandatory unmet)
- Needs clarification (none unmet but something missing or unclear)
- Meets recorded requirements (all mandatory satisfied)
Non-negotiable rule 6: What-if checks never modify saved data (ephemeral evaluation).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.domain.academic_results import AcademicResults
from app.domain.common_validators import (
    normalize_and_validate_study_level,
    validate_academic_results_dict,
)
from app.domain.shared_enums import (
    OverallEligibility,
    RequirementOutcome,
    UnresolvedReason,
)

# Backward-compatibility aliases
RequirementState = RequirementOutcome
OverallEligibilityResult = OverallEligibility


# ---------------------------------------------------------------------------
# Requirement Schemas
# ---------------------------------------------------------------------------
class RequirementBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    scholarship_version_id: str
    type: str = Field(
        ...,
        description="Requirement dimension e.g. academic_cgpa, nationality, study_level",
    )
    operator: str = Field(
        ...,
        description="Comparison operator: eq, gte, lte, lt, gt, in, contains",
    )
    value: Any = Field(..., description="Target threshold or qualifying criterion")
    is_mandatory: bool = True
    source_excerpt: str | None = None
    is_subjective: bool = False
    study_level_scope: list[str] | None = None
    confidence: str | None = None
    uncertainty_note: str | None = None


class RequirementCreate(RequirementBase):
    id: str | None = None


class RequirementUpdate(BaseModel):
    type: str | None = None
    operator: str | None = None
    value: Any | None = None
    is_mandatory: bool | None = None
    source_excerpt: str | None = None
    is_subjective: bool | None = None
    study_level_scope: list[str] | None = None
    confidence: str | None = None
    uncertainty_note: str | None = None


class RequirementRead(RequirementBase):
    id: str
    created_at: datetime


# ---------------------------------------------------------------------------
# Evaluation & Simulation Schemas
# ---------------------------------------------------------------------------
class RequirementEvaluation(BaseModel):
    requirement_id: str
    criterion_name: str
    is_mandatory: bool = True
    state: RequirementOutcome
    reason: str
    reason_code: UnresolvedReason | None = None
    operator: str | None = None
    required_value: Any = None
    student_value: Any = None
    unit: str | None = None
    source_excerpt: str | None = None
    is_subjective: bool = False
    study_level_scope: list[str] | None = None

    @model_validator(mode="after")
    def validate_reason_code(self) -> RequirementEvaluation:
        if self.state == RequirementOutcome.UNRESOLVED and self.reason_code is None:
            raise ValueError("Unresolved evaluations require a reason_code")
        if self.state != RequirementOutcome.UNRESOLVED and self.reason_code is not None:
            raise ValueError("Only unresolved evaluations may have a reason_code")
        if self.reason_code == UnresolvedReason.NO_REQUIREMENTS:
            raise ValueError("no_requirements is an overall result reason code")
        return self


class EligibilityEvaluationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scholarship_id: str


class EligibilityEvaluationResult(BaseModel):
    scholarship_id: str
    student_id: str
    overall_result: OverallEligibility
    evaluations: list[RequirementEvaluation]
    is_simulation: bool = False  # Rule 6: What-if checks are ephemeral simulations
    evaluated_at: datetime | None = None
    scholarship_title: str | None = None
    version_id: str | None = None
    freshness: str | None = None
    scholarship_status: str | None = None
    last_verified_at: datetime | None = None
    deadline: datetime | None = None
    overall_reason: str | None = None
    overall_reason_code: UnresolvedReason | None = None

    @model_validator(mode="after")
    def validate_overall_reason_code(self) -> EligibilityEvaluationResult:
        if (
            self.overall_reason_code == UnresolvedReason.NO_REQUIREMENTS
            and self.overall_result != OverallEligibility.NEEDS_CLARIFICATION
        ):
            raise ValueError("no_requirements requires Needs clarification")
        return self


class SimulationOverrides(BaseModel):
    """Typed allow-list for hypothetical profile values; explicit null means unknown."""

    model_config = ConfigDict(extra="forbid")

    cgpa: float | None = None
    household_income: float | None = None
    intended_field: str | None = Field(default=None, min_length=1, max_length=200)
    field_of_study: str | None = Field(default=None, min_length=1, max_length=200)
    study_level: str | None = None
    education_level: str | None = None
    nationality: str | None = Field(default=None, max_length=100)
    citizenship: str | None = Field(default=None, max_length=100)
    state_of_origin: str | None = Field(default=None, max_length=100)
    academic_results: dict[str, Any] | AcademicResults | None = None

    @field_validator("cgpa", mode="before")
    @classmethod
    def validate_cgpa(cls, value: Any) -> float | None:
        return _validate_decimal(value, minimum=Decimal("0"), maximum=Decimal("4"))

    @field_validator("household_income", mode="before")
    @classmethod
    def validate_household_income(cls, value: Any) -> float | None:
        return _validate_decimal(value, minimum=Decimal("0"))

    @field_validator("intended_field", "field_of_study", mode="before")
    @classmethod
    def normalize_field(cls, value: Any) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Field of study must be a non-empty string or null")
        return value.strip()

    @field_validator("study_level", "education_level", mode="before")
    @classmethod
    def normalize_level(cls, value: Any) -> str | None:
        return normalize_and_validate_study_level(value)

    @field_validator("academic_results", mode="before")
    @classmethod
    def validate_results(cls, value: Any) -> dict[str, Any] | None:
        return validate_academic_results_dict(value)

    @model_validator(mode="after")
    def validate_fields(self) -> SimulationOverrides:
        if not self.model_fields_set:
            raise ValueError("At least one profile field must be overridden")
        return self


class EligibilityWhatIfRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: Literal["named", "saved", "all"] = "named"
    scholarship_ids: list[str] = Field(default_factory=list, max_length=10)
    overrides: SimulationOverrides

    @model_validator(mode="after")
    def validate_scope(self) -> EligibilityWhatIfRequest:
        if self.scope == "named" and not self.scholarship_ids:
            raise ValueError("Named scope requires at least one scholarship_id")
        if self.scope != "named" and self.scholarship_ids:
            raise ValueError("scholarship_ids are only valid for named scope")
        if len(set(self.scholarship_ids)) != len(self.scholarship_ids):
            raise ValueError("scholarship_ids must be unique")
        return self


class RequirementImpactChange(BaseModel):
    requirement_id: str
    state_before: RequirementOutcome | None = None
    state_after: RequirementOutcome | None = None
    student_value_before: Any = None
    student_value_after: Any = None


class EligibilityImpactItem(BaseModel):
    scholarship_id: str
    scholarship_title: str | None = None
    before: EligibilityEvaluationResult
    after: EligibilityEvaluationResult
    changed_requirements: list[RequirementImpactChange] = Field(default_factory=list)
    changed: bool


class EligibilityUnchangedItem(BaseModel):
    scholarship_id: str
    scholarship_title: str | None = None
    overall_result: OverallEligibility
    version_id: str | None = None
    freshness: str | None = None
    scholarship_status: str | None = None
    deadline: datetime | None = None


class EligibilityWhatIfResponse(BaseModel):
    scope: Literal["named", "saved", "all"]
    items: list[EligibilityImpactItem]
    unchanged: list[EligibilityUnchangedItem] = Field(default_factory=list)
    evaluated_count: int = Field(ge=0)
    changed_count: int = Field(ge=0)
    unchanged_count: int = Field(ge=0)
    unchanged_truncated: bool = False
    evaluated_at: datetime
    truncated: bool


class EligibilityEvaluationBatch(BaseModel):
    scope: Literal["saved", "all"]
    items: list[EligibilityEvaluationResult]
    evaluated_count: int = Field(ge=0)
    truncated: bool


class ProfileChangeProposalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    overrides: SimulationOverrides


class ProfileChangeField(BaseModel):
    field: str
    label: str
    unit: str | None = None
    before: Any = None
    after: Any = None


class ProfileChangeProposalResponse(BaseModel):
    proposal_id: str
    status: Literal["pending", "confirmed", "cancelled", "expired"]
    server_now: datetime
    expires_at: datetime
    changes: list[ProfileChangeField]
    impact: EligibilityWhatIfResponse


class ProfileChangeProposalRead(BaseModel):
    proposal_id: str
    status: Literal["pending", "confirmed", "cancelled", "expired"]
    changes: list[ProfileChangeField]
    created_at: datetime
    expires_at: datetime
    resolved_at: datetime | None = None
    result: dict[str, Any] | None = None


class ProfileChangeConfirmResponse(BaseModel):
    proposal_id: str
    applied_changes: list[ProfileChangeField]
    impact: EligibilityWhatIfResponse
    tasks_created: int = Field(ge=0)


class ProfileChangeCancelResponse(BaseModel):
    proposal_id: str
    status: Literal["cancelled"]


# ---------------------------------------------------------------------------
# Legacy Compatibility Models
# ---------------------------------------------------------------------------
class EligibilityRuleBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    scholarship_id: str
    criterion_code: str
    rule_type: str
    rule_parameters: dict[str, Any]
    is_mandatory: bool = True


class EligibilityRuleCreate(EligibilityRuleBase):
    id: str | None = None


class EligibilityRuleUpdate(BaseModel):
    criterion_code: str | None = None
    rule_type: str | None = None
    rule_parameters: dict[str, Any] | None = None
    is_mandatory: bool | None = None


class EligibilityRuleRead(EligibilityRuleBase):
    id: str


def _validate_decimal(
    value: Any,
    *,
    minimum: Decimal,
    maximum: Decimal | None = None,
) -> float | None:
    """Range-check without rounding so what-if boundaries use the supplied value."""

    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("Value must be numeric")
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError("Value must be numeric") from exc
    if not number.is_finite() or number < minimum or (maximum is not None and number > maximum):
        if maximum is None:
            raise ValueError(f"Value must be at least {minimum}")
        raise ValueError(f"Value must be between {minimum} and {maximum}")
    return float(number)
