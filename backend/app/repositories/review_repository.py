"""
Repository for administrator review queue, detailed version inspection,
auditable lifecycle transitions, and student-facing published lookup (Phase 7).
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients.jev.client import normalize_evidence_label
from app.domain.audit_notifications.models import AuditLog
from app.domain.eligibility_impact.models import Requirement
from app.domain.eligibility_impact.schemas import RequirementRead
from app.domain.extraction_review.models import (
    EvidenceCheck,
    ExtractionReview,
    RequiredDocument,
)
from app.domain.extraction_review.schemas import (
    AdminAttachedSourceDocument,
    AdminClarificationPromoteRequest,
    AdminReviewAuditEntry,
    AdminReviewDecision,
    AdminReviewDecisionResponse,
    AdminReviewDetail,
    AdminReviewDraftUpdateRequest,
    AdminReviewQueueItem,
    AdminVersionDiffFieldChange,
    AdminVersionDiffRead,
    AdminVersionHistoryItem,
    CycleStatus,
    DraftRequiredDocumentPatch,
    DraftRequirementPatch,
    EvidenceCheckRead,
    ExcerptLocationRead,
    NumericPrecheckRead,
    RequiredDocumentRead,
    RequirementVerificationInsight,
)
from app.domain.scholarship_discovery.models import (
    Retrieval,
    Scholarship,
    ScholarshipVersion,
    VersionStatus,
)
from app.domain.shared_enums import (
    ApplicationStatus,
    CrawlOutcome,
    EvidenceLabel,
    FreshnessStatus,
    RecordOrigin,
    RetrievalStatus,
)
from app.repositories.audit_repository import audit_log_repository
from app.repositories.base import BaseRepository, supports_row_locks, with_row_lock
from app.repositories.retrieval_repository import _to_utc, retrieval_repository
from app.services.deadline_status import compute_effective_deadline_status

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
_CYCLE_YEAR_RE = re.compile(r"(?<!\d)20\d{2}(?!\d)")
logger = logging.getLogger(__name__)


class ReviewNotFoundError(LookupError):
    """Raised when a candidate ScholarshipVersion does not exist."""


class StaleReviewDecisionError(RuntimeError):
    """Raised when a review decision conflicts with current version state or concurrent sign-off."""


def _replaces(candidate: ScholarshipVersion, approved: ScholarshipVersion) -> bool:
    return (
        candidate.application_cycle == approved.application_cycle
        or candidate.parent_version_id == approved.id
        or (
            bool(_CYCLE_YEAR_RE.search(candidate.application_cycle or ""))
            and not _CYCLE_YEAR_RE.search(approved.application_cycle or "")
        )
    )


async def _replacement_ids(db, candidate: ScholarshipVersion) -> list[str]:
    approved = await db.scalars(
        select(ScholarshipVersion).where(
            ScholarshipVersion.scholarship_id == candidate.scholarship_id,
            ScholarshipVersion.id != candidate.id,
            ScholarshipVersion.status == VersionStatus.APPROVED.value,
        )
    )
    return sorted(row.id for row in approved if _replaces(candidate, row))


def _compute_content_revision(version, reqs, docs, replacement_ids) -> str:
    content = [
        replacement_ids,
        version.title,
        version.description,
        version.application_cycle,
        version.deadline.isoformat() if version.deadline else None,
        version.coverage_details,
        version.study_destinations,
        version.field_restrictions,
        version.retrieval_id,
        sorted(
            (
                r.id,
                r.type,
                r.operator,
                r.value,
                r.is_mandatory,
                r.is_subjective,
                r.source_excerpt,
                r.study_level_scope,
            )
            for r in reqs
        ),
        sorted(
            (
                d.id,
                d.name,
                d.description,
                d.is_mandatory,
                d.format_instructions,
                d.study_level_scope,
            )
            for d in docs
        ),
    ]
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()


def _parse_captured_patches(
    raw: dict[str, Any], key: str, model_cls: type, *, strict: bool = False
) -> list[Any]:
    raw_items = raw.get(key)
    if not isinstance(raw_items, list):
        return []
    parsed: list[Any] = []
    for idx, entry in enumerate(raw_items):
        if not isinstance(entry, dict):
            if strict:
                raise ValueError(
                    f"Captured {key} item #{idx + 1} is malformed; "
                    f"review and edit {key} before promoting."
                )
            logger.warning("Skipping non-dict captured %s entry at index %d", key, idx)
            continue
        cleaned = {k: v for k, v in entry.items() if k != "id"}
        try:
            parsed.append(model_cls.model_validate(cleaned))
        except ValidationError as exc:
            if strict:
                raise ValueError(
                    f"Captured {key} item #{idx + 1} needs correction before promoting: {exc}"
                ) from exc
            logger.warning("Skipping invalid captured %s entry at index %d: %s", key, idx, exc)
            continue
    return parsed


def _build_clarification_preview_reads(
    patches: Sequence[Any],
    read_cls: type,
    *,
    id_prefix: str,
    clarification_id: str,
    created_at: datetime,
) -> list[Any]:
    return [
        read_cls.model_validate(
            {
                **patch.model_dump(mode="json", exclude={"id", "source_doc_id"}),
                "id": f"{id_prefix}_{idx}",
                "scholarship_version_id": clarification_id,
                "created_at": created_at,
            }
        )
        for idx, patch in enumerate(patches, 1)
    ]


def _parse_clarification_captured_children(
    raw: dict[str, Any], *, clarification_id: str, created_at: datetime
) -> tuple[list[RequirementRead], list[RequiredDocumentRead]]:
    req_reads = _build_clarification_preview_reads(
        _parse_captured_patches(raw, "requirements", DraftRequirementPatch),
        RequirementRead,
        id_prefix="clar_req",
        clarification_id=clarification_id,
        created_at=created_at,
    )
    doc_reads = _build_clarification_preview_reads(
        _parse_captured_patches(raw, "required_documents", DraftRequiredDocumentPatch),
        RequiredDocumentRead,
        id_prefix="clar_doc",
        clarification_id=clarification_id,
        created_at=created_at,
    )
    return req_reads, doc_reads


async def _check_revision(db, version, expected_revision, replacement_ids):
    if expected_revision is None:
        return
    reqs = await db.scalars(
        select(Requirement)
        .where(Requirement.scholarship_version_id == version.id)
        .execution_options(populate_existing=True)
    )
    docs = await db.scalars(
        select(RequiredDocument)
        .where(RequiredDocument.scholarship_version_id == version.id)
        .execution_options(populate_existing=True)
    )
    if _compute_content_revision(version, reqs, docs, replacement_ids) != expected_revision:
        raise StaleReviewDecisionError(
            "Version content changed since you last loaded it. "
            "Refresh and review the latest changes before proceeding."
        )


def _is_versionless_clarification(rev: ExtractionReview) -> bool:
    return not (rev.extracted_data or {}).get("scholarship_version_id")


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


def _parse_optional_iso_dt(raw: Any) -> datetime | None:
    if isinstance(raw, datetime):
        return _to_utc(raw)
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return _to_utc(datetime.fromisoformat(raw.strip().replace("Z", "+00:00")))
    except ValueError:
        return None


def _verification_insight(req, check, snapshot, source_documents=None, retrieval=None):
    from app.services.evidence_verification import resolve_provenance_for_span
    from app.services.numeric_verifier import verify_numeric_claim
    from app.services.source_excerpt import locate_excerpt

    excerpt = req.source_excerpt or (check.evidence_excerpt if check else None)
    loc = locate_excerpt(snapshot, excerpt) if snapshot else None
    numeric = verify_numeric_claim(
        req_type=req.type,
        operator=req.operator,
        value=req.value,
        source_excerpt=excerpt,
        excerpt_location=loc,
    )
    admin_label = None
    if check and check.admin_verdict:
        # Historical free-text decisions remain available on EvidenceCheckRead.
        try:
            admin_label = normalize_evidence_label(check.admin_verdict)
        except ValueError:
            pass

    provenance = resolve_provenance_for_span(
        loc.get("start") if loc else None,
        loc.get("end") if loc else None,
        source_documents,
        fallback_url=retrieval.url if retrieval else None,
        fallback_hash=retrieval.content_hash if retrieval else None,
    )
    return RequirementVerificationInsight(
        requirement_id=req.id,
        check_id=check.id if check else None,
        jev_label=normalize_evidence_label(check.jev_label) if check else None,
        confidence=check.confidence if check else None,
        probabilities=check.probabilities if check else None,
        provider_name=check.provider_name if check else None,
        model_id=check.model_id if check else None,
        explanation=check.explanation if check else None,
        admin_verdict=admin_label,
        admin_notes=check.admin_notes if check else None,
        evidence_excerpt=check.evidence_excerpt if check else None,
        source_doc_id=(
            check.source_doc_id if check and check.source_doc_id else provenance["source_doc_id"]
        ),
        source_url=(check.source_url if check and check.source_url else provenance["source_url"]),
        source_type=(
            check.source_type if check and check.source_type else provenance["source_type"]
        ),
        source_doc_hash=(
            check.source_doc_hash
            if check and check.source_doc_hash
            else provenance["source_doc_hash"]
        ),
        excerpt_location=ExcerptLocationRead.model_validate(loc)
        if loc
        else ExcerptLocationRead(
            status="unverified", warnings=["No cleaned_snapshot available on retrieval."]
        ),
        numeric_precheck=NumericPrecheckRead.model_validate(numeric.model_dump()),
    )


def _build_queue_item(
    version: ScholarshipVersion,
    scholarship: Scholarship,
    retrieval: Retrieval | None,
    evidence_checks: list[EvidenceCheck],
) -> AdminReviewQueueItem:
    latest_verdict: EvidenceLabel | None = None
    if evidence_checks:
        try:
            latest_verdict = normalize_evidence_label(evidence_checks[-1].jev_label)
        except ValueError:
            latest_verdict = None

    eff = compute_effective_deadline_status(scholarship, version)
    warning_codes = {
        str(w.get("code")) for w in (version.extraction_warnings or []) if isinstance(w, dict)
    }
    has_unoverridden_contradiction = any(
        normalize_evidence_label(ev.jev_label) == EvidenceLabel.CONTRADICTED
        and not (ev.admin_verdict and ev.admin_notes and ev.admin_notes.strip())
        for ev in evidence_checks
    )
    has_conflicts = bool(
        has_unoverridden_contradiction
        or "CROSS_SOURCE_CONFLICT" in warning_codes
        or "CROSS_PORTAL_DUPLICATE" in warning_codes
    )
    return AdminReviewQueueItem(
        id=version.id,
        version_id=version.id,
        clarification_id=None,
        scholarship_id=scholarship.id,
        source_id=scholarship.source_id,
        retrieval_id=version.retrieval_id,
        version_number=version.version_number,
        title=version.title,
        provider=scholarship.provider,
        application_cycle=version.application_cycle,
        official_portal_url=scholarship.official_portal_url,
        deadline=version.deadline,
        deadline_type=eff.deadline_type.value,
        effective_application_status=eff.application_status.value,
        deadline_passed=eff.deadline_passed,
        is_past_cycle=eff.is_past_cycle,
        deadline_missing=eff.deadline_missing,
        review_status=VersionStatus(version.status),
        ai_verification_status=version.ai_verification_status or "verified",
        has_conflicts=has_conflicts,
        freshness=scholarship.freshness,
        retrieved_at=retrieval.retrieved_at if retrieval else None,
        retrieval_status=retrieval.status if retrieval else None,
        evidence_check_count=len(evidence_checks),
        latest_jev_verdict=latest_verdict,
        approved_by=version.approved_by,
        approved_at=version.approved_at,
        created_at=version.created_at,
    )


def _build_clarification_queue_item(
    rev: ExtractionReview,
    scholarship: Scholarship,
    retrieval: Retrieval | None,
) -> AdminReviewQueueItem:
    data = rev.extracted_data or {}
    item_timestamp = (
        retrieval.retrieved_at
        if retrieval is not None
        else (rev.reviewed_at or scholarship.created_at)
    )
    clar_deadline = _parse_optional_iso_dt(data.get("deadline")) or scholarship.deadline
    eff = compute_effective_deadline_status(scholarship, None)
    return AdminReviewQueueItem(
        id=rev.id,
        version_id=None,
        clarification_id=rev.id,
        clarification_reason=data.get("clarification_reason"),
        admin_notes=rev.admin_notes,
        scholarship_id=scholarship.id,
        source_id=scholarship.source_id,
        retrieval_id=data.get("retrieval_id"),
        version_number=None,
        title=str(data.get("title") or scholarship.title),
        provider=str(data.get("provider") or scholarship.provider),
        application_cycle=None,
        official_portal_url=rev.source_url or scholarship.official_portal_url,
        deadline=clar_deadline,
        deadline_type=eff.deadline_type.value,
        effective_application_status=eff.application_status.value,
        deadline_passed=eff.deadline_passed,
        is_past_cycle=eff.is_past_cycle,
        deadline_missing=clar_deadline is None and eff.deadline_missing,
        review_status=rev.review_status,
        freshness=scholarship.freshness,
        retrieved_at=retrieval.retrieved_at if retrieval else None,
        retrieval_status=retrieval.status if retrieval else None,
        evidence_check_count=0,
        latest_jev_verdict=None,
        approved_by=rev.reviewed_by,
        approved_at=rev.reviewed_at,
        created_at=item_timestamp,
    )


class ReviewRepository(BaseRepository[ScholarshipVersion]):
    """Repository managing ScholarshipVersion review queries and atomic publication decisions."""

    def __init__(self) -> None:
        super().__init__(model=ScholarshipVersion)

    async def _list_version_queue_items(
        self,
        db: AsyncSession,
        *,
        status_filter: str | None,
        provider_filter: str | None,
        include_reviewed: bool,
        fetch_window: int,
    ) -> list[AdminReviewQueueItem]:
        ver_stmt = (
            select(ScholarshipVersion, Scholarship, Retrieval)
            .join(Scholarship, ScholarshipVersion.scholarship_id == Scholarship.id)
            .outerjoin(Retrieval, ScholarshipVersion.retrieval_id == Retrieval.id)
            .where(
                Scholarship.is_demo.is_(False),
                Scholarship.record_origin != RecordOrigin.DEMO.value,
            )
        )
        if status_filter == VersionStatus.DRAFT.value:
            ver_stmt = ver_stmt.where(
                ScholarshipVersion.status.in_(
                    (VersionStatus.DRAFT.value, VersionStatus.PENDING.value)
                )
            )
        elif status_filter is not None:
            ver_stmt = ver_stmt.where(ScholarshipVersion.status == status_filter)
        elif not include_reviewed:
            ver_stmt = ver_stmt.where(ScholarshipVersion.status.in_(_DEFAULT_REVIEWABLE_STATUSES))

        if provider_filter is not None:
            ver_stmt = ver_stmt.where(Scholarship.provider == provider_filter)

        ver_stmt = ver_stmt.order_by(
            ScholarshipVersion.created_at.desc(), ScholarshipVersion.id.desc()
        ).limit(fetch_window)
        ver_rows = list(
            (await db.execute(ver_stmt.execution_options(populate_existing=True))).all()
        )
        if not ver_rows:
            return []

        version_ids = [ver.id for ver, _, _ in ver_rows]
        ev_stmt = (
            select(EvidenceCheck)
            .where(EvidenceCheck.scholarship_version_id.in_(version_ids))
            .order_by(EvidenceCheck.created_at.asc(), EvidenceCheck.id.asc())
        )
        ev_by_version: dict[str, list[EvidenceCheck]] = defaultdict(list)
        for ev in (await db.execute(ev_stmt)).scalars().all():
            ev_by_version[ev.scholarship_version_id].append(ev)

        return [
            _build_queue_item(ver, sch, ret, ev_by_version[ver.id]) for ver, sch, ret in ver_rows
        ]

    async def _list_clarification_queue_items(
        self,
        db: AsyncSession,
        *,
        status_filter: str | None,
        provider_filter: str | None,
        include_reviewed: bool,
        fetch_window: int,
    ) -> list[AdminReviewQueueItem]:
        clar_stmt = (
            select(ExtractionReview, Scholarship)
            .join(Scholarship, ExtractionReview.scholarship_id == Scholarship.id)
            .where(
                Scholarship.is_demo.is_(False),
                Scholarship.record_origin != RecordOrigin.DEMO.value,
            )
            .order_by(Scholarship.created_at.desc(), ExtractionReview.id.desc())
        )
        if status_filter == VersionStatus.REJECTED.value:
            clar_stmt = clar_stmt.where(
                ExtractionReview.review_status == VersionStatus.REJECTED.value
            )
        elif status_filter == "needs_clarification" or not include_reviewed:
            clar_stmt = clar_stmt.where(ExtractionReview.review_status == "needs_clarification")
        else:
            clar_stmt = clar_stmt.where(
                ExtractionReview.review_status.in_(
                    ("needs_clarification", VersionStatus.REJECTED.value)
                )
            )
        if provider_filter is not None:
            clar_stmt = clar_stmt.where(Scholarship.provider == provider_filter)

        clar_rows = [
            (rev, sch)
            for rev, sch in (await db.execute(clar_stmt)).all()
            if _is_versionless_clarification(rev)
        ][:fetch_window]
        if not clar_rows:
            return []

        ret_ids = {
            str(rev.extracted_data["retrieval_id"])
            for rev, _ in clar_rows
            if (rev.extracted_data or {}).get("retrieval_id")
        }
        retrievals_by_id: dict[str, Retrieval] = {}
        if ret_ids:
            ret_stmt = select(Retrieval).where(Retrieval.id.in_(ret_ids))
            for ret in (await db.execute(ret_stmt)).scalars().all():
                retrievals_by_id[ret.id] = ret

        items: list[AdminReviewQueueItem] = []
        for rev, sch in clar_rows:
            ret_id = (rev.extracted_data or {}).get("retrieval_id")
            ret = retrievals_by_id.get(str(ret_id)) if ret_id else None
            items.append(_build_clarification_queue_item(rev, sch, ret))
        return items

    async def list_review_queue(
        self,
        db: AsyncSession,
        *,
        status: VersionStatus | str | None = None,
        provider: str | None = None,
        source_id: str | None = None,
        q: str | None = None,
        include_reviewed: bool = False,
        skip: int = 0,
        limit: int = 100,
    ) -> list[AdminReviewQueueItem]:
        """
        List reviewable ScholarshipVersion records and versionless missing-cycle
        clarifications with full triage filters (pending_review, ai_pending, conflicts,
        deferred, published/approved, rejected, archived, freshness_uncertain,
        deadline_passed, keyword search `q`, and `source_id`).
        """
        raw_status = status.value if isinstance(status, VersionStatus) else status
        status_norm = (
            raw_status.strip().lower()
            if isinstance(raw_status, str) and raw_status.strip()
            else None
        )
        if status_norm == "published":
            status_norm = VersionStatus.APPROVED.value
        elif status_norm == "all":
            status_norm = None
            include_reviewed = True

        provider_filter = provider.strip() if provider and provider.strip() else None
        source_filter = source_id.strip() if source_id and source_id.strip() else None
        query_norm = q.strip().lower() if q and q.strip() else None

        special_triage = status_norm in {
            "pending_review",
            "ai_pending",
            "conflicts",
            "freshness_uncertain",
            "deadline_passed",
        }
        db_status_filter = None if special_triage else status_norm
        effective_include_reviewed = include_reviewed or status_norm in {
            "freshness_uncertain",
            "deadline_passed",
            "conflicts",
            "ai_pending",
        }
        fetch_window = (
            max(skip + limit, 500)
            if (special_triage or source_filter or query_norm)
            else (skip + limit)
        )
        queue_items: list[AdminReviewQueueItem] = []

        if db_status_filter != "needs_clarification":
            queue_items.extend(
                await self._list_version_queue_items(
                    db,
                    status_filter=db_status_filter,
                    provider_filter=provider_filter,
                    include_reviewed=effective_include_reviewed,
                    fetch_window=fetch_window,
                )
            )
        if db_status_filter in (
            None,
            "needs_clarification",
            VersionStatus.REJECTED.value,
        ) and status_norm not in {
            "ai_pending",
            "conflicts",
            "archived",
        }:
            queue_items.extend(
                await self._list_clarification_queue_items(
                    db,
                    status_filter=db_status_filter,
                    provider_filter=provider_filter,
                    include_reviewed=include_reviewed and status_norm is None,
                    fetch_window=fetch_window,
                )
            )

        filtered: list[AdminReviewQueueItem] = []
        for item in queue_items:
            if source_filter and item.source_id != source_filter:
                continue
            if query_norm:
                haystack = " ".join(
                    part
                    for part in (
                        item.title,
                        item.provider,
                        item.application_cycle or "",
                        item.official_portal_url,
                    )
                    if part
                ).lower()
                if query_norm not in haystack:
                    continue
            if status_norm == "pending_review":
                if str(item.review_status) not in {
                    VersionStatus.DRAFT.value,
                    VersionStatus.PENDING.value,
                    "needs_clarification",
                }:
                    continue
            elif status_norm == "ai_pending":
                if item.ai_verification_status != "ai_pending":
                    continue
            elif status_norm == "conflicts":
                if not item.has_conflicts:
                    continue
            elif status_norm == "freshness_uncertain":
                if str(item.freshness) != FreshnessStatus.UNCERTAIN.value:
                    continue
            elif status_norm == "deadline_passed":
                if not (item.deadline_passed or item.is_past_cycle):
                    continue
            filtered.append(item)

        filtered.sort(key=lambda item: (_to_utc(item.created_at), item.id), reverse=True)
        return filtered[skip : skip + limit]

    async def _get_clarification_detail(
        self,
        db: AsyncSession,
        clarification_id: str,
    ) -> AdminReviewDetail:
        clar_row = (
            await db.execute(
                select(ExtractionReview, Scholarship)
                .join(Scholarship, ExtractionReview.scholarship_id == Scholarship.id)
                .where(ExtractionReview.id == clarification_id)
            )
        ).first()
        if clar_row is None or not _is_versionless_clarification(clar_row[0]):
            raise ReviewNotFoundError(f"Review item '{clarification_id}' does not exist.")

        rev, scholarship = clar_row
        data = rev.extracted_data or {}
        ret_id = data.get("retrieval_id")
        retrieval = await retrieval_repository.get_by_id(db, str(ret_id)) if ret_id else None
        queue_item = _build_clarification_queue_item(rev, scholarship, retrieval)
        from app.services.ingestion import resolve_retrieval_source_documents

        raw_extracted = data.get("raw_extracted_data") or data
        extracted_dict = raw_extracted if isinstance(raw_extracted, dict) else {}
        captured_reqs, captured_docs = _parse_clarification_captured_children(
            extracted_dict, clarification_id=clarification_id, created_at=queue_item.created_at
        )
        audit_rows = await audit_log_repository.list_entity_events(
            db, entity_type="extraction_review", entity_id=clarification_id
        )
        return AdminReviewDetail(
            **queue_item.model_dump(),
            description=extracted_dict.get("description"),
            coverage_details=extracted_dict.get("coverage"),
            field_restrictions=(
                extracted_dict.get("field_restrictions")
                if isinstance(extracted_dict.get("field_restrictions"), dict)
                else None
            ),
            study_destinations=(
                extracted_dict.get("study_destinations")
                if isinstance(extracted_dict.get("study_destinations"), list)
                else None
            ),
            raw_extracted_data=extracted_dict or None,
            retrieval_error=retrieval.error if retrieval else None,
            content_hash=retrieval.content_hash if retrieval else None,
            cleaned_snapshot=(
                retrieval.cleaned_snapshot if retrieval else data.get("cleaned_snapshot")
            ),
            source_documents=resolve_retrieval_source_documents(retrieval),
            requirements=captured_reqs,
            required_documents=captured_docs,
            evidence_checks=[],
            clarification_notes=[rev.admin_notes] if rev.admin_notes else [],
            audit_history=[AdminReviewAuditEntry.model_validate(entry) for entry in audit_rows],
        )

    async def get_review_detail(
        self,
        db: AsyncSession,
        version_id: str,
    ) -> AdminReviewDetail:
        """
        Fetch full draft specification (or versionless missing-cycle clarification),
        captured retrieval snapshot, child requirements, documents, evidence checks,
        and audit history within a consistent read snapshot.
        """
        if supports_row_locks(db) and not db.in_transaction():
            await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))

        stmt = (
            select(ScholarshipVersion, Scholarship, Retrieval)
            .join(Scholarship, ScholarshipVersion.scholarship_id == Scholarship.id)
            .outerjoin(Retrieval, ScholarshipVersion.retrieval_id == Retrieval.id)
            .where(ScholarshipVersion.id == version_id)
        )
        row = (await db.execute(stmt)).first()
        if row is None:
            return await self._get_clarification_detail(db, version_id)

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

        from app.services.ingestion import resolve_retrieval_source_documents

        source_documents = resolve_retrieval_source_documents(retrieval)
        checks_by_req = {check.requirement_id: check for check in evidence_checks}
        queue_item = _build_queue_item(version, scholarship, retrieval, evidence_checks)
        docs_by_id = {str(d.get("doc_id")): d for d in source_documents if d.get("doc_id")}
        raw_docs_by_name: dict[str, dict[str, Any]] = {}
        if isinstance(version.raw_extracted_data, dict):
            for raw_doc in version.raw_extracted_data.get("required_documents") or []:
                if isinstance(raw_doc, dict) and raw_doc.get("name"):
                    raw_docs_by_name[str(raw_doc["name"])] = raw_doc

        enriched_docs: list[RequiredDocumentRead] = []
        default_doc = source_documents[0] if len(source_documents) == 1 else None
        for doc in docs:
            doc_read = RequiredDocumentRead.model_validate(doc)
            raw_doc = raw_docs_by_name.get(doc.name) or {}
            src_meta = docs_by_id.get(str(raw_doc.get("source_doc_id") or "")) or default_doc
            if src_meta:
                doc_read = doc_read.model_copy(
                    update={
                        "source_doc_id": src_meta.get("doc_id"),
                        "source_url": src_meta.get("url"),
                        "source_type": src_meta.get("source_type"),
                        "source_doc_hash": src_meta.get("content_hash"),
                    }
                )
            enriched_docs.append(doc_read)

        return AdminReviewDetail(
            **queue_item.model_dump(),
            content_revision=_compute_content_revision(
                version, reqs, docs, await _replacement_ids(db, version)
            ),
            description=version.description,
            cycle_status=version.cycle_status,
            cycle_windows=version.cycle_windows,
            coverage_details=version.coverage_details,
            field_restrictions=version.field_restrictions,
            study_destinations=version.study_destinations,
            approved_universities=version.approved_universities,
            extraction_warnings=version.extraction_warnings,
            raw_extracted_data=version.raw_extracted_data,
            retrieval_error=retrieval.error if retrieval else None,
            content_hash=retrieval.content_hash if retrieval else None,
            cleaned_snapshot=retrieval.cleaned_snapshot if retrieval else None,
            source_documents=source_documents,
            requirement_verifications=[
                _verification_insight(
                    req,
                    checks_by_req.get(req.id),
                    retrieval.cleaned_snapshot if retrieval else None,
                    source_documents=source_documents,
                    retrieval=retrieval,
                )
                for req in reqs
            ],
            requirements=[RequirementRead.model_validate(req) for req in reqs],
            required_documents=enriched_docs,
            evidence_checks=[
                EvidenceCheckRead.model_validate(
                    {
                        **{key: getattr(ev, key) for key in EvidenceCheckRead.model_fields},
                        "jev_label": normalize_evidence_label(ev.jev_label),
                    }
                )
                for ev in evidence_checks
            ],
            clarification_notes=clarification_notes,
            audit_history=[AdminReviewAuditEntry.model_validate(entry) for entry in audit_rows],
        )

    async def _editable_version(self, db, version_id, expected_status=None, *, lock=True):
        stmt = (
            select(ScholarshipVersion)
            .where(ScholarshipVersion.id == version_id)
            .execution_options(populate_existing=True)
        )
        if lock:
            stmt = with_row_lock(stmt, db)
        if lock and not supports_row_locks(db):
            await db.execute(
                update(ScholarshipVersion)
                .where(ScholarshipVersion.id == version_id)
                .values(version_number=ScholarshipVersion.version_number)
            )
        version = await db.scalar(stmt)
        if version is None:
            clarification = await db.get(ExtractionReview, version_id)
            if clarification and _is_versionless_clarification(clarification):
                raise StaleReviewDecisionError(
                    "A versionless clarification cannot be edited or verified."
                )
            raise ReviewNotFoundError(f"Unknown scholarship version '{version_id}'.")
        if lock:
            await db.scalar(
                with_row_lock(
                    select(Scholarship.id).where(Scholarship.id == version.scholarship_id), db
                )
            )
        if version.status in _TERMINAL_STATUSES or (
            expected_status and version.status != expected_status.value
        ):
            raise StaleReviewDecisionError(f"Version is currently '{version.status}'.")
        if await db.scalar(
            select(ScholarshipVersion.id)
            .where(
                ScholarshipVersion.scholarship_id == version.scholarship_id,
                ScholarshipVersion.application_cycle == version.application_cycle,
                ScholarshipVersion.version_number > version.version_number,
                ScholarshipVersion.status == VersionStatus.APPROVED.value,
            )
            .limit(1)
        ):
            raise StaleReviewDecisionError("A newer approved version supersedes this draft.")
        return version

    async def _sync_children(self, db, version_id, model, items):
        existing = {
            row.id: row
            for row in await db.scalars(
                select(model).where(model.scholarship_version_id == version_id)
            )
        }
        stale = set()
        for item in items:
            values = item.model_dump(mode="json", exclude={"id", "source_doc_id"})
            row = existing.pop(item.id, None)
            if row is None:
                prefix = "req" if model is Requirement else "doc"
                db.add(
                    model(
                        id=f"{prefix}_{uuid.uuid4().hex[:12]}",
                        scholarship_version_id=version_id,
                        **values,
                    )
                )
                continue
            if model is Requirement and any(
                getattr(row, k) != values[k]
                or (k == "value" and type(row.value) is not type(values[k]))
                for k in (
                    "type",
                    "operator",
                    "value",
                    "is_mandatory",
                    "is_subjective",
                    "source_excerpt",
                    "study_level_scope",
                )
            ):
                stale.add(row.id)
            for key, value in values.items():
                setattr(row, key, value)
        if model is Requirement and (stale or existing):
            await db.execute(
                delete(EvidenceCheck).where(
                    EvidenceCheck.scholarship_version_id == version_id,
                    EvidenceCheck.requirement_id.in_(stale.union(existing)),
                )
            )
        for row in existing.values():
            await db.delete(row)

    async def _attach_uploaded_documents_to_version(
        self,
        db: AsyncSession,
        *,
        scholarship: Scholarship | None,
        version: ScholarshipVersion,
        attached_documents: Sequence[AdminAttachedSourceDocument],
    ) -> None:
        """Create an immutable combined Retrieval linking uploaded files for evidence checks."""
        if not attached_documents:
            return
        if scholarship is None or not scholarship.source_id:
            raise ValueError(
                "Cannot attach an uploaded brochure because this scholarship is not linked "
                "to an official source."
            )
        from app.services.ingestion import compute_content_hash, resolve_retrieval_source_documents

        existing_ret = (
            await retrieval_repository.get_by_id(db, version.retrieval_id)
            if version.retrieval_id
            else None
        )
        existing_docs = (
            list(resolve_retrieval_source_documents(existing_ret))
            if existing_ret is not None
            else []
        )
        seen_hashes = {doc.get("content_hash") for doc in existing_docs if doc.get("content_hash")}
        existing_text = (existing_ret.cleaned_snapshot or "").strip() if existing_ret else ""
        if existing_text and not existing_docs:
            existing_docs = [
                {
                    "doc_id": "doc_main",
                    "source_type": "main_html",
                    "url": existing_ret.url if existing_ret else scholarship.official_portal_url,
                    "title": scholarship.title,
                    "content_hash": existing_ret.content_hash if existing_ret else None,
                    "char_start": 0,
                    "char_end": len(existing_text),
                    "warnings": [],
                }
            ]

        combined_text = existing_text
        updated_docs = list(existing_docs)
        added_any = False
        for attached_document in attached_documents:
            uploaded_text = attached_document.cleaned_text.strip()
            verified_hash = compute_content_hash(uploaded_text)
            if attached_document.content_hash != verified_hash:
                raise ValueError(
                    f"Uploaded document '{attached_document.filename}' failed integrity check "
                    "(content_hash does not match extracted text)."
                )
            if verified_hash in seen_hashes:
                continue
            seen_hashes.add(verified_hash)
            if combined_text:
                separator = "\n\n---\n\n"
                char_start = len(combined_text) + len(separator)
                combined_text = f"{combined_text}{separator}{uploaded_text}"
            else:
                char_start = 0
                combined_text = uploaded_text
            updated_docs.append(
                {
                    "doc_id": f"doc_upload_{verified_hash[:8]}",
                    "source_type": attached_document.source_type,
                    "url": existing_ret.url if existing_ret else scholarship.official_portal_url,
                    "title": attached_document.filename,
                    "http_status": 200,
                    "content_hash": verified_hash,
                    "char_start": char_start,
                    "char_end": char_start + len(uploaded_text),
                    "warnings": [],
                }
            )
            added_any = True

        if not added_any:
            return

        new_ret = Retrieval(
            id=f"ret_{uuid.uuid4().hex[:12]}",
            source_id=scholarship.source_id,
            url=existing_ret.url if existing_ret else scholarship.official_portal_url,
            status=RetrievalStatus.SUCCESS.value,
            outcome=CrawlOutcome.SUCCESS_WITH_ITEMS.value,
            retrieval_origin="admin_file_upload",
            http_status_code=200,
            content_hash=compute_content_hash(combined_text),
            cleaned_snapshot=combined_text,
            source_documents=updated_docs,
            retrieved_at=datetime.now(UTC),
        )
        db.add(new_ret)
        await db.flush()
        version.retrieval_id = new_ret.id

    async def update_draft(
        self,
        db: AsyncSession,
        *,
        version_id: str,
        admin_id: str,
        payload: AdminReviewDraftUpdateRequest,
    ) -> AdminReviewDetail:
        try:
            version = await self._editable_version(db, version_id, payload.expected_status)
            await _check_revision(
                db,
                version,
                payload.expected_revision,
                await _replacement_ids(db, version),
            )
            if payload.application_cycle and payload.application_cycle != version.application_cycle:
                if await db.scalar(
                    select(ScholarshipVersion.id).where(
                        ScholarshipVersion.scholarship_id == version.scholarship_id,
                        ScholarshipVersion.application_cycle == payload.application_cycle,
                        (ScholarshipVersion.version_number == version.version_number)
                        | (
                            (ScholarshipVersion.version_number > version.version_number)
                            & (ScholarshipVersion.status == VersionStatus.APPROVED.value)
                        ),
                        ScholarshipVersion.id != version_id,
                    )
                ):
                    raise StaleReviewDecisionError(
                        "This cycle has a conflicting or newer approved version."
                    )
            updates = payload.model_dump(
                exclude_none=True,
                exclude={
                    "clear_deadline",
                    "attached_document",
                    "attached_documents",
                    "notes",
                    "expected_status",
                    "expected_revision",
                    "requirements",
                    "required_documents",
                },
            )
            if payload.clear_deadline:
                updates["deadline"] = None
            attachments = payload.resolved_attached_documents()
            sections = set(updates) | {
                k for k in ("requirements", "required_documents") if getattr(payload, k) is not None
            }
            if attachments:
                sections.add("retrieval_id")
            before = (await self.get_review_detail(db, version_id)).model_dump(
                mode="json", include=sections
            )
            for key, value in updates.items():
                setattr(version, key, value)
            if attachments:
                scholarship = await db.get(Scholarship, version.scholarship_id)
                await self._attach_uploaded_documents_to_version(
                    db,
                    scholarship=scholarship,
                    version=version,
                    attached_documents=attachments,
                )
            for model, items in (
                (Requirement, payload.requirements),
                (RequiredDocument, payload.required_documents),
            ):
                if items is not None:
                    await self._sync_children(db, version_id, model, items)
            await db.flush()
            after = (await self.get_review_detail(db, version_id)).model_dump(
                mode="json", include=sections
            )
            await audit_log_repository.record_event(
                db,
                actor_id=admin_id,
                action="version_corrected",
                entity_type="scholarship_version",
                entity_id=version_id,
                changes={"before": before, "after": after, "notes": payload.notes},
                commit=False,
            )
            await db.commit()
        except Exception:
            await db.rollback()
            raise
        return await self.get_review_detail(db, version_id)

    async def reverify_version(
        self, db: AsyncSession, *, version_id: str, admin_id: str
    ) -> AdminReviewDetail:
        from app.services.evidence_verification import evidence_verification_service

        try:
            await self._editable_version(db, version_id, lock=False)
            await evidence_verification_service.verify_version(
                db, version_id, audit_admin_id=admin_id, require_editable=True
            )
        except Exception:
            await db.rollback()
            raise
        return await self.get_review_detail(db, version_id)

    async def apply_decision(
        self,
        db: AsyncSession,
        *,
        version_id: str,
        admin_id: str,
        decision: AdminReviewDecision,
        notes: str | None = None,
        acknowledge_conflicts: bool = False,
        allow_past_deadline_publish: bool = False,
        override_reason: str | None = None,
        expected_status: VersionStatus | None = None,
        expected_revision: str | None = None,
        ip_address: str | None = None,
    ) -> AdminReviewDecisionResponse:
        """
        Atomically transition a ScholarshipVersion (`approve`, `reject`, or `defer`)
        and record an immutable AuditLog entry in the same transaction.
        Prevents stale, superseded, or conflicting concurrent admin decisions via
        row-level locking and conditional status updates.
        """
        decision_enum = AdminReviewDecision(decision)
        try:
            if not supports_row_locks(db):
                # Acquire write lock upfront on SQLite to avoid snapshot-upgrade deadlocks
                await db.execute(
                    update(ScholarshipVersion)
                    .where(ScholarshipVersion.id == version_id)
                    .values(version_number=ScholarshipVersion.version_number)
                )

            ver_stmt = with_row_lock(
                select(ScholarshipVersion).where(ScholarshipVersion.id == version_id),
                db,
            )
            version = (
                (await db.execute(ver_stmt.execution_options(populate_existing=True)))
                .scalars()
                .first()
            )
            if version is None:
                clarification = await db.get(ExtractionReview, version_id)
                if clarification is not None and _is_versionless_clarification(clarification):
                    raise StaleReviewDecisionError(
                        "Missing-cycle clarification items require an application cycle "
                        "version before review decision."
                    )
                raise ReviewNotFoundError(f"Scholarship version '{version_id}' does not exist.")

            # Consistent lock order: ScholarshipVersion -> parent Scholarship, held through commit
            scholarship_stmt = with_row_lock(
                select(Scholarship).where(Scholarship.id == version.scholarship_id),
                db,
            )
            scholarship = (await db.execute(scholarship_stmt)).scalars().first()

            # Bind the decision to the live baseline under the scholarship lock.
            replacement_ids = await _replacement_ids(db, version)
            await _check_revision(db, version, expected_revision, replacement_ids)
            previous_live = await retrieval_repository.get_latest_approved_version(
                db, version.scholarship_id
            )
            previous_live_id = previous_live.id if previous_live else None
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

            if target_status == VersionStatus.APPROVED:
                if expected_revision is None and version.parent_version_id:
                    # Legacy clients may omit the revision. Never silently retire a
                    # publication that was absent when the working copy was created.
                    clone_event = await db.scalar(
                        select(AuditLog.changes).where(
                            AuditLog.entity_type == "scholarship_version",
                            AuditLog.entity_id == version.id,
                            AuditLog.action == "version_cloned_to_draft",
                        )
                    )
                    if (
                        clone_event
                        and clone_event.get("replacement_ids", [version.parent_version_id])
                        != replacement_ids
                    ):
                        raise StaleReviewDecisionError(
                            "The publication changed. Refresh and review before approving."
                        )
                # Publish Gate Hard Blocker 1: Explicitly closed-only cycle
                if version.cycle_status == CycleStatus.CLOSED.value:
                    raise StaleReviewDecisionError(
                        "Cannot publish: scholarship application cycle is marked CLOSED."
                    )

                # Publish Gate Hard Blocker 2: Un-overridden contradicted evidence checks
                ver_checks = (
                    await db.scalars(
                        select(EvidenceCheck).where(
                            EvidenceCheck.scholarship_version_id == version_id
                        )
                    )
                ).all()
                unoverridden_contradictions = [
                    ev
                    for ev in ver_checks
                    if normalize_evidence_label(ev.jev_label) == EvidenceLabel.CONTRADICTED
                    and not (ev.admin_verdict and ev.admin_notes and ev.admin_notes.strip())
                ]
                if unoverridden_contradictions:
                    raise StaleReviewDecisionError(
                        f"Cannot publish: {len(unoverridden_contradictions)} contradicted "
                        "evidence check(s) require explicit admin override (verdict and notes) "
                        "or draft correction before approval."
                    )

                # Publish Gate Hard Blocker 3: Empty extraction (0 requirements, 0 docs, 0 coverage)
                if version.raw_extracted_data is not None or version.cycle_status is not None:
                    has_req = (
                        await db.scalar(
                            select(Requirement.id)
                            .where(Requirement.scholarship_version_id == version_id)
                            .limit(1)
                        )
                        is not None
                    )
                    has_doc = (
                        await db.scalar(
                            select(RequiredDocument.id)
                            .where(RequiredDocument.scholarship_version_id == version_id)
                            .limit(1)
                        )
                        is not None
                    )
                    if not has_req and not has_doc and not version.coverage_details:
                        raise StaleReviewDecisionError(
                            "Cannot publish an empty extraction with zero requirements, "
                            "required documents, and coverage details."
                        )

                # Publish Gate Hard Blocker 4: Unresolved cross-source conflicts
                cross_source_conflicts = [
                    w
                    for w in (version.extraction_warnings or [])
                    if isinstance(w, dict) and w.get("code") == "CROSS_SOURCE_CONFLICT"
                ]
                if cross_source_conflicts and not (
                    acknowledge_conflicts and notes and notes.strip()
                ):
                    raise StaleReviewDecisionError(
                        f"Cannot publish: {len(cross_source_conflicts)} unresolved "
                        "CROSS_SOURCE_CONFLICT warning(s) require explicit conflict "
                        "acknowledgment (acknowledge_conflicts=true) and review notes "
                        "before approval."
                    )

                # Publish Gate Hard Blocker 5: Past-deadline / past-cycle guard
                eff_candidate = (
                    compute_effective_deadline_status(scholarship, version, now=datetime.now(UTC))
                    if scholarship is not None
                    else None
                )
                is_past_guarded = bool(
                    eff_candidate is not None
                    and (eff_candidate.deadline_passed or eff_candidate.is_past_cycle)
                )
                if is_past_guarded and not (
                    allow_past_deadline_publish and override_reason and override_reason.strip()
                ):
                    raise StaleReviewDecisionError(
                        "Cannot publish: scholarship deadline has passed or belongs to a past "
                        "cycle. Confirm allow_past_deadline_publish=true with a non-empty "
                        "override_reason to publish explicitly as closed/historical."
                    )

                newer_approved_stmt = (
                    select(ScholarshipVersion.id)
                    .where(
                        ScholarshipVersion.scholarship_id == version.scholarship_id,
                        ScholarshipVersion.application_cycle == version.application_cycle,
                        ScholarshipVersion.version_number > version.version_number,
                        ScholarshipVersion.status == VersionStatus.APPROVED.value,
                    )
                    .limit(1)
                )
                if (await db.execute(newer_approved_stmt)).scalars().first() is not None:
                    raise StaleReviewDecisionError(
                        f"Version '{version_id}' is superseded by a newer approved version "
                        f"for cycle '{version.application_cycle}'."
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

            superseded_ids: list[str] = []
            if target_status == VersionStatus.APPROVED:
                superseded_ids = replacement_ids
                if superseded_ids:
                    await db.execute(
                        update(ScholarshipVersion)
                        .where(ScholarshipVersion.id.in_(superseded_ids))
                        .values(
                            status=VersionStatus.ARCHIVED.value,
                            approved_at=func.coalesce(
                                ScholarshipVersion.approved_at,
                                ScholarshipVersion.created_at,
                            ),
                        )
                    )

            if target_status == VersionStatus.APPROVED and scholarship is not None:
                latest_approved = await retrieval_repository.get_latest_approved_version(
                    db, scholarship.id
                )
                if latest_approved is None or latest_approved.id == version.id:
                    eff_approved = compute_effective_deadline_status(
                        scholarship, version, now=decided_at
                    )
                    scholarship.title = version.title
                    scholarship.deadline = version.deadline
                    scholarship.deadline_type = eff_approved.deadline_type.value
                    if allow_past_deadline_publish and (
                        eff_approved.deadline_passed or eff_approved.is_past_cycle
                    ):
                        scholarship.application_status = ApplicationStatus.CLOSED.value
                        scholarship.status = "closed"
                        if eff_approved.is_past_cycle:
                            scholarship.record_origin = RecordOrigin.HISTORICAL.value
                    else:
                        scholarship.application_status = eff_approved.application_status.value
                scholarship.last_reviewed_at = decided_at
                scholarship.last_reviewed_by = admin_id
                retrieval = (
                    await retrieval_repository.get_by_id(db, version.retrieval_id)
                    if version.retrieval_id
                    else None
                )
                if (
                    retrieval is not None
                    and retrieval.status == RetrievalStatus.SUCCESS.value
                    and retrieval.retrieval_origin != "admin_file_upload"
                    and not await retrieval_repository.has_newer_failed_retrieval(
                        db,
                        scholarship=scholarship,
                        verified_at=retrieval.retrieved_at,
                        reference_url=retrieval.url,
                    )
                ):
                    verified_at_utc = _to_utc(retrieval.retrieved_at)
                    if scholarship.last_verified_at is None or verified_at_utc >= _to_utc(
                        scholarship.last_verified_at
                    ):
                        scholarship.freshness = FreshnessStatus.FRESH.value
                        scholarship.last_verified_at = verified_at_utc
                        scholarship.last_successful_check_at = verified_at_utc
                        scholarship.last_attempted_check_at = verified_at_utc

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
                    "acknowledge_conflicts": acknowledge_conflicts,
                    "allow_past_deadline_publish": allow_past_deadline_publish,
                    "override_reason": override_reason,
                    "previous_live_version_id": previous_live_id,
                    "superseded_version_ids": superseded_ids,
                },
                ip_address=ip_address,
                timestamp=decided_at,
                commit=False,
            )
            await db.flush()
            response = AdminReviewDecisionResponse(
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
            await db.commit()
            db.expire(version)
            return response
        except Exception:
            await db.rollback()
            raise

    async def override_evidence_check(
        self,
        db: AsyncSession,
        *,
        version_id: str,
        check_id: str,
        admin_id: str,
        admin_verdict: EvidenceLabel,
        admin_notes: str,
        ip_address: str | None = None,
    ) -> AdminReviewDetail:
        """Record an explicit administrator verdict + mandatory notes on an EvidenceCheck."""
        clean_notes = admin_notes.strip()
        if len(clean_notes) < 3:
            raise ValueError("admin_notes must contain at least 3 non-whitespace characters.")

        await self._editable_version(db, version_id, lock=False)
        check = await db.scalar(
            select(EvidenceCheck).where(
                EvidenceCheck.id == check_id,
                EvidenceCheck.scholarship_version_id == version_id,
            )
        )
        if check is None:
            raise ReviewNotFoundError(
                f"Evidence check '{check_id}' not found on version '{version_id}'."
            )

        previous_verdict = check.admin_verdict
        previous_notes = check.admin_notes
        check.admin_verdict = admin_verdict.value
        check.admin_notes = clean_notes

        await audit_log_repository.record_event(
            db,
            actor_id=admin_id,
            action="evidence_check_overridden",
            entity_type="scholarship_version",
            entity_id=version_id,
            changes={
                "check_id": check_id,
                "requirement_id": check.requirement_id,
                "jev_label": check.jev_label,
                "previous_admin_verdict": previous_verdict,
                "new_admin_verdict": admin_verdict.value,
                "previous_admin_notes": previous_notes,
                "new_admin_notes": clean_notes,
            },
            ip_address=ip_address,
            commit=False,
        )
        await db.commit()
        return await self.get_review_detail(db, version_id)

    async def clone_published_to_draft(
        self,
        db: AsyncSession,
        *,
        version_id: str,
        admin_id: str,
        notes: str | None = None,
        action_name: str = "version_cloned_to_draft",
        ip_address: str | None = None,
    ) -> AdminReviewDetail:
        """Resume a personal editable clone or create a new draft from published content."""
        source_ver = await db.get(ScholarshipVersion, version_id)
        if source_ver is None:
            raise ReviewNotFoundError(f"Scholarship version '{version_id}' does not exist.")
        if source_ver.status not in {VersionStatus.APPROVED.value, VersionStatus.ARCHIVED.value}:
            raise StaleReviewDecisionError(
                f"Version '{version_id}' is '{source_ver.status}'; only approved or archived "
                "versions need copy-on-write cloning."
            )

        if action_name == "version_cloned_to_draft":
            existing_draft = await db.scalar(
                select(ScholarshipVersion)
                .join(AuditLog, AuditLog.entity_id == ScholarshipVersion.id)
                .where(
                    AuditLog.entity_type == "scholarship_version",
                    AuditLog.action == action_name,
                    AuditLog.actor_id == admin_id,
                    ScholarshipVersion.scholarship_id == source_ver.scholarship_id,
                    ScholarshipVersion.parent_version_id == version_id,
                    ScholarshipVersion.status == VersionStatus.DRAFT.value,
                )
                .order_by(ScholarshipVersion.version_number.desc())
                .limit(1)
            )
            if existing_draft is not None:
                try:
                    await self._editable_version(db, existing_draft.id, VersionStatus.DRAFT)
                except StaleReviewDecisionError:
                    pass  # A newer publication requires a fresh working copy.
                else:
                    return await self.get_review_detail(db, existing_draft.id)

        cloned = await retrieval_repository.clone_version_to_draft(db, source_version_id=version_id)
        await audit_log_repository.record_event(
            db,
            actor_id=admin_id,
            action=action_name,
            entity_type="scholarship_version",
            entity_id=cloned.id,
            changes={
                "source_version_id": version_id,
                "new_draft_version_id": cloned.id,
                "replacement_ids": await _replacement_ids(db, cloned),
                "application_cycle": cloned.application_cycle,
                "version_number": cloned.version_number,
                "notes": notes,
            },
            ip_address=ip_address,
            commit=False,
        )
        await db.commit()
        return await self.get_review_detail(db, cloned.id)

    async def archive_version(
        self,
        db: AsyncSession,
        *,
        version_id: str,
        admin_id: str,
        notes: str | None = None,
        ip_address: str | None = None,
    ) -> AdminReviewDetail:
        """Archive a version without deleting history; close scholarship if no live version."""
        version = await db.get(ScholarshipVersion, version_id)
        if version is None:
            raise ReviewNotFoundError(f"Scholarship version '{version_id}' does not exist.")
        if version.status == VersionStatus.ARCHIVED.value:
            raise StaleReviewDecisionError(f"Version '{version_id}' is already archived.")

        previous_status = version.status
        now = datetime.now(UTC)
        await db.execute(
            update(ScholarshipVersion)
            .where(ScholarshipVersion.id == version_id)
            .values(status=VersionStatus.ARCHIVED.value)
        )

        scholarship = await db.get(Scholarship, version.scholarship_id)
        if scholarship is not None:
            remaining_approved = await retrieval_repository.get_latest_approved_version(
                db, scholarship.id
            )
            if remaining_approved is None or remaining_approved.id == version_id:
                scholarship.application_status = ApplicationStatus.CLOSED.value
                scholarship.status = "closed"
                scholarship.last_reviewed_at = now
                scholarship.last_reviewed_by = admin_id

        await audit_log_repository.record_event(
            db,
            actor_id=admin_id,
            action="review_archived",
            entity_type="scholarship_version",
            entity_id=version_id,
            changes={
                "scholarship_id": version.scholarship_id,
                "previous_status": previous_status,
                "new_status": VersionStatus.ARCHIVED.value,
                "notes": notes,
            },
            ip_address=ip_address,
            timestamp=now,
            commit=False,
        )
        await db.commit()
        db.expire(version)
        return await self.get_review_detail(db, version_id)

    async def list_scholarship_versions(
        self, db: AsyncSession, scholarship_id: str
    ) -> list[AdminVersionHistoryItem]:
        rows = list(
            (
                await db.scalars(
                    select(ScholarshipVersion)
                    .where(ScholarshipVersion.scholarship_id == scholarship_id)
                    .order_by(
                        ScholarshipVersion.created_at.desc(),
                        ScholarshipVersion.version_number.desc(),
                    )
                )
            ).all()
        )
        return [
            AdminVersionHistoryItem(
                version_id=v.id,
                scholarship_id=v.scholarship_id,
                application_cycle=v.application_cycle,
                version_number=v.version_number,
                title=v.title,
                status=VersionStatus(v.status),
                ai_verification_status=v.ai_verification_status or "verified",
                deadline=v.deadline,
                approved_by=v.approved_by,
                approved_at=v.approved_at,
                parent_version_id=v.parent_version_id,
                created_at=v.created_at,
            )
            for v in rows
        ]

    async def get_version_diff(self, db: AsyncSession, version_id: str) -> AdminVersionDiffRead:
        """Compare candidate version against latest published version (or parent_version_id)."""
        candidate = await db.get(ScholarshipVersion, version_id)
        if candidate is None:
            raise ReviewNotFoundError(f"Scholarship version '{version_id}' does not exist.")

        baseline = await db.scalar(
            select(ScholarshipVersion)
            .where(
                ScholarshipVersion.scholarship_id == candidate.scholarship_id,
                ScholarshipVersion.id != candidate.id,
                ScholarshipVersion.status == VersionStatus.APPROVED.value,
            )
            .order_by(
                ScholarshipVersion.approved_at.desc(),
                ScholarshipVersion.version_number.desc(),
            )
            .limit(1)
        )
        if baseline is None and candidate.parent_version_id:
            baseline = await db.get(ScholarshipVersion, candidate.parent_version_id)

        cand_reqs = list(
            (
                await db.scalars(
                    select(Requirement).where(Requirement.scholarship_version_id == candidate.id)
                )
            ).all()
        )
        cand_docs = list(
            (
                await db.scalars(
                    select(RequiredDocument).where(
                        RequiredDocument.scholarship_version_id == candidate.id
                    )
                )
            ).all()
        )
        base_reqs = (
            list(
                (
                    await db.scalars(
                        select(Requirement).where(Requirement.scholarship_version_id == baseline.id)
                    )
                ).all()
            )
            if baseline is not None
            else []
        )
        base_docs = (
            list(
                (
                    await db.scalars(
                        select(RequiredDocument).where(
                            RequiredDocument.scholarship_version_id == baseline.id
                        )
                    )
                ).all()
            )
            if baseline is not None
            else []
        )

        field_changes: list[AdminVersionDiffFieldChange] = []
        if baseline is not None:
            compare_fields = (
                ("title", baseline.title, candidate.title),
                ("application_cycle", baseline.application_cycle, candidate.application_cycle),
                (
                    "deadline",
                    baseline.deadline.isoformat() if baseline.deadline else None,
                    candidate.deadline.isoformat() if candidate.deadline else None,
                ),
                ("deadline_type", baseline.deadline_type, candidate.deadline_type),
                ("description", baseline.description, candidate.description),
                ("coverage_details", baseline.coverage_details, candidate.coverage_details),
                ("field_restrictions", baseline.field_restrictions, candidate.field_restrictions),
            )
            for fname, before_val, after_val in compare_fields:
                if before_val != after_val:
                    field_changes.append(
                        AdminVersionDiffFieldChange(field=fname, before=before_val, after=after_val)
                    )

        def _req_sig(r: Requirement) -> tuple[str, tuple[str, ...]]:
            scope = tuple(sorted(r.study_level_scope or []))
            return (r.type, scope)

        def _req_dict(r: Requirement) -> dict[str, Any]:
            return {
                "type": r.type,
                "operator": r.operator,
                "value": r.value,
                "is_mandatory": r.is_mandatory,
                "is_subjective": r.is_subjective,
                "study_level_scope": r.study_level_scope,
                "source_excerpt": r.source_excerpt,
            }

        base_req_map = {_req_sig(r): _req_dict(r) for r in base_reqs}
        cand_req_map = {_req_sig(r): _req_dict(r) for r in cand_reqs}
        reqs_added = [cand_req_map[k] for k in sorted(cand_req_map.keys() - base_req_map.keys())]
        reqs_removed = [base_req_map[k] for k in sorted(base_req_map.keys() - cand_req_map.keys())]
        reqs_changed = [
            {"before": base_req_map[k], "after": cand_req_map[k]}
            for k in sorted(base_req_map.keys() & cand_req_map.keys())
            if base_req_map[k] != cand_req_map[k]
        ]

        def _doc_dict(d: RequiredDocument) -> dict[str, Any]:
            return {
                "name": d.name,
                "is_mandatory": d.is_mandatory,
                "format_instructions": d.format_instructions,
                "study_level_scope": d.study_level_scope,
            }

        base_doc_map = {d.name.strip().lower(): _doc_dict(d) for d in base_docs}
        cand_doc_map = {d.name.strip().lower(): _doc_dict(d) for d in cand_docs}
        docs_added = [cand_doc_map[k] for k in sorted(cand_doc_map.keys() - base_doc_map.keys())]
        docs_removed = [base_doc_map[k] for k in sorted(base_doc_map.keys() - cand_doc_map.keys())]
        docs_changed = [
            {"before": base_doc_map[k], "after": cand_doc_map[k]}
            for k in sorted(base_doc_map.keys() & cand_doc_map.keys())
            if base_doc_map[k] != cand_doc_map[k]
        ]

        conflict_warnings = [
            w
            for w in (candidate.extraction_warnings or [])
            if isinstance(w, dict)
            and w.get("code") in {"CROSS_SOURCE_CONFLICT", "CROSS_PORTAL_DUPLICATE"}
        ]

        return AdminVersionDiffRead(
            candidate_version_id=candidate.id,
            scholarship_id=candidate.scholarship_id,
            baseline_version_id=baseline.id if baseline else None,
            baseline_cycle=baseline.application_cycle if baseline else None,
            baseline_version_number=baseline.version_number if baseline else None,
            field_changes=field_changes,
            requirements_added=reqs_added,
            requirements_removed=reqs_removed,
            requirements_changed=reqs_changed,
            documents_added=docs_added,
            documents_removed=docs_removed,
            documents_changed=docs_changed,
            conflict_warnings=conflict_warnings,
        )

    async def dismiss_clarification(
        self,
        db: AsyncSession,
        *,
        clarification_id: str,
        admin_id: str,
        notes: str | None = None,
        ip_address: str | None = None,
    ) -> dict[str, Any]:
        """Resolve or dismiss a versionless missing-cycle clarification item with audit logging."""
        clarification = await db.get(ExtractionReview, clarification_id)
        if clarification is None or not _is_versionless_clarification(clarification):
            raise ReviewNotFoundError(
                f"Versionless clarification '{clarification_id}' does not exist."
            )
        if clarification.review_status != "needs_clarification":
            raise StaleReviewDecisionError(
                f"Clarification '{clarification_id}' is already '{clarification.review_status}'."
            )
        decided_at = datetime.now(UTC)
        previous_status = clarification.review_status
        cleaned_notes = (notes or "Dismissed by administrator").strip()
        try:
            result = await db.execute(
                update(ExtractionReview)
                .where(
                    ExtractionReview.id == clarification_id,
                    ExtractionReview.review_status == "needs_clarification",
                )
                .values(
                    review_status="rejected",
                    reviewed_by=admin_id,
                    reviewed_at=decided_at,
                    admin_notes=cleaned_notes,
                )
            )
            if result.rowcount != 1:
                raise StaleReviewDecisionError(
                    f"Clarification '{clarification_id}' was already resolved by another request."
                )
            audit_entry = await audit_log_repository.record_event(
                db,
                actor_id=admin_id,
                action="admin_dismiss_clarification",
                entity_type="extraction_review",
                entity_id=clarification_id,
                changes={
                    "previous_status": previous_status,
                    "new_status": "rejected",
                    "notes": cleaned_notes,
                },
                ip_address=ip_address,
                timestamp=decided_at,
                commit=False,
            )
            await db.commit()
            db.expire(clarification)
            return {
                "clarification_id": clarification_id,
                "previous_status": previous_status,
                "review_status": "rejected",
                "audit_log_id": audit_entry.id,
                "decided_at": decided_at.isoformat(),
                "notes": cleaned_notes,
            }
        except Exception:
            await db.rollback()
            raise

    async def promote_clarification_to_draft(
        self,
        db: AsyncSession,
        *,
        clarification_id: str,
        admin_id: str,
        payload: AdminClarificationPromoteRequest,
        ip_address: str | None = None,
    ) -> AdminReviewDetail:
        """Resolve a clarification atomically by creating an unpublished version."""
        clarification = await db.get(ExtractionReview, clarification_id)
        if clarification is None:
            raise ReviewNotFoundError(f"Unknown clarification '{clarification_id}'.")
        if clarification.review_status == "resolved" and (clarification.extracted_data or {}).get(
            "promoted_version_id"
        ):
            raise StaleReviewDecisionError("Clarification has already been promoted.")
        if not _is_versionless_clarification(clarification):
            raise ReviewNotFoundError(f"Unknown versionless clarification '{clarification_id}'.")
        if clarification.review_status != "needs_clarification":
            raise StaleReviewDecisionError(
                f"Clarification is already '{clarification.review_status}'."
            )
        scholarship = await db.get(Scholarship, clarification.scholarship_id)
        if scholarship is None:
            raise ReviewNotFoundError(f"Unknown scholarship '{clarification.scholarship_id}'.")

        try:
            claimed = await db.execute(
                update(ExtractionReview)
                .where(
                    ExtractionReview.id == clarification_id,
                    ExtractionReview.review_status == "needs_clarification",
                )
                .values(review_status="resolved")
            )
            if claimed.rowcount != 1:
                raise StaleReviewDecisionError("Clarification was already resolved.")

            data = dict(clarification.extracted_data or {})
            raw = data.get("raw_extracted_data")
            raw = raw if isinstance(raw, dict) else {}
            retrieval_id = data.get("retrieval_id")
            retrieval = (
                await retrieval_repository.get_by_id(db, str(retrieval_id))
                if retrieval_id
                else None
            )
            if (
                retrieval is not None
                and scholarship.source_id is not None
                and retrieval.source_id != scholarship.source_id
            ):
                retrieval = None
            resolved_description = (
                payload.description
                if "description" in payload.model_fields_set
                else raw.get("description")
            )
            resolved_deadline = (
                None
                if payload.clear_deadline
                else (
                    payload.deadline
                    or _parse_optional_iso_dt(data.get("deadline"))
                    or _parse_optional_iso_dt(raw.get("deadline"))
                    or scholarship.deadline
                )
            )
            fallback_raw_data = {k: v for k, v in data.items() if k != "cleaned_snapshot"}
            version = await retrieval_repository.create_next_version(
                db,
                scholarship_id=scholarship.id,
                retrieval_id=retrieval.id if retrieval else None,
                application_cycle=payload.application_cycle,
                cycle_status=(
                    CycleStatus.CLOSED.value
                    if raw.get("cycle_status") == CycleStatus.CLOSED.value
                    else None
                ),
                title=payload.title or data.get("title") or scholarship.title,
                description=resolved_description,
                coverage_details=(
                    payload.coverage_details.model_dump(mode="json", exclude_none=True)
                    if payload.coverage_details is not None
                    else raw.get("coverage")
                    if isinstance(raw.get("coverage"), dict)
                    else None
                ),
                field_restrictions=(
                    payload.field_restrictions.model_dump(mode="json")
                    if payload.field_restrictions is not None
                    else raw.get("field_restrictions")
                    if isinstance(raw.get("field_restrictions"), dict)
                    else None
                ),
                study_destinations=(
                    list(payload.study_destinations)
                    if payload.study_destinations is not None
                    else raw.get("study_destinations")
                    if isinstance(raw.get("study_destinations"), list)
                    else None
                ),
                extraction_warnings=(
                    raw.get("extraction_warnings")
                    if isinstance(raw.get("extraction_warnings"), list)
                    else None
                ),
                deadline=resolved_deadline,
                deadline_type=payload.deadline_type,
                raw_extracted_data=raw or fallback_raw_data or None,
            )
            canonical_url = clarification.source_url or scholarship.official_portal_url
            if canonical_url:
                version.canonical_url = await retrieval_repository.resolve_unique_canonical_url(
                    db,
                    canonical_url=canonical_url,
                    application_cycle=version.application_cycle,
                    version_number=version.version_number,
                    scholarship_id=scholarship.id,
                    programme_key=scholarship.programme_key,
                )
            effective_requirements = (
                payload.requirements
                if payload.requirements is not None
                else _parse_captured_patches(
                    raw, "requirements", DraftRequirementPatch, strict=True
                )
            )
            effective_documents = (
                payload.required_documents
                if payload.required_documents is not None
                else _parse_captured_patches(
                    raw, "required_documents", DraftRequiredDocumentPatch, strict=True
                )
            )
            await self._sync_children(db, version.id, Requirement, effective_requirements)
            await self._sync_children(db, version.id, RequiredDocument, effective_documents)
            attachments = payload.resolved_attached_documents()
            if attachments:
                await self._attach_uploaded_documents_to_version(
                    db,
                    scholarship=scholarship,
                    version=version,
                    attached_documents=attachments,
                )
            decided_at = datetime.now(UTC)
            notes = payload.notes or f"Promoted to draft version {version.id}."
            updated_extracted_data = {
                **data,
                "scholarship_version_id": version.id,
                "promoted_version_id": version.id,
                "promoted_application_cycle": payload.application_cycle,
            }
            await db.execute(
                update(ExtractionReview)
                .where(ExtractionReview.id == clarification_id)
                .values(
                    review_status="resolved",
                    reviewed_by=admin_id,
                    reviewed_at=decided_at,
                    admin_notes=notes,
                    extracted_data=updated_extracted_data,
                )
            )
            await audit_log_repository.record_event(
                db,
                actor_id=admin_id,
                entity_type="extraction_review",
                entity_id=clarification_id,
                action="admin_promote_clarification",
                changes={
                    "previous_status": "needs_clarification",
                    "new_status": "resolved",
                    "promoted_version_id": version.id,
                    "application_cycle": payload.application_cycle,
                    "notes": notes,
                },
                ip_address=ip_address,
                timestamp=decided_at,
                commit=False,
            )
            await audit_log_repository.record_event(
                db,
                actor_id=admin_id,
                entity_type="scholarship_version",
                entity_id=version.id,
                action="clarification_promoted_to_draft",
                changes={
                    "source_clarification_id": clarification_id,
                    "application_cycle": payload.application_cycle,
                    "notes": notes,
                },
                ip_address=ip_address,
                timestamp=decided_at,
                commit=False,
            )
            version_id = version.id
            await db.commit()
            db.expire(clarification)
        except Exception:
            await db.rollback()
            raise
        return await self.get_review_detail(db, version_id)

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
