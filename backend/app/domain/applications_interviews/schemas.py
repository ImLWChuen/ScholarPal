"""
Applications and Interviews Domain Module.
Covers student application tracking, interview milestones, checklist, and deadlines.
Non-negotiable rule 7: Students submit on official provider portals;
ScholarPal never marks submission automatically (requires explicit student action/confirmation).
Non-negotiable rule 8: Backend enforces record ownership on every student endpoint.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.domain.common_validators import reject_explicit_nulls
from app.domain.shared_enums import ApplicationStage

MYT_ZONE = ZoneInfo("Asia/Kuala_Lumpur")


def _normalize_interview_datetime(value: datetime | str | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    else:
        parsed = value
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=MYT_ZONE)
    return parsed.astimezone(UTC)


# ---------------------------------------------------------------------------
# Application Schemas
# ---------------------------------------------------------------------------
class ApplicationBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    student_id: str
    scholarship_id: str
    stage: ApplicationStage = ApplicationStage.SAVED
    submitted_at: datetime | None = None
    submission_reference: str | None = None
    portal_submission_reference: str | None = None  # Legacy alias
    notes: str | None = None


class ApplicationCreate(ApplicationBase):
    id: str | None = None
    student_id: str | None = None


class ApplicationCreateRequest(BaseModel):
    """Request schema for creating an application (student_id derived from auth token)."""

    id: str | None = None
    scholarship_id: str
    stage: ApplicationStage = ApplicationStage.SAVED
    submitted_at: datetime | None = None
    submission_reference: str | None = None
    portal_submission_reference: str | None = None
    notes: str | None = None


class ApplicationUpdate(BaseModel):
    stage: ApplicationStage | None = None
    submitted_at: datetime | None = None
    submission_reference: str | None = None
    portal_submission_reference: str | None = None
    notes: str | None = None

    @model_validator(mode="after")
    def validate_non_nullable_fields(self) -> ApplicationUpdate:
        return reject_explicit_nulls(self, ("stage",))


class ApplicationRead(ApplicationBase):
    id: str
    created_at: datetime
    updated_at: datetime
    scholarship_title: str | None = None
    scholarship_provider: str | None = None
    application_cycle: str | None = None
    scholarship_deadline: datetime | None = None
    scholarship_deadline_type: str | None = None
    scholarship_application_status: str | None = None
    scholarship_freshness: str | None = None
    scholarship_freshness_status: str | None = None
    scholarship_last_checked_at: datetime | None = None
    official_portal_url: str | None = None
    readiness: DocumentReadinessRead | None = None


# Backward compatibility alias
StudentApplicationBase = ApplicationBase


# ---------------------------------------------------------------------------
# Application Task Schemas
# ---------------------------------------------------------------------------
class ApplicationTaskBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    application_id: str
    title: str = Field(..., min_length=1, max_length=255)
    description: str | None = None
    task_key: str | None = None
    is_completed: bool = False
    due_date: datetime | None = None


class ApplicationTaskCreate(ApplicationTaskBase):
    id: str | None = None


class ApplicationTaskUpdate(BaseModel):
    title: str | None = None
    description: str | None = None
    task_key: str | None = None
    is_completed: bool | None = None
    due_date: datetime | None = None

    @model_validator(mode="after")
    def validate_non_nullable_fields(self) -> ApplicationTaskUpdate:
        return reject_explicit_nulls(self, ("title", "task_key", "is_completed"))


class ApplicationTaskRead(ApplicationTaskBase):
    id: str
    completed_at: datetime | None = None
    created_at: datetime


# ---------------------------------------------------------------------------
# Document Checklist Item Schemas
# ---------------------------------------------------------------------------
class DocumentChecklistItemBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    application_id: str
    required_document_id: str
    file_path: str | None = None
    file_name: str | None = None
    is_ready: bool = False
    notes: str | None = None


class DocumentChecklistItemCreate(DocumentChecklistItemBase):
    id: str | None = None


class DocumentChecklistItemCreateRequest(BaseModel):
    """Request schema for creating a checklist item under an application."""

    id: str | None = None
    required_document_id: str
    file_path: str | None = None
    file_name: str | None = None
    is_ready: bool = False
    notes: str | None = None


class DocumentChecklistItemUpdate(BaseModel):
    file_path: str | None = None
    file_name: str | None = None
    is_ready: bool | None = None
    uploaded_at: datetime | None = None
    notes: str | None = None

    @model_validator(mode="after")
    def validate_non_nullable_fields(self) -> DocumentChecklistItemUpdate:
        return reject_explicit_nulls(self, ("is_ready",))


class DocumentChecklistItemRead(DocumentChecklistItemBase):
    id: str
    uploaded_at: datetime | None = None
    created_at: datetime
    document_name: str | None = None
    document_description: str | None = None
    is_mandatory: bool | None = None
    format_instructions: str | None = None
    scholarship_version_id: str | None = None
    is_current_version: bool = True


class MissingRequiredDocumentRead(BaseModel):
    """Required document from the latest approved scholarship version missing from the checklist."""

    required_document_id: str
    name: str
    description: str | None = None
    is_mandatory: bool = True
    format_instructions: str | None = None
    scholarship_version_id: str


class DocumentReadinessRead(BaseModel):
    """Document readiness calculation result for an application."""

    ready_count: int
    total_required: int | None
    readiness_percentage: float | None
    status: str
    display: str


class ApplicationChecklistRead(BaseModel):
    """Checklist items and computed document readiness for a saved application."""

    application_id: str
    readiness: DocumentReadinessRead
    items: list[DocumentChecklistItemRead]
    missing_documents: list[MissingRequiredDocumentRead] = Field(default_factory=list)
    has_version_updates: bool = False


# ---------------------------------------------------------------------------
# Interview Schemas
# ---------------------------------------------------------------------------
class InterviewBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    application_id: str
    scheduled_at: datetime
    duration_minutes: int = Field(default=60, ge=15, le=480)
    location_or_link: str | None = None
    round_name: str = "First Round"
    format: str = "in-person"
    status: str = "scheduled"  # scheduled, completed, cancelled, rescheduled
    feedback: str | None = None

    @field_validator("scheduled_at", mode="before")
    @classmethod
    def normalize_scheduled_at(cls, v: datetime | str) -> datetime:
        normalized = _normalize_interview_datetime(v)
        if normalized is None:
            raise ValueError("scheduled_at cannot be null")
        return normalized


class InterviewCreate(InterviewBase):
    id: str | None = None


class InterviewUpdate(BaseModel):
    scheduled_at: datetime | None = None
    duration_minutes: int | None = Field(default=None, ge=15, le=480)
    location_or_link: str | None = None
    round_name: str | None = None
    format: str | None = None
    status: str | None = None
    feedback: str | None = None

    @field_validator("scheduled_at", mode="before")
    @classmethod
    def normalize_scheduled_at(cls, v: datetime | str | None) -> datetime | None:
        return _normalize_interview_datetime(v)

    @model_validator(mode="after")
    def validate_non_nullable_fields(self) -> InterviewUpdate:
        return reject_explicit_nulls(
            self, ("scheduled_at", "duration_minutes", "round_name", "format", "status")
        )


class InterviewRead(InterviewBase):
    id: str
    created_at: datetime
    end_at: datetime | None = None
    scholarship_id: str | None = None
    scholarship_title: str | None = None
    scholarship_provider: str | None = None
    has_conflict: bool = False
    conflicting_interview_ids: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Award Offer Schemas
# ---------------------------------------------------------------------------
def _normalize_currency_code(value: Any) -> Any:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("Currency must be a three-letter ISO currency code")
    cleaned = value.strip().upper()
    if len(cleaned) != 3 or not cleaned.isascii() or not cleaned.isalpha():
        raise ValueError("Currency must be a three-letter ISO currency code (e.g. MYR)")
    return cleaned


class AwardOfferBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    application_id: str
    offer_amount: float | None = Field(default=None, ge=0.0)
    currency: str = "MYR"
    coverage_terms: dict[str, Any] | None = None
    bond_duration_years: int | None = Field(default=None, ge=0)
    decision: str = "pending"  # pending, accepted, declined
    decision_deadline: datetime | None = None


class AwardOfferCreate(AwardOfferBase):
    id: str | None = None
    currency: str = Field(default="MYR", min_length=3, max_length=3)

    @field_validator("currency", mode="before")
    @classmethod
    def validate_currency(cls, v: Any) -> Any:
        return _normalize_currency_code(v)


class AwardOfferUpdate(BaseModel):
    offer_amount: float | None = Field(default=None, ge=0.0)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    coverage_terms: dict[str, Any] | None = None
    bond_duration_years: int | None = Field(default=None, ge=0)
    decision: str | None = None
    decision_deadline: datetime | None = None

    @field_validator("currency", mode="before")
    @classmethod
    def validate_currency(cls, v: Any) -> Any:
        return _normalize_currency_code(v)

    @model_validator(mode="after")
    def validate_non_nullable_fields(self) -> AwardOfferUpdate:
        return reject_explicit_nulls(self, ("currency", "decision"))


class AwardOfferRead(AwardOfferBase):
    id: str
    received_at: datetime
    decided_at: datetime | None = None
    created_at: datetime


ApplicationRead.model_rebuild()
