# Module 3 Evidence Handoff — Phase 1 Reply

## 1. Snapshot Reference & IDs

- **Offline fixture path:** `crawler/tests/fixtures/yayasan_khazanah_global_cleaned.txt`
- **Database IDs (offline Phase 1):** `retrieval_id = null (pending)`, `scholarship_version_id = null (pending)`, `requirement_id = null (pending)`
- **Programme scope:** Khazanah Global Scholarship Programme — Undergraduate (Bachelor's Degree) track
- **Contextual claim:** Undergraduate applicants must be at most 21 years of age as at the enrolment date.

## 2. Validated Positive Candidate & Excerpt Verification

Confirmed against `ExtractedRequirement` (`backend/app/domain/extraction_review/schemas.py`) and verified verbatim on line 70 of `crawler/tests/fixtures/yayasan_khazanah_global_cleaned.txt` (including curly apostrophe `’` in `Bachelor’s`):

```json
{
  "type": "age_max",
  "operator": "lte",
  "value": 21,
  "is_mandatory": true,
  "is_subjective": false,
  "source_excerpt": "Not exceeding 21 years of age as at the enrolment date for the Bachelor’s Degree Programme."
}
```

## 3. Negative Control & Missing Excerpt Representation

- **Negative control (unsupported value `18`, same verbatim quote):**

```json
{
  "type": "age_max",
  "operator": "lte",
  "value": 18,
  "is_mandatory": true,
  "is_subjective": false,
  "source_excerpt": "Not exceeding 21 years of age as at the enrolment date for the Bachelor’s Degree Programme."
}
```

  Both positive (`21`) and negative (`18`) candidates pass `ExtractedRequirement` validation and share the exact substring from the snapshot; quote presence alone does not establish support.

- **Missing excerpt:** Represented as `"source_excerpt": null`. Empty, whitespace-only, and placeholder strings (`""`, `"   "`, `"N/A"`, `"unknown"`) are normalized to `null` by `ExtractedRequirement.normalize_source_excerpt`.

## 4. Snapshot Retrieval After Persistence

- **In-process / DB:** `ExtractionReviewService.extract_from_retrieval()` returns `ExtractionPipelineResult` containing `retrieval_id`, `version.id`, and persisted `requirements[i].id` (also packaged via `ExtractionReviewService.build_evidence_handoffs()` into `EvidenceVerificationHandoff`). The verifier can load the exact snapshot via `retrieval = await retrieval_repository.get_by_id(db, retrieval_id)` (on the `RetrievalRepository` instance, verifying `retrieval is not None` before reading `retrieval.cleaned_snapshot`, linked from `ScholarshipVersion.retrieval_id`).
- **HTTP API (admin-scoped):** `GET /api/v1/admin/reviews/{version_id}` returns `retrieval_id`, `cleaned_snapshot`, `content_hash`, and `requirements[]`.

## 5. Contract Gaps & Notes for Phase 2

1. **No structured track/programme scope field on `Requirement`:** The Khazanah Global snapshot contains 4 study tracks on one page with different age caps (`18` Foundation, `21` Bachelor's, `40` Master's, `40` PhD). Today `programme_scope` only lives on the `EvidenceVerificationHandoff` DTO and inside `source_excerpt` text, not as a column on `requirements`.
2. **Qualifiers exist only in `source_excerpt`:** Timing/scope qualifiers (`"as at the enrolment date"`, `"for the Bachelor’s Degree Programme"`) are not stored as structured fields on `ExtractedRequirement` or `Requirement` — they currently reach the verifier via `source_excerpt` (and optional `contextual_claim` / `qualifiers_in_excerpt_only` on `EvidenceVerificationHandoff`).
3. **No standalone `GET /api/v1/ingestion/retrievals/{retrieval_id}` endpoint yet:** Only list `GET /api/v1/ingestion/retrievals` and `GET /api/v1/admin/reviews/{version_id}` exist over HTTP. In-process verification can call `await retrieval_repository.get_by_id(db, retrieval_id)` (checking for `None` before reading `cleaned_snapshot`) directly; we can add a single-retrieval endpoint in Phase 2 if verification runs out-of-process.
4. **Jev label alignment:** Placeholder `JevChoiceOption` (`backend/app/clients/jev/client.py`) uses `"insufficient_evidence"`, while `EvidenceLabel` and the Phase 7 review repository/admin UI expect `"unclear"` (`supported`, `contradicted`, `unclear`) when persisting `EvidenceCheck.jev_label`.
