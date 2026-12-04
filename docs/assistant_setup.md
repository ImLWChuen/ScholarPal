# ScholarPal Assistant Setup

This setup follows the implementation blueprint through Phase 1b. It prepares a deterministic eligibility service for a later chat layer; it does not add chat, LLM providers, proposals, or profile-write paths.

## Current backend slice

- `POST /api/v1/eligibility/evaluate` checks the authenticated student's profile against the latest approved scholarship version.
- `POST /api/v1/eligibility/what-if` evaluates current and hypothetical profile views against the same loaded scholarship contexts. It performs no writes.
- `evaluate_many` provides a bounded service for `saved` and `all` scopes without adding a separate endpoint.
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

## Findings from the seed data

Petronas has legacy eligibility rules but no approved version with canonical requirements. It returns `Needs clarification`, `overall_reason_code=no_requirements`, and no requirement evaluations.

Some fixture requirement types exceed the first attribute registry. `academic_spm` and `academic_cgpa_or_spm` remain unresolved until the profile data and rule semantics are specified. Subjective requirements remain unresolved even if a profile value exists.

The three non-demo sample scholarships have deadlines in May, June, and July 2026 but retain status `open`. As of December 3, 2026, those records should be reviewed before being presented as current opportunities. The eligibility result exposes status, freshness, last verification time, and deadline separately from its verdict.

## Phase 1b acceptance coverage

`backend/tests/test_eligibility_impact.py` covers free-text safety, controlled aliases, blank values, reason codes, Rule 2, explicit-null overrides, the Ahmad seed cases, no-write behavior, fixed query count, demo filtering, ordering, truncation, and request identity fields.

OpenAPI and frontend TypeScript types should be regenerated after the backend environment has FastAPI installed. The conversational adapter can then build on these API contracts. Proposal storage and confirmation remain a separate next phase.
