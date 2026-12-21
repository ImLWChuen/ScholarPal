"""
SQLAlchemy models for Scholarship Discovery domain.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    and_,
    event,
    func,
    or_,
    select,
    text,
)
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship, validates

from app.core.db import Base
from app.domain.shared_enums import (
    ApplicationStatus,
    DeadlineType,
    RecordOrigin,
    VersionStatus,
)

if TYPE_CHECKING:
    from app.domain.eligibility_impact.models import Requirement
    from app.domain.extraction_review.models import EvidenceCheck, RequiredDocument


class Source(Base):
    __tablename__ = "sources"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    portal_key: Mapped[str | None] = mapped_column(
        String(64), unique=True, index=True, nullable=True
    )
    name: Mapped[str] = mapped_column(String, nullable=False, index=True)
    base_url: Mapped[str] = mapped_column(String, nullable=False)
    seed_urls: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    spider_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    crawl_mode: Mapped[str] = mapped_column(
        String(32), default="automated", server_default="automated", nullable=False
    )
    config: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    schedule: Mapped[str] = mapped_column(String, default="0 0 * * *", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    consecutive_failures: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    last_retrieved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_attempted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_successful_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_outcome: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_item_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    admin_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lock_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    active_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    # Relationships
    retrievals: Mapped[list[Retrieval]] = relationship(
        "Retrieval", back_populates="source", cascade="all, delete-orphan"
    )
    scholarships: Mapped[list[Scholarship]] = relationship("Scholarship", back_populates="source")


class Retrieval(Base):
    __tablename__ = "retrievals"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    source_id: Mapped[str] = mapped_column(
        String, ForeignKey("sources.id", ondelete="CASCADE"), index=True, nullable=False
    )
    url: Mapped[str] = mapped_column(String, nullable=False, index=True)
    # Status e.g. success, failed, pending
    status: Mapped[str] = mapped_column(String, default="pending", nullable=False, index=True)
    outcome: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    retrieval_origin: Mapped[str] = mapped_column(
        String(32),
        default="automated_crawl",
        server_default="automated_crawl",
        nullable=False,
    )
    item_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    http_status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    cleaned_snapshot: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_documents: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    retrieved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )

    # Relationships
    source: Mapped[Source] = relationship("Source", back_populates="retrievals")
    scholarship_versions: Mapped[list[ScholarshipVersion]] = relationship(
        "ScholarshipVersion", back_populates="retrieval"
    )

    __table_args__ = (Index("ix_retrievals_source_url_hash", "source_id", "url", "content_hash"),)


class RetrievalProcessingClaim(Base):
    """
    Atomic processing claim record at the crawler processing boundary.
    Enforces uniqueness for (source_id, url, content_hash) to guarantee
    that duplicate updates with identical non-null content hashes are not re-processed.
    """

    __tablename__ = "retrieval_processing_claims"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    source_id: Mapped[str] = mapped_column(
        String, ForeignKey("sources.id", ondelete="CASCADE"), index=True, nullable=False
    )
    url: Mapped[str] = mapped_column(String, nullable=False, index=True)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    claimed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "source_id",
            "url",
            "content_hash",
            name="uq_retrieval_processing_claims",
        ),
    )


class Scholarship(Base):
    __tablename__ = "scholarships"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    source_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("sources.id", ondelete="SET NULL"), index=True, nullable=True
    )
    title: Mapped[str] = mapped_column(String, nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String, nullable=False, index=True)
    programme_key: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    official_portal_url: Mapped[str] = mapped_column(String, nullable=False)
    deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deadline_type: Mapped[str] = mapped_column(
        String(16),
        default=DeadlineType.UNKNOWN.value,
        server_default=DeadlineType.UNKNOWN.value,
        nullable=False,
    )
    status: Mapped[str] = mapped_column(String, default="open", nullable=False, index=True)
    application_status: Mapped[str] = mapped_column(
        String(16),
        default=ApplicationStatus.UNKNOWN.value,
        server_default=ApplicationStatus.UNKNOWN.value,
        nullable=False,
        index=True,
    )
    record_origin: Mapped[str] = mapped_column(
        String(32),
        default=RecordOrigin.LIVE_CRAWL.value,
        server_default=RecordOrigin.LIVE_CRAWL.value,
        nullable=False,
        index=True,
    )
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    # Rule 4: "fresh" / "verified" / "stale" / "uncertain"
    freshness: Mapped[str] = mapped_column(String, default="fresh", nullable=False, index=True)
    last_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_successful_check_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_attempted_check_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_reviewed_by: Mapped[str | None] = mapped_column(
        String, ForeignKey("users.id", ondelete="SET NULL"), index=True, nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    # Relationships
    source: Mapped[Source | None] = relationship("Source", back_populates="scholarships")
    versions: Mapped[list[ScholarshipVersion]] = relationship(
        "ScholarshipVersion", back_populates="scholarship", cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index(
            "uq_scholarships_provider_programme_key",
            "provider",
            "programme_key",
            unique=True,
        ),
    )


class ScholarshipVersion(Base):
    """
    Revision snapshot representing a published or under-review scholarship specification.
    uq_scholarship_cycle_version enforces unique version numbers per cycle.
    Immutability of approved versions is enforced by the before_update event listener.
    """

    __tablename__ = "scholarship_versions"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    scholarship_id: Mapped[str] = mapped_column(
        String, ForeignKey("scholarships.id", ondelete="CASCADE"), index=True, nullable=False
    )
    retrieval_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("retrievals.id", ondelete="SET NULL"), index=True, nullable=True
    )
    application_cycle: Mapped[str] = mapped_column(String, nullable=False, index=True)
    cycle_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    cycle_windows: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    title: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    coverage_details: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    field_restrictions: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    study_destinations: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    approved_universities: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    extraction_warnings: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deadline_type: Mapped[str] = mapped_column(
        String(16),
        default=DeadlineType.UNKNOWN.value,
        server_default=DeadlineType.UNKNOWN.value,
        nullable=False,
    )
    canonical_url: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    parent_version_id: Mapped[str | None] = mapped_column(
        String,
        ForeignKey("scholarship_versions.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    status: Mapped[str] = mapped_column(
        String, default=VersionStatus.DRAFT.value, nullable=False, index=True
    )
    ai_verification_status: Mapped[str] = mapped_column(
        String(32), default="verified", server_default="verified", nullable=False, index=True
    )

    @validates("canonical_url")
    def _normalize_canonical_url(self, _key: str, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    raw_extracted_data: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    approved_by: Mapped[str | None] = mapped_column(
        String, ForeignKey("users.id", ondelete="SET NULL"), index=True, nullable=True
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    # Relationships
    scholarship: Mapped[Scholarship] = relationship("Scholarship", back_populates="versions")
    retrieval: Mapped[Retrieval | None] = relationship(
        "Retrieval", back_populates="scholarship_versions"
    )
    requirements: Mapped[list[Requirement]] = relationship(
        "Requirement", back_populates="scholarship_version", cascade="all, delete-orphan"
    )
    required_documents: Mapped[list[RequiredDocument]] = relationship(
        "RequiredDocument", back_populates="scholarship_version", cascade="all, delete-orphan"
    )
    evidence_checks: Mapped[list[EvidenceCheck]] = relationship(
        "EvidenceCheck",
        back_populates="scholarship_version",
        cascade="all, delete-orphan",
        overlaps="evidence_checks,requirement",
    )

    __table_args__ = (
        UniqueConstraint(
            "scholarship_id",
            "application_cycle",
            "version_number",
            name="uq_scholarship_cycle_version",
        ),
        Index(
            "uq_scholarship_versions_canonical_url_cycle_ver",
            "canonical_url",
            "application_cycle",
            "version_number",
            unique=True,
            postgresql_where=text("canonical_url IS NOT NULL"),
            sqlite_where=text("canonical_url IS NOT NULL"),
        ),
    )


@event.listens_for(ScholarshipVersion, "before_update")
def enforce_approved_version_immutability(
    mapper: Any, connection: Any, target: ScholarshipVersion
) -> None:
    """
    Prevents modifying content fields of an approved or archived version snapshot.
    Only approved -> archived lifecycle transitions are allowed without cloning;
    all content modifications must be published as a new cloned draft version.
    """
    stmt = select(
        ScholarshipVersion.status,
        ScholarshipVersion.title,
        ScholarshipVersion.description,
        ScholarshipVersion.coverage_details,
        ScholarshipVersion.deadline,
        ScholarshipVersion.deadline_type,
        ScholarshipVersion.canonical_url,
        ScholarshipVersion.application_cycle,
        ScholarshipVersion.version_number,
        ScholarshipVersion.raw_extracted_data,
        ScholarshipVersion.cycle_status,
        ScholarshipVersion.cycle_windows,
        ScholarshipVersion.field_restrictions,
        ScholarshipVersion.study_destinations,
        ScholarshipVersion.approved_universities,
        ScholarshipVersion.extraction_warnings,
    ).where(ScholarshipVersion.id == target.id)
    prev = connection.execute(stmt).first()
    if prev and prev[0] in {VersionStatus.APPROVED.value, VersionStatus.ARCHIVED.value}:
        prev_status = prev[0]
        if prev_status == VersionStatus.APPROVED.value and target.status not in {
            VersionStatus.APPROVED.value,
            VersionStatus.ARCHIVED.value,
        }:
            raise ValueError(
                f"Approved scholarship version '{target.id}' cannot transition to "
                f"'{target.status}'. Only archiving or cloning to a new draft version is allowed."
            )
        if (
            prev_status == VersionStatus.ARCHIVED.value
            and target.status != VersionStatus.ARCHIVED.value
        ):
            raise ValueError(
                f"Archived scholarship version '{target.id}' is immutable and cannot change status."
            )
        content_changed = (
            target.title != prev[1]
            or target.description != prev[2]
            or target.coverage_details != prev[3]
            or target.deadline != prev[4]
            or target.deadline_type != prev[5]
            or target.canonical_url != prev[6]
            or target.application_cycle != prev[7]
            or target.version_number != prev[8]
            or target.raw_extracted_data != prev[9]
            or target.cycle_status != prev[10]
            or target.cycle_windows != prev[11]
            or target.field_restrictions != prev[12]
            or target.study_destinations != prev[13]
            or target.approved_universities != prev[14]
            or target.extraction_warnings != prev[15]
        )
        if content_changed:
            raise ValueError(
                f"Approved scholarship version '{target.id}' is immutable. "
                "Content modifications must be published as a new version."
            )


@event.listens_for(Session, "before_flush")
def enforce_published_version_and_child_immutability(
    session: Session, flush_context: Any, instances: Any
) -> None:
    """
    Block direct deletion of approved/archived ScholarshipVersion rows and block
    in-place updates/deletions of Requirement / RequiredDocument rows attached to an
    approved/archived version (copy-on-write clone-to-draft is required instead).
    Cascade deletions triggered by deleting the owning Scholarship remain allowed.
    """
    from app.domain.eligibility_impact.models import Requirement
    from app.domain.extraction_review.models import RequiredDocument

    deleted_scholarships = {
        obj.id for obj in session.deleted if isinstance(obj, Scholarship) and obj.id
    }
    deleted_versions = {
        obj.id for obj in session.deleted if isinstance(obj, ScholarshipVersion) and obj.id
    }
    immutable_statuses = {VersionStatus.APPROVED.value, VersionStatus.ARCHIVED.value}

    for obj in session.deleted:
        if (
            isinstance(obj, ScholarshipVersion)
            and obj.status in immutable_statuses
            and obj.scholarship_id not in deleted_scholarships
        ):
            raise ValueError(
                f"Approved or archived scholarship version '{obj.id}' cannot be deleted directly."
            )

    child_version_ids: set[str] = set()
    mutated_children: list[tuple[str, str]] = []
    for obj in list(session.dirty) + list(session.deleted):
        if isinstance(obj, (Requirement, RequiredDocument)):
            if obj in session.dirty and not session.is_modified(obj, include_collections=False):
                continue
            vid = obj.scholarship_version_id
            if vid in deleted_versions:
                continue
            child_version_ids.add(vid)
            mutated_children.append((type(obj).__name__, vid))

    if child_version_ids:
        rows = session.execute(
            select(
                ScholarshipVersion.id,
                ScholarshipVersion.status,
                ScholarshipVersion.scholarship_id,
            ).where(ScholarshipVersion.id.in_(child_version_ids))
        ).all()
        locked_versions = {
            row[0]
            for row in rows
            if row[1] in immutable_statuses and row[2] not in deleted_scholarships
        }
        for model_name, vid in mutated_children:
            if vid in locked_versions:
                raise ValueError(
                    f"Cannot modify or delete {model_name} on approved/archived version '{vid}'. "
                    "Clone the version to a new draft before editing."
                )


def published_scholarship_filter(*, include_demo: bool = False) -> tuple[Any, ...]:
    """Return clauses for approved records and open baseline records without versions.

    An open record without any version is still discoverable so the eligibility engine can return
    ``no_requirements``. A record with only draft/rejected versions is not published.
    """
    from sqlalchemy import exists, select

    from app.domain.extraction_review.models import ExtractionReview

    no_extraction_reviews = ~exists(
        select(ExtractionReview.id).where(ExtractionReview.scholarship_id == Scholarship.id)
    )
    approved_version = Scholarship.versions.any(
        ScholarshipVersion.status == VersionStatus.APPROVED.value
    )
    no_versions = ~Scholarship.versions.any()
    clauses: list[Any] = [
        or_(
            approved_version, and_(Scholarship.status == "open", no_versions, no_extraction_reviews)
        ),
    ]
    if not include_demo:
        clauses.extend([Scholarship.is_demo.is_(False), Scholarship.status != "demo"])
    return tuple(clauses)
