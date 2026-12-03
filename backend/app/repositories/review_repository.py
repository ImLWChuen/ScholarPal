"""
Repository for administrator review queue, detailed version inspection,
auditable lifecycle transitions, and student-facing published lookup (Phase 7).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.eligibility_impact.models import Requirement
from app.domain.eligibility_impact.schemas import RequirementRead
from app.domain.extraction_review.models import (
    EvidenceCheck,
    ExtractionReview,
    RequiredDocument,
)
from app.domain.extraction_review.schemas import (
    AdminReviewAuditEntry,
    AdminReviewDecision,
    AdminReviewDecisionResponse,
    AdminReviewDetail,
    AdminReviewQueueItem,
    EvidenceCheckRead,
    RequiredDocumentRead,
)
from app.domain.scholarship_discovery.models import (
    Retrieval,
    Scholarship,
    ScholarshipVersion,
    VersionStatus,
)
from app.domain.shared_enums import EvidenceLabel, FreshnessStatus
from app.repositories.audit_repository import audit_log_repository
from app.repositories.base import BaseRepository
from app.repositories.retrieval_repository import retrieval_repository

_DEFAULT_REVIEWABLE_STATUSES = (
    VersionStatus.DRAFT.value,
    VersionStatus.PENDING.value,
    VersionStatus.DEFERRED.value,
)
_TERMINAL_STATUSES = {
    VersionStatus.APPROVED.value,
    VersionStatus.REJECTED.value,
}
_DECISION_TARGET_STATUS: dict[AdminReviewDecision, VersionStatus] = {
    AdminReviewDecision.APPROVE: VersionStatus.APPROVED,
    AdminReviewDecision.REJECT: VersionStatus.REJECTED,
    AdminReviewDecision.DEFER: VersionStatus.DEFERRED,
}


class ReviewNotFoundError(LookupError):
    """Raised when a candidate ScholarshipVersion does not exist."""


class StaleReviewDecisionError(RuntimeError):
    """Raised when a review decision conflicts with current version state or concurrent sign-off."""


def _matches_clarification_note(
    rev: ExtractionReview,
    version: ScholarshipVersion,
) -> bool:
    rev_ver_id = rev.extracted_data.get("scholarship_version_id")
    if rev_ver_id is not None:
        return rev_ver_id == version.id
    rev_ret_id = rev.extracted_data.get("retrieval_id")
    if rev_ret_id is not None:
        return version.retrieval_id is not None and rev_ret_id == version.retrieval_id
    return True


def _build_queue_item(
    version: ScholarshipVersion,
    scholarship: Scholarship,
    retrieval: Retrieval | None,
    evidence_checks: list[EvidenceCheck],
) -> AdminReviewQueueItem:
    latest_verdict: EvidenceLabel | None = None
    if evidence_checks:
        try:
            latest_verdict = EvidenceLabel(evidence_checks[-1].jev_label)
        except ValueError:
            latest_verdict = None

    return AdminReviewQueueItem(
        id=version.id,
        version_id=version.id,
        scholarship_id=scholarship.id,
        retrieval_id=version.retrieval_id,
        version_number=version.version_number,
        title=version.title,
        provider=scholarship.provider,
        application_cycle=version.application_cycle,
        official_portal_url=scholarship.official_portal_url,
        deadline=version.deadline,
        review_status=VersionStatus(version.status),
        freshness=scholarship.freshness,
        retrieved_at=retrieval.retrieved_at if retrieval else None,
        retrieval_status=retrieval.status if retrieval else None,
        evidence_check_count=len(evidence_checks),
        latest_jev_verdict=latest_verdict,
        approved_by=version.approved_by,
        approved_at=version.approved_at,
        created_at=version.created_at,
    )


class ReviewRepository(BaseRepository[ScholarshipVersion]):
    """Repository managing ScholarshipVersion review queries and atomic publication decisions."""

    def __init__(self) -> None:
        super().__init__(model=ScholarshipVersion)

    async def list_review_queue(
        self,
        db: AsyncSession,
        *,
        status: VersionStatus | None = None,
        provider: str | None = None,
        include_reviewed: bool = False,
        skip: int = 0,
        limit: int = 100,
    ) -> list[AdminReviewQueueItem]:
        """
        List reviewable ScholarshipVersion records with programme, cycle, and retrieval
        metadata. Filters by `status` (e.g. deferred) when provided.
        """
        stmt = (
            select(ScholarshipVersion, Scholarship, Retrieval)
            .join(Scholarship, ScholarshipVersion.scholarship_id == Scholarship.id)
            .outerjoin(Retrieval, ScholarshipVersion.retrieval_id == Retrieval.id)
        )
        if status is not None:
            stmt = stmt.where(ScholarshipVersion.status == status.value)
        elif not include_reviewed:
            stmt = stmt.where(ScholarshipVersion.status.in_(_DEFAULT_REVIEWABLE_STATUSES))

        if provider is not None and provider.strip():
            stmt = stmt.where(Scholarship.provider == provider.strip())

        stmt = (
            stmt.order_by(ScholarshipVersion.created_at.desc(), ScholarshipVersion.id.desc())
            .offset(skip)
            .limit(limit)
        )
        rows = list((await db.execute(stmt)).all())
        if not rows:
            return []

        version_ids = [ver.id for ver, _, _ in rows]
        ev_stmt = (
            select(EvidenceCheck)
            .where(EvidenceCheck.scholarship_version_id.in_(version_ids))
            .order_by(EvidenceCheck.created_at.asc(), EvidenceCheck.id.asc())
        )
        ev_by_version: dict[str, list[EvidenceCheck]] = defaultdict(list)
        for ev in (await db.execute(ev_stmt)).scalars().all():
            ev_by_version[ev.scholarship_version_id].append(ev)

        return [_build_queue_item(ver, sch, ret, ev_by_version[ver.id]) for ver, sch, ret in rows]

    async def get_review_detail(
        self,
        db: AsyncSession,
        version_id: str,
    ) -> AdminReviewDetail:
        """
        Fetch full draft specification, captured retrieval snapshot, child requirements,
        required documents, teammate Jev evidence checks, and audit history.
        """
        stmt = (
            select(ScholarshipVersion, Scholarship, Retrieval)
            .join(Scholarship, ScholarshipVersion.scholarship_id == Scholarship.id)
            .outerjoin(Retrieval, ScholarshipVersion.retrieval_id == Retrieval.id)
            .where(ScholarshipVersion.id == version_id)
        )
        row = (await db.execute(stmt)).first()
        if row is None:
            raise ReviewNotFoundError(f"Scholarship version '{version_id}' does not exist.")
        version, scholarship, retrieval = row

        reqs = list(
            (
                await db.execute(
                    select(Requirement)
                    .where(Requirement.scholarship_version_id == version_id)
                    .order_by(Requirement.created_at.asc(), Requirement.id.asc())
                )
            )
            .scalars()
            .all()
        )
        docs = list(
            (
                await db.execute(
                    select(RequiredDocument)
                    .where(RequiredDocument.scholarship_version_id == version_id)
                    .order_by(RequiredDocument.created_at.asc(), RequiredDocument.id.asc())
                )
            )
            .scalars()
            .all()
        )
        evidence_checks = list(
            (
                await db.execute(
                    select(EvidenceCheck)
                    .where(EvidenceCheck.scholarship_version_id == version_id)
                    .order_by(EvidenceCheck.created_at.asc(), EvidenceCheck.id.asc())
                )
            )
            .scalars()
            .all()
        )
        clarification_stmt = select(ExtractionReview).where(
            ExtractionReview.scholarship_id == scholarship.id,
            ExtractionReview.review_status == "needs_clarification",
        )
        clarification_notes = [
            rev.admin_notes
            for rev in (await db.execute(clarification_stmt)).scalars().all()
            if rev.admin_notes and _matches_clarification_note(rev, version)
        ]
        audit_rows = await audit_log_repository.list_entity_events(
            db,
            entity_type="scholarship_version",
            entity_id=version_id,
        )

        queue_item = _build_queue_item(version, scholarship, retrieval, evidence_checks)
        return AdminReviewDetail(
            **queue_item.model_dump(),
            description=version.description,
            coverage_details=version.coverage_details,
            raw_extracted_data=version.raw_extracted_data,
            retrieval_error=retrieval.error if retrieval else None,
            content_hash=retrieval.content_hash if retrieval else None,
            cleaned_snapshot=retrieval.cleaned_snapshot if retrieval else None,
            requirements=[RequirementRead.model_validate(req) for req in reqs],
            required_documents=[RequiredDocumentRead.model_validate(doc) for doc in docs],
            evidence_checks=[EvidenceCheckRead.model_validate(ev) for ev in evidence_checks],
            clarification_notes=clarification_notes,
            audit_history=[AdminReviewAuditEntry.model_validate(entry) for entry in audit_rows],
        )

    async def apply_decision(
        self,
        db: AsyncSession,
        *,
        version_id: str,
        admin_id: str,
        decision: AdminReviewDecision,
        notes: str | None = None,
        expected_status: VersionStatus | None = None,
        ip_address: str | None = None,
    ) -> AdminReviewDecisionResponse:
        """
        Atomically transition a ScholarshipVersion (`approve`, `reject`, or `defer`)
        and record an immutable AuditLog entry in the same transaction.
        Prevents stale or conflicting concurrent admin decisions via row-level locking
        and conditional status updates.
        """
        decision_enum = AdminReviewDecision(decision)
        try:
            bind = db.get_bind()
            if bind is not None and bind.dialect.name == "sqlite":
                # Acquire write lock upfront on SQLite to avoid snapshot-upgrade deadlocks
                await db.execute(
                    update(ScholarshipVersion)
                    .where(ScholarshipVersion.id == version_id)
                    .values(version_number=ScholarshipVersion.version_number)
                )

            ver_stmt = select(ScholarshipVersion).where(ScholarshipVersion.id == version_id)
            if bind is not None and bind.dialect.name != "sqlite":
                ver_stmt = ver_stmt.with_for_update()

            version = (await db.execute(ver_stmt)).scalars().first()
            if version is None:
                raise ReviewNotFoundError(f"Scholarship version '{version_id}' does not exist.")

            previous_status = version.status
            if expected_status is not None and previous_status != expected_status.value:
                raise StaleReviewDecisionError(
                    f"Version '{version_id}' is currently '{previous_status}', "
                    f"expected '{expected_status.value}'."
                )
            if previous_status in _TERMINAL_STATUSES:
                raise StaleReviewDecisionError(
                    f"Version '{version_id}' is already finalized as '{previous_status}'."
                )

            target_status = _DECISION_TARGET_STATUS[decision_enum]
            if previous_status == target_status.value:
                raise StaleReviewDecisionError(
                    f"Version '{version_id}' is already '{target_status.value}'."
                )

            decided_at = datetime.now(UTC)
            approved_by = admin_id if target_status == VersionStatus.APPROVED else None
            approved_at = decided_at if target_status == VersionStatus.APPROVED else None

            res = await db.execute(
                update(ScholarshipVersion)
                .where(
                    ScholarshipVersion.id == version_id,
                    ScholarshipVersion.status == previous_status,
                )
                .values(
                    status=target_status.value,
                    approved_by=approved_by,
                    approved_at=approved_at,
                )
            )
            if res.rowcount != 1:
                raise StaleReviewDecisionError(
                    f"Version '{version_id}' was concurrently modified by another review."
                )

            if target_status in _TERMINAL_STATUSES:
                pending_clarifications = (
                    await db.execute(
                        select(ExtractionReview).where(
                            ExtractionReview.scholarship_id == version.scholarship_id,
                            ExtractionReview.review_status == "needs_clarification",
                        )
                    )
                ).scalars()
                for rev in pending_clarifications:
                    if _matches_clarification_note(rev, version):
                        rev.review_status = "reviewed"
                        rev.reviewed_by = admin_id
                        rev.reviewed_at = decided_at

            if target_status == VersionStatus.APPROVED:
                scholarship = await db.get(Scholarship, version.scholarship_id)
                retrieval = (
                    await retrieval_repository.get_by_id(db, version.retrieval_id)
                    if version.retrieval_id
                    else None
                )
                if scholarship is not None:
                    scholarship.title = version.title
                    scholarship.deadline = version.deadline
                    scholarship.freshness = FreshnessStatus.FRESH.value
                    scholarship.last_verified_at = (
                        retrieval.retrieved_at if retrieval is not None else decided_at
                    )

            audit_entry = await audit_log_repository.record_event(
                db,
                actor_id=admin_id,
                action=f"review_{decision_enum.value}",
                entity_type="scholarship_version",
                entity_id=version_id,
                changes={
                    "scholarship_id": version.scholarship_id,
                    "application_cycle": version.application_cycle,
                    "version_number": version.version_number,
                    "decision": decision_enum.value,
                    "previous_status": previous_status,
                    "new_status": target_status.value,
                    "notes": notes,
                },
                ip_address=ip_address,
                timestamp=decided_at,
                commit=False,
            )
            await db.commit()
            await db.refresh(version)
        except Exception:
            await db.rollback()
            raise

        return AdminReviewDecisionResponse(
            version_id=version_id,
            scholarship_id=version.scholarship_id,
            previous_status=VersionStatus(previous_status),
            review_status=target_status,
            decision=decision_enum,
            approved_by=approved_by,
            approved_at=approved_at,
            audit_log_id=audit_entry.id,
            decided_at=decided_at,
            notes=notes,
        )

    async def get_published_scholarship(
        self,
        db: AsyncSession,
        scholarship_id: str,
    ) -> tuple[Scholarship, ScholarshipVersion] | None:
        """
        Return the student-facing scholarship paired with its latest approved version.
        Returns None when no version has been approved by an administrator (Rule 3).
        """
        scholarship = await db.get(Scholarship, scholarship_id)
        if scholarship is None:
            return None
        approved_version = await retrieval_repository.get_latest_approved_version(
            db, scholarship_id
        )
        if approved_version is None:
            return None
        return scholarship, approved_version


review_repository = ReviewRepository()
