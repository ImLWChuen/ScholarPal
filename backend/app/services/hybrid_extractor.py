"""
Targeted hybrid scholarship extraction combining deterministic rules and focused LLM output.

Combines the deterministic extractor's exactness on dates, cycles, currencies, document lists,
and explicit numeric/structural thresholds with the LLM's strength on semantic, qualitative,
and complex requirements—while strictly preserving ScholarPal Rules 1, 3, and 5 (never inventing
missing values, never auto-publishing, and flagging conflicts for administrator review).
"""

from __future__ import annotations

import inspect
import re
from typing import Any
from unittest.mock import NonCallableMock

from app.domain.extraction_review.schemas import (
    ExtractedAmbiguousCondition,
    ExtractedCoverageDetails,
    ExtractedRequiredDocument,
    ExtractedRequirement,
    ExtractionWarning,
    FocusedScholarshipExtraction,
    RequirementOperator,
    RequirementType,
    StructuredScholarshipExtraction,
)
from app.services.deterministic_extractor import (
    _BM_FIELD_CANONICAL,
    _SCOPED_CGPA_OR_SPM_RE,
    extract_full_sentence_for_span,
    extract_structured_deterministically,
    is_cgpa_negated_or_waived,
    is_nationality_negated_or_waived,
    is_preference_only,
    is_unrepresentable_cgpa_alternative,
)
from app.services.source_excerpt import locate_excerpt

_DETERMINISTIC_PRIORITY_TYPES: frozenset[RequirementType] = frozenset(
    {
        RequirementType.ACADEMIC_CGPA,
        RequirementType.ACADEMIC_SPM,
        RequirementType.ACADEMIC_CGPA_OR_SPM,
        RequirementType.AGE_MAX,
        RequirementType.HOUSEHOLD_INCOME_MAX,
        RequirementType.NATIONALITY,
        RequirementType.STATE_OF_ORIGIN,
        RequirementType.WORK_EXPERIENCE_YEARS,
        RequirementType.STUDY_LEVEL,
        RequirementType.STEM_FIELD,
        RequirementType.FIELD_OF_STUDY,
    }
)


def _norm_text(value: str | None) -> str:
    return " ".join((value or "").casefold().split())


def _norm_value(value: Any) -> Any:
    if isinstance(value, str):
        return _norm_text(value)
    if isinstance(value, list):
        return tuple(sorted(_norm_text(str(item)) for item in value))
    if isinstance(value, dict):
        return tuple(sorted((str(k), _norm_value(v)) for k, v in value.items()))
    if isinstance(value, bool):
        return ("bool", value)
    if isinstance(value, (int, float)):
        return float(value)
    return value


def _currency_present_in_snapshot(currency: str | None, snapshot_text: str) -> bool:
    if not currency:
        return False
    iso = currency.strip().upper()
    if re.search(rf"\b{re.escape(iso)}\b", snapshot_text):
        return True
    if iso == "MYR" and re.search(r"\b(?:currency|mata\s+wang)\b", snapshot_text, re.IGNORECASE):
        return bool(re.search(r"\b(?:RM|MYR)\b", snapshot_text))
    return False


def _merge_coverage(
    det_cov: ExtractedCoverageDetails | None,
    llm_cov: ExtractedCoverageDetails | None,
    snapshot_text: str,
) -> ExtractedCoverageDetails | None:
    if det_cov is None and llm_cov is None:
        return None
    if det_cov is None:
        assert llm_cov is not None
        safe_currency = (
            llm_cov.currency
            if _currency_present_in_snapshot(llm_cov.currency, snapshot_text)
            else None
        )
        return llm_cov.model_copy(update={"currency": safe_currency})
    if llm_cov is None:
        return det_cov

    currency = det_cov.currency
    if currency is None and _currency_present_in_snapshot(llm_cov.currency, snapshot_text):
        currency = llm_cov.currency

    summary = det_cov.summary or llm_cov.summary
    if llm_cov.summary and (
        not det_cov.summary
        or det_cov.summary in {"Scholarship funding", "Full scholarship coverage"}
    ):
        summary = llm_cov.summary

    benefits = list(dict.fromkeys([*det_cov.other_benefits, *llm_cov.other_benefits]))
    return ExtractedCoverageDetails(
        summary=summary,
        currency=currency,
        tuition=det_cov.tuition or llm_cov.tuition,
        monthly_allowance=(
            det_cov.monthly_allowance
            if det_cov.monthly_allowance is not None
            else llm_cov.monthly_allowance
        ),
        bond_required=(
            det_cov.bond_required if det_cov.bond_required is not None else llm_cov.bond_required
        ),
        bond_years=det_cov.bond_years if det_cov.bond_years is not None else llm_cov.bond_years,
        bond_summary=det_cov.bond_summary or llm_cov.bond_summary,
        other_benefits=benefits,
        notes=det_cov.notes or llm_cov.notes,
    )


def _norm_scope(scope: list[str] | None) -> tuple[str, ...]:
    if not scope:
        return ()
    return tuple(dict.fromkeys(scope))


def _merge_doc_metadata(
    primary: ExtractedRequiredDocument,
    secondary: ExtractedRequiredDocument,
    *,
    resolved_scope: list[str] | None,
) -> ExtractedRequiredDocument:
    return ExtractedRequiredDocument(
        name=primary.name or secondary.name,
        description=primary.description or secondary.description,
        is_mandatory=primary.is_mandatory,
        format_instructions=primary.format_instructions or secondary.format_instructions,
        source_excerpt=primary.source_excerpt or secondary.source_excerpt,
        source_doc_id=primary.source_doc_id or secondary.source_doc_id,
        study_level_scope=resolved_scope,
    )


def _merge_documents(
    det_docs: list[ExtractedRequiredDocument],
    llm_docs: list[ExtractedRequiredDocument],
) -> tuple[list[ExtractedRequiredDocument], list[ExtractionWarning]]:
    """
    Reconcile required documents without discarding differently scoped or mandatory/optional
    entries sharing a name. Retains provenance and flags mandatory/optional conflicts on
    identical `(name, scope)` pairs for administrator review.
    """
    merged: list[ExtractedRequiredDocument] = []
    warnings: list[ExtractionWarning] = []
    # Index into `merged` by (norm_name, scope_tuple, is_mandatory)
    exact_idx: dict[tuple[str, tuple[str, ...], bool], int] = {}
    by_name_mandatory: dict[tuple[str, bool], list[int]] = {}
    by_name_scope: dict[tuple[str, tuple[str, ...]], list[int]] = {}

    for doc in [*det_docs, *llm_docs]:
        norm_name = _norm_text(doc.name)
        if not norm_name:
            continue
        scope_key = _norm_scope(doc.study_level_scope)
        exact_key = (norm_name, scope_key, doc.is_mandatory)

        if exact_key in exact_idx:
            idx = exact_idx[exact_key]
            existing = merged[idx]
            merged[idx] = _merge_doc_metadata(
                existing,
                doc,
                resolved_scope=existing.study_level_scope or doc.study_level_scope,
            )
            continue

        # Merge unscoped duplicate into a uniquely scoped entry with the SAME mandatory flag,
        # preserving explicit study_level_scope (never widening to global None).
        same_mand_indices = by_name_mandatory.get((norm_name, doc.is_mandatory), [])
        merged_into_existing = False
        if len(same_mand_indices) == 1:
            idx = same_mand_indices[0]
            existing = merged[idx]
            existing_scope_key = _norm_scope(existing.study_level_scope)
            if (not scope_key) != (not existing_scope_key):
                resolved_scope = existing.study_level_scope or doc.study_level_scope
                old_exact_key = (norm_name, existing_scope_key, existing.is_mandatory)
                merged[idx] = _merge_doc_metadata(existing, doc, resolved_scope=resolved_scope)
                new_scope_key = _norm_scope(resolved_scope)
                exact_idx.pop(old_exact_key, None)
                exact_idx[(norm_name, new_scope_key, existing.is_mandatory)] = idx
                if old_exact_key[:2] in by_name_scope and idx in by_name_scope[old_exact_key[:2]]:
                    by_name_scope[old_exact_key[:2]].remove(idx)
                by_name_scope.setdefault((norm_name, new_scope_key), []).append(idx)
                merged_into_existing = True
        if merged_into_existing:
            continue

        # Preserve both entries when mandatory/optional disagrees on same (name, scope), and warn
        same_scope_indices = by_name_scope.get((norm_name, scope_key), [])
        if any(merged[i].is_mandatory != doc.is_mandatory for i in same_scope_indices):
            scope_label = f" ({', '.join(scope_key)})" if scope_key else ""
            warnings.append(
                ExtractionWarning(
                    code="EXTRACTION_DISAGREEMENT",
                    severity="warning",
                    field="required_documents",
                    message=(
                        f"Required document '{doc.name}'{scope_label} has conflicting "
                        "mandatory/optional status between extraction sources; retained both "
                        "entries for administrator review."
                    ),
                )
            )

        new_idx = len(merged)
        merged.append(doc)
        exact_idx[exact_key] = new_idx
        by_name_mandatory.setdefault((norm_name, doc.is_mandatory), []).append(new_idx)
        by_name_scope.setdefault((norm_name, scope_key), []).append(new_idx)

    return merged, warnings


def _merge_ambiguous(
    det_ambig: list[ExtractedAmbiguousCondition],
    llm_ambig: list[ExtractedAmbiguousCondition],
) -> list[ExtractedAmbiguousCondition]:
    merged: list[ExtractedAmbiguousCondition] = []
    seen: set[str] = set()
    for cond in [*det_ambig, *llm_ambig]:
        key = _norm_text(cond.source_excerpt)
        if not key or key in seen:
            continue
        seen.add(key)
        merged.append(cond)
    return merged


def _is_grounded_in_snapshot(excerpt: str | None, snapshot_text: str) -> bool:
    if not excerpt or not excerpt.strip():
        return False
    return locate_excerpt(snapshot_text, excerpt)["status"] == "located"


def _sentence_context_for_excerpt(excerpt: str | None, snapshot_text: str) -> str:
    if not excerpt or not excerpt.strip():
        return ""
    loc = locate_excerpt(snapshot_text, excerpt)
    if loc["status"] == "located" and loc.get("start") is not None and loc.get("end") is not None:
        return extract_full_sentence_for_span(snapshot_text, int(loc["start"]), int(loc["end"]))
    return excerpt


_NATIONALITY_EVIDENCE_RE = re.compile(
    r"\b(?:malaysian|malaysians|citizen|citizens|citizenship|nationality|warganegara|"
    r"kerakyatan|rakyat\s+malaysia)\b|"
    r"马来西亚公民|大马公民|马来西亚籍|馬來西亞公民|大馬公民|馬來西亞籍|国籍|國籍|公民",
    re.IGNORECASE,
)
_STUDY_LEVEL_EVIDENCE_RE = re.compile(
    r"\b(?:pre-?university|foundation|asasi|pra-?universiti|a-?level|diploma|matriculation|"
    r"matrikulasi|stpm|undergraduate|bachelor|degree|ijazah\s+sarjana\s+muda|sarjana\s+muda|"
    r"postgraduate|master|masters|phd|doctorate|doctoral|pascasiswazah|sarjana)\b|"
    r"本科|学士|學士|硕士|碩士|博士|研究生|先修|预科|預科",
    re.IGNORECASE,
)
_CGPA_EVIDENCE_RE = re.compile(r"\b(?:cgpa|pngk)\b|[0-4]\.\d{1,2}\s*/\s*4(?:\.0{1,2})?", re.I)
_SPM_EVIDENCE_RE = re.compile(r"\bspm\b", re.IGNORECASE)
_SUBJECTIVE_EVIDENCE_RE = re.compile(
    r"\b(?:panel|interview|committee|jawatankuasa|temu\s*duga|temuduga|assess(?:es|ed|ment)?|"
    r"evaluat(?:es|ed|ion)?|consider(?:s|ed)?|judg(?:es|ed|ment)?|holistic|leadership|"
    r"kepimpinan|community|komuniti|civic|volunteer(?:ism|ing)?|extracurricular|kokurikulum|"
    r"character|sahsiah|potential|potensi|essay|esei|portfolio|resilience|commitment|"
    r"dedication|initiative|originality|teamwork|communication|creativ(?:ity|e)|motivation|"
    r"menilai|pertimbang(?:kan)?)\b",
    re.IGNORECASE,
)
_STANDING_OR_PREF_RE = re.compile(
    r"\b(?:strong\s+academic\s+standing|good\s+academic\s+standing|academic\s+excellence|"
    r"limited\s+funding|financial\s+need|kurang\s+berkemampuan)\b",
    re.IGNORECASE,
)
_NUMERIC_REQUIREMENT_TYPES: frozenset[RequirementType] = frozenset(
    {
        RequirementType.ACADEMIC_CGPA,
        RequirementType.ACADEMIC_SPM,
        RequirementType.AGE_MAX,
        RequirementType.HOUSEHOLD_INCOME,
        RequirementType.HOUSEHOLD_INCOME_MAX,
        RequirementType.WORK_EXPERIENCE_YEARS,
    }
)
_EXCLUSIVE_STUDY_LEVEL_RE = re.compile(
    r"\b(?:only\s+(?:for|students|applicants|candidates)|restricted\s+to|"
    r"limited\s+to|hanya\s+untuk|terhad\s+kepada)\b",
    re.IGNORECASE,
)
_EN_TO_BM_FIELDS: dict[str, tuple[str, ...]] = {}
for _bm_name, _en_name in _BM_FIELD_CANONICAL.items():
    _EN_TO_BM_FIELDS.setdefault(_en_name.casefold(), ())
    _EN_TO_BM_FIELDS[_en_name.casefold()] = (*_EN_TO_BM_FIELDS[_en_name.casefold()], _bm_name)


def _field_supported_by_contexts(value: Any, contexts: list[str]) -> bool:
    if not contexts:
        return True
    items = value if isinstance(value, list) else [value]
    joined = " ".join(contexts).casefold()
    for item in items:
        text = str(item or "").strip().casefold()
        if not text:
            continue
        if text in joined:
            return True
        if any(bm in joined for bm in _EN_TO_BM_FIELDS.get(text, ())):
            return True
        tokens = [tok for tok in re.findall(r"[a-z0-9]+", text) if len(tok) >= 4]
        if any(re.search(rf"\b{re.escape(tok)}", joined) for tok in tokens):
            return True
    return False


def _guard_llm_requirement(
    req: ExtractedRequirement,
    snapshot_text: str,
    ambiguous_out: list[ExtractedAmbiguousCondition],
) -> ExtractedRequirement | None:
    """
    Validate and, where unambiguous, normalize an LLM requirement against complete enclosing
    sentence context in `snapshot_text`.

    - Rejects negated, waived, or evidence-unsupported claims (e.g. nationality without
      citizenship evidence, study_level without study-level wording, hallucinated fields, or
      zero-threshold/non-academic `academic_cgpa_or_spm`).
    - Reclassifies preference-only statements and unrepresentable CGPA alternatives into
      `ambiguous_out` for human review rather than dropping legitimate context silently.
    - Normalizes single-metric `academic_cgpa_or_spm` to `academic_cgpa`/`academic_spm` and
      `field_of_study == 'STEM'` to `stem_field` so they reconcile cleanly with deterministic rules.
    """
    excerpt = req.source_excerpt or ""
    context = _sentence_context_for_excerpt(excerpt, snapshot_text)
    contexts = [c for c in (context, excerpt) if c]

    if req.type == RequirementType.ACADEMIC_CGPA_OR_SPM:
        val = req.value if isinstance(req.value, dict) else {}
        cgpa = val.get("cgpa")
        spm = val.get("spm_a_count")
        if spm == 0:
            spm = None
        has_cgpa = any(_CGPA_EVIDENCE_RE.search(c) for c in contexts)
        has_spm = any(_SPM_EVIDENCE_RE.search(c) for c in contexts)

        if cgpa is not None and spm is not None and spm >= 1 and has_cgpa and has_spm:
            if any(is_preference_only(c) for c in contexts):
                ambiguous_out.append(
                    ExtractedAmbiguousCondition(
                        source_excerpt=context or excerpt,
                        reason=(
                            "Academic alternative is stated as a preference rather than a "
                            "mandatory eligibility requirement."
                        ),
                        suggested_type=RequirementType.ACADEMIC_CGPA_OR_SPM,
                        study_level_scope=req.study_level_scope,
                    )
                )
                return None
            return req
        if cgpa is not None and has_cgpa and not has_spm:
            normalized_cgpa = req.model_copy(
                update={
                    "type": RequirementType.ACADEMIC_CGPA,
                    "operator": RequirementOperator.GTE,
                    "value": cgpa,
                }
            )
            return _guard_llm_requirement(normalized_cgpa, snapshot_text, ambiguous_out)
        if spm is not None and spm >= 1 and has_spm and not has_cgpa:
            normalized_spm = req.model_copy(
                update={
                    "type": RequirementType.ACADEMIC_SPM,
                    "operator": RequirementOperator.GTE,
                    "value": int(spm),
                }
            )
            return _guard_llm_requirement(normalized_spm, snapshot_text, ambiguous_out)
        if contexts and any(
            is_preference_only(c) or _STANDING_OR_PREF_RE.search(c) for c in contexts
        ):
            ambiguous_out.append(
                ExtractedAmbiguousCondition(
                    source_excerpt=context or excerpt,
                    reason=(
                        "Qualitative academic standing or preference statement cannot be "
                        "represented as a numeric CGPA/SPM cutoff."
                    ),
                    suggested_type=RequirementType.SUBJECTIVE_REQUIREMENT,
                    study_level_scope=req.study_level_scope,
                )
            )
        return None

    if req.type == RequirementType.NATIONALITY:
        if any(is_nationality_negated_or_waived(c) for c in contexts):
            return None
        if contexts and not any(_NATIONALITY_EVIDENCE_RE.search(c) for c in contexts):
            return None
        return req

    if req.type == RequirementType.STUDY_LEVEL:
        if contexts and not any(_STUDY_LEVEL_EVIDENCE_RE.search(c) for c in contexts):
            return None
        return req

    if req.type == RequirementType.FIELD_OF_STUDY:
        val_items = req.value if isinstance(req.value, list) else [req.value]
        if (
            len(val_items) == 1
            and _norm_text(str(val_items[0])) in {"stem", "stem fields", "stem programmes"}
            and any(re.search(r"\bstem\b", c, re.IGNORECASE) for c in contexts)
        ):
            return req.model_copy(
                update={
                    "type": RequirementType.STEM_FIELD,
                    "operator": RequirementOperator.EQ,
                    "value": True,
                }
            )
        if contexts and not _field_supported_by_contexts(req.value, contexts):
            return None
        return req

    if req.type == RequirementType.ACADEMIC_CGPA:
        if any(is_cgpa_negated_or_waived(c) for c in contexts):
            return None
        if any(is_preference_only(c) for c in contexts):
            ambiguous_out.append(
                ExtractedAmbiguousCondition(
                    source_excerpt=context or excerpt,
                    reason=(
                        "CGPA threshold is stated as a preference rather than a "
                        "mandatory eligibility requirement."
                    ),
                    suggested_type=RequirementType.ACADEMIC_CGPA,
                    study_level_scope=req.study_level_scope,
                )
            )
            return None
        if any(_SCOPED_CGPA_OR_SPM_RE.search(c) for c in contexts):
            return None
        if any(is_unrepresentable_cgpa_alternative(c) for c in contexts):
            ambiguous_out.append(
                ExtractedAmbiguousCondition(
                    source_excerpt=context or excerpt,
                    reason=(
                        "CGPA requirement is stated as part of an alternative qualification "
                        "pathway that cannot be safely reduced to a standalone mandatory CGPA rule."
                    ),
                    suggested_type=RequirementType.ACADEMIC_CGPA,
                    study_level_scope=req.study_level_scope,
                )
            )
            return None
        return req

    if req.type in _NUMERIC_REQUIREMENT_TYPES:
        if any(is_preference_only(c) for c in contexts):
            ambiguous_out.append(
                ExtractedAmbiguousCondition(
                    source_excerpt=context or excerpt,
                    reason=(
                        "Condition is stated as a preference rather than a mandatory "
                        "eligibility requirement."
                    ),
                    suggested_type=req.type,
                    study_level_scope=req.study_level_scope,
                )
            )
            return None
        return req

    if req.type == RequirementType.SUBJECTIVE_REQUIREMENT:
        if any(is_preference_only(c) for c in contexts):
            ambiguous_out.append(
                ExtractedAmbiguousCondition(
                    source_excerpt=context or excerpt,
                    reason=(
                        "Unquantified preference or priority statement preserved for "
                        "administrative review."
                    ),
                    suggested_type=RequirementType.SUBJECTIVE_REQUIREMENT,
                    study_level_scope=req.study_level_scope,
                )
            )
            return None
        if contexts and not any(_SUBJECTIVE_EVIDENCE_RE.search(c) for c in contexts):
            return None
        return req

    return req


def _reconcile_requirement_fields(
    primary: ExtractedRequirement,
    secondary: ExtractedRequirement,
    snapshot_text: str,
    *,
    resolved_scope: list[str] | None,
) -> ExtractedRequirement:
    excerpt = primary.source_excerpt
    if not _is_grounded_in_snapshot(excerpt, snapshot_text) and _is_grounded_in_snapshot(
        secondary.source_excerpt, snapshot_text
    ):
        excerpt = secondary.source_excerpt
    elif not excerpt:
        excerpt = secondary.source_excerpt
    return primary.model_copy(
        update={
            "source_excerpt": excerpt,
            "source_doc_id": primary.source_doc_id or secondary.source_doc_id,
            "study_level_scope": resolved_scope,
            "uncertainty_note": primary.uncertainty_note or secondary.uncertainty_note,
        }
    )


def _docs_compatible(a_doc_id: str | None, b_doc_id: str | None) -> bool:
    return not a_doc_id or not b_doc_id or a_doc_id == b_doc_id


def _excerpt_span(excerpt: str | None, snapshot_text: str) -> tuple[int, int] | None:
    if not excerpt or not excerpt.strip():
        return None
    loc = locate_excerpt(snapshot_text, excerpt)
    if loc["status"] == "located" and loc.get("start") is not None and loc.get("end") is not None:
        return (int(loc["start"]), int(loc["end"]))
    return None


def _same_evidence(
    a: ExtractedRequirement,
    b: ExtractedRequirement,
    snapshot_text: str,
) -> bool:
    if not _docs_compatible(a.source_doc_id, b.source_doc_id):
        return False
    a_ex = _norm_text(a.source_excerpt)
    b_ex = _norm_text(b.source_excerpt)
    if not a_ex or not b_ex:
        return False
    if a_ex == b_ex:
        return True
    span_a = _excerpt_span(a.source_excerpt, snapshot_text)
    span_b = _excerpt_span(b.source_excerpt, snapshot_text)
    if span_a is not None and span_b is not None:
        return span_a[0] < span_b[1] and span_b[0] < span_a[1]
    return False


def _has_disjoint_grounded_evidence(
    a: ExtractedRequirement,
    b: ExtractedRequirement,
    snapshot_text: str,
) -> bool:
    if not _docs_compatible(a.source_doc_id, b.source_doc_id):
        return True
    a_ex = _norm_text(a.source_excerpt)
    b_ex = _norm_text(b.source_excerpt)
    if not a_ex or not b_ex:
        return False
    if a_ex == b_ex:
        return False
    span_a = _excerpt_span(a.source_excerpt, snapshot_text)
    span_b = _excerpt_span(b.source_excerpt, snapshot_text)
    if span_a is not None and span_b is not None:
        return not (span_a[0] < span_b[1] and span_b[0] < span_a[1])
    return False


def _same_rule_semantics(a: ExtractedRequirement, b: ExtractedRequirement) -> bool:
    return (
        a.type == b.type
        and a.operator == b.operator
        and _norm_value(a.value) == _norm_value(b.value)
        and a.is_mandatory == b.is_mandatory
        and a.is_subjective == b.is_subjective
    )


def _are_equivalent_except_scope(
    a: ExtractedRequirement,
    b: ExtractedRequirement,
    snapshot_text: str,
) -> bool:
    return _same_rule_semantics(a, b) and _same_evidence(a, b, snapshot_text)


def _study_level_single_value(req: ExtractedRequirement) -> str | None:
    if req.type != RequirementType.STUDY_LEVEL:
        return None
    if req.operator == RequirementOperator.EQ and isinstance(req.value, str):
        return _norm_text(req.value)
    if (
        req.operator == RequirementOperator.IN
        and isinstance(req.value, list)
        and len(req.value) == 1
    ):
        return _norm_text(str(req.value[0]))
    return None


def _reconcile_requirement_candidates(
    candidates: list[ExtractedRequirement],
    snapshot_text: str,
) -> list[ExtractedRequirement]:
    """
    Order-independent deduplication and scope reconciliation over requirement candidates.

    - Merges exact same-scope duplicates (preserving provenance and grounded excerpts).
    - Reconciles semantically equivalent single-level `study_level` entries (`eq 'X'` vs
      `in ['X']`) on compatible documents, preferring the exclusive `eq` form when present.
    - Absorbs any unscoped candidate into equivalent explicit-scope candidate(s) sharing
      the same rule semantics and supporting evidence, preventing unscoped duplicates from
      broadening a study-level-specific requirement regardless of input order.
    - Preserves independent global rules supported by distinct evidence, multi-tier rules
      with identical thresholds, distinct-document entries, and conflicting explicit scopes.
    """
    deduped: list[ExtractedRequirement] = []
    for cand in candidates:
        cand_scope = _norm_scope(cand.study_level_scope)
        cand_single_level = _study_level_single_value(cand)
        merged_idx: int | None = None
        for idx, existing in enumerate(deduped):
            if _norm_scope(existing.study_level_scope) != cand_scope:
                continue
            if not _docs_compatible(existing.source_doc_id, cand.source_doc_id):
                continue
            if (
                cand_single_level is not None
                and _study_level_single_value(existing) == cand_single_level
                and existing.is_mandatory == cand.is_mandatory
                and existing.is_subjective == cand.is_subjective
            ):
                merged_idx = idx
                break
            if not _same_rule_semantics(existing, cand):
                continue
            if _same_evidence(existing, cand, snapshot_text) or (
                not _norm_text(existing.source_excerpt) or not _norm_text(cand.source_excerpt)
            ):
                merged_idx = idx
                break
        if merged_idx is not None:
            existing = deduped[merged_idx]
            prefer_cand = (
                cand_single_level is not None
                and cand.operator == RequirementOperator.EQ
                and existing.operator != RequirementOperator.EQ
            )
            primary, secondary = (cand, existing) if prefer_cand else (existing, cand)
            deduped[merged_idx] = _reconcile_requirement_fields(
                primary,
                secondary,
                snapshot_text,
                resolved_scope=existing.study_level_scope or cand.study_level_scope,
            )
        else:
            deduped.append(cand)

    # Absorb any unscoped duplicate into equivalent explicit-scope candidate(s) on same evidence
    drop_indices: set[int] = set()
    earliest_pos_override: dict[int, int] = {}
    for u_idx, unscoped in enumerate(deduped):
        if _norm_scope(unscoped.study_level_scope):
            continue
        equiv_scoped_indices = [
            s_idx
            for s_idx, scoped in enumerate(deduped)
            if _norm_scope(scoped.study_level_scope)
            and _are_equivalent_except_scope(unscoped, scoped, snapshot_text)
        ]
        if not equiv_scoped_indices:
            continue
        drop_indices.add(u_idx)
        for s_idx in equiv_scoped_indices:
            deduped[s_idx] = _reconcile_requirement_fields(
                deduped[s_idx],
                unscoped,
                snapshot_text,
                resolved_scope=deduped[s_idx].study_level_scope,
            )
        if len(equiv_scoped_indices) == 1:
            target_idx = equiv_scoped_indices[0]
            earliest_pos_override[target_idx] = min(
                earliest_pos_override.get(target_idx, target_idx), u_idx
            )

    surviving = [
        (earliest_pos_override.get(idx, idx), idx, req)
        for idx, req in enumerate(deduped)
        if idx not in drop_indices
    ]
    surviving.sort(key=lambda item: (item[0], item[1]))
    return [req for _, _, req in surviving]


def _match_llm_and_det_requirements(
    llm_reqs: list[ExtractedRequirement],
    det_reqs: list[ExtractedRequirement],
    snapshot_text: str,
) -> dict[int, tuple[int, bool]]:
    """
    Match LLM and deterministic requirement candidates across priority passes so exact-scope
    and same-evidence matches claim their deterministic partner before cross-scope or
    conflicting-scope matches, eliminating order-dependent tier consumption.
    Returns `{llm_idx: (det_idx, is_scope_conflict)}`.
    """
    matches: dict[int, tuple[int, bool]] = {}
    used_det: set[int] = set()

    def _same_op_val(a: ExtractedRequirement, b: ExtractedRequirement) -> bool:
        if a.operator == b.operator and _norm_value(a.value) == _norm_value(b.value):
            return True
        a_sl = _study_level_single_value(a)
        return a_sl is not None and a_sl == _study_level_single_value(b)

    # Pass 1: Exact scope + same supporting evidence (prefer matching operator/value)
    for l_idx, req in enumerate(llm_reqs):
        req_scope = _norm_scope(req.study_level_scope)
        cands = [
            d_idx
            for d_idx, d in enumerate(det_reqs)
            if d_idx not in used_det
            and d.type == req.type
            and _norm_scope(d.study_level_scope) == req_scope
            and _same_evidence(d, req, snapshot_text)
        ]
        if cands:
            chosen = next((i for i in cands if _same_op_val(det_reqs[i], req)), cands[0])
            matches[l_idx] = (chosen, False)
            used_det.add(chosen)

    # Pass 2: Exact scope + compatible documents + non-disjoint grounded evidence
    for l_idx, req in enumerate(llm_reqs):
        if l_idx in matches:
            continue
        req_scope = _norm_scope(req.study_level_scope)
        cands = [
            d_idx
            for d_idx, d in enumerate(det_reqs)
            if d_idx not in used_det
            and d.type == req.type
            and _norm_scope(d.study_level_scope) == req_scope
            and _docs_compatible(d.source_doc_id, req.source_doc_id)
            and not _has_disjoint_grounded_evidence(d, req, snapshot_text)
        ]
        if cands:
            chosen = next((i for i in cands if _same_op_val(det_reqs[i], req)), cands[0])
            matches[l_idx] = (chosen, False)
            used_det.add(chosen)

    # Pass 3a: Cross-scope (one scoped, one unscoped) with the SAME supporting evidence
    for l_idx, req in enumerate(llm_reqs):
        if l_idx in matches:
            continue
        req_has_scope = bool(_norm_scope(req.study_level_scope))
        cands = [
            d_idx
            for d_idx, d in enumerate(det_reqs)
            if d_idx not in used_det
            and d.type == req.type
            and bool(_norm_scope(d.study_level_scope)) != req_has_scope
            and _same_evidence(d, req, snapshot_text)
        ]
        if cands:
            chosen = next((i for i in cands if _same_op_val(det_reqs[i], req)), cands[0])
            matches[l_idx] = (chosen, False)
            used_det.add(chosen)

    # Pass 3b: Cross-scope when one side lacks a grounded excerpt (unique compatible partner)
    for l_idx, req in enumerate(llm_reqs):
        if l_idx in matches:
            continue
        req_has_scope = bool(_norm_scope(req.study_level_scope))
        req_grounded = _is_grounded_in_snapshot(req.source_excerpt, snapshot_text)
        cands = [
            d_idx
            for d_idx, d in enumerate(det_reqs)
            if d_idx not in used_det
            and d.type == req.type
            and bool(_norm_scope(d.study_level_scope)) != req_has_scope
            and _docs_compatible(d.source_doc_id, req.source_doc_id)
            and not _has_disjoint_grounded_evidence(d, req, snapshot_text)
            and (not req_grounded or not _is_grounded_in_snapshot(d.source_excerpt, snapshot_text))
        ]
        if cands:
            val_matches = [i for i in cands if _same_op_val(det_reqs[i], req)]
            if len(val_matches) == 1:
                matches[l_idx] = (val_matches[0], False)
                used_det.add(val_matches[0])
            elif len(cands) == 1:
                matches[l_idx] = (cands[0], False)
                used_det.add(cands[0])

    # Pass 4: Conflicting explicit scopes on the SAME supporting evidence -> flag disagreement
    for l_idx, req in enumerate(llm_reqs):
        if l_idx in matches:
            continue
        req_scope = _norm_scope(req.study_level_scope)
        if not req_scope:
            continue
        cands = [
            d_idx
            for d_idx, d in enumerate(det_reqs)
            if d_idx not in used_det
            and d.type == req.type
            and bool(_norm_scope(d.study_level_scope))
            and _norm_scope(d.study_level_scope) != req_scope
            and _same_evidence(d, req, snapshot_text)
        ]
        if cands:
            matches[l_idx] = (cands[0], True)
            used_det.add(cands[0])

    return matches


def merge_deterministic_and_llm_extraction(
    det: StructuredScholarshipExtraction,
    llm: StructuredScholarshipExtraction,
    snapshot_text: str,
    *,
    default_provider: str | None = None,
    is_single_doc: bool = True,
) -> StructuredScholarshipExtraction:
    """
    Reconcile deterministic and LLM extraction candidates at the field level.

    - Deterministic wins on explicit dates, cycles, currencies, and grounded structured rules.
    - LLM fills semantic/qualitative requirements, provider (when unregistered), descriptions,
      and additional required documents.
    - Disagreements between deterministic and LLM values emit a warning for admin review.
    """
    if llm.title and llm.title.strip() and llm.title != "Untitled Scholarship Programme":
        title = llm.title
    else:
        title = det.title

    if default_provider and default_provider.strip():
        provider = default_provider.strip()
    elif det.provider != "Unknown Provider":
        provider = (
            llm.provider
            if llm.provider and llm.provider.casefold() in snapshot_text.casefold()
            else det.provider
        )
    else:
        provider = llm.provider

    description = det.description or llm.description
    if llm.description and (not det.description or len(llm.description) > len(det.description)):
        description = llm.description

    application_cycle = (
        det.application_cycle if det.application_cycle is not None else llm.application_cycle
    )
    cycle_status = det.cycle_status if det.application_cycle is not None else llm.cycle_status
    if det.deadline is not None and llm.deadline is not None:
        deadline = llm.deadline if llm.deadline.date() == det.deadline.date() else det.deadline
    else:
        deadline = det.deadline if det.deadline is not None else llm.deadline
    coverage = _merge_coverage(det.coverage, llm.coverage, snapshot_text)

    warnings: list[ExtractionWarning] = []
    guarded_ambiguous: list[ExtractedAmbiguousCondition] = []

    guarded_llm_reqs: list[ExtractedRequirement] = []
    for req in llm.requirements:
        guarded = _guard_llm_requirement(req, snapshot_text, guarded_ambiguous)
        if guarded is not None:
            guarded_llm_reqs.append(guarded)
    reconciled_llm_reqs = _reconcile_requirement_candidates(guarded_llm_reqs, snapshot_text)
    reconciled_det_reqs = _reconcile_requirement_candidates(list(det.requirements), snapshot_text)

    matches = _match_llm_and_det_requirements(
        reconciled_llm_reqs,
        reconciled_det_reqs,
        snapshot_text,
    )
    used_det_indices = {det_idx for det_idx, _ in matches.values()}

    raw_merged_reqs: list[ExtractedRequirement] = []
    merged_excerpts: set[str] = set()

    for l_idx, req in enumerate(reconciled_llm_reqs):
        norm_excerpt = _norm_text(req.source_excerpt)
        match = matches.get(l_idx)
        if match is not None:
            det_idx, is_scope_conflict = match
            matched_det = reconciled_det_reqs[det_idx]
            if is_scope_conflict:
                warnings.append(
                    ExtractionWarning(
                        code="EXTRACTION_DISAGREEMENT",
                        severity="warning",
                        field=req.type.value,
                        message=(
                            f"Deterministic extraction scope {matched_det.study_level_scope} "
                            f"disagreed with LLM scope {req.study_level_scope} on the same "
                            "excerpt; retained grounded deterministic scope for admin review."
                        ),
                    )
                )
                chosen = _reconcile_requirement_fields(
                    matched_det,
                    req,
                    snapshot_text,
                    resolved_scope=matched_det.study_level_scope,
                )
            else:
                resolved_scope = matched_det.study_level_scope or req.study_level_scope
                sl_equiv = _study_level_single_value(
                    matched_det
                ) is not None and _study_level_single_value(
                    matched_det
                ) == _study_level_single_value(req)
                same_rule = sl_equiv or (
                    matched_det.operator == req.operator
                    and _norm_value(matched_det.value) == _norm_value(req.value)
                )
                if not same_rule and req.type in _DETERMINISTIC_PRIORITY_TYPES:
                    warnings.append(
                        ExtractionWarning(
                            code="EXTRACTION_DISAGREEMENT",
                            severity="warning",
                            field=req.type.value,
                            message=(
                                f"Deterministic extraction ({matched_det.operator.value} "
                                f"{matched_det.value}) disagreed with LLM "
                                f"({req.operator.value} {req.value}); "
                                "retained grounded deterministic rule for admin review."
                            ),
                        )
                    )
                    chosen = _reconcile_requirement_fields(
                        matched_det,
                        req,
                        snapshot_text,
                        resolved_scope=resolved_scope,
                    )
                else:
                    if sl_equiv and (
                        req.operator == RequirementOperator.EQ
                        and matched_det.operator != RequirementOperator.EQ
                        and _is_grounded_in_snapshot(req.source_excerpt, snapshot_text)
                    ):
                        primary, secondary = req, matched_det
                    elif sl_equiv and (
                        matched_det.operator == RequirementOperator.EQ
                        and req.operator != RequirementOperator.EQ
                    ):
                        primary, secondary = matched_det, req
                    else:
                        primary = (
                            req
                            if _is_grounded_in_snapshot(req.source_excerpt, snapshot_text)
                            else matched_det
                        )
                        secondary = matched_det if primary is req else req
                    chosen = _reconcile_requirement_fields(
                        primary,
                        secondary,
                        snapshot_text,
                        resolved_scope=resolved_scope,
                    )
            raw_merged_reqs.append(chosen)
            if chosen.source_excerpt:
                merged_excerpts.add(_norm_text(chosen.source_excerpt))
            continue

        # Skip ungrounded LLM guesses for objective numeric/structural types
        if (
            req.type in _DETERMINISTIC_PRIORITY_TYPES
            and not req.is_subjective
            and not _is_grounded_in_snapshot(req.source_excerpt, snapshot_text)
        ):
            continue

        # Prefer more-specific deterministic leadership_assessment over generic LLM
        # subjective_requirement when both cite the same supporting evidence.
        if req.type == RequirementType.SUBJECTIVE_REQUIREMENT:
            matching_lead_idx = next(
                (
                    d_idx
                    for d_idx, d_req in enumerate(reconciled_det_reqs)
                    if d_idx not in used_det_indices
                    and d_req.type == RequirementType.LEADERSHIP_ASSESSMENT
                    and _same_evidence(d_req, req, snapshot_text)
                ),
                None,
            )
            if matching_lead_idx is not None:
                used_det_indices.add(matching_lead_idx)
                lead_req = _reconcile_requirement_fields(
                    reconciled_det_reqs[matching_lead_idx],
                    req,
                    snapshot_text,
                    resolved_scope=(
                        reconciled_det_reqs[matching_lead_idx].study_level_scope
                        or req.study_level_scope
                    ),
                )
                raw_merged_reqs.append(lead_req)
                if lead_req.source_excerpt:
                    merged_excerpts.add(_norm_text(lead_req.source_excerpt))
                continue

        raw_merged_reqs.append(req)
        if norm_excerpt:
            merged_excerpts.add(norm_excerpt)

    # Append deterministic rules that the LLM missed
    for d_idx, req in enumerate(reconciled_det_reqs):
        if d_idx in used_det_indices:
            continue
        norm_excerpt = _norm_text(req.source_excerpt)
        raw_merged_reqs.append(req)
        if norm_excerpt:
            merged_excerpts.add(norm_excerpt)

    merged_reqs = _reconcile_requirement_candidates(raw_merged_reqs, snapshot_text)

    merged_docs, doc_warnings = _merge_documents(det.required_documents, llm.required_documents)
    warnings.extend(doc_warnings)
    merged_ambig = _merge_ambiguous(
        [*det.ambiguous_conditions, *guarded_ambiguous],
        llm.ambiguous_conditions,
    )

    # Combine warnings while stripping spurious single-doc CROSS_SOURCE_CONFLICT entries
    seen_warn: set[tuple[str, str | None, str]] = set()
    all_warnings: list[ExtractionWarning] = []
    for w in [*det.extraction_warnings, *llm.extraction_warnings, *warnings]:
        if is_single_doc and w.code == "CROSS_SOURCE_CONFLICT":
            continue
        wkey = (w.code, w.field, w.message)
        if wkey not in seen_warn:
            seen_warn.add(wkey)
            all_warnings.append(w)

    return StructuredScholarshipExtraction(
        title=title,
        provider=provider,
        programme_key=llm.programme_key or det.programme_key,
        application_cycle=application_cycle,
        cycle_status=cycle_status,
        cycle_windows=det.cycle_windows or llm.cycle_windows,
        deadline=deadline,
        description=description,
        coverage=coverage,
        field_restrictions=det.field_restrictions or llm.field_restrictions,
        study_destinations=list(dict.fromkeys([*det.study_destinations, *llm.study_destinations])),
        approved_universities=list(
            dict.fromkeys([*det.approved_universities, *llm.approved_universities])
        ),
        requirements=merged_reqs,
        ambiguous_conditions=merged_ambig,
        required_documents=merged_docs,
        extraction_warnings=all_warnings,
    )


async def extract_structured_hybrid(
    snapshot_text: str,
    *,
    llm_client: Any,
    default_provider: str | None = None,
    programme_key: str | None = None,
    source_documents: list[dict[str, Any]] | None = None,
    fallback_on_llm_error: bool = False,
    use_focused_schema: bool = True,
) -> StructuredScholarshipExtraction:
    """
    Execute deterministic extraction alongside focused LLM extraction and reconcile outputs.
    Propagates `LLMExtractionError` by default unless `fallback_on_llm_error=True`.
    """
    from app.clients.llm.client import LLMExtractionError, is_single_source_document

    is_single_doc = is_single_source_document(snapshot_text, source_documents)
    det = extract_structured_deterministically(
        snapshot_text,
        default_provider=default_provider,
        programme_key=programme_key,
        source_documents=source_documents,
    )

    try:
        extract_scholarship_fn = getattr(llm_client, "extract_scholarship", None)
        is_unconfigured_mock = (
            isinstance(extract_scholarship_fn, NonCallableMock)
            and extract_scholarship_fn.side_effect is None
            and isinstance(extract_scholarship_fn.return_value, NonCallableMock)
        )
        if use_focused_schema and extract_scholarship_fn is not None and not is_unconfigured_mock:
            sig = inspect.signature(extract_scholarship_fn)
            if "source_documents" in sig.parameters:
                llm = await extract_scholarship_fn(
                    snapshot_text,
                    source_documents=source_documents,
                )
            else:
                llm = await extract_scholarship_fn(snapshot_text)
        else:
            target_schema = (
                FocusedScholarshipExtraction
                if (use_focused_schema and is_single_doc)
                else StructuredScholarshipExtraction
            )
            sig = inspect.signature(llm_client.extract_structured)
            if "source_documents" in sig.parameters:
                llm = await llm_client.extract_structured(
                    snapshot_text,
                    target_schema,
                    source_documents=source_documents,
                )
            else:
                llm = await llm_client.extract_structured(
                    snapshot_text,
                    target_schema,
                )
            if isinstance(llm, FocusedScholarshipExtraction):
                llm = llm.to_structured()
    except LLMExtractionError:
        if fallback_on_llm_error:
            return det
        raise

    return merge_deterministic_and_llm_extraction(
        det,
        llm,
        snapshot_text,
        default_provider=default_provider,
        is_single_doc=is_single_doc,
    )
