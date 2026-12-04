# ScholarPal Assistant Setup

This setup follows the implementation blueprint through Phase 2. It provides a deterministic eligibility service and durable, confirmed profile-change proposals for a later chat layer. Chat and LLM providers are still separate work.

## Current backend slice

- `POST /api/v1/eligibility/evaluate` checks the authenticated student's profile against the latest approved scholarship version.
- `POST /api/v1/eligibility/what-if` evaluates current and hypothetical profile views against the same loaded scholarship contexts. It performs no writes.
- `evaluate_many` provides a bounded service for `saved` and `all` scopes without adding a separate endpoint.
- `POST /api/v1/eligibility/profile-changes` stores a 15-minute proposal and returns a read-only impact preview. A student can have one pending proposal; creating a new proposal cancels the prior one.
- `GET /api/v1/eligibility/profile-changes/{id}`, `POST .../{id}/confirm`, and `POST .../{id}/cancel` are scoped to the authenticated student. Confirmation is atomic and idempotent; it is the only profile-field write path. Direct profile PUT/PATCH routes return `409 profile_change_proposal_required`.
- A proposal can update every `StudentProfile` field, including demographic fields and academic results. Creating the first profile remains a separate operation; the current frontend profile form is still a dummy prototype and is not connected to these endpoints.
- Explicit `null` is allowed in a proposal to clear a field to unknown. It is stored as `NULL`, never converted to zero.
- Confirmed profile changes compare the saved profile before and after, create deterministic preparation tasks only where an application verdict or requirement state changes, and preserve application stages, submission timestamps, completed tasks, and reminders.
- Administrator approval triggers scholarship-version reassessment. Student groups are isolated so one failure does not block others; a `version_reassessed` audit row is written only after every group succeeds. The scheduler retries approved versions that have no marker. Failed crawls and unapproved versions do not trigger reassessment.
- The legacy `EligibilityRule` table is not used. Missing approved requirements, empty requirement sets, unsupported requirement types, and subjective rules cannot produce a positive result.

## Decisions and safe comparisons

| Area | Decision |
| --- | --- |
| Rule 2 | Any mandatory unmet requirement yields `Does not meet`; otherwise any unresolved requirement yields `Needs clarification`; only satisfied mandatory requirements and no unresolved requirements yield `Meets`. Optional unresolved requirements still require clarification. |
| Numeric comparisons | Compare CGPA and household income with `Decimal`; `gte` and `lte` include the boundary. Income is gross monthly MYR and the response labels it `RM/month`. |
| Controlled text | Study level, nationality, and Malaysian state values are compared only after both sides normalize to known values. Aliases include Undergrad/Undergraduate and Penang/Pulau Pinang. Known different values can be unmet; unknown vocabulary values stay unresolved. |
| Free text | Field of study is satisfied only by a clear normalized equality, `in` match, or `contains` match. A mismatch stays unresolved with `not_comparable`; `stem_field` stays unsupported until a STEM vocabulary is defined. |
| Empty profile strings | Empty and whitespace-only strings are treated as missing, then legacy profile aliases are checked. |
| Reason codes | Every unresolved requirement has a reason code. Empty or unpublished requirement sets use `no_requirements` at the result level. |
| Identity | Eligibility requests reject extra fields. Student identity is taken only from the JWT. |
| What-if response | `{scope, items, evaluated_count, truncated}` distinguishes no saved applications from no changes. Named scope includes unchanged named results; saved/all scopes return changed results only. In the saved-scope CGPA 3.78 example, Khazanah is evaluated and remains `Meets` but is omitted from the diff; JPA is returned because it changes. A separate named check verifies the unchanged Khazanah result. This follows T4/T6's changed-items response shape. `changed` means the verdict or a requirement's state changed; a value-only change is not counted. |
| Version consistency | Scholarship, latest approved version, and requirements are loaded in bounded batch queries before evaluation, so before and after use the same version. |
| Ordering | What-if regressions sort before improvements, then other requirement changes. Within a group, results sort by soonest non-expired deadline, title, and ID. |
| Demo data | The `all` scope excludes scholarships whose status is `demo`. Saved records and explicitly named demo records can still be evaluated. |
| Deadlines | The eligibility engine does not alter scholarship status or decide whether an application window has passed. A later renderer should compute `deadline_passed` using an injectable clock. |
| Proposal expiry | Proposal expiry is 15 minutes and checked with an injectable clock. A changed profile fingerprint expires the proposal and returns `409 profile_changed`. Confirm replay returns the stored result without repeating audit or task writes. |
| Proposal writes | The proposal row is durable in the database. A partial unique index enforces at most one pending proposal per student. Explicit `null` means the field is unknown and is allowed. |
| Reassessment retry | Successful student groups may commit while failed groups remain retryable. The version audit marker is written only when all groups complete; task keys and notification uniqueness prevent duplicates on repair. |

## Findings from the seed data

Petronas has legacy eligibility rules but no approved version with canonical requirements. It returns `Needs clarification`, `overall_reason_code=no_requirements`, and no requirement evaluations.

Some fixture requirement types exceed the first attribute registry. `academic_spm` and `academic_cgpa_or_spm` remain unresolved until the profile data and rule semantics are specified. Subjective requirements remain unresolved even if a profile value exists.

The three non-demo sample scholarships have deadlines in May, June, and July 2026 but retain status `open`. As of December 4, 2026, those records should be reviewed before being presented as current opportunities. The eligibility result exposes status, freshness, last verification time, and deadline separately from its verdict.

## Phase 1b and Phase 2 acceptance coverage

`backend/tests/test_eligibility_impact.py` covers free-text safety, controlled aliases, blank values, reason codes, Rule 2, explicit-null overrides, the Ahmad seed cases, no-write behavior, fixed query count, demo filtering, ordering, truncation, and request identity fields. `backend/tests/test_profile_change_phase2.py` covers proposal expiry/replacement, preview non-mutation, explicit-null confirmation, fingerprint conflict, ownership, cancel, rollback after reassessment failure, idempotent confirmation, preserved application work, approved-version reassessment, repair, and migration up/down.

The conversational adapter can build on the generated OpenAPI and TypeScript contracts. Its Confirm button must call the same profile-change confirmation endpoint; it must not write profile fields directly.
