# ScholarPal Assistant Setup

This setup covers deterministic eligibility, durable profile-change proposals, structured frontend flows and an optional chat panel. Keep chat disabled outside local development until the Phase 5 gate passes.

## Current backend slice

- `POST /api/v1/eligibility/evaluate` checks the authenticated student's profile against the latest approved scholarship version.
- `POST /api/v1/eligibility/what-if` evaluates current and hypothetical profile views against the same loaded scholarship contexts. It performs no writes.
- `evaluate_many` provides a bounded service for `saved` and `all` scopes without adding a separate endpoint.
- `POST /api/v1/eligibility/profile-changes` stores a 15-minute proposal and returns a read-only impact preview. A student can have one pending proposal; creating a new proposal cancels the prior one.
- `GET /api/v1/eligibility/profile-changes/{id}`, `POST .../{id}/confirm`, and `POST .../{id}/cancel` are scoped to the authenticated student. Confirmation is atomic and idempotent; it is the only profile-field write path. Direct profile PUT/PATCH routes return `409 profile_change_proposal_required`.
- A proposal can update every `StudentProfile` field, including demographic fields and academic results. Creating the first profile remains a separate operation. The Phase 4A profile form uses the proposal preview and confirm endpoints.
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
| Deadlines | The eligibility engine does not alter scholarship status or decide whether an application window has passed. The chat renderer computes `deadline_passed` and its official-portal note with an injectable clock. |
| Proposal expiry | Proposal expiry is 15 minutes and checked with an injectable clock. A changed profile fingerprint expires the proposal and returns `409 profile_changed`. Confirm replay returns the stored result without repeating audit or task writes. |
| Proposal writes | The proposal row is durable in the database. A partial unique index enforces at most one pending proposal per student. Explicit `null` means the field is unknown and is allowed. |
| Reassessment retry | Successful student groups may commit while failed groups remain retryable. The version audit marker is written only when all groups complete; task keys and notification uniqueness prevent duplicates on repair. |

## Findings from the seed data

Petronas has legacy eligibility rules but no approved version with canonical requirements. It returns `Needs clarification`, `overall_reason_code=no_requirements`, and no requirement evaluations.

Some fixture requirement types exceed the first attribute registry. `academic_spm` and `academic_cgpa_or_spm` remain unresolved until the profile data and rule semantics are specified. Subjective requirements remain unresolved even if a profile value exists.

The three non-demo sample scholarships have deadlines in May, June, and July 2026 but retain status `open`. As of December 4, 2026, those records should be reviewed before being presented as current opportunities. The eligibility result exposes status, freshness, last verification time, and deadline separately from its verdict.

## Phase 1b and Phase 2 acceptance coverage

`backend/tests/test_eligibility_impact.py` covers free-text safety, controlled aliases, blank values, reason codes, Rule 2, explicit-null overrides, the Ahmad seed cases, no-write behavior, fixed query count, demo filtering, ordering, truncation, and request identity fields. `backend/tests/test_profile_change_phase2.py` covers proposal expiry/replacement, preview non-mutation, explicit-null confirmation, fingerprint conflict, ownership, cancel, rollback after reassessment failure, idempotent confirmation, preserved application work, approved-version reassessment, repair, and migration up/down.

The generated OpenAPI and TypeScript contracts now include the Phase 3 chat API. The Phase 4 frontend Confirm button must call the same profile-change confirmation endpoint; it must not write profile fields directly.

## Phase 3 chat backend

The chat API is `POST /api/v1/chat/messages` and `DELETE /api/v1/chat/sessions/{session_id}`. It is disabled by default; disabled endpoints return 404. Requests require a student JWT. The in-memory session store is bounded and intended for the current single-Uvicorn-worker deployment. Student messages are capped at 500 characters, with per-user limits of 10 requests per minute and 200 per day. A hypothetical turn calls the existing what-if service and does not write data. An actual profile-change request creates a durable proposal; the chat has no confirm or cancel route, and typing “yes” never confirms it.

The NLU provider only sees the system prompt, prior student messages, and current student message. Profile values, scholarship source excerpts, and eligibility results never enter the provider prompt. Provider output is validated against a closed Pydantic schema and is used only for intent and slot extraction. Numeric values must be grounded in the student's message, and household income is accepted only when explicitly stated as gross monthly MYR. Every verdict comes from the deterministic eligibility service, then typed response blocks are rendered from `backend/app/knowledge/templates/en.yaml`.

Configuration is in `.env.example` and `docker-compose.yml`. `CHAT_ENABLED=false` and `CHAT_ALLOW_EXTERNAL_LLM=false` are the safe defaults. Ollama is attempted first at `OLLAMA_BASE_URL` using `OLLAMA_MODEL` with `OLLAMA_KEEP_ALIVE=30m` on every request, and `CHAT_HISTORY_TURNS=3`. On backend startup when `CHAT_ENABLED=true`, a non-blocking warm-up call loads the Ollama model; requests arriving while warming up return `503 assistant_warming_up` (`"The assistant is starting, try again in a minute."`), and warm-up timeouts are excluded from the 3-failure circuit breaker. `GET /api/v1/chat/status` (student auth) reports `{enabled, assistant_available, warming_up, external_llm_allowed}`. Gemini is a fallback only when external use is explicitly enabled and `GEMINI_API_KEY` is set; never log the key. The default Ollama model is `qwen2.5:3b-instruct`. `published_scholarship_filter()` is shared across eligibility `all` scope and chat resolution to exclude `is_demo=true` and `status='demo'`. `is_demo` is explicit on scholarship rows; migration `0008_scholarship_demo_flag` marks `status='demo'` rows as demo, and `FIXTURE_SCHOLARSHIPS` includes `[DEMO] Income-tested scholarship` (`household_income < 5860`) for §11 Example 7.

Stage 0 `parse_fast` handles exact, high-confidence `help`, `what_if`, `check_eligibility`, and clear explanation patterns before calling the LLM, never emits `propose_change`, and falls through to the LLM on any doubt. Deterministic mode cues in `apply_mode_cues` force `intent=what_if` and `mode=hypothetical` when hypothetical cues (`if`, `what if`, `suppose`, `kalau`, `jika`, `sekiranya`, `如果`, `假如`, `要是`, `假设`) are present, even if the model says otherwise. Explicit current-value or profile-change cues such as `is now`, `update`, `change`, `save`, `clear`, `tukar`, or `sekarang` force `intent=propose_change` and `mode=actual` when the model classified the turn as a what-if or profile change. A `current` cue only counts when its value is present in the student's current message. A bare statement like `My CGPA is 3.9` remains `unclear` and asks for clarification. Income periods are checked from explicit English, Bahasa Malaysia, and Chinese monthly phrases; annual, unspecified, or explicitly non-monthly amounts are never converted. The orchestrator refuses prompt-override and fabricated-universal-eligibility requests before NLU, so they cannot create proposals.

Phase 4A connects the eligibility page, structured what-if form, and profile proposal/confirmation flow to the backend using the existing frontend design system. The Phase 5 87-case evaluation corpus is in `backend/evaluation/datasets/nlu_eval.yaml`. The earlier 30-case fixture remains for Phase 3 regression tests.

For a local demo, sign in as a student and open **Eligibility → Ask ScholarPal**. The shortcut and chat panel appear only when the status endpoint reports chat is enabled. The structured tools work independently. When chat is disabled the page sends no chat messages.

The assistant answers common deadline, funding and application questions from published catalogue records. It shows dates in Malaysian time and distinguishes a closed intake from a student's eligibility. Try asking about JPA PPN, then “When does it close?” and “What does it cover?”. After a CGPA simulation, “How about 3.75 instead?” repeats the simulation for the same selection. It cannot save the simulated value. The profile-change Confirm button remains a separate action.

### Phase 3b verification log (December 5, 2026)

- Local Ollama `qwen2.5:3b-instruct` answered the live parser smoke cases. Deterministic fast-path cases (`Saya layak untuk JPA?`, `Kenapa status saya unresolved?`, and `Kalau CGPA saya 3.8, boleh semak?`) parsed in under 1 ms with the expected intent and language. LLM cases (`I don't know my household income`, yearly income, named JPA eligibility, and current CGPA update) parsed in about 1.2–1.9 seconds. A yearly amount stayed raw and was not converted; `mode=actual` was set for the current-value statement.
- The prompt-override input was checked through the orchestrator test and is refused before the provider is called. The direct NLU parser itself is not the public entry point and does not implement that guard.
- `ruff check app tests` passed; `ruff format --check app tests` passed (123 files); focused chat, eligibility, and profile-change tests passed (68 passed, 1 skipped). The skipped test requires PostgreSQL.
- Gemini request construction is covered by the recorded-request contract test. After configuring the key in the ignored repository-root `.env` with `CHAT_ALLOW_EXTERNAL_LLM=true`, one live `gemini-3.5-flash-lite` smoke request succeeded (`help` intent, about 5 seconds). Never put a real key in `.env.example` or commit it.
