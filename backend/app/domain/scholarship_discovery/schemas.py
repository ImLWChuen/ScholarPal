"""
Scholarship Discovery Domain Module.
Covers scholarship listing, search, filtering, and freshness tracking.
Non-negotiable rule 4: Failed retrieval keeps the last known record and flags uncertain freshness;
it never marks a scholarship closed.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.domain.shared_enums import (
    ApplicationStatus,
    CrawlMode,
    CrawlOutcome,
    DeadlineType,
    FreshnessStatus,
    RecordOrigin,
    RetrievalStatus,
    ScholarshipStatus,
    VersionStatus,
)


# ---------------------------------------------------------------------------
# Source Schemas
# ---------------------------------------------------------------------------
class SourceBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str = Field(..., min_length=1, max_length=255)
    base_url: str
    config: dict[str, Any] = Field(default_factory=dict)
    schedule: str = "0 0 * * *"
    is_active: bool = True


class SourceCreate(SourceBase):
    id: str | None = None


class SourceUpdate(BaseModel):
    name: str | None = None
    base_url: str | None = None
    config: dict[str, Any] | None = None
    schedule: str | None = None
    is_active: bool | None = None


class SourceRead(SourceBase):
    id: str
    last_retrieved_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


# ---------------------------------------------------------------------------
# Retrieval & Claim Schemas
# ---------------------------------------------------------------------------
class SourceDocumentEntry(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="allow")

    doc_id: str = Field(..., min_length=1, max_length=64)
    source_type: str = Field(..., min_length=1, max_length=32)
    url: str = ""
    title: str | None = None
    http_status: int | None = None
    content_hash: str | None = Field(default=None, max_length=64)
    char_start: int | None = Field(default=None, ge=0)
    char_end: int | None = Field(default=None, ge=0)
    warnings: list[str] = Field(default_factory=list)


class RetrievalBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    source_id: str
    url: str
    status: RetrievalStatus = RetrievalStatus.PENDING
    outcome: CrawlOutcome | None = None
    retrieval_origin: str = "automated_crawl"
    item_count: int | None = None
    http_status_code: int | None = None
    error: str | None = None
    content_hash: str | None = Field(default=None, max_length=64)
    cleaned_snapshot: str | None = None
    source_documents: list[dict[str, Any]] | None = None

    @field_validator("source_documents", mode="before")
    @classmethod
    def validate_source_documents(cls, val: Any) -> list[dict[str, Any]] | None:
        if val is None:
            return None
        if not isinstance(val, list):
            raise ValueError("source_documents must be a list of document manifest entries.")
        return [SourceDocumentEntry.model_validate(entry).model_dump(mode="json") for entry in val]


class RetrievalCreate(RetrievalBase):
    id: str | None = None


class RetrievalIngestRequest(RetrievalBase):
    retrieved_at: datetime | None = None
    idempotency_key: str | None = Field(default=None, max_length=128)
    title: str | None = None
    programme_key: str | None = None
    application_cycle: str | None = None
    attachment_urls: list[str] = Field(default_factory=list)
    attachment_warnings: list[str] = Field(default_factory=list)


class RetrievalRead(RetrievalBase):
    id: str
    retrieved_at: datetime


class RetrievalSourceSummary(BaseModel):
    """Per-source aggregated retrieval counts and health metadata for admin views."""

    source_id: str
    portal_key: str | None = None
    source_name: str
    base_url: str
    seed_urls: list[str] = Field(default_factory=list)
    spider_name: str | None = None
    crawl_mode: CrawlMode = CrawlMode.AUTOMATED
    schedule: str = "0 0 * * *"
    is_active: bool
    consecutive_failures: int = 0
    last_attempted_at: datetime | None = None
    last_successful_at: datetime | None = None
    last_outcome: CrawlOutcome | None = None
    last_http_status: int | None = None
    last_error_summary: str | None = None
    last_item_count: int | None = None
    admin_notes: str | None = None
    is_running: bool = False
    locked_until: datetime | None = None
    active_run_id: str | None = None
    total_retrievals: int = 0
    success_count: int = 0
    failed_count: int = 0
    latest_retrieved_at: datetime | None = None


class AdminSourceUpdateRequest(BaseModel):
    """Admin-editable fields for a portal source (persisted across YAML syncs)."""

    is_active: bool | None = None
    schedule: str | None = Field(default=None, min_length=5, max_length=64)
    crawl_mode: CrawlMode | None = None
    admin_notes: str | None = Field(default=None, max_length=2000)
    seed_urls: list[str] | None = Field(default=None, max_length=20)


class AdminCrawlTriggerResponse(BaseModel):
    """Response returned when an asynchronous single-source crawl is launched."""

    run_id: str
    source_id: str
    portal_key: str | None = None
    spider_name: str
    status: str = "running"
    started_at: datetime


class AdminCrawlRunStatusRead(BaseModel):
    """Live status of an asynchronous crawl run."""

    run_id: str
    source_id: str
    portal_key: str | None = None
    spider_name: str | None = None
    status: str  # running | completed | failed
    outcome: CrawlOutcome | None = None
    error: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


class ManualImportUrlRequest(BaseModel):
    """Admin request to fetch a single public scholarship page/PDF URL safely."""

    url: str = Field(..., min_length=8, max_length=2048)
    title: str | None = Field(default=None, max_length=255)
    application_cycle: str | None = Field(default=None, max_length=64)


class ManualImportSnapshotRequest(BaseModel):
    """Admin request to ingest pasted HTML or plain-text announcement snapshot."""

    url: str = Field(..., min_length=8, max_length=2048)
    content: str = Field(..., min_length=25, max_length=2_000_000)
    content_format: str = Field(default="html", pattern="^(html|text)$")
    title: str | None = Field(default=None, max_length=255)
    application_cycle: str | None = Field(default=None, max_length=64)


class ManualImportResponse(BaseModel):
    """Result summary for an Admin manual snapshot import."""

    retrieval_id: str
    source_id: str
    url: str
    outcome: CrawlOutcome
    content_hash: str
    claim_status: str
    created_version_ids: list[str] = Field(default_factory=list)
    clarification_ids: list[str] = Field(default_factory=list)
    extracted_chars: int = 0


class RetrievalProcessingClaimBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    source_id: str
    url: str
    content_hash: str = Field(..., max_length=64)


class RetrievalProcessingClaimCreate(RetrievalProcessingClaimBase):
    id: str | None = None


class RetrievalProcessingClaimRead(RetrievalProcessingClaimBase):
    id: str
    claimed_at: datetime
    processed_at: datetime | None = None


# ---------------------------------------------------------------------------
# Scholarship Schemas
# ---------------------------------------------------------------------------
class ScholarshipBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    title: str = Field(..., min_length=1)
    provider: str = Field(..., min_length=1)
    programme_key: str | None = None
    official_portal_url: str
    deadline: datetime | None = None
    deadline_type: DeadlineType = DeadlineType.UNKNOWN
    status: ScholarshipStatus = ScholarshipStatus.OPEN
    application_status: ApplicationStatus = ApplicationStatus.UNKNOWN
    record_origin: RecordOrigin = RecordOrigin.LIVE_CRAWL
    freshness: FreshnessStatus = FreshnessStatus.FRESH
    last_verified_at: datetime | None = None
    last_successful_check_at: datetime | None = None
    last_attempted_check_at: datetime | None = None


class ScholarshipCreate(ScholarshipBase):
    id: str | None = None
    source_id: str | None = None


class ScholarshipUpdate(BaseModel):
    title: str | None = None
    provider: str | None = None
    programme_key: str | None = None
    official_portal_url: str | None = None
    deadline: datetime | None = None
    status: ScholarshipStatus | None = None
    freshness: FreshnessStatus | None = None
    last_verified_at: datetime | None = None


class ScholarshipRead(ScholarshipBase):
    id: str
    source_id: str | None = None
    created_at: datetime
    updated_at: datetime
    approved_version_id: str | None = None
    application_cycle: str | None = None
    description: str | None = None
    coverage_details: dict[str, Any] | None = None
    study_levels: list[str] = Field(default_factory=list)
    study_destinations: list[str] = Field(default_factory=list)
    fields_of_study: list[str] = Field(default_factory=list)
    last_checked_at: datetime | None = None
    last_reviewed_at: datetime | None = None
    last_reviewed_by: str | None = None
    freshness_status: FreshnessStatus = FreshnessStatus.VERIFIED
    deadline_passed: bool = False
    is_past_cycle: bool = False
    deadline_missing: bool = False


# ---------------------------------------------------------------------------
# Scholarship Version Schemas
# ---------------------------------------------------------------------------
class ScholarshipVersionBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    scholarship_id: str
    application_cycle: str
    version_number: int = 1
    title: str
    description: str | None = None
    coverage_details: dict[str, Any] | None = None
    deadline: datetime | None = None
    deadline_type: DeadlineType = DeadlineType.UNKNOWN
    canonical_url: str | None = None
    parent_version_id: str | None = None
    status: VersionStatus = VersionStatus.DRAFT
    raw_extracted_data: dict[str, Any] | None = None


class ScholarshipVersionCreate(ScholarshipVersionBase):
    id: str | None = None
    retrieval_id: str | None = None


class ScholarshipVersionUpdate(BaseModel):
    title: str | None = None
    description: str | None = None
    coverage_details: dict[str, Any] | None = None
    deadline: datetime | None = None
    status: VersionStatus | None = None
    raw_extracted_data: dict[str, Any] | None = None
    approved_by: str | None = None
    approved_at: datetime | None = None


class ScholarshipVersionRead(ScholarshipVersionBase):
    id: str
    retrieval_id: str | None = None
    approved_by: str | None = None
    approved_at: datetime | None = None
    created_at: datetime


# ---------------------------------------------------------------------------
# Filter Query Schema
# ---------------------------------------------------------------------------
class ScholarshipFilter(BaseModel):
    query: str | None = None
    provider: str | None = None
    study_level: str | None = None
    status: ScholarshipStatus | None = None
    freshness: FreshnessStatus | None = None
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0)
