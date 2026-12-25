from __future__ import annotations

import hashlib
import logging
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import unquote, urlparse

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients.evidence_verifier import EvidenceVerifier
from app.clients.llm.client import LLMClient, LLMExtractionError
from app.core.config import settings
from app.core.url_safety import canonicalize_url
from app.domain.extraction_review.models import ExtractionReview
from app.domain.extraction_review.schemas import CycleStatus
from app.domain.scholarship_discovery.models import (
    Retrieval,
    ScholarshipVersion,
)
from app.domain.scholarship_discovery.schemas import (
    RetrievalIngestRequest,
    RetrievalSourceSummary,
    RetrievalStatus,
)
from app.domain.shared_enums import CrawlOutcome
from app.repositories.retrieval_repository import (
    FAILURE_OUTCOMES,
    RetrievalRepository,
    classify_retrieval_outcome,
    retrieval_repository,
)
from app.services.base import BaseService

_MULTI_BLANK_RE = re.compile(r"\n{3,}")
_SOURCE_DOC_MARKER_RE = re.compile(r"^<<<SOURCE_DOC\s+([^>]+)>>>\s*$", re.MULTILINE)
_SOURCE_DOC_ATTR_RE = re.compile(r'([a-zA-Z_]+)="([^"]*)"')
_CLAUSE_SPLIT_RE = re.compile(r"[\n.!?;,]+|\b(?:while|whereas|however|but)\b", re.IGNORECASE)
_CLOSED_CYCLE_RE = re.compile(
    r"\b(?:closed|ended|previous|past|expired|tutup|ditutup|tamat)\b",
    re.IGNORECASE,
)
_OPEN_CYCLE_RE = re.compile(
    r"\b(?:open|current|active|upcoming|now\s+open|dibuka|terkini)\b",
    re.IGNORECASE,
)
_EXPLICIT_INTAKE_PATTERNS = (
    re.compile(
        r"\b(20\d{2}(?:\s*/\s*20\d{2})?)\s+(?:intake|session|cycle|entry|entrance|ambilan|sesi)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:intake|application\s+cycle|session|entry|entrance|ambilan|sesi)\s*[:\-]?\s*"
        r"(20\d{2}(?:\s*/\s*20\d{2})?)\b",
        re.IGNORECASE,
    ),
    re.compile(r"(20\d{2})年(?:度|申请|申請|奖学金|獎學金|助学金|助學金|贷学金|貸學金)"),
)
_MONTH_TOKEN = (
    r"(?:January|February|March|April|May|June|July|August|September|October|November|December"
    r"|Januari|Februari|Mac|Mei|Jun|Julai|Ogos|Oktober|Disember)"
)
_MONTH_SPAN = rf"{_MONTH_TOKEN}(?:\s*(?:/|-|to|and|&)\s*{_MONTH_TOKEN})*"
_RECURRING_MARKER = r"(?:yearly|annually|every\s+year|each\s+year|annual|tahunan)"
_RECURRING_ENTRY_RE = re.compile(
    rf"(?:\bin\s+)?(?P<months>{_MONTH_SPAN})\s*,?\s*{_RECURRING_MARKER}"
    rf"|{_RECURRING_MARKER}\s*(?:in\s+|every\s+)?(?P<months_after>{_MONTH_SPAN})",
    re.IGNORECASE,
)
_SCOPE_PAREN_RE = re.compile(r"^\(\s*(?:for\s+)?([^()]{2,80}?)\s*\)$", re.IGNORECASE)
_HAS_EXPLICIT_YEAR_RE = re.compile(r"\b20\d{2}\b")
_PLACEHOLDER_CYCLES = {"", "tbd", "unknown", "n/a", "na", "none", "unspecified", "null"}


@dataclass(frozen=True)
class CycleResolution:
    """Resolved application cycle label, explicitness status, and conflict indicator."""

    application_cycle: str | None
    cycle_status: CycleStatus
    has_explicit_conflict: bool = False


class SourceNotFoundError(LookupError):
    """Raised when a retrieval references a non-existent Source ID."""


class RetrievalNotFoundError(LookupError):
    """Raised when a retrieval ID does not exist."""


class SnapshotHashMismatchError(ValueError):
    """Raised when a supplied content_hash does not match cleaned_snapshot."""


@dataclass(frozen=True)
class ExtractedProgrammeCandidate:
    """Programme-level payload passed into deduplication and cycle versioning."""

    title: str
    provider: str
    official_portal_url: str
    programme_key: str | None = None
    application_cycle: str | None = None
    section_text: str | None = None
    deadline: datetime | None = None
    description: str | None = None
    coverage_details: dict[str, Any] | None = None
    raw_extracted_data: dict[str, Any] | None = None


@dataclass
class ProcessRetrievalResult:
    """Result summary from processing a cleaned retrieval snapshot."""

    retrieval_id: str
    claim_status: str  # "processed" | "reclaimed" | "duplicate_skipped"
    content_hash: str
    created_versions: list[ScholarshipVersion] = field(default_factory=list)
    clarifications: list[ExtractionReview] = field(default_factory=list)


def normalize_cleaned_content(text: str) -> str:
    """Normalize line endings and excess blank lines before hashing."""
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").splitlines()]
    return _MULTI_BLANK_RE.sub("\n\n", "\n".join(lines).strip())


def compute_content_hash(
    cleaned_text: str,
    *,
    attachment_texts: Sequence[str] | None = None,
) -> str:
    """Compute a deterministic SHA-256 hash over cleaned content and optional attachments."""
    parts = [normalize_cleaned_content(cleaned_text)]
    if attachment_texts:
        normalized_attachments = [
            normalize_cleaned_content(att) for att in attachment_texts if att and att.strip()
        ]
        parts.extend(normalized_attachments)
    canonical_payload = "\n\n---ATTACHMENT---\n\n".join(parts)
    return hashlib.sha256(canonical_payload.encode("utf-8")).hexdigest()


def compute_bundle_content_hash(
    source_documents: Sequence[dict[str, Any]] | None,
) -> str | None:
    """
    Compute deterministic bundle hash matching crawler/crawler/pipelines.py.
    Single main_html documents return their direct content_hash for legacy parity;
    multi-document bundles hash the ordered (doc_id, content_hash) manifest.
    """
    if not source_documents:
        return None
    valid = [
        doc
        for doc in source_documents
        if isinstance(doc, dict) and doc.get("doc_id") and doc.get("content_hash")
    ]
    if not valid:
        return None
    if len(valid) == 1 and valid[0].get("source_type") == "main_html":
        return str(valid[0]["content_hash"]).strip().lower()
    manifest = "\n".join(
        f"{doc['doc_id']}:{str(doc['content_hash']).strip().lower()}" for doc in valid
    )
    return hashlib.sha256(manifest.encode("utf-8")).hexdigest()


def parse_source_document_markers(snapshot: str | None) -> list[dict[str, Any]]:
    """
    Parse explicit ``<<<SOURCE_DOC ...>>>`` section boundaries from a bundled snapshot
    into structured manifest entries with exact ``char_start`` and ``char_end`` spans.
    """
    if not snapshot:
        return []
    matches = list(_SOURCE_DOC_MARKER_RE.finditer(snapshot))
    if not matches:
        return []
    docs: list[dict[str, Any]] = []
    for idx, match in enumerate(matches):
        attrs = dict(_SOURCE_DOC_ATTR_RE.findall(match.group(1)))
        body_start = match.end()
        if body_start < len(snapshot) and snapshot[body_start] == "\n":
            body_start += 1
        next_start = matches[idx + 1].start() if idx + 1 < len(matches) else len(snapshot)
        body_end = next_start
        while body_end > body_start and snapshot[body_end - 1] in "\n\r":
            body_end -= 1
        body_text = snapshot[body_start:body_end]
        doc_hash = (attrs.get("hash") or "").strip().lower() or compute_content_hash(body_text)
        docs.append(
            {
                "doc_id": attrs.get("id") or f"doc_{idx + 1}",
                "source_type": attrs.get("type") or ("main_html" if idx == 0 else "faq_html"),
                "url": attrs.get("url") or "",
                "title": attrs.get("title") or None,
                "http_status": None,
                "content_hash": doc_hash,
                "char_start": body_start,
                "char_end": body_end,
                "warnings": [],
            }
        )
    return docs


def resolve_retrieval_source_documents(retrieval: Retrieval | None) -> list[dict[str, Any]]:
    """
    Return the ordered source_documents manifest for a Retrieval, falling back cleanly
    to parsed ``<<<SOURCE_DOC>>>`` markers or a single ``doc_main`` entry for legacy rows
    where ``source_documents`` is NULL.
    """
    if retrieval is None:
        return []
    if retrieval.source_documents:
        return [dict(doc) for doc in retrieval.source_documents if isinstance(doc, dict)]
    snapshot = retrieval.cleaned_snapshot or ""
    parsed = parse_source_document_markers(snapshot)
    if parsed:
        for entry in parsed:
            if not entry.get("url"):
                entry["url"] = retrieval.url
        return parsed
    return [
        {
            "doc_id": "doc_main",
            "source_type": "main_html",
            "url": retrieval.url,
            "title": None,
            "http_status": retrieval.http_status_code,
            "content_hash": (
                retrieval.content_hash
                or (compute_content_hash(snapshot) if snapshot.strip() else None)
            ),
            "char_start": 0,
            "char_end": len(snapshot),
            "warnings": [],
        }
    ]


def _normalize_cycle_label(cycle: str | None) -> str | None:
    if cycle is None:
        return None
    normalized = " ".join(cycle.split()).strip()
    if normalized.lower() in _PLACEHOLDER_CYCLES:
        return None
    return re.sub(r"\s*/\s*", "/", normalized)


def _analyze_source_cycles(text: str) -> tuple[str | None, bool]:
    explicitly_open_cycles: set[str] = set()
    non_closed_cycles: set[str] = set()
    has_cycle_mentions = False

    for clause in _CLAUSE_SPLIT_RE.split(text):
        clause_matches: list[tuple[re.Match[str], str]] = []
        for pattern in _EXPLICIT_INTAKE_PATTERNS:
            for match in pattern.finditer(clause):
                cycle = re.sub(r"\s*/\s*", "/", match.group(1).strip())
                clause_matches.append((match, cycle))
        if not clause_matches:
            continue

        has_cycle_mentions = True
        distinct_in_clause = {cycle for _, cycle in clause_matches}
        for match, cycle in clause_matches:
            context = (
                clause
                if len(distinct_in_clause) == 1
                else clause[max(0, match.start() - 35) : min(len(clause), match.end() + 35)]
            )
            is_closed = bool(_CLOSED_CYCLE_RE.search(context))
            is_open = bool(_OPEN_CYCLE_RE.search(context))
            if not is_closed:
                non_closed_cycles.add(cycle)
                if is_open:
                    explicitly_open_cycles.add(cycle)

    if len(explicitly_open_cycles) == 1:
        return next(iter(explicitly_open_cycles)), True
    if len(explicitly_open_cycles) > 1:
        return None, True
    if len(non_closed_cycles) == 1:
        return next(iter(non_closed_cycles)), True
    return None, has_cycle_mentions


def _format_month_span(raw: str) -> str:
    cleaned = " ".join(raw.split()).strip()
    cleaned = re.sub(r"\s*/\s*", "/", cleaned)
    cleaned = re.sub(r"\s*-\s*", "-", cleaned)
    return re.sub(
        _MONTH_TOKEN,
        lambda m: m.group(0).capitalize(),
        cleaned,
        flags=re.IGNORECASE,
    )


def _format_cycle_scope(raw_scope: str) -> str:
    cleaned = " ".join(raw_scope.split()).strip()
    cleaned = re.sub(r"\s+studies$", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+programmes?$", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*/\s*", "/", cleaned)
    return cleaned.strip()


def extract_recurring_application_cycle(text: str) -> str | None:
    """
    Detect recurring/annual application cycle schedules when no explicit calendar year is stated
    (e.g. 'In March / April, yearly (for Foundation / A-Level studies) In June, yearly').
    Returns None when no month-anchored recurring pattern is present.
    """
    if not text or not text.strip():
        return None

    lines = [line.strip() for line in text.replace("\r\n", "\n").splitlines() if line.strip()]
    entries: list[str] = []
    seen_entries: set[str] = set()

    i = 0
    while i < len(lines):
        line = lines[i]
        matches = list(_RECURRING_ENTRY_RE.finditer(line))
        if not matches:
            i += 1
            continue

        for idx, match in enumerate(matches):
            raw_months = match.group("months") or match.group("months_after")
            if not raw_months:
                continue
            months_label = _format_month_span(raw_months)
            scope: str | None = None

            # Check inline parenthetical scope immediately after match on the same line
            trailing = line[match.end() :].strip()
            inline_scope = re.match(r"^\(\s*(?:for\s+)?([^()]{2,80}?)\s*\)", trailing, re.I)
            if inline_scope:
                scope = _format_cycle_scope(inline_scope.group(1))
            elif idx == len(matches) - 1 and i + 1 < len(lines):
                # Check next non-empty line for parenthetical scope like "(for Foundation studies)"
                next_scope = _SCOPE_PAREN_RE.match(lines[i + 1])
                if next_scope:
                    scope = _format_cycle_scope(next_scope.group(1))
                    i += 1

            entry = f"{months_label} ({scope})" if scope else months_label
            if entry.lower() not in seen_entries:
                seen_entries.add(entry.lower())
                entries.append(entry)
        i += 1

    if not entries:
        return None
    summary = "Annual: " + ", ".join(entries)
    return summary[:160].rstrip(", ")


def _looks_recurring_cycle(cycle: str) -> bool:
    if _HAS_EXPLICIT_YEAR_RE.search(cycle):
        return False
    lowered = cycle.lower()
    return bool(
        re.search(_RECURRING_MARKER, lowered, re.IGNORECASE)
        or re.search(_MONTH_TOKEN, cycle, re.IGNORECASE)
    )


def resolve_cycle_info(
    source_text: str,
    model_cycle: str | None = None,
    model_cycle_status: CycleStatus | str | None = None,
) -> CycleResolution:
    """
    Resolve an intake cycle together with its explicitness status.
    Prevents untrusted LLM output from overriding explicit closed-only or conflicting
    year declarations, while supporting recurring annual schedules without exact dates.
    """
    source_cycle, has_cycle_mentions = _analyze_source_cycles(source_text)
    normalized_model = _normalize_cycle_label(model_cycle)

    parsed_model_status: CycleStatus | None = None
    if isinstance(model_cycle_status, CycleStatus):
        parsed_model_status = model_cycle_status
    elif isinstance(model_cycle_status, str) and model_cycle_status.strip():
        try:
            parsed_model_status = CycleStatus(model_cycle_status.strip().upper())
        except ValueError:
            parsed_model_status = None

    if source_cycle is not None:
        return CycleResolution(source_cycle, CycleStatus.EXPLICIT, False)
    if has_cycle_mentions:
        has_closed_marker = bool(_CLOSED_CYCLE_RE.search(source_text))
        has_open_marker = bool(_OPEN_CYCLE_RE.search(source_text))
        if has_closed_marker and not has_open_marker:
            return CycleResolution(None, CycleStatus.CLOSED, True)
        return CycleResolution(None, CycleStatus.UNSPECIFIED, True)

    if parsed_model_status == CycleStatus.CLOSED:
        return CycleResolution(normalized_model, CycleStatus.CLOSED, False)

    if bool(_CLOSED_CYCLE_RE.search(source_text)) and not bool(_OPEN_CYCLE_RE.search(source_text)):
        if re.search(
            r"\b(?:applications?\s+(?:are\s+)?closed|intake\s+closed|"
            r"permohonan\s+(?:telah\s+)?ditutup|tutup\s+permohonan)\b",
            source_text,
            re.IGNORECASE,
        ):
            return CycleResolution(normalized_model, CycleStatus.CLOSED, False)

    recurring_source = extract_recurring_application_cycle(source_text)
    if recurring_source is not None:
        if normalized_model and (
            parsed_model_status == CycleStatus.RECURRING_NO_EXACT_DATE
            or _looks_recurring_cycle(normalized_model)
        ):
            return CycleResolution(
                normalized_model[:160],
                CycleStatus.RECURRING_NO_EXACT_DATE,
                False,
            )
        return CycleResolution(recurring_source, CycleStatus.RECURRING_NO_EXACT_DATE, False)

    if normalized_model is not None:
        if parsed_model_status == CycleStatus.RECURRING_NO_EXACT_DATE or _looks_recurring_cycle(
            normalized_model
        ):
            return CycleResolution(
                normalized_model[:160],
                CycleStatus.RECURRING_NO_EXACT_DATE,
                False,
            )
        return CycleResolution(normalized_model, CycleStatus.EXPLICIT, False)

    return CycleResolution(None, CycleStatus.UNSPECIFIED, False)


def resolve_application_cycle(
    source_text: str,
    model_cycle: str | None = None,
) -> str | None:
    """
    Resolve an intake cycle while preventing untrusted LLM output from overriding
    explicit source signals (closed-only cycles, ambiguous cycles, or another open cycle).
    """
    return resolve_cycle_info(source_text, model_cycle=model_cycle).application_cycle


def extract_application_cycle(
    text: str,
    explicit_cycle: str | None = None,
) -> str | None:
    """
    Resolve an explicit or recurring intake/application cycle (e.g. '2027', '2026/2027',
    or 'Annual: March/April (Foundation/A-Level), June (Undergraduate)').
    Prioritizes open/current cycle declarations over closed/past mentions and
    returns None when competing non-closed cycles remain ambiguous or no schedule is stated.
    """
    if explicit_cycle is not None:
        return _normalize_cycle_label(explicit_cycle)

    return resolve_cycle_info(text).application_cycle


def _derive_programme_key_from_url(url: str) -> str | None:
    path = urlparse(url).path.strip("/")
    if not path:
        return None
    slug = unquote(path.rsplit("/", 1)[-1]).strip().lower()
    return slug or None


def _derive_title_from_snapshot(snapshot: str, fallback_url: str) -> str:
    for line in snapshot.splitlines():
        cleaned = line.lstrip("#").strip()
        if cleaned:
            return cleaned[:255]
    return fallback_url


class IngestionService(BaseService[RetrievalRepository]):
    """Application service for retrieval persistence, deduplication, and cycle versioning."""

    def __init__(self, repository: RetrievalRepository = retrieval_repository) -> None:
        super().__init__(repository=repository)

    async def record_retrieval(
        self, db: AsyncSession, payload: RetrievalIngestRequest
    ) -> Retrieval:
        source = await self.repository.get_source_by_id(db, payload.source_id)
        if source is None:
            raise SourceNotFoundError(f"Source '{payload.source_id}' does not exist.")

        status_value = (
            payload.status.value if hasattr(payload.status, "value") else str(payload.status)
        )
        error_message = payload.error
        cleaned_snapshot = payload.cleaned_snapshot
        content_hash = payload.content_hash
        source_documents = payload.source_documents

        if cleaned_snapshot is not None:
            if not cleaned_snapshot.strip():
                cleaned_snapshot = None
                content_hash = None
                if status_value == RetrievalStatus.SUCCESS.value:
                    status_value = RetrievalStatus.FAILED.value
                    error_message = error_message or "Parsing failed: empty cleaned snapshot"
            else:
                snapshot_hash = compute_content_hash(cleaned_snapshot)
                if source_documents:
                    for doc in source_documents:
                        if not isinstance(doc, dict):
                            continue
                        doc_hash = doc.get("content_hash")
                        c_start = doc.get("char_start")
                        c_end = doc.get("char_end")
                        if doc_hash and c_start is not None and c_end is not None:
                            if c_start < 0 or c_end < c_start or c_end > len(cleaned_snapshot):
                                raise SnapshotHashMismatchError(
                                    f"Document '{doc.get('doc_id')}' char span is out of bounds "
                                    "for cleaned_snapshot."
                                )
                            actual_doc_hash = compute_content_hash(cleaned_snapshot[c_start:c_end])
                            if str(doc_hash).strip().lower() != actual_doc_hash:
                                raise SnapshotHashMismatchError(
                                    f"Document '{doc.get('doc_id')}' content_hash does not match "
                                    "its cleaned_snapshot slice."
                                )
                bundle_hash = compute_bundle_content_hash(source_documents)
                canonical_hash = bundle_hash or snapshot_hash
                accepted_hashes = {canonical_hash, snapshot_hash}
                if content_hash is not None and content_hash.strip().lower() not in accepted_hashes:
                    raise SnapshotHashMismatchError(
                        "Supplied content_hash does not match canonical cleaned_snapshot digest."
                    )
                content_hash = canonical_hash

        canonical_target_url = canonicalize_url(payload.url) or payload.url
        explicit_outcome = payload.outcome
        item_count = payload.item_count
        if explicit_outcome == CrawlOutcome.EMPTY_UNEXPECTED or (
            status_value == RetrievalStatus.SUCCESS.value
            and item_count == 0
            and cleaned_snapshot is None
            and int(source.last_item_count or 0) > 0
        ):
            status_value = RetrievalStatus.FAILED.value
            explicit_outcome = CrawlOutcome.EMPTY_UNEXPECTED
            error_message = (
                error_message or "Empty unexpected crawl: HTTP 200 returned 0 scholarship items."
            )

        resolved_outcome = classify_retrieval_outcome(
            status=status_value,
            http_status_code=payload.http_status_code,
            error=error_message,
            explicit_outcome=explicit_outcome,
        )
        if resolved_outcome in FAILURE_OUTCOMES and status_value == RetrievalStatus.SUCCESS.value:
            status_value = RetrievalStatus.FAILED.value

        if payload.idempotency_key:
            key_seed = f"{payload.source_id}:{payload.idempotency_key}"
            retrieval_id = f"ret_{uuid.uuid5(uuid.NAMESPACE_URL, key_seed).hex[:24]}"
            existing = await self.repository.get_by_id(db, retrieval_id)
            if existing is not None:
                if existing.status == RetrievalStatus.FAILED.value:
                    await self.repository.mark_scholarships_uncertain(
                        db, source, existing.url, attempted_at=existing.retrieved_at
                    )
                return existing
        else:
            retrieval_id = f"ret_{uuid.uuid4().hex[:12]}"

        retrieved_at = payload.retrieved_at or datetime.now(UTC)
        entry = Retrieval(
            id=retrieval_id,
            source_id=payload.source_id,
            url=canonical_target_url,
            status=status_value,
            outcome=resolved_outcome,
            retrieval_origin=payload.retrieval_origin or "automated_crawl",
            item_count=(
                item_count
                if item_count is not None
                else (
                    1 if status_value == RetrievalStatus.SUCCESS.value and cleaned_snapshot else 0
                )
            ),
            http_status_code=payload.http_status_code,
            error=error_message,
            content_hash=content_hash,
            cleaned_snapshot=cleaned_snapshot,
            source_documents=source_documents,
            retrieved_at=retrieved_at,
        )
        prev_consecutive_failures = int(source.consecutive_failures or 0)
        try:
            db.add(entry)
            await db.flush()
            await self.repository.update_source_health_from_retrieval(
                db,
                source,
                entry,
                outcome=resolved_outcome,
                item_count=entry.item_count,
                commit=False,
            )
            if entry.status == RetrievalStatus.FAILED.value:
                await self.repository.mark_scholarships_uncertain(
                    db, source, entry.url, attempted_at=retrieved_at, commit=False
                )
            await db.commit()
            await db.refresh(entry)
        except IntegrityError:
            await db.rollback()
            if not payload.idempotency_key:
                raise
            existing = await self.repository.get_by_id(db, retrieval_id)
            if existing is None:
                raise
            if existing.status == RetrievalStatus.FAILED.value:
                await self.repository.mark_scholarships_uncertain(
                    db, source, existing.url, attempted_at=existing.retrieved_at
                )
            return existing

        try:
            from app.services.email_notification_service import enqueue_admin_source_alert

            await enqueue_admin_source_alert(
                db,
                source=source,
                outcome=resolved_outcome,
                consecutive_failures=int(source.consecutive_failures or 0),
                prev_consecutive_failures=prev_consecutive_failures,
                error_summary=error_message,
                now=retrieved_at,
            )
        except Exception:
            logging.getLogger(__name__).exception(
                "Failed enqueuing source health alert for source '%s'", source.id
            )

        return entry

    async def ingest_and_process_retrieval(
        self,
        db: AsyncSession,
        payload: RetrievalIngestRequest,
        *,
        llm_client: LLMClient | None = None,
        verifier: EvidenceVerifier | None = None,
    ) -> tuple[Retrieval, ProcessRetrievalResult | None]:
        """
        Persist a retrieval attempt and, when a valid cleaned snapshot succeeded,
        process it into scholarship draft versions or admin clarifications.
        """
        retrieval = await self.record_retrieval(db, payload)
        if retrieval.status != RetrievalStatus.SUCCESS.value or not retrieval.cleaned_snapshot:
            return retrieval, None

        from app.services.extraction_review import extraction_review_service

        retrieval_id = retrieval.id
        active_llm = llm_client or extraction_review_service.llm_client
        use_llm = llm_client is not None or active_llm.is_configured
        if settings.AUTO_EXTRACT_ON_INGEST:
            content_hash = compute_bundle_content_hash(
                retrieval.source_documents
            ) or compute_content_hash(retrieval.cleaned_snapshot)
            claim, acquired = await self.repository.try_acquire_claim(
                db, source_id=retrieval.source_id, url=retrieval.url, content_hash=content_hash
            )
            if acquired and claim is not None:
                claim_id, lease = claim.id, claim.claimed_at
                result = ProcessRetrievalResult(retrieval_id, "processed", content_hash)

                async def finish_claim(extraction):
                    # Commit the lease, PDF warnings and draft together so replay is safe.
                    if extraction.clarification:
                        result.clarifications.append(extraction.clarification)
                    if extraction.version:
                        result.created_versions.append(extraction.version)
                    if payload.attachment_warnings:
                        await db.refresh(retrieval)
                        owner = extraction.version or extraction.clarification
                        warning = self._build_attachment_warning_clarification(
                            retrieval=retrieval,
                            scholarship_id=owner.scholarship_id,
                            version_id=extraction.version.id if extraction.version else None,
                            attachment_urls=payload.attachment_urls,
                            attachment_warnings=payload.attachment_warnings,
                        )
                        db.add(warning)
                        result.clarifications.append(warning)
                    await self.repository.mark_claim_processed(
                        db, claim_id, expected_claimed_at=lease
                    )

                try:
                    await extraction_review_service.extract_from_retrieval(
                        db,
                        retrieval_id,
                        llm_client=active_llm if use_llm else None,
                        verify=settings.AUTO_VERIFY_ON_EXTRACT,
                        verifier=verifier,
                        before_commit=finish_claim,
                    )
                except Exception as exc:
                    await db.rollback()
                    await self.repository.release_unfinished_claim(
                        db, claim_id, expected_claimed_at=lease
                    )
                    if not isinstance(exc, LLMExtractionError):
                        raise
                    logging.getLogger(__name__).warning(
                        "Extraction unavailable for retrieval %s; processing raw snapshot",
                        retrieval_id,
                    )
                else:
                    await db.refresh(retrieval)
                    for ver in result.created_versions:
                        await db.refresh(ver)
                    for rev in result.clarifications:
                        await db.refresh(rev)
                    return retrieval, result

        result = await self.process_retrieval(
            db,
            retrieval_id,
            default_title=payload.title,
            default_programme_key=payload.programme_key,
            default_application_cycle=payload.application_cycle,
            attachment_urls=payload.attachment_urls,
            attachment_warnings=payload.attachment_warnings,
        )
        await db.refresh(retrieval)
        return retrieval, result

    async def list_retrieval_history(
        self,
        db: AsyncSession,
        *,
        source_id: str | None = None,
        status: str | None = None,
        skip: int = 0,
        limit: int = 100,
    ) -> list[Retrieval]:
        return await self.repository.list_history(
            db,
            source_id=source_id,
            status=status,
            skip=skip,
            limit=limit,
        )

    async def list_retrieval_source_summaries(
        self,
        db: AsyncSession,
    ) -> list[RetrievalSourceSummary]:
        return await self.repository.list_source_retrieval_summaries(db)

    @staticmethod
    def _build_attachment_warning_clarification(
        *,
        retrieval: Retrieval,
        scholarship_id: str,
        version_id: str | None,
        attachment_urls: Sequence[str] | None,
        attachment_warnings: Sequence[str],
    ) -> ExtractionReview:
        return ExtractionReview(
            id=f"rev_{uuid.uuid4().hex[:12]}",
            scholarship_id=scholarship_id,
            source_url=retrieval.url,
            extracted_data={
                "retrieval_id": retrieval.id,
                "source_id": retrieval.source_id,
                "content_hash": retrieval.content_hash,
                "scholarship_version_id": version_id,
                "attachment_urls": list(attachment_urls or []),
                "attachment_warnings": list(attachment_warnings),
                "clarification_reason": "unreadable_pdf_attachment",
                "cleaned_snapshot": retrieval.cleaned_snapshot,
            },
            review_status="needs_clarification",
            admin_notes=(
                "Unreadable PDF attachment(s) flagged for review: " + "; ".join(attachment_warnings)
            ),
        )

    async def _record_duplicate_attachment_warnings(
        self,
        db: AsyncSession,
        *,
        retrieval: Retrieval,
        default_title: str | None,
        default_programme_key: str | None,
        attachment_urls: Sequence[str] | None,
        attachment_warnings: Sequence[str],
    ) -> list[ExtractionReview]:
        """Surface new attachment warnings on unchanged snapshots without creating drafts."""
        warnings_list = list(attachment_warnings)
        if not warnings_list:
            return []

        source = await self.repository.get_source_by_id(db, retrieval.source_id)
        provider = source.name if source else retrieval.source_id
        programme_key = default_programme_key or _derive_programme_key_from_url(retrieval.url)
        scholarship = await self.repository.find_scholarship(
            db,
            provider=provider,
            programme_key=programme_key,
            official_portal_url=retrieval.url,
            title=default_title,
            source_id=retrieval.source_id,
        )
        if scholarship is None:
            return []

        matching_version = (
            (
                await db.execute(
                    select(ScholarshipVersion)
                    .join(Retrieval, ScholarshipVersion.retrieval_id == Retrieval.id)
                    .where(
                        ScholarshipVersion.scholarship_id == scholarship.id,
                        Retrieval.source_id == retrieval.source_id,
                        Retrieval.url == retrieval.url,
                        Retrieval.content_hash == retrieval.content_hash,
                    )
                    .order_by(
                        ScholarshipVersion.version_number.desc(),
                        ScholarshipVersion.created_at.desc(),
                    )
                    .limit(1)
                )
            )
            .scalars()
            .first()
        )
        target_version_id = matching_version.id if matching_version is not None else None

        existing_reviews = (
            await db.execute(
                select(ExtractionReview).where(
                    ExtractionReview.scholarship_id == scholarship.id,
                    ExtractionReview.review_status == "needs_clarification",
                )
            )
        ).scalars()
        for existing in existing_reviews:
            data = existing.extracted_data or {}
            if (
                data.get("clarification_reason") == "unreadable_pdf_attachment"
                and data.get("scholarship_version_id") == target_version_id
                and data.get("attachment_warnings") == warnings_list
            ):
                if target_version_id is not None:
                    return []
                if (
                    existing.source_url == retrieval.url
                    and data.get("content_hash") == retrieval.content_hash
                ):
                    return []

        clarification = self._build_attachment_warning_clarification(
            retrieval=retrieval,
            scholarship_id=scholarship.id,
            version_id=target_version_id,
            attachment_urls=attachment_urls,
            attachment_warnings=warnings_list,
        )
        db.add(clarification)
        await db.commit()
        await db.refresh(clarification)
        return [clarification]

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
    ):
        """Re-run extraction and evidence verification on an existing stored snapshot."""
        from app.services.extraction_review import extraction_review_service

        return await extraction_review_service.reextract_retrieval(
            db,
            retrieval_id,
            force=force,
            llm_client=llm_client,
            verify=verify,
            verifier=verifier,
            audit_admin_id=audit_admin_id,
        )

    async def process_retrieval(
        self,
        db: AsyncSession,
        retrieval_id: str,
        *,
        programmes: Sequence[ExtractedProgrammeCandidate] | None = None,
        attachment_texts: Sequence[str] | None = None,
        attachment_urls: Sequence[str] | None = None,
        attachment_warnings: Sequence[str] | None = None,
        stale_after_seconds: int = 300,
        default_title: str | None = None,
        default_programme_key: str | None = None,
        default_application_cycle: str | None = None,
    ) -> ProcessRetrievalResult:
        """
        Process a successful retrieval with atomic claim deduplication,
        stable scholarship matching, and cycle-aware draft versioning.
        """
        retrieval = await self.repository.get_by_id(db, retrieval_id)
        if retrieval is None:
            raise RetrievalNotFoundError(f"Retrieval '{retrieval_id}' does not exist.")
        if retrieval.status != RetrievalStatus.SUCCESS.value:
            raise ValueError(
                f"Cannot process retrieval '{retrieval_id}' with status '{retrieval.status}'."
            )
        if not retrieval.cleaned_snapshot or not retrieval.cleaned_snapshot.strip():
            raise ValueError(f"Retrieval '{retrieval_id}' has no cleaned snapshot to process.")

        bundle_hash = (
            compute_bundle_content_hash(retrieval.source_documents)
            if not attachment_texts
            else None
        )
        content_hash = bundle_hash or compute_content_hash(
            retrieval.cleaned_snapshot, attachment_texts=attachment_texts
        )
        if retrieval.content_hash != content_hash:
            retrieval.content_hash = content_hash

        # Acquire claim and immediately enter cleanup guard using exact lease generation
        claim, acquired = await self.repository.try_acquire_claim(
            db,
            source_id=retrieval.source_id,
            url=retrieval.url,
            content_hash=content_hash,
            stale_after_seconds=stale_after_seconds,
        )
        if not acquired or claim is None:
            duplicate_clarifications: list[ExtractionReview] = []
            if claim is not None and claim.processed_at is not None:
                retrieval.outcome = CrawlOutcome.SUCCESS_NO_CHANGE.value
                source_obj = await self.repository.get_source_by_id(db, retrieval.source_id)
                if source_obj is not None:
                    await self.repository.update_source_health_from_retrieval(
                        db,
                        source_obj,
                        retrieval,
                        outcome=CrawlOutcome.SUCCESS_NO_CHANGE.value,
                        item_count=0,
                        commit=False,
                    )
                await db.commit()
                await self.repository.refresh_verified_scholarships(
                    db,
                    source_id=retrieval.source_id,
                    url=retrieval.url,
                    content_hash=content_hash,
                    verified_at=retrieval.retrieved_at,
                )
                if attachment_warnings:
                    duplicate_clarifications = await self._record_duplicate_attachment_warnings(
                        db,
                        retrieval=retrieval,
                        default_title=default_title,
                        default_programme_key=default_programme_key,
                        attachment_urls=attachment_urls,
                        attachment_warnings=attachment_warnings,
                    )
            return ProcessRetrievalResult(
                retrieval_id=retrieval.id,
                claim_status="duplicate_skipped",
                content_hash=content_hash,
                clarifications=duplicate_clarifications,
            )

        claim_id = claim.id
        lease_claimed_at = claim.claimed_at
        created_versions: list[ScholarshipVersion] = []
        clarifications: list[ExtractionReview] = []

        try:
            source = await self.repository.get_source_by_id(db, retrieval.source_id)
            default_provider = source.name if source else retrieval.source_id

            candidates = (
                list(programmes)
                if programmes is not None
                else [
                    ExtractedProgrammeCandidate(
                        title=default_title
                        or _derive_title_from_snapshot(retrieval.cleaned_snapshot, retrieval.url),
                        provider=default_provider,
                        official_portal_url=retrieval.url,
                        programme_key=default_programme_key
                        or _derive_programme_key_from_url(retrieval.url),
                        application_cycle=default_application_cycle,
                    )
                ]
            )

            for cand in candidates:
                scholarship = await self.repository.get_or_create_scholarship(
                    db,
                    source_id=retrieval.source_id,
                    title=cand.title,
                    provider=cand.provider,
                    programme_key=cand.programme_key,
                    official_portal_url=cand.official_portal_url,
                    deadline=cand.deadline,
                    last_verified_at=retrieval.retrieved_at,
                )

                if cand.section_text is not None:
                    cycle_source_text = cand.section_text
                elif len(candidates) == 1:
                    cycle_source_text = retrieval.cleaned_snapshot
                else:
                    cycle_source_text = ""

                if cand.application_cycle is not None:
                    normalized_explicit = _normalize_cycle_label(cand.application_cycle)
                    cycle_res = CycleResolution(
                        application_cycle=normalized_explicit,
                        cycle_status=(
                            CycleStatus.RECURRING_NO_EXACT_DATE
                            if normalized_explicit and _looks_recurring_cycle(normalized_explicit)
                            else (
                                CycleStatus.EXPLICIT
                                if normalized_explicit
                                else CycleStatus.UNSPECIFIED
                            )
                        ),
                    )
                else:
                    cycle_res = resolve_cycle_info(cycle_source_text)

                cycle = cycle_res.application_cycle
                if cycle is None:
                    notes = "Source did not clearly identify an application cycle."
                    extra_data: dict[str, Any] = {
                        "retrieval_id": retrieval.id,
                        "source_id": retrieval.source_id,
                        "programme_key": cand.programme_key,
                        "title": cand.title,
                        "provider": cand.provider,
                        "deadline": cand.deadline.isoformat() if cand.deadline else None,
                        "cleaned_snapshot": (
                            cand.section_text
                            if cand.section_text is not None
                            else retrieval.cleaned_snapshot
                        ),
                        "clarification_reason": "application_cycle_missing",
                        "raw_extracted_data": cand.raw_extracted_data,
                    }
                    if attachment_urls:
                        extra_data["attachment_urls"] = list(attachment_urls)
                    if attachment_warnings:
                        extra_data["attachment_warnings"] = list(attachment_warnings)
                        notes = f"{notes} Unreadable PDF attachment(s): " + "; ".join(
                            attachment_warnings
                        )
                    clarification = ExtractionReview(
                        id=f"rev_{uuid.uuid4().hex[:12]}",
                        scholarship_id=scholarship.id,
                        source_url=retrieval.url,
                        extracted_data=extra_data,
                        review_status="needs_clarification",
                        admin_notes=notes,
                    )
                    db.add(clarification)
                    clarifications.append(clarification)
                    continue

                canon_portal_url = (
                    canonicalize_url(cand.official_portal_url) or cand.official_portal_url
                )
                cross_dup = await self.repository.find_cross_portal_duplicate(
                    db,
                    source_id=retrieval.source_id,
                    canonical_url=canon_portal_url,
                    provider=cand.provider,
                    title=cand.title,
                )
                version = await self.repository.create_next_version(
                    db,
                    scholarship_id=scholarship.id,
                    retrieval_id=retrieval.id,
                    application_cycle=cycle,
                    cycle_status=(
                        cycle_res.cycle_status.value
                        if cycle_res.cycle_status
                        in (CycleStatus.RECURRING_NO_EXACT_DATE, CycleStatus.CLOSED)
                        else None
                    ),
                    title=cand.title,
                    description=cand.description,
                    coverage_details=cand.coverage_details,
                    deadline=cand.deadline,
                    raw_extracted_data=cand.raw_extracted_data,
                )
                if cross_dup is None:
                    version.canonical_url = await self.repository.resolve_unique_canonical_url(
                        db,
                        canonical_url=canon_portal_url,
                        application_cycle=cycle,
                        version_number=version.version_number,
                        scholarship_id=scholarship.id,
                        programme_key=scholarship.programme_key,
                    )
                else:
                    existing_warnings = list(version.extraction_warnings or [])
                    existing_warnings.append(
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
                    version.extraction_warnings = existing_warnings
                created_versions.append(version)

                if cycle_res.cycle_status == CycleStatus.RECURRING_NO_EXACT_DATE:
                    recurring_clarification = ExtractionReview(
                        id=f"rev_{uuid.uuid4().hex[:12]}",
                        scholarship_id=scholarship.id,
                        source_url=retrieval.url,
                        extracted_data={
                            "retrieval_id": retrieval.id,
                            "source_id": retrieval.source_id,
                            "scholarship_version_id": version.id,
                            "programme_key": cand.programme_key,
                            "title": cand.title,
                            "provider": cand.provider,
                            "application_cycle": cycle,
                            "cycle_status": cycle_res.cycle_status.value,
                            "deadline": cand.deadline.isoformat() if cand.deadline else None,
                            "cleaned_snapshot": (
                                cand.section_text
                                if cand.section_text is not None
                                else retrieval.cleaned_snapshot
                            ),
                            "clarification_reason": "exact_deadline_unconfirmed",
                            "raw_extracted_data": cand.raw_extracted_data,
                        },
                        review_status="needs_clarification",
                        admin_notes=(
                            "Needs clarification: exact closing deadline and calendar year "
                            "unconfirmed for recurring annual cycle."
                        ),
                    )
                    db.add(recurring_clarification)
                    clarifications.append(recurring_clarification)

            if attachment_warnings and created_versions:
                target_version = created_versions[0] if len(created_versions) == 1 else None
                pdf_clarification = self._build_attachment_warning_clarification(
                    retrieval=retrieval,
                    scholarship_id=created_versions[0].scholarship_id,
                    version_id=target_version.id if target_version else None,
                    attachment_urls=attachment_urls,
                    attachment_warnings=attachment_warnings,
                )
                db.add(pdf_clarification)
                clarifications.append(pdf_clarification)

            await self.repository.mark_claim_processed(
                db,
                claim_id,
                expected_claimed_at=lease_claimed_at,
            )
            await db.commit()
            for ver in created_versions:
                await db.refresh(ver)
            for rev in clarifications:
                await db.refresh(rev)
        except Exception:
            await db.rollback()
            await self.repository.release_unfinished_claim(
                db,
                claim_id,
                expected_claimed_at=lease_claimed_at,
            )
            raise

        return ProcessRetrievalResult(
            retrieval_id=retrieval.id,
            claim_status="processed",
            content_hash=content_hash,
            created_versions=created_versions,
            clarifications=clarifications,
        )


ingestion_service = IngestionService()
