"""Tests for Phase 6 structured scholarship extraction, validation, and atomic persistence."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.clients.llm.client import LLMClient, LLMConfigurationError, LLMExtractionError
from app.domain.eligibility_impact.models import Requirement
from app.domain.extraction_review.models import ExtractionReview, RequiredDocument
from app.domain.extraction_review.schemas import (
    EvidenceVerificationHandoff,
    ExtractedRequiredDocument,
    ExtractedRequirement,
    StructuredScholarshipExtraction,
)
from app.domain.scholarship_discovery.models import (
    Retrieval,
    Scholarship,
    ScholarshipVersion,
    Source,
    VersionStatus,
)
from app.domain.scholarship_discovery.schemas import RetrievalIngestRequest, RetrievalStatus
from app.services.extraction_review import ExtractionReviewService, extraction_review_service
from app.services.ingestion import ingestion_service


async def _seed_source_and_retrieval(
    async_db,
    *,
    retrieval_suffix: str,
    snapshot: str,
) -> Retrieval:
    url = (
        "https://www.yayasankhazanah.com.my/scholarship-programmes/"
        f"khazanah-global-scholarship-{retrieval_suffix}"
    )
    async with async_db() as db:
        source = await db.get(Source, "src-yayasan-khazanah")
        if source is None:
            db.add(
                Source(
                    id="src-yayasan-khazanah",
                    name="Yayasan Khazanah",
                    base_url="https://www.yayasankhazanah.com.my",
                    config={"spider_name": "yayasan_khazanah"},
                    schedule="0 2 * * *",
                    is_active=True,
                )
            )
            await db.commit()

        return await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-yayasan-khazanah",
                url=url,
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot=snapshot,
                retrieved_at=datetime(2026, 12, 3, 2, 0, tzinfo=UTC),
            ),
        )


def test_extraction_schema_validation_enforces_types_operators_dates_and_nulls():
    valid = StructuredScholarshipExtraction(
        title="Khazanah Global Scholarship Programme",
        provider="Yayasan Khazanah",
        application_cycle="2026 / 2027",
        deadline="2026-04-30",
        coverage={"tuition": "Full tuition", "monthly_allowance": 3000.0},
        requirements=[
            {
                "type": "academic_cgpa",
                "operator": "gte",
                "value": 3.5,
                "source_excerpt": "Minimum CGPA of 3.50.",
            },
            {
                "type": "study_level",
                "operator": "in",
                "value": ["Pre-University", "Undergraduate"],
                "source_excerpt": "Pre-university or undergraduate studies.",
            },
            {
                "type": "leadership_assessment",
                "operator": "eq",
                "value": True,
                "source_excerpt": "Strong leadership potential.",
            },
        ],
        ambiguous_conditions=[
            {
                "source_excerpt": "Second Class Upper Division or equivalent",
                "reason": "Degree classification without numeric CGPA threshold.",
            }
        ],
        required_documents=[
            {
                "name": "Official Academic Transcript",
                "format_instructions": "PDF under 5MB",
            }
        ],
    )
    assert valid.application_cycle == "2026/2027"
    # Date-only deadlines interpret end-of-day in MYT (23:59:59+08:00 == 15:59:59Z)
    assert valid.deadline == datetime(2026, 4, 30, 15, 59, 59, tzinfo=UTC)
    assert valid.requirements[0].value == 3.5
    assert valid.requirements[2].is_subjective is True
    assert valid.coverage.currency is None
    defs = StructuredScholarshipExtraction.model_json_schema()["$defs"]
    assert defs["ExtractedCoverageDetails"].get("additionalProperties") is not True
    alternatives = defs["ExtractedRequirement"]["properties"]["value"]["anyOf"]
    assert all("type" in item or "$ref" in item for item in alternatives)

    # Rule 5: optional missing / placeholder fields stay None
    missing_deadline = StructuredScholarshipExtraction(
        title="Khazanah Watan Scholarship",
        provider="Yayasan Khazanah",
        application_cycle="TBD",
        deadline=None,
    )
    assert missing_deadline.application_cycle is None
    assert missing_deadline.deadline is None

    # Disallowed operator rejected
    with pytest.raises(ValidationError):
        ExtractedRequirement(type="academic_cgpa", operator="approx", value=3.5)

    # Out-of-range CGPA rejected
    with pytest.raises(ValidationError):
        ExtractedRequirement(type="academic_cgpa", operator="gte", value=4.5)

    # Negative household income rejected
    with pytest.raises(ValidationError):
        ExtractedRequirement(type="household_income_max", operator="lte", value=-500)

    # Boolean disguised as numeric CGPA rejected
    with pytest.raises(ValidationError):
        ExtractedRequirement(type="academic_cgpa", operator="gte", value=True)

    # Unrecognized study level rejected
    with pytest.raises(ValidationError):
        ExtractedRequirement(type="study_level", operator="in", value=["UnknownLevel"])

    # Invalid date format rejected
    with pytest.raises(ValidationError):
        StructuredScholarshipExtraction(
            title="Test",
            provider="Yayasan Khazanah",
            deadline="next friday",
        )


@pytest.mark.asyncio
async def test_llm_client_extract_structured_calls_api_and_rejects_invalid_output():
    # Missing API key raises LLMConfigurationError
    unconfigured = LLMClient(api_key="", model="gemini-1.5-pro")
    with pytest.raises(LLMConfigurationError):
        await unconfigured.extract_structured("Minimum CGPA 3.50", StructuredScholarshipExtraction)

    captured_requests: list[dict[str, object]] = []
    valid_payload = {
        "title": "Khazanah Global Scholarship",
        "provider": "Yayasan Khazanah",
        "application_cycle": "2027",
        "deadline": None,
        "coverage": {"summary": "Full coverage"},
        "requirements": [
            {
                "type": "academic_cgpa",
                "operator": "gte",
                "value": 3.5,
                "source_excerpt": "Minimum CGPA of 3.50.",
            }
        ],
        "ambiguous_conditions": [],
        "required_documents": [{"name": "MyKad Copy", "is_mandatory": True}],
    }

    async def valid_handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(
            {
                "url": str(request.url),
                "api_key": request.headers.get("x-goog-api-key"),
                "body": json.loads(request.content.decode("utf-8")),
            }
        )
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {"content": {"parts": [{"text": f"```json\n{json.dumps(valid_payload)}\n```"}]}}
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(valid_handler)) as http_client:
        client = LLMClient(
            api_key="test-gemini-key",
            model="gemini-1.5-pro",
            base_url="https://llm.test/v1beta",
            http_client=http_client,
        )
        parsed = await client.extract_structured(
            "Khazanah Global 2027 intake. Minimum CGPA 3.50.",
            StructuredScholarshipExtraction,
        )

    assert parsed.title == "Khazanah Global Scholarship"
    assert parsed.deadline is None
    assert parsed.requirements[0].value == 3.5
    assert captured_requests[0]["url"] == (
        "https://llm.test/v1beta/models/gemini-1.5-pro:generateContent"
    )
    assert captured_requests[0]["api_key"] == "test-gemini-key"
    req_body = captured_requests[0]["body"]
    assert isinstance(req_body, dict)
    assert req_body["generationConfig"]["responseMimeType"] == "application/json"

    # Malformed / schema-invalid LLM JSON raises LLMExtractionError
    async def invalid_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": json.dumps(
                                        {
                                            "title": "Bad",
                                            "provider": "Yayasan Khazanah",
                                            "requirements": [
                                                {
                                                    "type": "academic_cgpa",
                                                    "operator": "gte",
                                                    "value": 4.9,
                                                }
                                            ],
                                        }
                                    )
                                }
                            ]
                        }
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(invalid_handler)) as bad_client:
        client = LLMClient(api_key="test-gemini-key", http_client=bad_client)
        with pytest.raises(LLMExtractionError):
            await client.extract_structured("Minimum CGPA 4.9", StructuredScholarshipExtraction)


@pytest.mark.asyncio
async def test_phase6_completion_check_valid_missing_deadline_and_invalid_responses(async_db):
    """
    Phase 6 completion check:
    1. Valid page creates draft version + child requirements + documents + preserves ambiguous text.
    2. Page missing deadline keeps deadline as null.
    3. Invalid model response leaves zero partially saved version or child rows and keeps snapshot.
    """
    ret_valid = await _seed_source_and_retrieval(
        async_db,
        retrieval_suffix="valid",
        snapshot=(
            "# Khazanah Global Scholarship Programme\n\n"
            "2027 intake closing date: 31 March 2027.\n"
            "Eligibility: Malaysian citizen, minimum CGPA of 3.50, strong leadership skills.\n"
            "Documents: Official transcript, MyKad copy."
        ),
    )
    ret_missing_deadline = await _seed_source_and_retrieval(
        async_db,
        retrieval_suffix="no-deadline",
        snapshot=(
            "# Khazanah Watan Scholarship\n\n"
            "2027 intake.\n"
            "Eligibility: Malaysian citizen, minimum CGPA of 3.50."
        ),
    )
    ret_invalid = await _seed_source_and_retrieval(
        async_db,
        retrieval_suffix="invalid",
        snapshot="# Invalid Extraction Test\n\n2027 intake. Details coming soon.",
    )

    responses = {
        ret_valid.cleaned_snapshot: {
            "title": "Khazanah Global Scholarship Programme",
            "provider": "Yayasan Khazanah",
            "programme_key": "khazanah-global-valid",
            "application_cycle": "2027",
            "deadline": "2027-03-31T23:59:00Z",
            "description": "Prestigious award for high-achieving Malaysians.",
            "coverage": {
                "summary": "Full tuition and living allowance",
                "currency": None,
                "bond_years": 2,
            },
            "requirements": [
                {
                    "type": "academic_cgpa",
                    "operator": "gte",
                    "value": 3.5,
                    "is_mandatory": True,
                    "source_excerpt": "minimum CGPA of 3.50",
                },
                {
                    "type": "nationality",
                    "operator": "eq",
                    "value": "Malaysian",
                    "is_mandatory": True,
                    "source_excerpt": "Malaysian citizen",
                },
            ],
            "ambiguous_conditions": [
                {
                    "source_excerpt": "strong leadership skills",
                    "reason": "Qualitative criterion cannot be converted to a numeric cutoff.",
                    "suggested_type": "leadership_assessment",
                }
            ],
            "required_documents": [
                {
                    "name": "Official academic transcript",
                    "is_mandatory": True,
                    "format_instructions": "PDF under 5MB",
                },
                {"name": "MyKad copy", "is_mandatory": True},
            ],
        },
        ret_missing_deadline.cleaned_snapshot: {
            "title": "Khazanah Watan Scholarship",
            "provider": "Yayasan Khazanah",
            "programme_key": "khazanah-watan-no-deadline",
            "description": None,
            "application_cycle": "2027",
            "deadline": None,
            "coverage": {"summary": "Full tuition", "currency": None},
            "requirements": [
                {
                    "type": "academic_cgpa",
                    "operator": "gte",
                    "value": 3.5,
                    "source_excerpt": "minimum CGPA of 3.50",
                }
            ],
            "ambiguous_conditions": [],
            "required_documents": [],
        },
        ret_invalid.cleaned_snapshot: "{not valid json",
    }

    async def fake_gemini(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        prompt_text = body["contents"][0]["parts"][0]["text"]
        source, _, _feedback = prompt_text.partition("\n\nCorrect the previous extraction:")
        raw = responses[source]
        text_payload = raw if isinstance(raw, str) else json.dumps(raw)
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": text_payload}]}}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(fake_gemini)) as http_client:
        llm = LLMClient(api_key="test-gemini-key", http_client=http_client)
        service = ExtractionReviewService(llm_client=llm)

        async with async_db() as db:
            # 1. Valid page -> complete draft + child requirements/docs + preserved ambiguous review
            res_valid = await service.extract_from_retrieval(db, ret_valid.id)
            assert res_valid.status == "draft_created"
            assert res_valid.version is not None
            assert res_valid.version.status == VersionStatus.DRAFT.value
            assert res_valid.version.retrieval_id == ret_valid.id
            assert res_valid.version.deadline is not None
            assert res_valid.version.deadline.replace(tzinfo=None) == datetime(2027, 3, 31, 23, 59)
            assert len(res_valid.requirements) == 3
            condition = res_valid.requirements[-1]
            assert condition.type == "subjective_requirement"
            assert condition.is_mandatory and condition.is_subjective
            from app.domain.eligibility_impact.registry import ProfileView
            from app.services.eligibility_service import evaluate_context, load_scholarship_contexts

            res_valid.version.status = "approved"
            await db.commit()
            sid = res_valid.version.scholarship_id
            contexts = await load_scholarship_contexts(db, [sid])
            evaluation = evaluate_context(
                contexts[sid], ProfileView(cgpa=4.0, nationality="Malaysian"), "student"
            )
            assert evaluation.overall_result.value == "Needs clarification"
            assert any(
                e.requirement_id == condition.id and e.state.value == "unresolved"
                for e in evaluation.evaluations
            )
            assert {check.requirement_id for check in res_valid.evidence_checks} == {
                req.id for req in res_valid.requirements
            }
            assert res_valid.requirements[0].type == "academic_cgpa"
            assert res_valid.requirements[0].operator == "gte"
            assert res_valid.requirements[0].value == 3.5
            assert len(res_valid.required_documents) == 2
            assert res_valid.clarification is not None
            assert res_valid.clarification.review_status == "needs_clarification"

            # 2. Missing deadline -> draft saved cleanly with deadline=None (and hybrid recovers
            #    explicitly stated nationality omitted by the mock LLM)
            res_no_dl = await service.extract_from_retrieval(db, ret_missing_deadline.id)
            assert res_no_dl.status == "draft_created"
            assert res_no_dl.version is not None
            assert res_no_dl.version.deadline is None
            assert {r.type for r in res_no_dl.requirements} == {"academic_cgpa", "nationality"}

            # 3. Invalid model response -> raises error, writes nothing, preserves snapshot
            versions_before = len((await db.execute(select(ScholarshipVersion))).scalars().all())
            reqs_before = len((await db.execute(select(Requirement))).scalars().all())
            docs_before = len((await db.execute(select(RequiredDocument))).scalars().all())
            scholarships_before = len((await db.execute(select(Scholarship))).scalars().all())

            with pytest.raises(LLMExtractionError):
                await service.extract_from_retrieval(db, ret_invalid.id)

            assert len((await db.execute(select(ScholarshipVersion))).scalars().all()) == (
                versions_before
            )
            assert len((await db.execute(select(Requirement))).scalars().all()) == reqs_before
            assert len((await db.execute(select(RequiredDocument))).scalars().all()) == docs_before
            assert len((await db.execute(select(Scholarship))).scalars().all()) == (
                scholarships_before
            )
            preserved_ret = await db.get(Retrieval, ret_invalid.id)
            assert preserved_ret is not None
            assert preserved_ret.cleaned_snapshot == ret_invalid.cleaned_snapshot


@pytest.mark.asyncio
async def test_missing_cycle_routes_to_clarification_and_db_failure_rolls_back_atomically(async_db):
    ret_recurring = await _seed_source_and_retrieval(
        async_db,
        retrieval_suffix="recurring-cycle",
        snapshot="# Khazanah Global\n\nApplications open yearly in March. Minimum CGPA 3.50.",
    )
    ret_empty_no_cycle = await _seed_source_and_retrieval(
        async_db,
        retrieval_suffix="no-cycle",
        snapshot="# Khazanah Announcement\n\nDetails to be announced soon.",
    )
    ret_db_fail = await _seed_source_and_retrieval(
        async_db,
        retrieval_suffix="db-fail",
        snapshot="# Khazanah Rollback Test\n\n2027 intake. Minimum CGPA 3.50.",
    )

    class _StaticLLM(LLMClient):
        def __init__(self, mapping: dict[str, dict[str, object]]) -> None:
            super().__init__(api_key="test-key")
            self._mapping = mapping

        async def extract_structured(self, raw_html_or_text: str, response_schema):
            return response_schema.model_validate(self._mapping[raw_html_or_text])

    static_llm = _StaticLLM(
        {
            ret_recurring.cleaned_snapshot: {
                "title": "Khazanah Global Scholarship",
                "provider": "Yayasan Khazanah",
                "programme_key": "khazanah-global-recurring",
                "description": None,
                "application_cycle": None,
                "deadline": None,
                "coverage": None,
                "requirements": [
                    {
                        "type": "academic_cgpa",
                        "operator": "gte",
                        "value": 3.5,
                        "source_excerpt": "Minimum CGPA 3.50",
                    },
                ],
                "ambiguous_conditions": [],
                "required_documents": [],
            },
            ret_empty_no_cycle.cleaned_snapshot: {
                "title": "Khazanah Announcement",
                "provider": "Yayasan Khazanah",
                "programme_key": "khazanah-announcement-no-cycle",
                "description": None,
                "application_cycle": None,
                "deadline": None,
                "coverage": None,
                "requirements": [],
                "ambiguous_conditions": [],
                "required_documents": [],
            },
            ret_db_fail.cleaned_snapshot: {
                "title": "Khazanah Rollback Programme",
                "provider": "Yayasan Khazanah",
                "programme_key": "khazanah-rollback",
                "description": None,
                "application_cycle": "2027",
                "deadline": None,
                "coverage": None,
                "requirements": [
                    {
                        "type": "academic_cgpa",
                        "operator": "gte",
                        "value": 3.5,
                        "source_excerpt": "Minimum CGPA 3.50.",
                    },
                ],
                "ambiguous_conditions": [],
                "required_documents": [{"name": "Transcript"}],
            },
        }
    )

    async with async_db() as db:
        # 1. Recurring annual cycle without exact date preserves draft criteria & evidence checks
        #    and attaches a linked warning clarification (exact_deadline_unconfirmed).
        recurring_res = await extraction_review_service.extract_from_retrieval(
            db, ret_recurring.id, llm_client=static_llm
        )
        assert recurring_res.status == "draft_created"
        assert recurring_res.version is not None
        assert recurring_res.version.application_cycle == "Annual: March"
        assert recurring_res.version.deadline is None
        assert len(recurring_res.requirements) == 1
        assert len(recurring_res.evidence_checks) == 1
        assert recurring_res.clarification is not None
        assert (
            recurring_res.clarification.extracted_data["clarification_reason"]
            == "exact_deadline_unconfirmed"
        )
        assert (
            recurring_res.clarification.extracted_data["scholarship_version_id"]
            == recurring_res.version.id
        )

        # 2. Empty page with no cycle and no criteria still routes to versionless clarification
        clarify_res = await extraction_review_service.extract_from_retrieval(
            db, ret_empty_no_cycle.id, llm_client=static_llm
        )
        assert clarify_res.status == "needs_clarification"
        assert clarify_res.version is None
        assert clarify_res.clarification is not None
        assert (
            clarify_res.clarification.extracted_data["clarification_reason"]
            == "application_cycle_missing"
        )

        from app.domain.scholarship_discovery.models import published_scholarship_filter

        db.add(
            Scholarship(
                id="baseline",
                title="Baseline",
                provider="Baseline",
                official_portal_url="https://example.org",
            )
        )
        await db.commit()
        visible = set(
            await db.scalars(select(Scholarship.id).where(*published_scholarship_filter()))
        )
        assert "baseline" in visible
        assert clarify_res.clarification.scholarship_id not in visible
        assert recurring_res.version.scholarship_id not in visible
        # Simulate DB failure during child persistence -> full rollback leaves zero partial rows
        scholarships_before = len((await db.execute(select(Scholarship))).scalars().all())
        versions_before = len((await db.execute(select(ScholarshipVersion))).scalars().all())
        reqs_before = len((await db.execute(select(Requirement))).scalars().all())
        docs_before = len((await db.execute(select(RequiredDocument))).scalars().all())

        with (
            patch(
                "app.services.extraction_review.RequiredDocument",
                side_effect=RuntimeError("Simulated DB failure"),
            ),
            pytest.raises(RuntimeError, match="Simulated DB failure"),
        ):
            await extraction_review_service.extract_from_retrieval(
                db, ret_db_fail.id, llm_client=static_llm
            )

        assert len((await db.execute(select(Scholarship))).scalars().all()) == scholarships_before
        assert (
            len((await db.execute(select(ScholarshipVersion))).scalars().all()) == versions_before
        )
        assert len((await db.execute(select(Requirement))).scalars().all()) == reqs_before
        assert len((await db.execute(select(RequiredDocument))).scalars().all()) == docs_before
        assert (await db.execute(select(ExtractionReview))).scalars().all() != []


@pytest.mark.asyncio
@pytest.mark.parametrize("transport,invalid", [("rest", "not json"), ("sdk", "{}")])
async def test_structured_retry_transports(transport, invalid):
    payload = json.dumps({"title": "Award", "provider": "Foundation"})
    replies = iter([invalid, payload])
    prompts = []

    def respond(request):
        prompts.append(json.loads(request.content)["contents"][0]["parts"][0]["text"])
        return httpx.Response(
            200, json={"candidates": [{"content": {"parts": [{"text": next(replies)}]}}]}
        )

    async def generate(**kwargs):
        assert kwargs["config"]["response_schema"] is StructuredScholarshipExtraction
        prompts.append(kwargs["contents"])
        return SimpleNamespace(text=next(replies))

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        sdk = SimpleNamespace(
            aio=SimpleNamespace(models=SimpleNamespace(generate_content=generate))
        )
        client = LLMClient(
            api_key="offline",
            max_retries=1,
            http_client=http if transport == "rest" else None,
            genai_client=sdk if transport == "sdk" else None,
        )
        result = await client.extract_structured("Award source", StructuredScholarshipExtraction)
    assert result.title == "Award"
    assert len(prompts) == 2 and prompts[1].startswith(prompts[0])
    assert ("Expecting value" if transport == "rest" else "Field required") in prompts[1]


@pytest.mark.parametrize("corrected", [True, False])
async def test_quote_feedback_preserves_final_valid_output(corrected):
    quote = "Minimum CGPA 3.5"
    absent = "An unrelated invented passage"

    def reply(excerpt):
        return SimpleNamespace(
            text=json.dumps(
                {
                    "title": "Award",
                    "provider": "Foundation",
                    "requirements": [
                        {
                            "type": "academic_cgpa",
                            "operator": "gte",
                            "value": 3.5,
                            "source_excerpt": excerpt,
                        }
                    ],
                }
            )
        )

    generate = AsyncMock(side_effect=[reply(absent), reply(quote if corrected else absent)])
    sdk = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=generate)))
    result = await LLMClient(genai_client=sdk, max_retries=1).extract_structured(
        quote, StructuredScholarshipExtraction
    )
    assert absent in generate.await_args.kwargs["contents"]
    assert result.requirements[0].source_excerpt == (quote if corrected else absent)


@pytest.mark.parametrize("gemini_configured", [True, False])
async def test_ollama_extraction_fallback(gemini_configured):
    def respond(request):
        body = json.loads(request.content)
        assert request.url.path == "/api/chat" and body["format"]["$defs"]
        return httpx.Response(
            200, json={"message": {"content": '{"title":"Local","provider":"Found"}'}}
        )

    generate = AsyncMock(side_effect=RuntimeError("offline"))
    sdk = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=generate)))
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        client = LLMClient(
            api_key="",
            genai_client=sdk if gemini_configured else None,
            max_retries=0,
            ollama_fallback_enabled=True,
            ollama_http_client=http,
        )
        assert (
            await client.extract_structured("source", StructuredScholarshipExtraction)
        ).title == "Local"
    assert generate.await_count == int(gemini_configured)


@pytest.mark.asyncio
async def test_pr22_schema_and_llm_client_validation_hardening():
    async def list_envelope_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=["unexpected", "array"])

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(list_envelope_handler)
    ) as list_http_client:
        client = LLMClient(api_key="test-key", http_client=list_http_client)
        with pytest.raises(LLMExtractionError, match="JSON object"):
            await client.extract_structured("Source text", StructuredScholarshipExtraction)

    # Reject dict coercion in text fields
    with pytest.raises(ValidationError):
        StructuredScholarshipExtraction.model_validate(
            {
                "title": {"bad": "object"},
                "provider": "Yayasan Khazanah",
            }
        )

    # Reject non-finite numbers and booleans
    for bad_req in [
        {"type": "academic_cgpa", "operator": "gte", "value": float("nan")},
        {"type": "household_income_max", "operator": "lte", "value": float("inf")},
        {"type": "age_max", "operator": "lte", "value": float("inf")},
        {
            "type": "academic_cgpa_or_spm",
            "operator": "gte",
            "value": {"cgpa": None, "spm_a_count": None},
        },
        {"type": "academic_cgpa_or_spm", "operator": "gte", "value": {"spm_a_count": True}},
        {"type": "academic_cgpa_or_spm", "operator": "gte", "value": {"cgpa": True}},
        {"type": "academic_cgpa_or_spm", "operator": "gte", "value": {"spm_a_count": 5.5}},
        {"type": "study_level", "operator": "in", "value": ["undergraduate", ""]},
    ]:
        with pytest.raises(ValidationError):
            ExtractedRequirement.model_validate(bad_req)

    # Valid normalized outputs
    normalized_study = ExtractedRequirement.model_validate(
        {"type": "study_level", "operator": "in", "value": ["degree", "masters"]}
    )
    assert normalized_study.value == ["Undergraduate", "Postgraduate"]

    normalized_or = ExtractedRequirement.model_validate(
        {"type": "academic_cgpa_or_spm", "operator": "gte", "value": {"spm_a_count": "6"}}
    )
    assert normalized_or.value == {"spm_a_count": 6}


@pytest.mark.asyncio
async def test_pr22_extraction_cycle_conflict_canonical_key_and_releases_read_tx(async_db):
    ret_open = await _seed_source_and_retrieval(
        async_db,
        retrieval_suffix="open-vs-model",
        snapshot="# Khazanah Global\n\n2026 Intake Closed. 2027 Intake Open. Minimum CGPA 3.50.",
    )
    ret_closed = await _seed_source_and_retrieval(
        async_db,
        retrieval_suffix="closed-only",
        snapshot="# Khazanah Closed Programme\n\n2026 Intake Closed. Minimum CGPA 3.50.",
    )

    tx_state_during_llm: list[bool] = []

    class _CheckingLLM(LLMClient):
        def __init__(self, db_session, mapping: dict[str, dict[str, object]]) -> None:
            super().__init__(api_key="test-key")
            self._db_session = db_session
            self._mapping = mapping

        async def extract_structured(self, raw_html_or_text: str, response_schema):
            tx_state_during_llm.append(self._db_session.in_transaction())
            return response_schema.model_validate(self._mapping[raw_html_or_text])

    async with async_db() as db:
        client = _CheckingLLM(
            db,
            {
                ret_open.cleaned_snapshot: {
                    "title": "Khazanah Global Scholarship",
                    "provider": "Yayasan Khazanah",
                    "programme_key": "hallucinated-llm-key",
                    "description": None,
                    "application_cycle": "2026",
                    "deadline": None,
                    "coverage": None,
                    "requirements": [
                        {
                            "type": "academic_cgpa",
                            "operator": "gte",
                            "value": 3.5,
                            "source_excerpt": "Minimum CGPA 3.50.",
                        }
                    ],
                    "ambiguous_conditions": [],
                    "required_documents": [],
                },
                ret_closed.cleaned_snapshot: {
                    "title": "Khazanah Closed Programme",
                    "provider": "Yayasan Khazanah",
                    "programme_key": "closed-prog",
                    "description": None,
                    "application_cycle": "2026",
                    "deadline": None,
                    "coverage": None,
                    "requirements": [],
                    "ambiguous_conditions": [],
                    "required_documents": [],
                },
            },
        )
        res_open = await extraction_review_service.extract_from_retrieval(
            db, ret_open.id, llm_client=client
        )
        assert tx_state_during_llm == [False]
        assert res_open.status == "draft_created"
        assert res_open.version is not None
        assert res_open.version.application_cycle == "2027"
        assert res_open.version.raw_extracted_data["programme_key"] == "hallucinated-llm-key"

        sch = await db.get(Scholarship, res_open.version.scholarship_id)
        assert sch is not None
        assert sch.programme_key == "khazanah-global-scholarship-open-vs-model"

        res_closed = await extraction_review_service.extract_from_retrieval(
            db, ret_closed.id, llm_client=client
        )
        assert res_closed.status == "needs_clarification"
        assert res_closed.version is None
        assert res_closed.clarification is not None


@pytest.mark.asyncio
async def test_module3_evidence_handoff_positive_negative_and_missing_excerpt(async_db):
    fixture_rel = "crawler/tests/fixtures/yayasan_khazanah_global_cleaned.txt"
    fixture_path = Path(__file__).resolve().parents[2] / fixture_rel
    snapshot_text = fixture_path.read_text(encoding="utf-8")

    excerpt = (
        "Not exceeding 21 years of age as at the enrolment date "
        "for the Bachelor’s Degree Programme."
    )
    assert excerpt in snapshot_text

    # 1. Positive candidate (age_max <= 21) validates cleanly and pairs with offline fixture ref
    positive_req = ExtractedRequirement.model_validate(
        {
            "type": "age_max",
            "operator": "lte",
            "value": 21,
            "is_mandatory": True,
            "is_subjective": False,
            "source_excerpt": excerpt,
        }
    )
    offline_handoff = EvidenceVerificationHandoff(
        fixture_path=fixture_rel,
        programme_scope="Khazanah Global Scholarship Programme — Undergraduate (Bachelor's Degree)",
        contextual_claim="Undergraduate applicants must be at most 21 years of age at enrolment.",
        qualifiers_in_excerpt_only=["as at the enrolment date", "Bachelor's Degree Programme"],
        requirement=positive_req,
    )
    assert offline_handoff.retrieval_id is None
    assert offline_handoff.scholarship_version_id is None
    assert offline_handoff.requirement_id is None
    assert offline_handoff.requirement.value == 21

    # 2. Negative control (age_max <= 18) with the same verbatim excerpt also passes schema check
    negative_req = ExtractedRequirement.model_validate(
        {
            "type": "age_max",
            "operator": "lte",
            "value": 18,
            "is_mandatory": True,
            "is_subjective": False,
            "source_excerpt": excerpt,
        }
    )
    assert negative_req.value == 18
    assert negative_req.source_excerpt == excerpt

    # 3. Missing, blank, and placeholder source excerpts normalize consistently to None,
    #    while multi-line verbatim excerpts preserve internal newlines and indentation.
    for missing_excerpt in (None, "", "   ", "N/A", "unknown"):
        req_missing = ExtractedRequirement.model_validate(
            {
                "type": "age_max",
                "operator": "lte",
                "value": 21,
                "source_excerpt": missing_excerpt,
            }
        )
        assert req_missing.source_excerpt is None

    multiline_excerpt = "Obtained a minimum of:\n  - 3As for STPM; or\n  - 3As for A-Level"
    req_multiline = ExtractedRequirement.model_validate(
        {
            "type": "academic_cgpa",
            "operator": "gte",
            "value": 3.5,
            "source_excerpt": f"  {multiline_excerpt}\n",
        }
    )
    assert req_multiline.source_excerpt == multiline_excerpt
    doc_multiline = ExtractedRequiredDocument.model_validate(
        {
            "name": "Academic Transcript",
            "source_excerpt": multiline_excerpt,
        }
    )
    assert doc_multiline.source_excerpt == multiline_excerpt

    # 4. Persisted handoff exposes retrieval_id, scholarship_version_id, and requirement_id
    ret = await _seed_source_and_retrieval(
        async_db,
        retrieval_suffix="handoff",
        snapshot=f"# Khazanah Global Scholarship Programme\n\n2027 intake.\n{excerpt}",
    )

    class _StaticHandoffLLM(LLMClient):
        def __init__(self) -> None:
            super().__init__(api_key="test-key")

        async def extract_structured(self, raw_html_or_text: str, response_schema):
            return response_schema.model_validate(
                {
                    "title": "Khazanah Global Scholarship Programme",
                    "provider": "Yayasan Khazanah",
                    "application_cycle": "2027",
                    "requirements": [positive_req.model_dump(mode="json")],
                }
            )

    async with async_db() as db:
        result = await extraction_review_service.extract_from_retrieval(
            db, ret.id, llm_client=_StaticHandoffLLM(), hybrid=False
        )
        handoffs = extraction_review_service.build_evidence_handoffs(
            result,
            programme_scope="Khazanah Global Scholarship Programme — Undergraduate",
        )
        assert len(handoffs) == 1
        assert handoffs[0].retrieval_id == ret.id
        assert handoffs[0].scholarship_version_id == result.version.id
        assert handoffs[0].requirement_id == result.requirements[0].id
        assert handoffs[0].requirement.source_excerpt == excerpt


@pytest.mark.asyncio
async def test_shared_url_bnm_programmes_stay_distinct_during_structured_extraction(async_db):
    shared_url = "https://www.bnm.gov.my/careers/scholarships"
    preu_snapshot = (
        "# Kijang Pre-University Scholarship\n\n"
        "2026 intake. Minimum of 8As in SPM. Not exceeding 19 years of age."
    )
    undergrad_snapshot = (
        "# Kijang Undergraduate Scholarship\n\n"
        "2026 intake. Minimum CGPA of 3.50. Not exceeding 22 years of age."
    )

    async with async_db() as db:
        db.add(
            Source(
                id="src-bank-negara-malaysia",
                name="Bank Negara Malaysia",
                base_url="https://www.bnm.gov.my",
                config={
                    "spider_name": "bnm",
                    "listing_url": shared_url,
                },
                schedule="0 4 * * *",
                is_active=True,
            )
        )
        await db.commit()

        ret_preu = await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-bank-negara-malaysia",
                url=shared_url,
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot=preu_snapshot,
                retrieved_at=datetime(2026, 12, 6, 10, 0, tzinfo=UTC),
            ),
        )
        ret_ug = await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-bank-negara-malaysia",
                url=shared_url,
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot=undergrad_snapshot,
                retrieved_at=datetime(2026, 12, 6, 10, 1, tzinfo=UTC),
            ),
        )

    class _SharedUrlLLM(LLMClient):
        def __init__(self) -> None:
            super().__init__(api_key="test-key")

        async def extract_structured(self, raw_html_or_text: str, response_schema):
            if "Pre-University" in raw_html_or_text:
                return response_schema.model_validate(
                    {
                        "title": "Kijang Pre-University Scholarship",
                        "provider": "Bank Negara Malaysia",
                        "description": None,
                        "application_cycle": "2026",
                        "deadline": None,
                        "coverage": None,
                        "requirements": [
                            {
                                "type": "age_max",
                                "operator": "lte",
                                "value": 19,
                                "source_excerpt": "Pre-University",
                            }
                        ],
                        "ambiguous_conditions": [],
                        "required_documents": [],
                    }
                )
            return response_schema.model_validate(
                {
                    "title": "Kijang Undergraduate Scholarship",
                    "provider": "Bank Negara Malaysia",
                    "description": None,
                    "application_cycle": "2026",
                    "deadline": None,
                    "coverage": None,
                    "requirements": [
                        {
                            "type": "academic_cgpa",
                            "operator": "gte",
                            "value": 3.5,
                            "source_excerpt": "Undergraduate",
                        }
                    ],
                    "ambiguous_conditions": [],
                    "required_documents": [],
                }
            )

    async with async_db() as db:
        llm = _SharedUrlLLM()
        res_preu = await extraction_review_service.extract_from_retrieval(
            db, ret_preu.id, llm_client=llm
        )
        assert res_preu.version is not None
        preu_scholarship_id = res_preu.version.scholarship_id

        res_ug = await extraction_review_service.extract_from_retrieval(
            db, ret_ug.id, llm_client=llm
        )
        assert res_ug.version is not None
        ug_scholarship_id = res_ug.version.scholarship_id

        assert preu_scholarship_id != ug_scholarship_id

        sch_preu = await db.get(Scholarship, preu_scholarship_id)
        sch_ug = await db.get(Scholarship, ug_scholarship_id)
        assert sch_preu is not None and sch_ug is not None
        assert sch_preu.programme_key == "kijang-pre-university-scholarship"
        assert sch_ug.programme_key == "kijang-undergraduate-scholarship"


@pytest.mark.asyncio
async def test_pr33_cycle_independent_keys_legacy_rekey_and_multi_linked_discrimination(async_db):
    from app.services.ingestion import ExtractedProgrammeCandidate

    shared_url = "https://www.bnm.gov.my/careers/scholarships"
    async with async_db() as db:
        db.add(
            Source(
                id="src-bank-negara-malaysia",
                name="Bank Negara Malaysia",
                base_url="https://www.bnm.gov.my",
                config={"spider_name": "bnm", "listing_url": shared_url},
                schedule="0 4 * * *",
                is_active=True,
            )
        )
        # Finding #2: Pre-existing scholarship stored under legacy URL-derived key "scholarships"
        legacy_sch = Scholarship(
            id="sch-bnm-legacy-ug",
            source_id="src-bank-negara-malaysia",
            title="Kijang Undergraduate Scholarship 2025",
            provider="Bank Negara Malaysia",
            programme_key="scholarships",
            official_portal_url=shared_url,
            status="open",
            freshness="fresh",
        )
        db.add(legacy_sch)
        await db.commit()

        ret_2026 = await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-bank-negara-malaysia",
                url=shared_url,
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot="Kijang Undergraduate Scholarship 2026 intake. Min CGPA 3.50.",
                retrieved_at=datetime(2026, 4, 1, 10, 0, tzinfo=UTC),
            ),
        )
        ret_2027 = await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-bank-negara-malaysia",
                url=shared_url,
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot="Kijang Undergraduate Scholarship 2027 intake. Min CGPA 3.50.",
                retrieved_at=datetime(2027, 4, 1, 10, 0, tzinfo=UTC),
            ),
        )

    class _YearBearingLLM(LLMClient):
        def __init__(self, mapping: dict[str, dict[str, object]]) -> None:
            super().__init__(api_key="test-key")
            self._mapping = mapping

        async def extract_structured(self, raw_html_or_text: str, response_schema):
            return response_schema.model_validate(self._mapping[raw_html_or_text])

    llm = _YearBearingLLM(
        {
            ret_2026.cleaned_snapshot: {
                "title": "Kijang Undergraduate Scholarship 2026",
                "provider": "Bank Negara Malaysia",
                "description": None,
                "application_cycle": "2026",
                "deadline": None,
                "coverage": None,
                "requirements": [
                    {
                        "type": "academic_cgpa",
                        "operator": "gte",
                        "value": 3.5,
                        "source_excerpt": "2026",
                    }
                ],
                "ambiguous_conditions": [],
                "required_documents": [],
            },
            ret_2027.cleaned_snapshot: {
                "title": "Kijang Undergraduate Scholarship 2027",
                "provider": "Bank Negara Malaysia",
                "description": None,
                "application_cycle": "2027",
                "deadline": None,
                "coverage": None,
                "requirements": [
                    {
                        "type": "academic_cgpa",
                        "operator": "gte",
                        "value": 3.5,
                        "source_excerpt": "2027",
                    }
                ],
                "ambiguous_conditions": [],
                "required_documents": [],
            },
        }
    )

    async with async_db() as db:
        # Finding #2 & #3: 2026 extraction adopts & rekeys legacy row; 2027 resolves to SAME row
        res_2026 = await extraction_review_service.extract_from_retrieval(
            db, ret_2026.id, llm_client=llm
        )
        assert res_2026.version is not None
        sch_id_2026 = res_2026.version.scholarship_id
        assert sch_id_2026 == "sch-bnm-legacy-ug"

        res_2027 = await extraction_review_service.extract_from_retrieval(
            db, ret_2027.id, llm_client=llm
        )
        assert res_2027.version is not None
        assert res_2027.version.scholarship_id == "sch-bnm-legacy-ug"
        assert res_2027.version.application_cycle == "2027"

        rekeyed = await db.get(Scholarship, "sch-bnm-legacy-ug")
        assert rekeyed is not None
        assert rekeyed.programme_key == "kijang-undergraduate-scholarship"

        # Finding #1: Multi-programme retrieval linked to BOTH Pre-University and Undergraduate
        # discriminates strictly by extracted programme identity and rejects unmatched identity.
        ret_multi = await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-bank-negara-malaysia",
                url=shared_url,
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot="2028 intake. Kijang Pre-University and Kijang Undergraduate.",
                retrieved_at=datetime(2028, 4, 1, 10, 0, tzinfo=UTC),
            ),
        )
        await ingestion_service.process_retrieval(
            db,
            ret_multi.id,
            programmes=[
                ExtractedProgrammeCandidate(
                    title="Kijang Pre-University Scholarship",
                    provider="Bank Negara Malaysia",
                    official_portal_url=shared_url,
                    programme_key="kijang-pre-university-scholarship",
                    application_cycle="2028",
                ),
                ExtractedProgrammeCandidate(
                    title="Kijang Undergraduate Scholarship",
                    provider="Bank Negara Malaysia",
                    official_portal_url=shared_url,
                    programme_key="kijang-undergraduate-scholarship",
                    application_cycle="2028",
                ),
            ],
        )

        ug_llm = _YearBearingLLM(
            {
                ret_multi.cleaned_snapshot: {
                    "title": "Kijang Undergraduate Scholarship 2028",
                    "provider": "Bank Negara Malaysia",
                    "description": None,
                    "application_cycle": "2028",
                    "deadline": None,
                    "coverage": None,
                    "requirements": [
                        {
                            "type": "academic_cgpa",
                            "operator": "gte",
                            "value": 3.5,
                            "source_excerpt": "2028",
                        }
                    ],
                    "ambiguous_conditions": [],
                    "required_documents": [],
                }
            }
        )
        res_multi_ug = await extraction_review_service.extract_from_retrieval(
            db, ret_multi.id, llm_client=ug_llm
        )
        assert res_multi_ug.version is not None
        assert res_multi_ug.version.scholarship_id == "sch-bnm-legacy-ug"

        unmatched_llm = _YearBearingLLM(
            {
                ret_multi.cleaned_snapshot: {
                    "title": "Kijang Doctoral Fellowship 2028",
                    "provider": "Bank Negara Malaysia",
                    "description": None,
                    "application_cycle": "2028",
                    "deadline": None,
                    "coverage": None,
                    "requirements": [
                        {
                            "type": "academic_cgpa",
                            "operator": "gte",
                            "value": 3.8,
                            "source_excerpt": "2028",
                        }
                    ],
                    "ambiguous_conditions": [],
                    "required_documents": [],
                }
            }
        )
        with pytest.raises(ValueError, match="linked to multiple scholarships"):
            await extraction_review_service.extract_from_retrieval(
                db, ret_multi.id, llm_client=unmatched_llm
            )


@pytest.mark.asyncio
async def test_pr36_provider_scoping_canonical_ownership_and_cycle_phrases(async_db):
    from app.services.extraction_review import _derive_cycle_independent_title_key

    # Cycle-phrase normalization is identical regardless of intake wording or short ranges
    assert (
        _derive_cycle_independent_title_key("Kijang Undergraduate Scholarship 2026 intake")
        == "kijang-undergraduate-scholarship"
    )
    assert (
        _derive_cycle_independent_title_key("Kijang Undergraduate Scholarship 2026-27")
        == "kijang-undergraduate-scholarship"
    )
    assert _derive_cycle_independent_title_key("2026-27") == "2026-27"

    shared_url = "https://www.bnm.gov.my/careers/scholarships"
    async with async_db() as db:
        db.add(
            Source(
                id="src-bank-negara-malaysia",
                name="Bank Negara Malaysia",
                base_url="https://www.bnm.gov.my",
                config={"spider_name": "bnm", "listing_url": shared_url},
                schedule="0 4 * * *",
                is_active=True,
            )
        )
        await db.flush()
        ret = await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-bank-negara-malaysia",
                url=shared_url,
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot="2027 intake. Kijang Undergraduate Scholarship. Min CGPA 3.50.",
                retrieved_at=datetime(2027, 4, 1, 10, 0, tzinfo=UTC),
            ),
        )
        # Canonical-keyed scholarship + separate unkeyed linked scholarship for same provider,
        # plus another linked scholarship under a different provider string ("BNM").
        canonical_sch = Scholarship(
            id="sch-bnm-canonical",
            source_id="src-bank-negara-malaysia",
            title="Kijang Undergraduate Scholarship",
            provider="Bank Negara Malaysia",
            programme_key="kijang-undergraduate-scholarship",
            official_portal_url=shared_url,
            status="open",
            freshness="fresh",
        )
        unkeyed_linked_sch = Scholarship(
            id="sch-bnm-unkeyed",
            source_id="src-bank-negara-malaysia",
            title="Kijang Undergraduate Scholarship 2026 intake",
            provider="Bank Negara Malaysia",
            programme_key=None,
            official_portal_url=shared_url,
            status="open",
            freshness="fresh",
        )
        db.add(Source(id="source-b", name="Other Foundation", base_url="https://other.example"))
        other_provider_sch = Scholarship(
            id="sch-bnm-alt-provider",
            source_id="source-b",
            title="Kijang Undergraduate Scholarship",
            provider="Other Foundation",
            programme_key="kijang-undergraduate-scholarship",
            official_portal_url=shared_url,
            status="open",
            freshness="fresh",
        )
        db.add_all([canonical_sch, unkeyed_linked_sch, other_provider_sch])
        db.add_all(
            [
                ScholarshipVersion(
                    id="ver-unkeyed-link",
                    scholarship_id=unkeyed_linked_sch.id,
                    retrieval_id=ret.id,
                    application_cycle="2026",
                    version_number=1,
                    title=unkeyed_linked_sch.title,
                    status=VersionStatus.DRAFT.value,
                ),
                ScholarshipVersion(
                    id="ver-alt-provider-link",
                    scholarship_id=other_provider_sch.id,
                    retrieval_id=ret.id,
                    application_cycle="2026",
                    version_number=1,
                    title=other_provider_sch.title,
                    status=VersionStatus.DRAFT.value,
                ),
            ]
        )
        await db.commit()

    class _SingleUgLLM(LLMClient):
        def __init__(self) -> None:
            super().__init__(api_key="test-key")

        async def extract_structured(self, raw_html_or_text: str, response_schema):
            return response_schema.model_validate(
                {
                    "title": "Kijang Undergraduate Scholarship 2027 intake",
                    "provider": "Other Foundation",
                    "description": None,
                    "application_cycle": "2027",
                    "deadline": None,
                    "coverage": None,
                    "requirements": [
                        {
                            "type": "academic_cgpa",
                            "operator": "gte",
                            "value": 3.5,
                            "source_excerpt": "Min CGPA 3.50.",
                        }
                    ],
                    "ambiguous_conditions": [],
                    "required_documents": [],
                }
            )

    async with async_db() as db:
        res = await extraction_review_service.extract_from_retrieval(
            db, ret.id, llm_client=_SingleUgLLM()
        )
        assert res.version is not None
        # Reused existing canonical scholarship instead of colliding on unique constraint
        # and ignored the linked row from the different provider string ("BNM").
        assert res.version.scholarship_id == "sch-bnm-canonical"
        from app.repositories.retrieval_repository import retrieval_repository

        assert (
            await db.scalar(
                select(Scholarship).where(
                    Scholarship.source_id == "src-bank-negara-malaysia",
                    Scholarship.provider == "Other Foundation",
                )
            )
            is None
        )
        assert (
            await retrieval_repository.find_scholarship(
                db,
                source_id="src-different-provider",
                provider="Bank Negara Malaysia",
                programme_key="kijang-undergraduate-scholarship",
            )
            is None
        )
        unkeyed_after = await db.get(Scholarship, "sch-bnm-unkeyed")
        assert unkeyed_after is not None
        assert unkeyed_after.programme_key is None


@pytest.mark.asyncio
async def test_recurring_khazanah_snapshot_extracts_criteria_docs_and_evidence_checks(async_db):
    """
    Recurring annual schedules (e.g. 'In March / April, yearly') must never short-circuit
    criteria/document extraction or evidence verification; they create a draft version with
    deadline=None, a non-blocking warning clarification, and verified numeric evidence checks.
    """
    fixture_path = (
        Path(__file__).resolve().parents[2]
        / "crawler/tests/fixtures/yayasan_khazanah_global_cleaned.txt"
    )
    snapshot_text = fixture_path.read_text(encoding="utf-8")

    ret = await _seed_source_and_retrieval(
        async_db,
        retrieval_suffix="global-recurring-e2e",
        snapshot=snapshot_text,
    )

    unconfigured_service = ExtractionReviewService(llm_client=LLMClient(api_key=""))
    async with async_db() as db:
        result = await unconfigured_service.extract_from_retrieval(db, ret.id)

        assert result.status == "draft_created"
        assert result.version is not None
        assert result.version.status == VersionStatus.DRAFT.value
        assert result.version.deadline is None
        assert result.version.application_cycle is not None
        assert result.version.application_cycle.startswith("Annual: March/April")
        assert result.extracted.cycle_status is not None
        assert result.extracted.cycle_status.value == "RECURRING_NO_EXACT_DATE"

        req_types = {req.type for req in result.requirements}
        expected_types = {"nationality", "study_level", "academic_spm", "academic_cgpa", "age_max"}
        assert expected_types <= req_types
        assert len(result.required_documents) >= 2
        assert len(result.evidence_checks) == len(result.requirements)
        assert any(check.jev_label == "supported" for check in result.evidence_checks)

        assert result.clarification is not None
        assert result.clarification.review_status == "needs_clarification"
        assert (
            result.clarification.extracted_data["clarification_reason"]
            == "exact_deadline_unconfirmed"
        )
        assert result.clarification.extracted_data["scholarship_version_id"] == result.version.id


def test_step3_faq_bleed_prevention_and_universal_bond_extraction():
    """
    A shared portal FAQ mentioning sibling programme rules (e.g. Khazanah Watan local-only
    CGPA 3.30 and age <= 25) must NOT bleed into Khazanah Global extraction, while universal
    provider-wide policies (e.g. 5-year service bond and Malaysian citizenship) ARE extracted
    with doc_faq_1 attribution.
    """
    from app.services.deterministic_extractor import extract_structured_deterministically
    from app.services.ingestion import compute_content_hash

    main_url = (
        "https://www.yayasankhazanah.com.my/scholarship-programmes/"
        "khazanah-global-scholarship-programme"
    )
    faq_url = "https://www.yayasankhazanah.com.my/faq"

    main_text = (
        "# Khazanah Global Scholarship Programme\n\n"
        "Application Cycle\nIn June, yearly (for Undergraduate studies)\n\n"
        "Scholarship Coverage\nFull\n\n"
        "Undergraduate (Bachelor's Degree)\n"
        "Obtained a minimum CGPA of 3.50 / 4.00 for Undergraduate admission.\n"
        "Not exceeding 21 years of age as at enrolment date."
    )
    faq_text = (
        "Q1: What are the requirements for Khazanah Watan Scholarship?\n"
        "Khazanah Watan applicants must have a minimum CGPA of 3.30 / 4.00 and "
        "not exceeding 25 years of age for local Malaysian universities.\n\n"
        "Q2: Is there a service bond for scholars?\n"
        "All Yayasan Khazanah scholars must serve a service bond of 5 years upon graduation.\n\n"
        "Q3: Who can apply?\n"
        "Applicants must be a Malaysian citizen."
    )
    main_hash = compute_content_hash(main_text)
    faq_hash = compute_content_hash(faq_text)
    bundled = (
        f'<<<SOURCE_DOC hash="{main_hash}" id="doc_main" type="main_html" url="{main_url}">>>\n'
        f"{main_text}\n\n"
        f'<<<SOURCE_DOC hash="{faq_hash}" id="doc_faq_1" type="faq_html" url="{faq_url}">>>\n'
        f"{faq_text}"
    )

    extracted = extract_structured_deterministically(
        bundled,
        default_provider="Yayasan Khazanah",
        programme_key="khazanah-global-scholarship-programme",
    )

    # Khazanah Watan's CGPA 3.30 and age 25 MUST NOT bleed in (and no false conflict)
    cgpas = [r for r in extracted.requirements if r.type.value == "academic_cgpa"]
    ages = [r for r in extracted.requirements if r.type.value == "age_max"]
    assert [r.value for r in cgpas] == [3.5]
    assert [r.value for r in ages] == [21]
    assert not any(w.code == "CROSS_SOURCE_CONFLICT" for w in extracted.extraction_warnings)

    # Universal FAQ policies ARE extracted with doc_faq_1 attribution
    nat_reqs = [r for r in extracted.requirements if r.type.value == "nationality"]
    assert len(nat_reqs) == 1
    assert nat_reqs[0].value == "Malaysian"
    assert nat_reqs[0].source_doc_id == "doc_faq_1"

    assert extracted.coverage is not None
    assert extracted.coverage.bond_required is True
    assert extracted.coverage.bond_years == 5
    assert extracted.coverage.bond_summary and "5 years" in extracted.coverage.bond_summary


def test_uec_and_chinese_deterministic_extraction_support():
    """
    Chinese-language Malaysian scholarship pages (e.g. Huazong Education Fund / Sin Chew)
    extract baseline nationality, age cap, UEC pathway, study level, cycle, and deadline
    deterministically even when no external LLM is configured.
    """
    from app.services.deterministic_extractor import extract_structured_deterministically

    zh_snapshot = (
        "# 华总教育基金 2026年度助学金\n\n"
        "申请条件：\n"
        "1. 申请人必须为马来西亚公民。\n"
        "2. 申请者年龄不超过25岁。\n"
        "3. 持有独中统考（UEC）或STPM成绩，并获大学本科录取。\n"
        "4. 请提交统考成绩及官方成绩单。\n"
        "申请截止日期：2026年5月31日。\n"
    )
    extracted = extract_structured_deterministically(zh_snapshot)
    assert extracted.provider == "Huazong Education Fund (华总教育基金)"
    assert extracted.application_cycle == "2026"
    assert extracted.deadline is not None
    assert extracted.deadline.year == 2026
    assert extracted.deadline.month == 5
    assert extracted.deadline.day == 31

    by_type = {r.type.value: r for r in extracted.requirements}
    assert "nationality" in by_type and by_type["nationality"].value == "Malaysian"
    assert "age_max" in by_type and by_type["age_max"].value == 25
    assert by_type["age_max"].operator.value == "lte"
    assert "study_level" in by_type
    # UEC/STPM are entry qualifications for funded Undergraduate study, not funded Pre-University
    assert by_type["study_level"].value == ["Undergraduate"]
    assert any("UEC" in cond.reason for cond in extracted.ambiguous_conditions)
    assert any("UEC" in doc.name for doc in extracted.required_documents)


def test_faq_multiparagraph_sibling_drop_and_closed_cycle_preservation() -> None:
    from app.services.deterministic_extractor import filter_faq_for_target_programme
    from app.services.ingestion import resolve_cycle_info

    faq_text = (
        "Q1. What are the requirements for Khazanah Watan Scholarship?\n\n"
        "Khazanah Watan covers selected local universities only.\n\n"
        "Minimum CGPA 3.30 is required for Watan applicants.\n\n"
        "Q2. Do scholars have a service bond?\n\n"
        "All Yayasan Khazanah scholars must serve in Malaysia after graduation."
    )
    filtered = filter_faq_for_target_programme(faq_text, target_title="Khazanah Global Scholarship")
    assert "3.30" not in filtered
    assert "local universities" not in filtered
    assert "serve in Malaysia" in filtered

    res = resolve_cycle_info(
        "Applications for this scholarship are currently closed.",
        None,
        model_cycle_status="CLOSED",
    )
    assert res.application_cycle is None
    assert res.cycle_status.value == "CLOSED"
