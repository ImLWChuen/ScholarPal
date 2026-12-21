import hashlib
import json
from collections.abc import Sequence
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients.evidence_verifier.base import (
    EvidenceVerifier,
    EvidenceVerifierError,
    VerificationClaim,
    VerificationOutcome,
)
from app.clients.evidence_verifier.factory import create_evidence_verifier
from app.core.config import settings
from app.domain.eligibility_impact.models import Requirement
from app.domain.extraction_review.models import EvidenceCheck
from app.domain.extraction_review.schemas import EvidenceVerificationHandoff, ExtractedRequirement
from app.domain.scholarship_discovery.models import ScholarshipVersion
from app.domain.shared_enums import EvidenceLabel
from app.repositories.audit_repository import audit_log_repository
from app.repositories.base import supports_row_locks, with_row_lock
from app.repositories.retrieval_repository import retrieval_repository
from app.repositories.review_repository import ReviewNotFoundError, review_repository
from app.services.ingestion import resolve_retrieval_source_documents
from app.services.numeric_verifier import verify_numeric_claim
from app.services.source_excerpt import locate_excerpt


def resolve_provenance_for_span(
    char_start: int | None,
    char_end: int | None,
    source_documents: Sequence[dict] | None,
    *,
    fallback_url: str | None = None,
    fallback_hash: str | None = None,
) -> dict[str, str | None]:
    """
    Map a located ``char_start..char_end`` character span inside a cleaned snapshot
    back to its exact originating document (``doc_main``, ``doc_faq_1``, ``doc_pdf_1``).
    Falls back cleanly for legacy retrievals without multi-doc manifests.
    """
    docs = [doc for doc in (source_documents or []) if isinstance(doc, dict)]
    if docs and char_start is not None:
        for doc in docs:
            start = doc.get("char_start")
            end = doc.get("char_end")
            if start is None or end is None:
                continue
            start_i = int(start)
            end_i = int(end)
            if start_i <= char_start < end_i or (
                start_i <= char_start <= end_i and char_start == char_end
            ):
                return {
                    "source_doc_id": doc.get("doc_id"),
                    "source_url": doc.get("url") or fallback_url,
                    "source_type": doc.get("source_type"),
                    "source_doc_hash": doc.get("content_hash") or fallback_hash,
                }
        # Secondary overlap check when an excerpt starts slightly before a section boundary
        if char_end is not None:
            for doc in docs:
                start = doc.get("char_start")
                end = doc.get("char_end")
                if start is None or end is None:
                    continue
                if max(int(start), char_start) < min(int(end), char_end):
                    return {
                        "source_doc_id": doc.get("doc_id"),
                        "source_url": doc.get("url") or fallback_url,
                        "source_type": doc.get("source_type"),
                        "source_doc_hash": doc.get("content_hash") or fallback_hash,
                    }

    if len(docs) == 1:
        only = docs[0]
        return {
            "source_doc_id": only.get("doc_id"),
            "source_url": only.get("url") or fallback_url,
            "source_type": only.get("source_type"),
            "source_doc_hash": only.get("content_hash") or fallback_hash,
        }

    return {
        "source_doc_id": None,
        "source_url": fallback_url,
        "source_type": "main_html" if (fallback_url and not docs) else None,
        "source_doc_hash": fallback_hash,
    }


def _claim_fingerprint(req: Requirement) -> str:
    claim = (
        req.type,
        req.operator,
        req.value,
        req.is_mandatory,
        req.is_subjective,
        req.source_excerpt,
    )
    return hashlib.sha256(json.dumps(claim, sort_keys=True).encode()).hexdigest()


def _outcome(
    claim,
    layer,
    explanation,
    *,
    label=EvidenceLabel.UNCLEAR,
    confidence=0.0,
    provider="deterministic",
):
    probs = {"supported": 0.0, "contradicted": 0.0, "unclear": 1.0}
    if label != EvidenceLabel.UNCLEAR:
        probs[label.value] = confidence
        probs["unclear"] = round(1 - confidence, 4)
    return VerificationOutcome(
        claim_id=claim.claim_id,
        layer_used=layer,
        label=label,
        confidence=confidence,
        provider_name=provider,
        probabilities=probs,
        evidence_excerpt=claim.source_excerpt,
        excerpt_location=claim.excerpt_location,
        qualifier_warning=bool(claim.qualifiers_in_excerpt_only),
        qualifiers=claim.qualifiers_in_excerpt_only,
        explanation=explanation,
    )


class EvidenceVerificationService:
    async def verify_handoffs(
        self,
        *,
        snapshot: str,
        handoffs: Sequence[EvidenceVerificationHandoff],
        verifier: EvidenceVerifier | None = None,
        source_documents: Sequence[dict] | None = None,
    ) -> list[VerificationOutcome]:
        outcomes = {}
        deferred = []
        ids = [h.requirement_id or f"claim_{i}" for i, h in enumerate(handoffs)]
        if len(set(ids)) != len(ids):
            raise ValueError("Claim IDs must be unique")
        docs_by_id = {
            str(doc["doc_id"]): doc
            for doc in (source_documents or [])
            if isinstance(doc, dict)
            and doc.get("doc_id")
            and doc.get("char_start") is not None
            and doc.get("char_end") is not None
            and int(doc["char_end"]) > int(doc["char_start"])
        }
        for claim_id, handoff in zip(ids, handoffs, strict=True):
            req = handoff.requirement
            loc = None
            origin_doc = docs_by_id.get(req.source_doc_id or "")
            if origin_doc is not None and snapshot:
                d_start = int(origin_doc["char_start"])
                d_end = int(origin_doc["char_end"])
                doc_slice = snapshot[d_start:d_end]
                scoped_loc = locate_excerpt(
                    doc_slice,
                    req.source_excerpt,
                    section_hint=handoff.programme_scope,
                )
                if scoped_loc["status"] == "located" and scoped_loc["start"] is not None:
                    abs_start = d_start + scoped_loc["start"]
                    abs_end = d_start + scoped_loc["end"]
                    loc = {
                        **scoped_loc,
                        "start": abs_start,
                        "end": abs_end,
                        "matched_text": snapshot[abs_start:abs_end],
                        "context": snapshot[max(0, abs_start - 160) : abs_end + 160],
                    }
            if loc is None:
                loc = locate_excerpt(
                    snapshot,
                    req.source_excerpt,
                    section_hint=handoff.programme_scope,
                )
            claim = VerificationClaim(
                claim_id=claim_id,
                req_type=req.type.value,
                operator=req.operator.value,
                value=req.value,
                is_subjective=req.is_subjective,
                is_mandatory=req.is_mandatory,
                programme_scope=handoff.programme_scope,
                contextual_claim=handoff.contextual_claim,
                source_excerpt=loc["matched_text"],
                excerpt_location=loc,
                qualifiers_in_excerpt_only=handoff.qualifiers_in_excerpt_only,
            )
            if loc["status"] != "located":
                reason = ", ".join([loc["status"], *loc["warnings"]])
                outcomes[claim_id] = _outcome(claim, "layer1_locator", reason)
                continue
            numeric = verify_numeric_claim(
                req_type=claim.req_type,
                operator=claim.operator,
                value=claim.value,
                source_excerpt=claim.source_excerpt,
                excerpt_location=loc,
            )
            claim.qualifiers_in_excerpt_only = list(
                dict.fromkeys([*numeric.qualifiers, *claim.qualifiers_in_excerpt_only])
            )
            if numeric.verdict is not None and not claim.is_subjective:
                outcomes[claim_id] = _outcome(
                    claim,
                    "layer2_numeric",
                    numeric.explanation,
                    label=numeric.verdict,
                    confidence=numeric.confidence,
                )
            else:
                claim.numeric_precheck = numeric.model_dump(mode="json")
                deferred.append(claim)
        if deferred:
            provider = verifier.provider_name if verifier else settings.EVIDENCE_VERIFIER_PROVIDER
            try:
                active = verifier or create_evidence_verifier()
                batch = await active.verify_batch(snapshot=snapshot, claims=deferred)
                for claim in deferred:
                    result = batch.get(claim.claim_id)
                    if result is None or result.claim_id != claim.claim_id:
                        raise EvidenceVerifierError("Missing or mismatched provider result")
                    qualifiers = list(
                        dict.fromkeys([*claim.qualifiers_in_excerpt_only, *result.qualifiers])
                    )
                    outcomes[claim.claim_id] = result.model_copy(
                        update={
                            "evidence_excerpt": claim.source_excerpt,
                            "excerpt_location": claim.excerpt_location,
                            "qualifiers": qualifiers,
                            "qualifier_warning": bool(qualifiers) or result.qualifier_warning,
                        }
                    )
            except EvidenceVerifierError as exc:
                for claim in deferred:
                    outcomes[claim.claim_id] = _outcome(
                        claim,
                        "fallback_unavailable",
                        f"Verification provider unavailable: {exc}",
                        provider=provider,
                    )
        return [outcomes[i] for i in ids]

    async def verify_version(
        self,
        db: AsyncSession,
        version_id: str,
        *,
        verifier: EvidenceVerifier | None = None,
        audit_admin_id: str | None = None,
        require_editable: bool = False,
    ) -> list[EvidenceCheck]:
        started_here = not db.in_transaction()
        version = await db.get(ScholarshipVersion, version_id)
        if version is None:
            raise ReviewNotFoundError(f"Unknown scholarship version: {version_id}")
        retrieval = (
            await retrieval_repository.get_by_id(db, version.retrieval_id)
            if version.retrieval_id
            else None
        )
        snapshot = (retrieval.cleaned_snapshot or "") if retrieval else ""
        requirements = (
            await db.scalars(
                select(Requirement)
                .where(Requirement.scholarship_version_id == version_id)
                .order_by(Requirement.created_at, Requirement.id)
            )
        ).all()
        raw_req_doc_ids: dict[tuple[str, str, str, str | None], str] = {}
        if isinstance(version.raw_extracted_data, dict):
            for raw_r in version.raw_extracted_data.get("requirements") or []:
                if isinstance(raw_r, dict) and raw_r.get("source_doc_id"):
                    r_key = (
                        str(raw_r.get("type") or ""),
                        str(raw_r.get("operator") or ""),
                        json.dumps(raw_r.get("value"), sort_keys=True, default=str),
                        raw_r.get("source_excerpt"),
                    )
                    raw_req_doc_ids[r_key] = str(raw_r["source_doc_id"])

        handoffs = []
        for req in requirements:
            extracted_req = ExtractedRequirement.model_validate(req, from_attributes=True)
            r_key = (
                req.type,
                req.operator,
                json.dumps(req.value, sort_keys=True, default=str),
                req.source_excerpt,
            )
            recovered_doc_id = raw_req_doc_ids.get(r_key)
            if recovered_doc_id and not extracted_req.source_doc_id:
                extracted_req = extracted_req.model_copy(update={"source_doc_id": recovered_doc_id})
            handoffs.append(
                EvidenceVerificationHandoff(
                    requirement_id=req.id,
                    scholarship_version_id=version_id,
                    retrieval_id=version.retrieval_id,
                    fixture_path=None if version.retrieval_id else "db_snapshot",
                    programme_scope=version.title,
                    requirement=extracted_req,
                )
            )
        initial = {r.id: _claim_fingerprint(r) for r in requirements}
        retrieval_id = retrieval.id if retrieval else None
        source_documents = resolve_retrieval_source_documents(retrieval)
        fallback_url = retrieval.url if retrieval else None
        fallback_hash = retrieval.content_hash if retrieval else None
        if db.in_transaction() and not (db.new or db.dirty or db.deleted):
            if started_here:
                # End our read-only transaction without expiring the caller's extraction result.
                await db.commit()
            else:
                await db.rollback()
        outcomes = await self.verify_handoffs(
            snapshot=snapshot,
            handoffs=handoffs,
            verifier=verifier,
            source_documents=source_documents,
        )
        insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else pg_insert
        try:
            if require_editable:
                await review_repository._editable_version(db, version_id)
            else:
                if not supports_row_locks(db):
                    await db.execute(
                        update(ScholarshipVersion)
                        .where(ScholarshipVersion.id == version_id)
                        .values(version_number=ScholarshipVersion.version_number)
                    )
                stmt = select(ScholarshipVersion.id).where(ScholarshipVersion.id == version_id)
                if await db.scalar(with_row_lock(stmt, db)) is None:
                    raise ReviewNotFoundError("Version no longer exists.")
            current = await db.scalars(
                select(Requirement)
                .where(Requirement.scholarship_version_id == version_id)
                .execution_options(populate_existing=True)
            )
            fingerprints = {r.id: _claim_fingerprint(r) for r in current}
            valid = [
                o
                for o in outcomes
                if o.claim_id in fingerprints
                and fingerprints[o.claim_id] == initial.get(o.claim_id)
            ]
            skipped_count = len(outcomes) - len(valid)
            outcomes = valid
            has_ai_unavailable = any(o.layer_used == "fallback_unavailable" for o in outcomes)
            for outcome in outcomes:
                loc = outcome.excerpt_location or {}
                provenance = resolve_provenance_for_span(
                    loc.get("start"),
                    loc.get("end"),
                    source_documents,
                    fallback_url=fallback_url,
                    fallback_hash=fallback_hash,
                )
                values = {
                    "retrieval_id": retrieval_id,
                    "jev_label": outcome.label.value,
                    "probabilities": outcome.probabilities,
                    "confidence": outcome.confidence,
                    "evidence_excerpt": outcome.evidence_excerpt,
                    "source_doc_id": provenance["source_doc_id"],
                    "source_url": provenance["source_url"],
                    "source_type": provenance["source_type"],
                    "source_doc_hash": provenance["source_doc_hash"],
                    "provider_name": outcome.provider_name,
                    "model_id": outcome.model_id,
                    "explanation": outcome.explanation or None,
                }
                stmt = insert(EvidenceCheck).values(
                    id=f"evc_{uuid4().hex[:12]}",
                    scholarship_version_id=version_id,
                    requirement_id=outcome.claim_id,
                    **values,
                )
                keys = ["scholarship_version_id", "requirement_id"]
                if outcome.layer_used == "fallback_unavailable" or not snapshot:
                    stmt = stmt.on_conflict_do_nothing(index_elements=keys)
                else:
                    stmt = stmt.on_conflict_do_update(index_elements=keys, set_=values)
                await db.execute(stmt)

            version_row = await db.get(ScholarshipVersion, version_id)
            if version_row is not None:
                if has_ai_unavailable:
                    version_row.ai_verification_status = "ai_pending"
                    existing_warnings = list(version_row.extraction_warnings or [])
                    if not any(
                        isinstance(w, dict) and w.get("code") == "AI_UNAVAILABLE_MANUAL_REVIEW"
                        for w in existing_warnings
                    ):
                        existing_warnings.append(
                            {
                                "code": "AI_UNAVAILABLE_MANUAL_REVIEW",
                                "severity": "warning",
                                "field": "evidence_checks",
                                "message": (
                                    "AI evidence verifier was unavailable (missing key, "
                                    "timeout, or open circuit breaker); manual review required."
                                ),
                            }
                        )
                        version_row.extraction_warnings = existing_warnings
                elif outcomes and all(
                    o.provider_name in {"deterministic", "deterministic_only"} for o in outcomes
                ):
                    version_row.ai_verification_status = "deterministic_only"
                else:
                    version_row.ai_verification_status = "verified"
                    if version_row.extraction_warnings:
                        filtered = [
                            w
                            for w in version_row.extraction_warnings
                            if not (
                                isinstance(w, dict)
                                and w.get("code") == "AI_UNAVAILABLE_MANUAL_REVIEW"
                            )
                        ]
                        version_row.extraction_warnings = filtered or None
            rows = (
                await db.scalars(
                    select(EvidenceCheck)
                    .where(
                        EvidenceCheck.scholarship_version_id == version_id,
                        EvidenceCheck.requirement_id.in_([o.claim_id for o in outcomes]),
                    )
                    .execution_options(populate_existing=True)
                )
            ).all()
            by_id = {row.requirement_id: row for row in rows}
            ordered = [by_id[o.claim_id] for o in outcomes]
            if audit_admin_id is not None:
                await audit_log_repository.record_event(
                    db,
                    actor_id=audit_admin_id,
                    action="evidence_reverified",
                    entity_type="scholarship_version",
                    entity_id=version_id,
                    changes={"checked_count": len(ordered), "skipped_stale_count": skipped_count},
                    commit=False,
                )
            await db.commit()
            return ordered
        except Exception:
            await db.rollback()
            raise


evidence_verification_service = EvidenceVerificationService()
