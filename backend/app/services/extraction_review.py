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
from typing import Any

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients.evidence_verifier import EvidenceVerifier
from app.clients.llm.client import LLMClient
from app.core.config import settings
from app.domain.eligibility_impact.models import Requirement
from app.domain.extraction_review.models import EvidenceCheck, ExtractionReview, RequiredDocument
from app.domain.extraction_review.schemas import (
    EvidenceVerificationHandoff,
    RequirementOperator,
    RequirementType,
    StructuredScholarshipExtraction,
)
from app.domain.scholarship_discovery.models import Retrieval, ScholarshipVersion, Source
from app.domain.scholarship_discovery.schemas import RetrievalStatus
from app.repositories.base import supports_row_locks
from app.repositories.retrieval_repository import (
    RetrievalRepository,
    is_source_entry_url,
    retrieval_repository,
)
from app.services.base import BaseService
from app.services.evidence_verification import evidence_verification_service
from app.services.ingestion import (
    RetrievalNotFoundError,
    _derive_programme_key_from_url,
    resolve_application_cycle,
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

        # Release any read-only implicit transaction before the outbound LLM HTTP request
        # without disrupting callers that hold uncommitted pending writes.
        if db.in_transaction() and not (db.new or db.dirty or db.deleted):
            await db.rollback()

        client = llm_client or self.llm_client
        extracted = await client.extract_structured(
            snapshot_text,
            StructuredScholarshipExtraction,
        )

        provider = (default_provider or "").strip() or extracted.provider
        cycle = resolve_application_cycle(snapshot_text, extracted.application_cycle)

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

            version = await self.repository.create_next_version(
                db,
                scholarship_id=scholarship.id,
                retrieval_id=retrieval_id,
                application_cycle=cycle,
                title=extracted.title,
                description=extracted.description,
                coverage_details=(
                    extracted.coverage.model_dump(mode="json") if extracted.coverage else None
                ),
                deadline=extracted.deadline,
                raw_extracted_data=_review_payload(extracted, snapshot_text),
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
                )
                db.add(doc)
                created_documents.append(doc)

            if extracted.ambiguous_conditions:
                for condition in extracted.ambiguous_conditions:
                    value = (
                        condition.reason
                        or condition.source_excerpt
                        or "Ambiguous eligibility condition requires clarification"
                    )
                    existing = next(
                        (
                            row
                            for row in created_requirements
                            if row.type == RequirementType.SUBJECTIVE_REQUIREMENT.value
                            and row.source_excerpt == condition.source_excerpt
                            and row.value == value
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
                    )
                    db.add(requirement)
                    created_requirements.append(requirement)
                clarification = self._build_clarification_record(
                    scholarship_id=scholarship.id,
                    retrieval=retrieval,
                    extracted=extracted,
                    reason="ambiguous_requirement_thresholds",
                    admin_notes=(
                        "Ambiguous or subjective conditions preserved for administrator review."
                    ),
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
