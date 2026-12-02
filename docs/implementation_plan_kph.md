# ScholarPal Implementation Plan for KPH

Your revised scope covers all four tasks in **Scholarship Crawler & Aggregator** and three tasks in **Information Extraction & Evidence Review**. Two changes from the earlier plan matter for your implementation:

1. **Scheduled retrieval** is part of your crawler work.
2. **Application-cycle handling** needs its own logic so a scholarship reopening for a new intake is recorded correctly.

Your teammate owns Jev evidence checks and source excerpts.

## Scope & Phase Overview

| Module | Your assigned task | Phase |
| :--- | :--- | :---: |
| Scholarship Crawler & Aggregator | Source configuration and adapters | 1 |
| Scholarship Crawler & Aggregator | Scheduled retrieval and retrieval history | 2 |
| Information Extraction & Evidence Review | Content cleaning | 3 |
| Scholarship Crawler & Aggregator | Duplicate detection and application cycles | 4 |
| Scholarship Crawler & Aggregator | Content change and freshness detection | 5 |
| Information Extraction & Evidence Review | Structured information extraction and validation | 6 |
| Information Extraction & Evidence Review | Administrator review and publication | 7 |

> **Why content cleaning comes before duplicate detection:** A provider may change its navigation menu while leaving the scholarship requirements untouched. Comparing cleaned programme content lets you distinguish a website layout change from a meaningful scholarship update.

The paths below follow the ScholarPal README. `(new)` marks a suggested filename. Start with one Yayasan Khazanah programme, take it through all seven phases, then extend the same flow to JPA and Bank Negara Malaysia.

- [ScholarPal README](https://github.com/ImLWChuen/ScholarPal/blob/main/README.md)
- [Source feasibility checklist](https://github.com/ImLWChuen/ScholarPal/blob/main/docs/source_feasibility_checklist.md)

---

## Phase 1 — Configure sources and build provider adapters

**Deliverable:** Each enabled provider has a configuration record and a Scrapy spider that knows how to find its scholarship programmes. An adapter here is the provider-specific code that turns a website’s layout into ScholarPal’s common item format.

| What you need to implement | What to use | Involved files |
| :--- | :--- | :--- |
| Register each provider with a name, base URL, crawl schedule, and active flag. Associate it with the appropriate spider. Check the existing seed entries before adding records. | Existing SQLAlchemy `Source` model. Its `config` field can hold provider-specific settings such as spider name and listing URL. | `backend/app/domain/scholarship_discovery/models.py`, `backend/app/core/fixtures.py`, `backend/app/core/seed.py` |
| Build the Khazanah adapter first. Start at the programme listing, follow detail links, and emit the official URL, provider, title, retrieval time, HTTP status, and raw content. | Scrapy `Spider`, CSS selectors, `response.follow()`, existing `RawScholarshipItem` | `crawler/crawler/spiders/yayasan_khazanah.py` (new), `crawler/crawler/items.py`, `crawler/crawler/spiders/base_spider.py` |
| Extend coverage once the first programme completes the full workflow. JPA needs pagination and linked PDF handling. BNM needs programme sections distinguished on a shared page. | Separate provider spiders with a common output format. Preserve a stable programme identifier where the provider supplies one. | `crawler/crawler/spiders/jpa.py` (new), `crawler/crawler/spiders/bnm.py` (new), `crawler/crawler/settings.py` |

**Completion check:** Run `scrapy crawl yayasan_khazanah -O khazanah.json` from `crawler/`, using that name for your new spider. Confirm that each exported item points to a real programme detail page and contains the content for that programme.

- [Existing crawler structure](https://github.com/ImLWChuen/ScholarPal/tree/main/crawler/crawler)

---

## Phase 2 — Schedule retrievals and maintain retrieval history

**Deliverable:** ScholarPal can run a provider crawl when it is due and show a history of successful and failed attempts.

| What you need to implement | What to use | Involved files |
| :--- | :--- | :--- |
| Select active sources whose schedules are due. Trigger the configured spider once for each due run. Prevent overlapping scheduler ticks from launching the same source twice. | Existing scheduler runner, `Source.schedule`, and `Source.is_active`. Keep the due-time decision separate from the runner’s heartbeat. | `backend/app/jobs/scheduler.py`, `backend/app/jobs/runner.py`, `backend/app/domain/scholarship_discovery/models.py` |
| Make the scheduled crawl executable in Docker. Verify how the scheduler reaches the crawler, since the README places the backend and Scrapy in separate project directories. | Existing Docker Compose setup. If the scheduler launches Scrapy directly, its runtime must contain the crawler package and dependencies. | `docker-compose.yml`, `backend/Dockerfile`, `crawler/pyproject.toml` |
| Connect crawler output to backend persistence. The existing `BackendSyncPipeline` only logs a URL. Record source ID, requested URL, timestamp, outcome, HTTP status when available, and failure reason. Capture timeouts and failed requests through the spider’s error path too. | Existing `Retrieval` model, Scrapy request callbacks and errbacks, SQLAlchemy. A small internal FastAPI ingestion route is one implementation option. | `crawler/crawler/pipelines.py`, provider spider files, `backend/app/services/ingestion.py` (new), `backend/app/repositories/retrieval_repository.py` (new). If using HTTP, add `backend/app/api/v1/endpoints/ingestion.py` (new) and register it in `backend/app/api/v1/router.py`. |

**Completion check:** Configure one source as active and due, and another as inactive. Trigger the scheduler twice within the same interval. The active source should run once and the inactive source should remain idle. Then simulate a timeout and confirm that a failed retrieval appears in history with its URL and reason.

- [Scheduler jobs](https://github.com/ImLWChuen/ScholarPal/blob/main/backend/app/jobs/scheduler.py)
- [Retrieval model](https://github.com/ImLWChuen/ScholarPal/blob/main/backend/app/domain/scholarship_discovery/models.py)

---

## Phase 3 — Clean HTML and document content

**Deliverable:** Each successfully retrieved programme has readable, source-linked text suitable for comparison and structured extraction.

| What you need to implement | What to use | Involved files |
| :--- | :--- | :--- |
| Check the existing HTML cleaner against real programme pages. Preserve headings, bullet lists, eligibility tables, deadlines, and document instructions. Remove navigation, footers, scripts, and unrelated sections. | Existing `ContentCleaningPipeline`, which already uses Trafilatura with BeautifulSoup as a fallback. Start by testing its output. | `crawler/crawler/pipelines.py`, `crawler/crawler/items.py` |
| Handle provider-specific boundaries. For BNM, keep each programme’s text separate. For JPA, associate linked PDF instructions with the correct programme and preserve the attachment URL. Flag unreadable PDFs for review. | Scrapy selectors for programme boundaries. A PDF text reader such as `pypdf` for text-based attachments. | `crawler/crawler/spiders/bnm.py`, `crawler/crawler/spiders/jpa.py`, `crawler/crawler/pipelines.py`, `crawler/pyproject.toml` |
| Preserve the cleaned snapshot used for extraction. Store its retrieval reference so an administrator can inspect what ScholarPal read even if the provider later edits the page. Treat empty output or a menu-only page as a parsing failure. | `Retrieval` already holds metadata and a hash. Add a snapshot field or durable snapshot reference if needed, together with an Alembic migration. | `backend/app/services/ingestion.py`, `backend/app/domain/scholarship_discovery/models.py`, `backend/alembic/versions/` |

**Completion check:** Choose a programme with a requirement inside a table or list. Confirm that the cleaned output preserves both the condition and its value together. For example, “minimum CGPA” and “3.50” must remain associated. Your output at this phase is the cleaned source document used by downstream processing.

- [Existing cleaning pipeline](https://github.com/ImLWChuen/ScholarPal/blob/main/crawler/crawler/pipelines.py)

---

## Phase 4 — Detect duplicates and manage application cycles

**Deliverable:** ScholarPal can tell the difference between the same content retrieved twice, a revision in the same intake, and a genuinely new intake. These are three different cases.

| Situation | Expected behaviour |
| :--- | :--- |
| The same programme page is crawled twice with identical content | Record both retrieval attempts. Process the content once. |
| The provider changes the closing date for the same intake | Keep the same scholarship and application cycle. Create a new draft version for the change. |
| The provider opens the same programme for a new intake | Reuse the scholarship identity. Start a new application cycle with its own version sequence. |
| Two programmes share one provider URL | Keep separate programme identities. One URL alone cannot identify a BNM programme. |
| The source does not clearly identify the intake | Retain the extraction for admin clarification. The current database requires `application_cycle`, so an invented year would create a misleading record. |

### What to implement

- Compute a consistent SHA-256 hash over cleaned content. For a shared page, ensure its processing result contains all programme sections. For a programme with a linked PDF, include relevant attachment content in change detection.
- Use `RetrievalProcessingClaim` and its existing unique key `(source_id, url, content_hash)` to prevent duplicate processing, including when two workers receive the same page.
- Match each extracted programme to a stable scholarship identity. Use the provider and a stable programme identifier where available. Read the intake from explicit provider information, such as “2027 intake”.
- Use the existing version constraint on `(scholarship_id, application_cycle, version_number)`. Make interrupted processing retryable so a saved claim cannot permanently block an unfinished draft.

**Involved files:** `backend/app/services/ingestion.py`, `backend/app/repositories/retrieval_repository.py`, `backend/app/domain/scholarship_discovery/models.py`, and `backend/tests/test_ingestion.py` (new). Phase 6 supplies the validated cycle when it must be extracted from the source text.

**Completion check:** Use three sample inputs: an unchanged repeat, a revised deadline for the same intake, and a new intake. Inspect the database and verify that they produce, respectively, one processed result, a new version, and a new cycle.

- [Processing claim and version constraints](https://github.com/ImLWChuen/ScholarPal/blob/main/backend/app/domain/scholarship_discovery/models.py)

---

## Phase 5 — Detect content changes and update freshness

**Deliverable:** Meaningful provider changes enter the review workflow. Retrieval failures preserve the last known scholarship and accurately communicate uncertainty.

| Event | What your implementation should do |
| :--- | :--- |
| Only whitespace, menus, or footer text changed | Keep the retrieval history. Skip creating a new draft if the normalized programme content is unchanged. |
| A requirement, deadline, document checklist, or funding detail changed | Process the new content and create a draft for review. Keep the existing approved version available until an administrator approves the replacement. |
| The official page times out, returns an error, or loses its expected structure | Record the failed attempt. Mark affected scholarship freshness as uncertain and preserve its last known details and open/closed status. |
| A later crawl succeeds | Record the successful retrieval. If the content matches the known version, freshness can return to fresh. If it differs, retain the distinction between a successful retrieval and an approved update. |

**What to use:** The normalized content hash from Phase 4, `Scholarship.freshness`, the existing `FreshnessStatus` enum, and the project’s Rule 4. Keep a programme’s freshness, open/closed status, and draft review status separate. A timeout is evidence about retrieval reliability. It does not establish that applications have closed.

**Involved files:** `backend/app/services/ingestion.py`, `backend/app/jobs/scheduler.py`, `backend/app/domain/scholarship_discovery/models.py`, `backend/app/domain/shared_enums.py`, and `backend/tests/test_ingestion.py`.

**Completion check:** Start with an approved scholarship, simulate a timeout, then supply a page with a changed deadline. The timeout should preserve the approved record and mark freshness uncertain. The changed page should produce a draft while the previously approved deadline remains the student-facing value.

- [ScholarPal core rules](https://github.com/ImLWChuen/ScholarPal/blob/main/docs/non_negotiable_rules.md)

---

## Phase 6 — Extract and validate structured scholarship information

**Deliverable:** Convert a cleaned source snapshot into a draft scholarship version, its requirements, and its required documents.

| What you need to implement | What to use | Involved files |
| :--- | :--- | :--- |
| Define the extraction fields: programme title, provider, cycle, deadline, coverage, requirements, and required documents. Represent missing optional values as `null`. | Pydantic v2 extraction schema. Validate dates, field types, and allowed operators before writing. | `backend/app/domain/extraction_review/schemas.py` |
| Implement `LLMClient.extract_structured()`. Pass the cleaned snapshot and expected response schema, then validate the result. | Existing LLM client interface and configured model. Use controlled responses in unit tests. | `backend/app/clients/llm/client.py`, `backend/app/core/config.py`, `backend/app/services/extraction_review.py` (new) |
| Translate explicit conditions into the existing requirement format. For example, “minimum CGPA of 3.50” can produce `type=academic_cgpa`, `operator=gte`, `value=3.50`. Preserve ambiguous wording for review when a threshold cannot be derived. | Existing `Requirement` model. Agree on supported types and operators with the teammates implementing deterministic eligibility. | `backend/app/domain/eligibility_impact/models.py`, `backend/app/services/extraction_review.py` |
| Save the draft and child records together. Link the draft to its `retrieval_id`. Route incomplete required information for clarification, and preserve the source snapshot if the model returns invalid output. | `ScholarshipVersion`, `Requirement`, `RequiredDocument`, and a SQLAlchemy transaction | `backend/app/domain/scholarship_discovery/models.py`, `backend/app/domain/extraction_review/models.py`, `backend/tests/test_extraction_review.py` (new) |

**Completion check:** Feed in one valid page, one with a missing deadline, and one invalid model response. The valid page should create a complete draft. The missing deadline should remain `null`. The invalid response should leave no partially saved version or child records.

- [LLM client interface](https://github.com/ImLWChuen/ScholarPal/blob/main/backend/app/clients/llm/client.py)
- [Requirement model](https://github.com/ImLWChuen/ScholarPal/blob/main/backend/app/domain/eligibility_impact/models.py)

---

## Phase 7 — Implement administrator review and publication

**Deliverable:** An administrator can open a pending scholarship draft, compare its fields with the captured source, and approve, reject, or defer publication. Your backend supplies the contract used by the existing admin page.

| Proposed endpoint | What it should do |
| :--- | :--- |
| `GET /api/v1/admin/reviews` | List reviewable versions with programme title, provider, cycle, retrieval date, and review status. Allow filtering so deferred items can be found again. |
| `GET /api/v1/admin/reviews/{version_id}` | Return the exact draft, requirements, required documents, official URL, and cleaned source snapshot or reference. The frontend can display your teammate’s evidence results when available. |
| `POST /api/v1/admin/reviews/{version_id}/decision` | Accept `approve`, `reject`, or `defer` with reviewer notes. Return the resulting status. |

### What to implement

- Protect queue, detail, and decision routes with the existing administrator-role dependency. Use the `ScholarshipVersion` lifecycle for the exact version under review.
- Make the decision auditable. Record the administrator, version ID, decision, time, and notes. Save the transition and audit event together. Prevent a second administrator’s stale decision from overwriting an earlier one.
- Define publication with the discovery team. Approval makes the selected version eligible for student-facing discovery. A rejected or deferred update leaves the last approved version visible. A deferred draft should remain accessible for later review.
- Hand off the response contract to the frontend lead. Provide sample queue, detail, and decision responses for `AdminPage.tsx`. Agree with your Jev teammate on how their separately produced results are linked to a version or requirement.

**Involved files:** `backend/app/api/v1/endpoints/admin_reviews.py` (new), `backend/app/api/v1/router.py`, `backend/app/api/deps.py`, `backend/app/repositories/review_repository.py` (new), `backend/app/repositories/audit_repository.py`, `backend/app/domain/extraction_review/schemas.py`, and `backend/tests/test_admin_reviews.py` (new). `frontend/src/pages/AdminPage.tsx` is the integration reference for the frontend lead.

**Completion check:** Approve an initial programme version. Crawl a revised deadline and defer the resulting draft. Confirm that students still see the original approved deadline. Then approve the revision and confirm that student-facing discovery shows the new deadline and the audit history identifies both decisions.

- [API router](https://github.com/ImLWChuen/ScholarPal/blob/main/backend/app/api/v1/router.py)
- [Audit repository](https://github.com/ImLWChuen/ScholarPal/blob/main/backend/app/repositories/audit_repository.py)
- [Admin page](https://github.com/ImLWChuen/ScholarPal/blob/main/frontend/src/pages/AdminPage.tsx)

---

## First Coding Task

Create `crawler/crawler/spiders/yayasan_khazanah.py` and export one genuine programme through the existing cleaning pipeline. Save a small HTML fixture and its expected cleaned output. That one example gives you a repeatable input for testing retrieval history, duplicate detection, cycle handling, extraction, and publication throughout the remaining phases.
