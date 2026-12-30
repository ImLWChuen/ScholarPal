"""
Extraction and Evidence Review Domain Module.
Covers LLM structured extraction, Jev evidence verification, and admin review console.
Non-negotiable rule 3: Jev results assist the administrator and never auto-publish.
"""

from __future__ import annotations

import math
import re
from datetime import datetime
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator, model_validator
from typing_extensions import TypedDict

from app.domain.common_validators import (
    normalize_and_validate_study_level,
    to_finite_float,
    validate_cgpa_range,
    validate_non_negative_income,
)
from app.domain.eligibility_impact.schemas import RequirementRead
from app.domain.shared_enums import EvidenceLabel, FreshnessStatus, RetrievalStatus, VersionStatus

_PLACEHOLDER_STRINGS = {"", "tbd", "unknown", "n/a", "na", "none", "unspecified", "null"}
_NUMERIC_TYPES = {
    "academic_cgpa",
    "academic_spm",
    "household_income",
    "household_income_max",
    "age_max",
    "work_experience_years",
}
_SUBJECTIVE_TYPES = {"leadership_assessment", "subjective_requirement"}


class RequirementOperator(str, Enum):
    """Allowed deterministic requirement comparison operators."""

    EQ = "eq"
    GTE = "gte"
    LTE = "lte"
    LT = "lt"
    GT = "gt"
    IN = "in"
    CONTAINS = "contains"


class RequirementType(str, Enum):
    """Supported requirement dimensions aligned with deterministic eligibility rules."""

    ACADEMIC_CGPA = "academic_cgpa"
    ACADEMIC_SPM = "academic_spm"
    ACADEMIC_CGPA_OR_SPM = "academic_cgpa_or_spm"
    HOUSEHOLD_INCOME = "household_income"
    HOUSEHOLD_INCOME_MAX = "household_income_max"
    NATIONALITY = "nationality"
    STUDY_LEVEL = "study_level"
    STATE_OF_ORIGIN = "state_of_origin"
    FIELD_OF_STUDY = "field_of_study"
    STEM_FIELD = "stem_field"
    AGE_MAX = "age_max"
    WORK_EXPERIENCE_YEARS = "work_experience_years"
    LEADERSHIP_ASSESSMENT = "leadership_assessment"
    SUBJECTIVE_REQUIREMENT = "subjective_requirement"


class ReviewStatus(str, Enum):
    PENDING_REVIEW = "pending_review"  # Never auto-published
    APPROVED = "approved"  # Explicit admin action
    REJECTED = "rejected"  # Explicit admin action


class CycleStatus(str, Enum):
    """Explicitness of the scholarship's application cycle schedule."""

    EXPLICIT = "EXPLICIT"
    RECURRING_NO_EXACT_DATE = "RECURRING_NO_EXACT_DATE"
    UNSPECIFIED = "UNSPECIFIED"
    CLOSED = "CLOSED"


class ConfidenceLevel(str, Enum):
    """Extraction confidence tier for an individual requirement."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


# ---------------------------------------------------------------------------
# Required Document Schemas
# ---------------------------------------------------------------------------
class RequiredDocumentBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    scholarship_version_id: str
    name: str = Field(..., min_length=1, max_length=255)
    description: str | None = None
    is_mandatory: bool = True
    format_instructions: str | None = None
    study_level_scope: list[str] | None = None


class RequiredDocumentCreate(RequiredDocumentBase):
    id: str | None = None


class RequiredDocumentUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    is_mandatory: bool | None = None
    format_instructions: str | None = None


class RequiredDocumentRead(RequiredDocumentBase):
    id: str
    created_at: datetime
    source_doc_id: str | None = None
    source_url: str | None = None
    source_type: str | None = None
    source_doc_hash: str | None = None


# ---------------------------------------------------------------------------
# Evidence Check (Jev) Schemas
# ---------------------------------------------------------------------------
class EvidenceCheckBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    scholarship_version_id: str
    requirement_id: str | None = None
    retrieval_id: str | None = None
    jev_label: EvidenceLabel
    probabilities: dict[str, float] = Field(default_factory=dict)
    confidence: float = Field(..., ge=0.0, le=1.0)
    evidence_excerpt: str | None = None
    source_doc_id: str | None = None
    source_url: str | None = None
    source_type: str | None = None
    source_doc_hash: str | None = None
    provider_name: str | None = None
    model_id: str | None = None
    explanation: str | None = None
    admin_verdict: str | None = None
    admin_notes: str | None = None


class EvidenceCheckCreate(EvidenceCheckBase):
    id: str | None = None


class EvidenceCheckUpdate(BaseModel):
    jev_label: EvidenceLabel | None = None
    probabilities: dict[str, float] | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    evidence_excerpt: str | None = None
    source_doc_id: str | None = None
    source_url: str | None = None
    source_type: str | None = None
    source_doc_hash: str | None = None
    provider_name: str | None = None
    model_id: str | None = None
    explanation: str | None = None
    admin_verdict: str | None = None
    admin_notes: str | None = None


class EvidenceCheckRead(EvidenceCheckBase):
    id: str
    created_at: datetime


# ---------------------------------------------------------------------------
# Extraction Review Schemas (Legacy compatibility)
# ---------------------------------------------------------------------------
class ExtractionReviewBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    scholarship_id: str
    source_url: str
    extracted_data: dict[str, Any]
    jev_evidence_score: float | None = None
    jev_evidence_verdict: str | None = None
    review_status: ReviewStatus = ReviewStatus.PENDING_REVIEW
    admin_notes: str | None = None
    reviewed_at: datetime | None = None
    reviewed_by: str | None = None


class ExtractionReviewCreate(ExtractionReviewBase):
    id: str | None = None


class ExtractionReviewUpdate(BaseModel):
    extracted_data: dict[str, Any] | None = None
    jev_evidence_score: float | None = None
    jev_evidence_verdict: str | None = None
    review_status: ReviewStatus | None = None
    admin_notes: str | None = None
    reviewed_at: datetime | None = None
    reviewed_by: str | None = None


class ExtractionReviewRead(ExtractionReviewBase):
    id: str


# ---------------------------------------------------------------------------
# Structured LLM Extraction Schemas (Phase 6)
# ---------------------------------------------------------------------------
def _strip_optional_text(val: Any, *, preserve_whitespace: bool = False) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise ValueError(f"Expected string or null, got {type(val).__name__}.")
    cleaned = val.strip() if preserve_whitespace else " ".join(val.split()).strip()
    if cleaned.lower() in _PLACEHOLDER_STRINGS:
        return None
    return cleaned


def _parse_non_negative_exact_int(raw: Any, field_name: str) -> int:
    if isinstance(raw, bool):
        raise ValueError(f"{field_name} must be a non-negative integer, got boolean.")
    if isinstance(raw, int):
        count = raw
    elif isinstance(raw, float):
        if not math.isfinite(raw) or not raw.is_integer():
            raise ValueError(f"{field_name} must be a whole integer, got '{raw}'.")
        count = int(raw)
    elif isinstance(raw, str):
        stripped = raw.strip()
        try:
            count = int(stripped)
        except ValueError as exc:
            raise ValueError(f"{field_name} must be an integer, got '{raw}'.") from exc
    else:
        raise ValueError(f"{field_name} must be an integer, got {type(raw).__name__}.")

    if count < 0:
        raise ValueError(f"{field_name} cannot be negative.")
    return count


def _normalize_study_level_scope(val: Any) -> list[str] | None:
    if val is None:
        return None
    raw_items = [val] if isinstance(val, str) else list(val) if isinstance(val, list) else None
    if raw_items is None:
        raise ValueError("study_level_scope must be a list of study level strings or null.")
    normalized: list[str] = []
    for item in raw_items:
        cleaned = _strip_optional_text(item)
        if cleaned is None:
            continue
        canonical = normalize_and_validate_study_level(cleaned)
        if canonical is None:
            raise ValueError(f"Unsupported study level in scope: '{cleaned}'.")
        if canonical not in normalized:
            normalized.append(canonical)
    return normalized or None


class ExtractedCycleWindow(BaseModel):
    """Individual intake window scoped to one or more study levels."""

    study_levels: list[str] = Field(default_factory=list)
    window_text: str = Field(..., min_length=1, max_length=255)
    open_date: str | None = None
    deadline: str | None = None
    source_excerpt: str | None = None


class ExtractedFieldRestrictions(BaseModel):
    """Structured eligible and excluded fields of study with level applicability."""

    eligible_fields: list[str] = Field(default_factory=list)
    excluded_fields: list[str] = Field(default_factory=list)
    excluded_applies_to_levels: list[str] = Field(default_factory=list)
    exception_note: str | None = None
    source_excerpt: str | None = None

    @field_validator("excluded_applies_to_levels", mode="before")
    @classmethod
    def normalize_applies_to(cls, val: Any) -> list[str]:
        return _normalize_study_level_scope(val) or []


class ExtractionWarning(BaseModel):
    """Non-destructive extraction warning surfaced to administrators during review."""

    code: str = Field(..., min_length=1, max_length=64)
    severity: Literal["warning", "error", "info"] = "warning"
    field: str | None = None
    message: str = Field(..., min_length=1, max_length=2000)
    details: dict[str, Any] | None = None


class ExtractedCoverageDetails(BaseModel):
    """Structured funding and tenure coverage extracted from source text."""

    model_config = ConfigDict(allow_inf_nan=False)

    summary: str | None = None
    tuition: str | None = None
    monthly_allowance: float | None = Field(default=None, ge=0)
    monthly_stipend: float | None = Field(default=None, ge=0)
    currency: str | None = None
    other_benefits: list[str] = Field(default_factory=list)
    bond_required: bool | None = None
    bond_years: int | None = Field(default=None, ge=0)
    bond_summary: str | None = None
    notes: str | None = None


class CgpaOrSpmValue(TypedDict, total=False):
    cgpa: float | int | str | None
    spm_a_count: int | float | str | bool | None


class SpmTieredValue(TypedDict):
    count: int | float | str
    min_grade: str


RequirementValue = bool | int | float | str | list[str] | CgpaOrSpmValue | SpmTieredValue


class ExtractedRequirement(BaseModel):
    """Deterministic or subjective eligibility condition extracted for review."""

    type: RequirementType
    operator: RequirementOperator
    model_config = ConfigDict(allow_inf_nan=False)
    value: RequirementValue
    is_mandatory: bool = True
    is_subjective: bool = False
    source_excerpt: str | None = None
    source_doc_id: str | None = None
    study_level_scope: list[str] | None = None
    confidence: ConfidenceLevel | None = None
    uncertainty_note: str | None = None

    @field_validator("study_level_scope", mode="before")
    @classmethod
    def normalize_scope(cls, val: Any) -> list[str] | None:
        return _normalize_study_level_scope(val)

    @field_validator("confidence", mode="before")
    @classmethod
    def normalize_confidence(cls, val: Any) -> ConfidenceLevel | None:
        if val is None or isinstance(val, ConfidenceLevel):
            return val
        cleaned = _strip_optional_text(val)
        if cleaned is None:
            return None
        return ConfidenceLevel(cleaned.lower())

    @field_validator("value", mode="before")
    @classmethod
    def validate_raw_requirement_value(cls, value: Any, info: ValidationInfo) -> Any:
        # A typed numeric union can coerce a nested JSON boolean before range validation.
        if isinstance(value, dict):
            if isinstance(value.get("cgpa"), bool):
                raise ValueError("CGPA must be a finite number, got boolean.")
            if info.data.get("type") == RequirementType.ACADEMIC_SPM:
                extra_keys = set(value) - {"count", "min_grade"}
                if extra_keys:
                    raise ValueError(
                        f"Unsupported keys for academic_spm: {', '.join(sorted(extra_keys))}."
                    )
            if isinstance(value.get("count"), bool):
                raise ValueError("SPM count must be an integer, got boolean.")
        return value

    @field_validator("source_excerpt", mode="before")
    @classmethod
    def normalize_source_excerpt(cls, val: Any) -> str | None:
        return _strip_optional_text(val, preserve_whitespace=True)

    @model_validator(mode="after")
    def validate_type_operator_and_value(self) -> ExtractedRequirement:
        if self.value is None:
            raise ValueError("Extracted requirement value cannot be null.")
        if isinstance(self.value, str) and not self.value.strip():
            raise ValueError("Extracted requirement string value cannot be empty.")

        req_type = self.type.value
        op = self.operator.value

        if op in {RequirementOperator.LT.value, RequirementOperator.GT.value} and (
            req_type not in _NUMERIC_TYPES or req_type == RequirementType.ACADEMIC_CGPA_OR_SPM.value
        ):
            raise ValueError(f"Operator '{op}' is only valid for numeric requirements.")

        if op == RequirementOperator.IN.value:
            if not isinstance(self.value, list) or len(self.value) == 0:
                raise ValueError("Operator 'in' requires a non-empty list of values.")

        if req_type in _SUBJECTIVE_TYPES:
            self.is_subjective = True
            return self

        if req_type in _NUMERIC_TYPES:
            if op in {RequirementOperator.IN.value, RequirementOperator.CONTAINS.value}:
                raise ValueError(f"Operator '{op}' is not valid for numeric type '{req_type}'.")
            if req_type == RequirementType.ACADEMIC_CGPA.value:
                self.value = validate_cgpa_range(self.value)
            elif req_type == RequirementType.ACADEMIC_SPM.value and isinstance(self.value, dict):
                count = _parse_non_negative_exact_int(self.value.get("count"), "count")
                if count > 20:
                    raise ValueError("SPM count cannot exceed 20.")
                raw_tier = self.value.get("min_grade")
                tier = raw_tier.strip().upper() if isinstance(raw_tier, str) else ""
                if tier not in {"A+", "A", "A-"}:
                    raise ValueError("SPM min_grade must be one of: A+, A, A-.")
                self.value = {"count": count, "min_grade": tier}
            elif req_type in {
                RequirementType.HOUSEHOLD_INCOME.value,
                RequirementType.HOUSEHOLD_INCOME_MAX.value,
            }:
                self.value = validate_non_negative_income(self.value)
            else:
                num_val = to_finite_float(self.value, f"Requirement '{req_type}'")
                if req_type == RequirementType.AGE_MAX.value and num_val <= 0:
                    raise ValueError("Maximum age must be greater than 0.")
                if num_val < 0:
                    raise ValueError(f"Requirement '{req_type}' cannot be negative.")
                self.value = int(num_val) if num_val.is_integer() else num_val
            return self

        if req_type == RequirementType.ACADEMIC_CGPA_OR_SPM.value:
            if not isinstance(self.value, dict):
                raise ValueError("Requirement 'academic_cgpa_or_spm' requires a dictionary value.")
            normalized = dict(self.value)
            if "cgpa" in normalized and normalized["cgpa"] is not None:
                normalized["cgpa"] = validate_cgpa_range(normalized["cgpa"])
            if "spm_a_count" in normalized and normalized["spm_a_count"] is not None:
                normalized["spm_a_count"] = _parse_non_negative_exact_int(
                    normalized["spm_a_count"], "spm_a_count"
                )
            if normalized.get("cgpa") is None and normalized.get("spm_a_count") is None:
                raise ValueError(
                    "academic_cgpa_or_spm must include a non-null 'cgpa' or 'spm_a_count'."
                )
            self.value = normalized
            return self

        if req_type == RequirementType.STUDY_LEVEL.value:
            items = self.value if isinstance(self.value, list) else [self.value]
            if not items:
                raise ValueError("study_level value cannot be empty.")
            normalized_items: list[str] = []
            for item in items:
                normalized_item = normalize_and_validate_study_level(item)
                if normalized_item is None:
                    raise ValueError("study_level items cannot be empty or null.")
                normalized_items.append(normalized_item)
            self.value = normalized_items if isinstance(self.value, list) else normalized_items[0]
            return self

        return self


class ExtractedAmbiguousCondition(BaseModel):
    """Source requirement wording preserved for admin review when no clear threshold exists."""

    source_excerpt: str = Field(..., min_length=1)
    reason: str = Field(..., min_length=1)
    suggested_type: str | None = None
    study_level_scope: list[str] | None = None

    @field_validator("study_level_scope", mode="before")
    @classmethod
    def normalize_scope(cls, val: Any) -> list[str] | None:
        return _normalize_study_level_scope(val)


class ExtractedRequiredDocument(BaseModel):
    """Required application document extracted from cleaned source text."""

    name: str = Field(..., min_length=1, max_length=255)
    description: str | None = None
    is_mandatory: bool = True
    format_instructions: str | None = None
    source_excerpt: str | None = None
    source_doc_id: str | None = None
    study_level_scope: list[str] | None = None

    @field_validator("source_excerpt", mode="before")
    @classmethod
    def normalize_source_excerpt(cls, val: Any) -> str | None:
        return _strip_optional_text(val, preserve_whitespace=True)

    @field_validator("study_level_scope", mode="before")
    @classmethod
    def normalize_scope(cls, val: Any) -> list[str] | None:
        return _normalize_study_level_scope(val)


class EvidenceVerificationHandoff(BaseModel):
    """
    Contract payload handing an extracted requirement and its source snapshot
    reference to the Module 3 evidence-verification owner (Jev).
    Offline fixture examples supply `fixture_path` with database IDs set to None.
    """

    retrieval_id: str | None = None
    scholarship_version_id: str | None = None
    requirement_id: str | None = None
    fixture_path: str | None = None
    programme_scope: str | None = None
    contextual_claim: str | None = None
    qualifiers_in_excerpt_only: list[str] = Field(default_factory=list)
    requirement: ExtractedRequirement

    @model_validator(mode="after")
    def require_snapshot_reference(self) -> EvidenceVerificationHandoff:
        if not self.retrieval_id and not self.fixture_path:
            raise ValueError("Either 'retrieval_id' or 'fixture_path' must be provided.")
        return self


class FocusedCoverageDetails(BaseModel):
    """Compact funding coverage schema for focused single-document LLM extraction."""

    summary: str | None = Field(...)
    currency: str | None = Field(...)
    tuition: str | None = Field(default=None)
    monthly_allowance: float | None = Field(default=None, ge=0)
    bond_required: bool | None = Field(default=None)
    bond_years: int | None = Field(default=None, ge=0, le=20)
    bond_summary: str | None = Field(default=None)
    other_benefits: list[str] = Field(default_factory=list)
    notes: str | None = Field(default=None)


class FocusedExtractedRequirement(ExtractedRequirement):
    """Requirement schema requiring a non-empty verbatim source quote from the LLM."""

    source_excerpt: str = Field(..., min_length=1)


class FocusedRequiredDocument(BaseModel):
    """Compact required-document item for focused LLM extraction preserving optional metadata."""

    name: str = Field(..., min_length=1, max_length=255)
    is_mandatory: bool = True
    description: str | None = Field(default=None)
    format_instructions: str | None = Field(default=None)
    source_excerpt: str | None = Field(default=None)
    source_doc_id: str | None = Field(default=None)
    study_level_scope: list[str] | None = Field(default=None)

    @field_validator("study_level_scope", mode="before")
    @classmethod
    def normalize_scope(cls, val: Any) -> list[str] | None:
        return _normalize_study_level_scope(val)


class FocusedScholarshipExtraction(BaseModel):
    """
    Dedicated LLM response schema for single-document extraction.

    Every core field key is required in the JSON schema so models cannot silently omit
    requirements, deadlines, cycles, coverage, or required documents; genuinely absent
    values must be emitted explicitly as `null` or `[]`. Optional programme/tier metadata
    is preserved when emitted.
    """

    title: str = Field(..., min_length=1, max_length=255)
    provider: str = Field(..., min_length=1, max_length=255)
    programme_key: str | None = Field(default=None)
    description: str | None = Field(...)
    application_cycle: str | None = Field(...)
    cycle_status: CycleStatus | None = Field(default=None)
    cycle_windows: list[ExtractedCycleWindow] = Field(default_factory=list)
    deadline: datetime | None = Field(...)
    coverage: FocusedCoverageDetails | None = Field(...)
    field_restrictions: ExtractedFieldRestrictions | None = Field(default=None)
    study_destinations: list[str] = Field(default_factory=list)
    approved_universities: list[str] = Field(default_factory=list)
    requirements: list[FocusedExtractedRequirement] = Field(...)
    ambiguous_conditions: list[ExtractedAmbiguousCondition] = Field(...)
    required_documents: list[FocusedRequiredDocument] = Field(...)

    @field_validator("title", "provider", mode="before")
    @classmethod
    def require_non_blank_text(cls, val: Any) -> str:
        cleaned = _strip_optional_text(val)
        if not cleaned:
            raise ValueError("Field must be a non-empty string.")
        return cleaned

    @field_validator("application_cycle", "description", mode="before")
    @classmethod
    def normalize_optional_text(cls, val: Any) -> str | None:
        return _strip_optional_text(val)

    @field_validator("deadline", mode="before")
    @classmethod
    def parse_optional_deadline(cls, val: Any) -> datetime | None:
        return StructuredScholarshipExtraction.parse_optional_deadline(val)

    def to_structured(self) -> StructuredScholarshipExtraction:
        """Convert focused LLM output into the canonical StructuredScholarshipExtraction."""
        cov = (
            ExtractedCoverageDetails(
                summary=self.coverage.summary,
                currency=self.coverage.currency,
                tuition=self.coverage.tuition,
                monthly_allowance=self.coverage.monthly_allowance,
                bond_required=self.coverage.bond_required,
                bond_years=self.coverage.bond_years,
                bond_summary=self.coverage.bond_summary,
                other_benefits=list(self.coverage.other_benefits),
                notes=self.coverage.notes,
            )
            if self.coverage is not None
            else None
        )
        return StructuredScholarshipExtraction(
            title=self.title,
            provider=self.provider,
            programme_key=self.programme_key,
            description=self.description,
            application_cycle=self.application_cycle,
            cycle_status=self.cycle_status,
            cycle_windows=list(self.cycle_windows),
            deadline=self.deadline,
            coverage=cov,
            field_restrictions=self.field_restrictions,
            study_destinations=list(self.study_destinations),
            approved_universities=list(self.approved_universities),
            requirements=[
                ExtractedRequirement.model_validate(req.model_dump(mode="python"))
                for req in self.requirements
            ],
            ambiguous_conditions=list(self.ambiguous_conditions),
            required_documents=[
                ExtractedRequiredDocument(
                    name=doc.name,
                    description=doc.description,
                    is_mandatory=doc.is_mandatory,
                    format_instructions=doc.format_instructions,
                    source_excerpt=doc.source_excerpt,
                    source_doc_id=doc.source_doc_id,
                    study_level_scope=doc.study_level_scope,
                )
                for doc in self.required_documents
            ],
        )


class StructuredScholarshipExtraction(BaseModel):
    """Validated structured scholarship extraction emitted by LLMClient."""

    title: str = Field(..., min_length=1, max_length=255)
    provider: str = Field(..., min_length=1, max_length=255)
    programme_key: str | None = None
    application_cycle: str | None = None
    cycle_status: CycleStatus | None = None
    cycle_windows: list[ExtractedCycleWindow] = Field(default_factory=list)
    deadline: datetime | None = None
    description: str | None = None
    coverage: ExtractedCoverageDetails | None = None
    field_restrictions: ExtractedFieldRestrictions | None = None
    study_destinations: list[str] = Field(default_factory=list)
    approved_universities: list[str] = Field(default_factory=list)
    requirements: list[ExtractedRequirement] = Field(default_factory=list)
    ambiguous_conditions: list[ExtractedAmbiguousCondition] = Field(default_factory=list)
    required_documents: list[ExtractedRequiredDocument] = Field(default_factory=list)
    extraction_warnings: list[ExtractionWarning] = Field(default_factory=list)

    @field_validator("title", "provider", mode="before")
    @classmethod
    def require_non_blank_text(cls, val: Any) -> str:
        cleaned = _strip_optional_text(val)
        if not cleaned:
            raise ValueError("Field must be a non-empty string.")
        return cleaned

    @field_validator("application_cycle", mode="before")
    @classmethod
    def normalize_cycle(cls, val: Any) -> str | None:
        cleaned = _strip_optional_text(val)
        if cleaned is None:
            return None
        return re.sub(r"\s*/\s*", "/", cleaned)

    @field_validator("cycle_status", mode="before")
    @classmethod
    def normalize_cycle_status(cls, val: Any) -> CycleStatus | None:
        if val is None or isinstance(val, CycleStatus):
            return val
        cleaned = _strip_optional_text(val)
        if cleaned is None:
            return None
        upper = cleaned.upper().replace("-", "_").replace(" ", "_")
        return CycleStatus(upper)

    @field_validator("deadline", mode="before")
    @classmethod
    def parse_optional_deadline(cls, val: Any) -> datetime | None:
        from app.services.deadline_status import parse_deadline_myt

        if val is None:
            return None
        if isinstance(val, str):
            cleaned = _strip_optional_text(val)
            if cleaned is None:
                return None
            val = cleaned
        try:
            return parse_deadline_myt(val)
        except ValueError as exc:
            raise ValueError(f"Invalid deadline format '{val}'. Expected ISO date.") from exc


# ---------------------------------------------------------------------------
# Administrator Review & Publication Schemas (Phase 7)
# ---------------------------------------------------------------------------
class AdminReviewDecision(str, Enum):
    """Allowed administrator review actions on a candidate scholarship version."""

    APPROVE = "approve"
    REJECT = "reject"
    DEFER = "defer"


class RetrievalReextractResponse(BaseModel):
    """Summary returned by POST /api/v1/admin/retrievals/{retrieval_id}/reextract."""

    retrieval_id: str
    status: str
    version_id: str | None = None
    scholarship_id: str | None = None
    application_cycle: str | None = None
    cycle_status: CycleStatus | None = None
    requirements_count: int = 0
    required_documents_count: int = 0
    evidence_checks_count: int = 0
    supported_checks_count: int = 0
    clarification_id: str | None = None


class AdminReviewAuditEntry(BaseModel):
    """Immutable audit trail entry associated with a reviewed scholarship version."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    actor_id: str | None = None
    action: str
    entity_type: str
    entity_id: str
    changes: dict[str, Any] | None = None
    ip_address: str | None = None
    timestamp: datetime


class AdminReviewQueueItem(BaseModel):
    """Queue summary item returned by GET /api/v1/admin/reviews."""

    id: str
    version_id: str | None = None
    clarification_id: str | None = None
    clarification_reason: str | None = None
    admin_notes: str | None = None
    scholarship_id: str
    source_id: str | None = None
    retrieval_id: str | None = None
    version_number: int | None = None
    title: str
    provider: str
    application_cycle: str | None = None
    official_portal_url: str
    deadline: datetime | None = None
    deadline_type: str = "unknown"
    effective_application_status: str = "unknown"
    deadline_passed: bool = False
    is_past_cycle: bool = False
    deadline_missing: bool = False
    review_status: VersionStatus | str
    ai_verification_status: str = "verified"
    has_conflicts: bool = False
    freshness: FreshnessStatus | str
    retrieved_at: datetime | None = None
    retrieval_status: RetrievalStatus | str | None = None
    evidence_check_count: int = 0
    latest_jev_verdict: EvidenceLabel | None = None
    approved_by: str | None = None
    approved_at: datetime | None = None
    created_at: datetime


class ExcerptLocationRead(BaseModel):
    status: str
    match_type: str | None = None
    score: float | None = None
    start: int | None = None
    end: int | None = None
    matched_text: str | None = None
    context: str | None = None
    warnings: list[str] = Field(default_factory=list)


class NumericPrecheckRead(BaseModel):
    verdict: EvidenceLabel | None = None
    confidence: float
    reason_code: str
    qualifiers: list[str] = Field(default_factory=list)
    explanation: str


class RequirementVerificationInsight(BaseModel):
    requirement_id: str
    check_id: str | None = None
    jev_label: EvidenceLabel | None = None
    confidence: float | None = None
    probabilities: dict[str, float] | None = None
    provider_name: str | None = None
    model_id: str | None = None
    explanation: str | None = None
    evidence_excerpt: str | None = None
    source_doc_id: str | None = None
    source_url: str | None = None
    source_type: str | None = None
    source_doc_hash: str | None = None
    admin_verdict: EvidenceLabel | None = None
    admin_notes: str | None = None
    excerpt_location: ExcerptLocationRead | None = None
    numeric_precheck: NumericPrecheckRead | None = None


class DraftRequirementPatch(ExtractedRequirement):
    id: str | None = Field(default=None, min_length=1)

    @field_validator("id", mode="before")
    @classmethod
    def strip_id(cls, value):
        return value.strip() if isinstance(value, str) else value


class DraftRequiredDocumentPatch(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    id: str | None = Field(default=None, min_length=1)
    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None)
    is_mandatory: bool = True
    format_instructions: str | None = Field(default=None)
    study_level_scope: list[str] | None = None

    @field_validator("study_level_scope", mode="before")
    @classmethod
    def normalize_doc_scope(cls, val: Any) -> list[str] | None:
        return _normalize_study_level_scope(val)

    @field_validator("name", "description", "format_instructions", mode="before")
    @classmethod
    def clean_text(cls, value):
        return _strip_optional_text(value)


def _normalize_draft_deadline(val: Any) -> datetime | None:
    from app.services.deadline_status import parse_deadline_myt

    if val is None:
        return None
    if isinstance(val, str):
        cleaned = _strip_optional_text(val)
        if cleaned is None:
            return None
        val = cleaned
    return parse_deadline_myt(val)


def _validate_unique_child_ids(
    requirements: list[DraftRequirementPatch] | None,
    required_documents: list[DraftRequiredDocumentPatch] | None,
) -> None:
    for items in (requirements, required_documents):
        ids = [item.id for item in items or [] if item.id is not None]
        if len(set(ids)) != len(ids):
            raise ValueError("Duplicate child ID in draft correction.")


MAX_EXTRACTED_TEXT_CHARS = 200_000


class AdminAttachedSourceDocument(BaseModel):
    """Cleaned text & provenance from an admin-uploaded file attached on draft save/promote."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    filename: str = Field(..., min_length=1, max_length=255)
    source_type: str = Field(default="pdf_attachment", min_length=1, max_length=32)
    content_hash: str = Field(..., min_length=16, max_length=64)
    cleaned_text: str = Field(..., min_length=20, max_length=MAX_EXTRACTED_TEXT_CHARS)


def _clean_string_list(val: Any) -> list[str] | None:
    if val is None:
        return None
    raw_items = [val] if isinstance(val, str) else list(val) if isinstance(val, list) else None
    if raw_items is None:
        raise ValueError("Expected a list of strings or null.")
    cleaned_items: list[str] = []
    seen_lower: set[str] = set()
    for item in raw_items:
        cleaned = _strip_optional_text(item)
        if cleaned is None:
            continue
        key = cleaned.lower()
        if key not in seen_lower:
            seen_lower.add(key)
            cleaned_items.append(cleaned)
    return cleaned_items


class AdminFileExtractionPreviewResponse(BaseModel):
    """Non-persistent extraction preview returned from POST /admin/reviews/extract-file."""

    filename: str
    source_type: str
    content_hash: str
    extracted_chars: int
    provider_used: str
    title: str | None = None
    application_cycle: str | None = None
    description: str | None = None
    deadline: datetime | None = None
    coverage_details: ExtractedCoverageDetails | None = None
    study_destinations: list[str] = Field(default_factory=list)
    field_restrictions: ExtractedFieldRestrictions | None = None
    requirements: list[ExtractedRequirement] = Field(default_factory=list)
    required_documents: list[ExtractedRequiredDocument] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    cleaned_text: str


class _AdminDraftFieldsBase(BaseModel):
    """Shared editable fields and validators for draft updates and clarification promotion."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=10000)
    deadline: datetime | None = None
    deadline_type: str | None = Field(default=None, pattern="^(fixed|rolling|unknown)$")
    clear_deadline: bool = False
    coverage_details: ExtractedCoverageDetails | None = None
    study_destinations: list[str] | None = None
    field_restrictions: ExtractedFieldRestrictions | None = None
    attached_document: AdminAttachedSourceDocument | None = None
    attached_documents: list[AdminAttachedSourceDocument] = Field(default_factory=list)
    notes: str | None = Field(default=None, max_length=2000)

    def resolved_attached_documents(self) -> list[AdminAttachedSourceDocument]:
        docs: list[AdminAttachedSourceDocument] = []
        seen: set[str] = set()
        for doc in [
            *self.attached_documents,
            *([self.attached_document] if self.attached_document is not None else []),
        ]:
            if doc.content_hash not in seen:
                seen.add(doc.content_hash)
                docs.append(doc)
        return docs

    @field_validator("study_destinations", mode="before")
    @classmethod
    def clean_destinations(cls, val: Any) -> list[str] | None:
        return _clean_string_list(val)

    @field_validator("deadline", mode="before")
    @classmethod
    def normalize_draft_deadline(cls, val: Any) -> datetime | None:
        return _normalize_draft_deadline(val)


class AdminReviewDraftUpdateRequest(_AdminDraftFieldsBase):
    application_cycle: str | None = Field(default=None, min_length=1, max_length=64)
    requirements: list[DraftRequirementPatch] | None = None
    required_documents: list[DraftRequiredDocumentPatch] | None = None
    expected_status: VersionStatus | None = None
    expected_revision: str | None = Field(default=None, min_length=1, max_length=128)

    @model_validator(mode="after")
    def validate_patch(self):
        if self.deadline is not None and self.clear_deadline:
            raise ValueError("Choose a deadline or clear it.")
        has_payload_field = any(
            (bool(getattr(self, k)) if k == "attached_documents" else getattr(self, k) is not None)
            for k in self.model_fields_set
            - {"expected_status", "expected_revision", "clear_deadline"}
        )
        if not self.clear_deadline and not has_payload_field:
            raise ValueError("Supply a draft correction or revision notes.")
        _validate_unique_child_ids(self.requirements, self.required_documents)
        return self


class AdminClarificationPromoteRequest(_AdminDraftFieldsBase):
    """Administrator-supplied information for creating an unpublished draft."""

    application_cycle: str = Field(min_length=1, max_length=64)
    requirements: list[DraftRequirementPatch] | None = None
    required_documents: list[DraftRequiredDocumentPatch] | None = None

    @field_validator("application_cycle", mode="before")
    @classmethod
    def validate_cycle(cls, value: Any) -> str:
        cleaned = _strip_optional_text(value)
        if cleaned is None:
            raise ValueError("Enter a valid application cycle (e.g. '2026' or '2026/2027').")
        return cleaned

    @field_validator("title", "description", "notes", mode="before")
    @classmethod
    def clean_optional_text(cls, value: Any) -> str | None:
        return _strip_optional_text(value, preserve_whitespace=True)

    @model_validator(mode="after")
    def validate_children(self):
        if self.deadline is not None and self.clear_deadline:
            raise ValueError("Choose a deadline or clear it.")
        _validate_unique_child_ids(self.requirements, self.required_documents)
        return self


class AdminReviewDetail(AdminReviewQueueItem):
    content_revision: str | None = None
    """Detailed version, source snapshot, child criteria, and evidence payload."""

    description: str | None = None
    cycle_status: str | None = None
    cycle_windows: list[dict[str, Any]] | None = None
    coverage_details: dict[str, Any] | None = None
    field_restrictions: dict[str, Any] | None = None
    study_destinations: list[str] | None = None
    approved_universities: list[str] | None = None
    extraction_warnings: list[dict[str, Any]] | None = None
    raw_extracted_data: dict[str, Any] | None = None
    retrieval_error: str | None = None
    content_hash: str | None = None
    cleaned_snapshot: str | None = None
    source_documents: list[dict[str, Any]] = Field(default_factory=list)
    requirements: list[RequirementRead] = Field(default_factory=list)
    required_documents: list[RequiredDocumentRead] = Field(default_factory=list)
    evidence_checks: list[EvidenceCheckRead] = Field(default_factory=list)
    clarification_notes: list[str] = Field(default_factory=list)
    requirement_verifications: list[RequirementVerificationInsight] = Field(default_factory=list)
    audit_history: list[AdminReviewAuditEntry] = Field(default_factory=list)


class AdminReviewDecisionRequest(BaseModel):
    """Request payload for POST /api/v1/admin/reviews/{version_id}/decision."""

    decision: AdminReviewDecision
    notes: str | None = Field(default=None, max_length=2000)
    acknowledge_conflicts: bool = False
    allow_past_deadline_publish: bool = False
    override_reason: str | None = Field(default=None, max_length=2000)
    expected_status: VersionStatus | None = None
    expected_revision: str | None = Field(default=None, min_length=1, max_length=128)

    @field_validator("notes", "override_reason", mode="before")
    @classmethod
    def clean_notes(cls, val: Any) -> str | None:
        return _strip_optional_text(val)


class AdminEvidenceOverrideRequest(BaseModel):
    """Admin override for a contradicted/unclear evidence check (requires non-empty notes)."""

    admin_verdict: EvidenceLabel
    admin_notes: str = Field(..., min_length=3, max_length=2000)

    @field_validator("admin_notes", mode="before")
    @classmethod
    def require_non_blank_notes(cls, val: Any) -> str:
        cleaned = _strip_optional_text(val)
        if not cleaned or len(cleaned) < 3:
            raise ValueError("admin_notes must contain at least 3 non-whitespace characters.")
        return cleaned


class AdminArchiveRequest(BaseModel):
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("notes", mode="before")
    @classmethod
    def clean_notes(cls, val: Any) -> str | None:
        return _strip_optional_text(val)


class AdminRollbackRequest(BaseModel):
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("notes", mode="before")
    @classmethod
    def clean_notes(cls, val: Any) -> str | None:
        return _strip_optional_text(val)


class AdminVersionDiffFieldChange(BaseModel):
    field: str
    before: Any = None
    after: Any = None


class AdminVersionDiffRead(BaseModel):
    candidate_version_id: str
    scholarship_id: str
    baseline_version_id: str | None = None
    baseline_cycle: str | None = None
    baseline_version_number: int | None = None
    field_changes: list[AdminVersionDiffFieldChange] = Field(default_factory=list)
    requirements_added: list[dict[str, Any]] = Field(default_factory=list)
    requirements_removed: list[dict[str, Any]] = Field(default_factory=list)
    requirements_changed: list[dict[str, Any]] = Field(default_factory=list)
    documents_added: list[dict[str, Any]] = Field(default_factory=list)
    documents_removed: list[dict[str, Any]] = Field(default_factory=list)
    documents_changed: list[dict[str, Any]] = Field(default_factory=list)
    conflict_warnings: list[dict[str, Any]] = Field(default_factory=list)


class AdminVersionHistoryItem(BaseModel):
    version_id: str
    scholarship_id: str
    application_cycle: str
    version_number: int
    title: str
    status: VersionStatus
    ai_verification_status: str = "verified"
    deadline: datetime | None = None
    approved_by: str | None = None
    approved_at: datetime | None = None
    parent_version_id: str | None = None
    created_at: datetime


class AdminReviewDecisionResponse(BaseModel):
    """Result returned after recording an auditable administrator review decision."""

    version_id: str
    scholarship_id: str
    previous_status: VersionStatus
    review_status: VersionStatus
    decision: AdminReviewDecision
    approved_by: str | None = None
    approved_at: datetime | None = None
    audit_log_id: str
    decided_at: datetime
    notes: str | None = None
