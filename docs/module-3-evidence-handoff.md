# Module 3 evidence handoff for the extraction agent

**Requested deliverable:** Return one prepared Khazanah requirement and its matching cleaned retrieval to the evidence-verification owner. A fixture-based response is sufficient for Phase 1.

## Ownership and interface

The crawler supplies the cleaned programme snapshot. The extraction agent proposes a structured requirement and copies its source wording. The evidence-verification owner locates the quote, checks whether it supports the claim, and prepares the review result. An administrator decides publication.

Use [ExtractedRequirement](../backend/app/domain/extraction_review/schemas.py) for the candidate. The [extraction service](../backend/app/services/extraction_review.py) already copies its optional `source_excerpt` to the persisted requirement. Pass the retrieval ID, scholarship version ID and requirement ID once assigned. Those IDs come from the application. For an offline example, identify the fixture by repository path and mark database IDs as pending.

## First shared example

Use the [Khazanah cleaned fixture](../crawler/tests/fixtures/yayasan_khazanah_global_cleaned.txt). The candidate claim is that undergraduate applicants must be at most 21 **at enrolment**. Preserve the programme and timing when handing over the candidate. The following object illustrates the existing extraction schema. Keep the contextual claim alongside it for this exercise.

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

## Acceptance and reply

1. Confirm the example validates against the extraction schema and its excerpt occurs in the supplied snapshot.
2. Identify how the verifier can retrieve the same snapshot after persistence. Confirm how programme scope and the enrolment-date qualifier reach the verifier. Flag any qualifier that exists only in the excerpt.
3. Include a negative control using the same excerpt with a proposed maximum age of 18. The quote exists in both cases, but it supports only the first value. Also identify how the extractor represents a missing excerpt; the current schema allows null.
4. Reply with the fixture or retrieval reference, candidate, scope, and any contract gap. The verification owner will use that reply for Phase 2. A live model call, database migration, or UI change is unnecessary for this handoff.
