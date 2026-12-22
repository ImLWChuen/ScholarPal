"""
Structured information extraction service for Phase 6.
Converts cleaned Retrieval snapshots into validated draft ScholarshipVersion,
Requirement, and RequiredDocument records inside a single atomic transaction.
"""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients.evidence_verifier import EvidenceVerifier
from app.clients.llm.client import LLMClient, LLMExtractionError
from app.core.config import settings
from app.core.url_safety import canonicalize_url
from app.domain.eligibility_impact.models import Requirement
from app.domain.extraction_review.models import EvidenceCheck, ExtractionReview, RequiredDocument
from app.domain.extraction_review.schemas import (
    MAX_EXTRACTED_TEXT_CHARS,
    AdminFileExtractionPreviewResponse,
    ConfidenceLevel,
    CycleStatus,
    EvidenceVerificationHandoff,
    ExtractedRequirement,
    RequirementOperator,
    RequirementType,
    StructuredScholarshipExtraction,
)
from app.domain.scholarship_discovery.models import Retrieval, ScholarshipVersion, Source
from app.domain.scholarship_discovery.schemas import RetrievalStatus
from app.repositories.audit_repository import audit_log_repository
from app.repositories.base import supports_row_locks
from app.repositories.retrieval_repository import (
    RetrievalRepository,
    is_source_entry_url,
    retrieval_repository,
)
from app.services.base import BaseService
from app.services.deterministic_extractor import (
    extract_structured_deterministically,
    reconcile_cross_source_requirements,
)
from app.services.evidence_verification import evidence_verification_service
from app.services.ingestion import (
    RetrievalNotFoundError,
    _derive_programme_key_from_url,
    resolve_cycle_info,
    resolve_retrieval_source_documents,
)
from app.services.source_excerpt import locate_excerpt


def _review_payload(extracted: StructuredScholarshipExtraction, snapshot: str) -> dict:
    payload = extracted.model_dump(mode="json")
    for requirement in payload["requirements"]:
        requirement["excerpt_location"] = locate_excerpt(snapshot, requirement["source_excerpt"])
    return payload


_NON_SLUG_RE = re.compile(r"[^a-z0-9]+")
_STATUS_TAG_RE = re.compile(
    r"\s*\((?:apply\s+now|applications?\s+(?:open|closed)|open|closed|now\s+open)\)\s*",
    re.IGNORECASE,
)
_YEAR_RANGE_FRAGMENT = r"20\d{2}(?:\s*[-/–—]\s*(?:20)?\d{2})?"
_CYCLE_TOKEN_PATTERNS = (
    re.compile(
        rf"\b(?:intake|cycle|session|ambilan|sesi)\s*[:\-]?\s*{_YEAR_RANGE_FRAGMENT}\b",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\b{_YEAR_RANGE_FRAGMENT}\s*(?:intake|cycle|session|ambilan|sesi)\b",
        re.IGNORECASE,
    ),
    re.compile(rf"\b{_YEAR_RANGE_FRAGMENT}\b"),
)


def _derive_cycle_independent_title_key(title: str) -> str | None:
    """
    Generate a stable, cycle-independent programme slug from a programme title so
    year-bearing titles (e.g. '... 2026 intake' vs '... 2027') resolve to the same key.
    """
    cleaned = _STATUS_TAG_RE.sub(" ", title)
    for pattern in _CYCLE_TOKEN_PATTERNS:
        cleaned = pattern.sub(" ", cleaned)
    cleaned = re.sub(r"\(\s*\)", " ", cleaned)
    slug = _NON_SLUG_RE.sub("-", cleaned.lower()).strip("-")
    if slug:
        return slug
    fallback = _NON_SLUG_RE.sub("-", title.lower()).strip("-")
    return fallback or None


def _ambiguous_condition_value(condition: Any) -> str:
    return (
        condition.reason
        or condition.source_excerpt
        or "Ambiguous eligibility condition requires clarification"
    )


def build_extraction_llm_client(provider: str = "auto") -> LLMClient | None:
    """Resolve an explicit extraction LLM client for `auto`, `gemini`, `ollama`, or `offline`."""
    if provider == "offline":
        return LLMClient(api_key="", ollama_fallback_enabled=False)
    if provider == "gemini":
        return LLMClient(
            api_key=settings.resolved_gemini_api_key or "",
            ollama_fallback_enabled=False,
        )
    if provider == "ollama":
        return LLMClient(api_key="", ollama_fallback_enabled=True)
    return None


@dataclass
class ExtractionPipelineResult:
    """Outcome summary from structured extraction on a cleaned retrieval snapshot."""

    retrieval_id: str
    status: str  # "draft_created" | "needs_clarification"
    extracted: StructuredScholarshipExtraction
    version: ScholarshipVersion | None = None
    requirements: list[Requirement] = field(default_factory=list)
    required_documents: list[RequiredDocument] = field(default_factory=list)
    clarification: ExtractionReview | None = None
    evidence_checks: list[EvidenceCheck] = field(default_factory=list)


class ExtractionReviewService(BaseService[RetrievalRepository]):
    """Application service for LLM-based structured scholarship extraction and persistence."""

    def __init__(
        self,
        repository: RetrievalRepository = retrieval_repository,
        llm_client: LLMClient | None = None,
    ) -> None:
        super().__init__(repository=repository)
        self.llm_client = llm_client or LLMClient()

    def _build_clarification_record(
        self,
        *,
        scholarship_id: str,
        retrieval: Retrieval,
        extracted: StructuredScholarshipExtraction,
        reason: str,
        admin_notes: str,
        version_id: str | None = None,
    ) -> ExtractionReview:
        payload: dict[str, Any] = {
            "retrieval_id": retrieval.id,
            "source_id": retrieval.source_id,
            "scholarship_version_id": version_id,
            "title": extracted.title,
            "provider": extracted.provider,
            "application_cycle": extracted.application_cycle,
            "ambiguous_conditions": [
                cond.model_dump(mode="json") for cond in extracted.ambiguous_conditions
            ],
            "cleaned_snapshot": retrieval.cleaned_snapshot,
            "clarification_reason": reason,
            "raw_extracted_data": _review_payload(extracted, retrieval.cleaned_snapshot or ""),
        }
        return ExtractionReview(
            id=f"rev_{uuid.uuid4().hex[:12]}",
            scholarship_id=scholarship_id,
            source_url=retrieval.url,
            extracted_data=payload,
            review_status="needs_clarification",
            admin_notes=admin_notes,
        )

    async def _resolve_programme_key(
        self,
        db: AsyncSession,
        *,
        retrieval_id: str,
        source: Source | None,
        source_id: str,
        provider: str,
        retrieval_url: str,
        title: str,
        model_programme_key: str | None,
    ) -> str | None:
        is_entry_url = is_source_entry_url(source, retrieval_url)
        title_key = _derive_cycle_independent_title_key(title)
        url_key = _derive_programme_key_from_url(retrieval_url)
        canonical_key = title_key if is_entry_url else url_key

        linked_scholarships = [
            sch
            for sch in await self.repository.get_scholarships_linked_to_retrieval(db, retrieval_id)
            if sch.provider == provider and sch.source_id == source_id
        ]
        if linked_scholarships:
            candidate_keys = {k for k in (model_programme_key, canonical_key, title_key) if k}
            matched_linked = [
                sch
                for sch in linked_scholarships
                if (sch.programme_key and sch.programme_key in candidate_keys)
                or (
                    title_key is not None
                    and _derive_cycle_independent_title_key(sch.title) == title_key
                )
            ]
            if len(matched_linked) == 1:
                matched_sch = matched_linked[0]
                if matched_sch.programme_key:
                    return matched_sch.programme_key
                if canonical_key:
                    existing_owner = await self.repository.find_scholarship(
                        db,
                        source_id=source_id,
                        provider=provider,
                        programme_key=canonical_key,
                    )
                    if existing_owner is not None and existing_owner.id != matched_sch.id:
                        return existing_owner.programme_key or canonical_key
                    matched_sch.programme_key = canonical_key
                    return canonical_key
            elif len(matched_linked) > 1:
                raise ValueError(
                    f"Retrieval '{retrieval_id}' links to multiple scholarships matching '{title}'."
                )
            elif len(linked_scholarships) > 1:
                raise ValueError(
                    f"Retrieval '{retrieval_id}' is linked to multiple scholarships, "
                    f"none matching '{title}'."
                )
            elif not is_entry_url and linked_scholarships[0].programme_key:
                return linked_scholarships[0].programme_key

        effective_source_id = source.id if source is not None else source_id
        if canonical_key is None:
            return model_programme_key

        canonical_match = await self.repository.find_scholarship(
            db,
            provider=provider,
            programme_key=canonical_key,
            official_portal_url=retrieval_url,
            title=title,
            source_id=effective_source_id,
        )
        if canonical_match is not None:
            return canonical_key

        if model_programme_key:
            model_match = await self.repository.find_scholarship(
                db,
                provider=provider,
                programme_key=model_programme_key,
                official_portal_url=retrieval_url,
                title=title,
                source_id=effective_source_id,
            )
            if model_match is not None:
                return model_programme_key

        if is_entry_url and url_key and url_key != canonical_key:
            legacy_match = await self.repository.find_scholarship(
                db,
                provider=provider,
                programme_key=url_key,
                official_portal_url=retrieval_url,
                title=title,
                source_id=effective_source_id,
            )
            if (
                legacy_match is not None
                and _derive_cycle_independent_title_key(legacy_match.title) == canonical_key
            ):
                legacy_match.programme_key = canonical_key
                return canonical_key

        return canonical_key

    async def extract_from_retrieval(
        self,
        db: AsyncSession,
        retrieval_id: str,
        *,
        llm_client: LLMClient | None = None,
        verify: bool | None = None,
        verifier: EvidenceVerifier | None = None,
        before_commit: Callable[[ExtractionPipelineResult], Awaitable[None]] | None = None,
    ) -> ExtractionPipelineResult:
        """
        Run structured LLM extraction against a successful retrieval snapshot and
        atomically persist the resulting draft version, requirements, and documents.

        If the LLM fails or emits invalid schema output, no version or child records
        are saved and the cleaned snapshot remains intact on Retrieval.
        """
        retrieval = await self.repository.get_by_id(db, retrieval_id)
        if retrieval is None:
            raise RetrievalNotFoundError(f"Retrieval '{retrieval_id}' does not exist.")
        if retrieval.status != RetrievalStatus.SUCCESS.value:
            raise ValueError(
                f"Cannot extract retrieval '{retrieval_id}' with status '{retrieval.status}'."
            )
        if not retrieval.cleaned_snapshot or not retrieval.cleaned_snapshot.strip():
            raise ValueError(f"Retrieval '{retrieval_id}' has no cleaned snapshot to extract.")

        source = await self.repository.get_source_by_id(db, retrieval.source_id)
        snapshot_text = retrieval.cleaned_snapshot
        source_id = retrieval.source_id
        retrieval_url = retrieval.url
        retrieved_at = retrieval.retrieved_at
        default_provider = source.name if source else source_id

        source_docs = resolve_retrieval_source_documents(retrieval)
        url_programme_key = _derive_programme_key_from_url(retrieval_url)

        # Release any read-only implicit transaction before the outbound LLM HTTP request
        # without disrupting callers or expiring previously loaded ORM objects.
        if db.in_transaction() and not (db.new or db.dirty or db.deleted):
            await db.commit()

        client = llm_client or self.llm_client
        use_llm = (
            bool(client.is_configured)
            if hasattr(client, "is_configured")
            else (llm_client is not None)
        )
        if use_llm:
            extracted = await client.extract_structured(
                snapshot_text,
                StructuredScholarshipExtraction,
            )
            if len(source_docs) > 1 and extracted.requirements:
                from app.services.evidence_verification import resolve_provenance_for_span

                docs_by_id = {str(d.get("doc_id")): d for d in source_docs if d.get("doc_id")}
                fallback_doc = source_docs[0]
                pairs = []
                for req in extracted.requirements:
                    doc_meta = docs_by_id.get(req.source_doc_id or "")
                    if doc_meta is None and req.source_excerpt:
                        loc = locate_excerpt(snapshot_text, req.source_excerpt)
                        prov = resolve_provenance_for_span(
                            loc.get("start"), loc.get("end"), source_docs
                        )
                        doc_meta = docs_by_id.get(prov.get("source_doc_id") or "")
                    pairs.append((doc_meta or fallback_doc, req))
                reconciled_reqs, conflict_warnings = reconcile_cross_source_requirements(pairs)
                existing_warn_msgs = {
                    (w.code, w.field, w.message) for w in extracted.extraction_warnings
                }
                merged_warnings = list(extracted.extraction_warnings)
                for cw in conflict_warnings:
                    if (cw.code, cw.field, cw.message) not in existing_warn_msgs:
                        merged_warnings.append(cw)
                extracted = extracted.model_copy(
                    update={
                        "requirements": reconciled_reqs,
                        "extraction_warnings": merged_warnings,
                    }
                )
        else:
            extracted = extract_structured_deterministically(
                snapshot_text,
                default_provider=default_provider,
                programme_key=url_programme_key,
                source_documents=source_docs,
            )

        provider = (default_provider or "").strip() or extracted.provider
        cycle_res = resolve_cycle_info(
            snapshot_text,
            model_cycle=extracted.application_cycle,
            model_cycle_status=extracted.cycle_status,
        )
        has_extracted_content = bool(
            extracted.requirements
            or extracted.ambiguous_conditions
            or extracted.required_documents
            or extracted.coverage
        )
        cycle = cycle_res.application_cycle
        if cycle is None and not cycle_res.has_explicit_conflict and has_extracted_content:
            cycle = "Unspecified (Exact Dates Unconfirmed)"
        extracted = extracted.model_copy(
            update={
                "application_cycle": cycle,
                "cycle_status": cycle_res.cycle_status,
            }
        )

        version: ScholarshipVersion | None = None
        created_requirements: list[Requirement] = []
        created_documents: list[RequiredDocument] = []
        clarification: ExtractionReview | None = None

        try:
            if not supports_row_locks(db):
                # On sqlite+aiosqlite, SELECT does not emit BEGIN, so nested SAVEPOINTs in
                # get_or_create_scholarship/create_next_version would auto-commit on exit.
                # A harmless no-op UPDATE guarantees a single outer SQLite transaction.
                await db.execute(
                    update(Retrieval)
                    .where(Retrieval.id == retrieval_id)
                    .values(status=RetrievalStatus.SUCCESS.value)
                )

            retrieval = await self.repository.get_by_id(db, retrieval_id)
            if retrieval is None:
                raise RetrievalNotFoundError(f"Retrieval '{retrieval_id}' does not exist.")

            source = await self.repository.get_source_by_id(db, source_id)
            programme_key = await self._resolve_programme_key(
                db,
                source_id=source_id,
                retrieval_id=retrieval_id,
                source=source,
                provider=provider,
                retrieval_url=retrieval_url,
                title=extracted.title,
                model_programme_key=extracted.programme_key,
            )

            scholarship = await self.repository.get_or_create_scholarship(
                db,
                source_id=source_id,
                title=extracted.title,
                provider=provider,
                programme_key=programme_key,
                official_portal_url=retrieval_url,
                deadline=extracted.deadline,
                last_verified_at=retrieved_at,
            )

            if cycle is None:
                clarification = self._build_clarification_record(
                    scholarship_id=scholarship.id,
                    retrieval=retrieval,
                    extracted=extracted,
                    reason="application_cycle_missing",
                    admin_notes="Extracted data did not clearly identify an application cycle.",
                )
                db.add(clarification)
                await db.flush()
                result = ExtractionPipelineResult(
                    retrieval_id=retrieval_id,
                    status="needs_clarification",
                    extracted=extracted,
                    clarification=clarification,
                )
                if before_commit:
                    await before_commit(result)
                await db.commit()
                return result

            warnings_payload = [w.model_dump(mode="json") for w in extracted.extraction_warnings]
            existing_codes = {w.get("code") for w in warnings_payload}
            if (
                cycle_res.cycle_status == CycleStatus.RECURRING_NO_EXACT_DATE
                and "EXACT_DEADLINE_UNCONFIRMED" not in existing_codes
            ):
                warnings_payload.append(
                    {
                        "code": "EXACT_DEADLINE_UNCONFIRMED",
                        "severity": "warning",
                        "field": "deadline",
                        "message": (
                            "Recurring annual cycle detected without an exact calendar year "
                            "or closing deadline."
                        ),
                    }
                )
            elif (
                cycle_res.cycle_status == CycleStatus.UNSPECIFIED
                and "CYCLE_UNSPECIFIED" not in existing_codes
            ):
                warnings_payload.append(
                    {
                        "code": "CYCLE_UNSPECIFIED",
                        "severity": "warning",
                        "field": "application_cycle",
                        "message": (
                            "No explicit intake year or closing deadline stated in snapshot."
                        ),
                    }
                )

            canon_url = canonicalize_url(retrieval.url) or retrieval.url
            cross_dup = await self.repository.find_cross_portal_duplicate(
                db,
                source_id=retrieval.source_id,
                canonical_url=canon_url,
                provider=extracted.provider or scholarship.provider,
                title=extracted.title or scholarship.title,
            )
            if cross_dup is not None and "CROSS_PORTAL_DUPLICATE" not in existing_codes:
                warnings_payload.append(
                    {
                        "code": "CROSS_PORTAL_DUPLICATE",
                        "severity": "warning",
                        "field": "official_portal_url",
                        "message": (
                            f"Potential duplicate of scholarship '{cross_dup.title}' "
                            f"(source '{cross_dup.source_id}'). Review before publishing."
                        ),
                        "details": {
                            "matching_scholarship_id": cross_dup.id,
                            "matching_source_id": cross_dup.source_id,
                            "matching_url": cross_dup.official_portal_url,
                        },
                    }
                )

            version = await self.repository.create_next_version(
                db,
                scholarship_id=scholarship.id,
                retrieval_id=retrieval_id,
                application_cycle=cycle,
                cycle_status=cycle_res.cycle_status.value,
                cycle_windows=(
                    [w.model_dump(mode="json") for w in extracted.cycle_windows]
                    if extracted.cycle_windows
                    else None
                ),
                title=extracted.title,
                description=extracted.description,
                coverage_details=(
                    extracted.coverage.model_dump(mode="json") if extracted.coverage else None
                ),
                field_restrictions=(
                    extracted.field_restrictions.model_dump(mode="json")
                    if extracted.field_restrictions
                    else None
                ),
                study_destinations=(
                    list(extracted.study_destinations) if extracted.study_destinations else None
                ),
                approved_universities=(
                    list(extracted.approved_universities)
                    if extracted.approved_universities
                    else None
                ),
                extraction_warnings=warnings_payload or None,
                deadline=extracted.deadline,
                raw_extracted_data=_review_payload(extracted, snapshot_text),
            )
            if cross_dup is None:
                version.canonical_url = await self.repository.resolve_unique_canonical_url(
                    db,
                    canonical_url=canon_url,
                    application_cycle=cycle,
                    version_number=version.version_number,
                    scholarship_id=scholarship.id,
                    programme_key=scholarship.programme_key,
                )

            for req_item in extracted.requirements:
                req = Requirement(
                    id=f"req_{uuid.uuid4().hex[:12]}",
                    scholarship_version_id=version.id,
                    type=req_item.type.value,
                    operator=req_item.operator.value,
                    value=req_item.value,
                    is_mandatory=req_item.is_mandatory,
                    source_excerpt=req_item.source_excerpt,
                    is_subjective=req_item.is_subjective,
                    study_level_scope=req_item.study_level_scope,
                    confidence=req_item.confidence.value if req_item.confidence else None,
                    uncertainty_note=req_item.uncertainty_note,
                )
                db.add(req)
                created_requirements.append(req)

            for doc_item in extracted.required_documents:
                doc = RequiredDocument(
                    id=f"doc_{uuid.uuid4().hex[:12]}",
                    scholarship_version_id=version.id,
                    name=doc_item.name,
                    description=doc_item.description,
                    is_mandatory=doc_item.is_mandatory,
                    format_instructions=doc_item.format_instructions,
                    study_level_scope=doc_item.study_level_scope,
                )
                db.add(doc)
                created_documents.append(doc)

            if extracted.ambiguous_conditions:
                for condition in extracted.ambiguous_conditions:
                    value = _ambiguous_condition_value(condition)
                    existing = next(
                        (
                            row
                            for row in created_requirements
                            if row.type == RequirementType.SUBJECTIVE_REQUIREMENT.value
                            and row.source_excerpt == condition.source_excerpt
                            and row.value == value
                            and (row.study_level_scope or None)
                            == (condition.study_level_scope or None)
                        ),
                        None,
                    )
                    if existing is not None:
                        existing.is_mandatory = existing.is_subjective = True
                        continue
                    requirement = Requirement(
                        id=f"req_{uuid.uuid4().hex[:12]}",
                        scholarship_version_id=version.id,
                        type=RequirementType.SUBJECTIVE_REQUIREMENT.value,
                        operator=RequirementOperator.EQ.value,
                        value=value,
                        is_mandatory=True,
                        is_subjective=True,
                        source_excerpt=condition.source_excerpt,
                        study_level_scope=condition.study_level_scope,
                        confidence="medium",
                        uncertainty_note=condition.reason,
                    )
                    db.add(requirement)
                    created_requirements.append(requirement)
            needs_cycle_warning = cycle_res.cycle_status != CycleStatus.EXPLICIT
            if extracted.ambiguous_conditions or needs_cycle_warning:
                if needs_cycle_warning and extracted.ambiguous_conditions:
                    reason = "exact_deadline_unconfirmed"
                    notes = (
                        "Needs clarification: exact closing deadline or calendar year "
                        "unconfirmed, and ambiguous/subjective conditions preserved for review."
                    )
                elif needs_cycle_warning:
                    reason = "exact_deadline_unconfirmed"
                    notes = (
                        "Needs clarification: exact closing deadline or calendar year "
                        "unconfirmed. Extracted criteria and evidence checks preserved for review."
                    )
                else:
                    reason = "ambiguous_requirement_thresholds"
                    notes = "Ambiguous or subjective conditions preserved for administrator review."
                clarification = self._build_clarification_record(
                    scholarship_id=scholarship.id,
                    retrieval=retrieval,
                    extracted=extracted,
                    reason=reason,
                    admin_notes=notes,
                    version_id=version.id,
                )
                db.add(clarification)

            await db.flush()
            result = ExtractionPipelineResult(
                retrieval_id=retrieval_id,
                status="draft_created",
                extracted=extracted,
                version=version,
                requirements=created_requirements,
                required_documents=created_documents,
                clarification=clarification,
            )
            if before_commit:
                await before_commit(result)
            await db.commit()
        except Exception:
            await db.rollback()
            raise

        should_verify = settings.AUTO_VERIFY_ON_EXTRACT if verify is None else verify
        if should_verify:
            try:
                result.evidence_checks = await evidence_verification_service.verify_version(
                    db, version.id, verifier=verifier
                )
            except Exception:
                logging.getLogger(__name__).warning(
                    "Evidence verification failed for committed draft from retrieval %s",
                    retrieval_id,
                    exc_info=True,
                )
                await db.rollback()
                for record in [version, *result.requirements, *result.required_documents]:
                    await db.refresh(record)
                if result.clarification:
                    await db.refresh(result.clarification)
        return result

    async def reextract_retrieval(
        self,
        db: AsyncSession,
        retrieval_id: str,
        *,
        force: bool = True,
        llm_client: LLMClient | None = None,
        verify: bool | None = None,
        verifier: EvidenceVerifier | None = None,
        audit_admin_id: str | None = None,
    ) -> ExtractionPipelineResult:
        """
        Safely re-run structured extraction and evidence verification on a stored
        Retrieval snapshot without re-crawling or bypassing human publish approval.
        When `force=True`, bypasses RetrievalProcessingClaim deduplication and
        creates the next draft version while superseding prior empty versionless
        clarification records for the same retrieval.
        """
        retrieval = await self.repository.get_by_id(db, retrieval_id)
        if retrieval is None:
            raise RetrievalNotFoundError(f"Retrieval '{retrieval_id}' does not exist.")
        if retrieval.status != RetrievalStatus.SUCCESS.value:
            raise ValueError(
                f"Cannot re-extract retrieval '{retrieval_id}' with status '{retrieval.status}'."
            )
        if not retrieval.cleaned_snapshot or not retrieval.cleaned_snapshot.strip():
            raise ValueError(f"Retrieval '{retrieval_id}' has no cleaned snapshot to extract.")

        if not force:
            existing_ver = await db.scalar(
                select(ScholarshipVersion.id)
                .where(ScholarshipVersion.retrieval_id == retrieval_id)
                .limit(1)
            )
            if existing_ver is not None:
                raise ValueError(
                    f"Retrieval '{retrieval_id}' already has extracted version '{existing_ver}'. "
                    "Pass force=True to re-extract."
                )

        should_verify = True if verify is None else verify
        result = await self.extract_from_retrieval(
            db,
            retrieval_id,
            llm_client=llm_client,
            verify=should_verify,
            verifier=verifier,
        )

        if result.version is not None:
            prior_reviews = (
                await db.scalars(
                    select(ExtractionReview).where(
                        ExtractionReview.scholarship_id == result.version.scholarship_id,
                        ExtractionReview.review_status == "needs_clarification",
                    )
                )
            ).all()
            superseded = False
            for rev in prior_reviews:
                data = rev.extracted_data or {}
                if data.get("retrieval_id") == retrieval_id and not data.get(
                    "scholarship_version_id"
                ):
                    rev.review_status = "dismissed"
                    rev.reviewed_at = datetime.now(UTC)
                    if audit_admin_id is not None:
                        rev.reviewed_by = audit_admin_id
                    rev.admin_notes = f"Superseded by re-extraction ({result.version.id})."
                    superseded = True
            if audit_admin_id is not None:
                await audit_log_repository.record_event(
                    db,
                    actor_id=audit_admin_id,
                    action="retrieval_reextracted",
                    entity_type="retrieval",
                    entity_id=retrieval_id,
                    changes={
                        "version_id": result.version.id,
                        "application_cycle": result.version.application_cycle,
                        "requirements_count": len(result.requirements),
                        "documents_count": len(result.required_documents),
                        "evidence_checks_count": len(result.evidence_checks),
                        "force": force,
                    },
                    commit=False,
                )
            if superseded or audit_admin_id is not None:
                await db.commit()

        return result

    async def preview_extraction_from_text(
        self,
        cleaned_text: str,
        *,
        filename: str,
        source_type: str,
        content_hash: str,
        provider: str = "auto",
        default_provider: str | None = None,
        llm_client: LLMClient | None = None,
    ) -> AdminFileExtractionPreviewResponse:
        """
        Run structured extraction on an admin-uploaded file strictly as a non-persistent
        form preview (Rule 3: writes nothing to the database and never auto-publishes).
        """
        selected_client = (
            llm_client
            if llm_client is not None
            else (build_extraction_llm_client(provider) or self.llm_client)
        )
        warnings: list[str] = []
        provider_used = "offline"
        extracted: StructuredScholarshipExtraction | None = None

        use_llm = provider != "offline" and (
            bool(selected_client.is_configured)
            if hasattr(selected_client, "is_configured")
            else (llm_client is not None)
        )
        if use_llm:
            try:
                extracted = await selected_client.extract_structured(
                    cleaned_text,
                    StructuredScholarshipExtraction,
                )
                provider_used = provider if provider in {"gemini", "ollama"} else "llm"
            except LLMExtractionError as exc:
                if provider in {"gemini", "ollama"}:
                    raise
                warnings.append(
                    f"AI extraction unavailable ({exc}); used offline deterministic extractor."
                )

        if extracted is None:
            extracted = extract_structured_deterministically(
                cleaned_text,
                default_provider=default_provider,
                source_documents=[
                    {
                        "doc_id": f"doc_upload_{content_hash[:8]}",
                        "source_type": source_type,
                        "url": filename,
                        "title": filename,
                        "content_hash": content_hash,
                        "char_start": 0,
                        "char_end": len(cleaned_text),
                    }
                ],
            )
            provider_used = "offline"

        cycle_res = resolve_cycle_info(
            cleaned_text,
            model_cycle=extracted.application_cycle,
            model_cycle_status=extracted.cycle_status,
        )
        resolved_cycle = cycle_res.application_cycle
        for w in extracted.extraction_warnings:
            if w.message and w.message not in warnings:
                warnings.append(w.message)

        preview_requirements = list(extracted.requirements)
        for condition in extracted.ambiguous_conditions:
            value = _ambiguous_condition_value(condition)
            existing_req = next(
                (
                    row
                    for row in preview_requirements
                    if row.type == RequirementType.SUBJECTIVE_REQUIREMENT
                    and row.source_excerpt == condition.source_excerpt
                    and row.value == value
                    and (row.study_level_scope or None) == (condition.study_level_scope or None)
                ),
                None,
            )
            if existing_req is not None:
                existing_req.is_mandatory = True
                existing_req.is_subjective = True
                continue
            preview_requirements.append(
                ExtractedRequirement(
                    type=RequirementType.SUBJECTIVE_REQUIREMENT,
                    operator=RequirementOperator.EQ,
                    value=value,
                    is_mandatory=True,
                    is_subjective=True,
                    source_excerpt=condition.source_excerpt,
                    study_level_scope=condition.study_level_scope,
                    confidence=ConfidenceLevel.MEDIUM,
                    uncertainty_note=condition.reason,
                )
            )

        return AdminFileExtractionPreviewResponse(
            filename=filename,
            source_type=source_type,
            content_hash=content_hash,
            extracted_chars=len(cleaned_text),
            provider_used=provider_used,
            title=extracted.title,
            application_cycle=resolved_cycle,
            description=extracted.description,
            deadline=extracted.deadline,
            coverage_details=extracted.coverage,
            study_destinations=list(extracted.study_destinations),
            field_restrictions=extracted.field_restrictions,
            requirements=preview_requirements,
            required_documents=list(extracted.required_documents),
            warnings=warnings,
            cleaned_text=cleaned_text[:MAX_EXTRACTED_TEXT_CHARS],
        )

    def build_evidence_handoffs(
        self,
        result: ExtractionPipelineResult,
        *,
        programme_scope: str | None = None,
    ) -> list[EvidenceVerificationHandoff]:
        """Package persisted requirement IDs and retrieval references for Module 3 verification."""
        if result.version is None:
            return []
        scope = programme_scope or result.extracted.title
        return [
            EvidenceVerificationHandoff(
                retrieval_id=result.retrieval_id,
                scholarship_version_id=result.version.id,
                requirement_id=persisted_req.id,
                programme_scope=scope,
                requirement=extracted_req,
            )
            for persisted_req, extracted_req in zip(
                result.requirements,
                result.extracted.requirements,
                strict=True,
            )
        ]


extraction_review_service = ExtractionReviewService()
