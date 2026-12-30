"""Unit and regression tests for targeted hybrid Module 3 extraction improvements."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from app.clients.llm.client import (
    LLMClient,
    LLMExtractionError,
    _system_instruction_for,
)
from app.domain.extraction_review.schemas import (
    ExtractedRequiredDocument,
    ExtractedRequirement,
    FocusedScholarshipExtraction,
    RequirementOperator,
    RequirementType,
    StructuredScholarshipExtraction,
)
from app.services.deterministic_extractor import extract_structured_deterministically
from app.services.extraction_review import ExtractionReviewService
from app.services.hybrid_extractor import (
    extract_structured_hybrid,
    merge_deterministic_and_llm_extraction,
)


def test_single_doc_prompt_omits_cross_source_conflict_instructions():
    single_prompt = _system_instruction_for("Global Degree Award\nIntake: 2026.")
    single_marked_prompt = _system_instruction_for(
        '<<<SOURCE_DOC hash="abc" id="doc_main" type="main_html" url="https://ex.my">>>\nAward'
    )
    multi_prompt = _system_instruction_for(
        '<<<SOURCE_DOC hash="abc" id="doc_main" type="main_html" url="https://ex.my">>>\nAward\n\n'
        '<<<SOURCE_DOC hash="def" id="doc_faq" type="faq_html" url="https://ex.my/faq">>>\nFAQ'
    )
    assert "CROSS_SOURCE_CONFLICT" not in single_prompt
    assert "<<<SOURCE_DOC" not in single_prompt
    assert "CROSS_SOURCE_CONFLICT" not in single_marked_prompt
    assert "CROSS_SOURCE_CONFLICT" in multi_prompt
    assert "source_doc_id" in multi_prompt


def test_focused_schema_requires_explicit_core_keys_and_non_empty_quotes():
    schema = FocusedScholarshipExtraction.model_json_schema()
    required = set(schema["required"])
    assert {
        "title",
        "provider",
        "description",
        "application_cycle",
        "deadline",
        "coverage",
        "requirements",
        "ambiguous_conditions",
        "required_documents",
    } <= required

    with pytest.raises(ValidationError):
        FocusedScholarshipExtraction.model_validate({"title": "Award", "provider": "Foundation"})

    valid = FocusedScholarshipExtraction.model_validate(
        {
            "title": "Award",
            "provider": "Foundation",
            "description": "Support for undergraduate students.",
            "application_cycle": "2026",
            "deadline": None,
            "coverage": {"summary": "Tuition assistance.", "currency": None},
            "requirements": [
                {
                    "type": "academic_cgpa",
                    "operator": "gte",
                    "value": 3.5,
                    "source_excerpt": "Minimum CGPA of 3.50.",
                }
            ],
            "ambiguous_conditions": [],
            "required_documents": [{"name": "Academic transcript", "is_mandatory": True}],
        }
    )
    converted = valid.to_structured()
    assert isinstance(converted, StructuredScholarshipExtraction)
    assert converted.requirements[0].source_excerpt == "Minimum CGPA of 3.50."


@pytest.mark.asyncio
async def test_blank_source_excerpt_triggers_quote_retry():
    quote = "Applicants must achieve a minimum CGPA of 3.50."

    def reply(excerpt):
        return SimpleNamespace(
            text=json.dumps(
                {
                    "title": "Merit Award",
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

    generate = AsyncMock(side_effect=[reply(None), reply(quote)])
    sdk = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=generate)))
    result = await LLMClient(genai_client=sdk, max_retries=1).extract_structured(
        quote, StructuredScholarshipExtraction
    )
    assert generate.await_count == 2
    assert "verbatim source_excerpt" in generate.await_args.kwargs["contents"]
    assert result.requirements[0].source_excerpt == quote


def test_deterministic_extractor_handles_annual_income_guard_and_bullet_docs():
    snapshot = (
        "Annual Income Guard Grant\n"
        "Example Foundation\n"
        "Support for Malaysian undergraduate students in engineering.\n\n"
        "Intake: 2026. Closing date: 2026-06-30.\n\n"
        "Eligibility\n"
        "Household income not exceeding RM60,000 per annum.\n"
        "The minimum CGPA is 3.40.\n\n"
        "Funding\n"
        "Tuition assistance without a stated currency.\n\n"
        "Required documents\n"
        "- Academic transcript\n"
        "- Proof of household income\n"
    )
    extracted = extract_structured_deterministically(snapshot)
    assert extracted.description == "Support for Malaysian undergraduate students in engineering."
    assert extracted.application_cycle == "2026"
    assert (
        extracted.deadline is not None and extracted.deadline.strftime("%Y-%m-%d") == "2026-06-30"
    )
    # Currency must remain null (RM60,000 in eligibility is not funding currency)
    assert extracted.coverage is not None and extracted.coverage.currency is None
    # Annual household income must NOT be emitted as monthly household_income_max
    req_types = {r.type.value for r in extracted.requirements}
    assert "academic_cgpa" in req_types
    assert "household_income_max" not in req_types
    assert [d.name for d in extracted.required_documents] == [
        "Academic transcript",
        "Proof of household income",
    ]


@pytest.mark.asyncio
async def test_hybrid_merge_recovers_missing_fields_strips_bogus_warning_and_flags_conflict():
    snapshot = (
        "Global Degree Award\n"
        "Yayasan Khazanah\n"
        "For Malaysian degree students at partner universities in the UK.\n\n"
        "Intake: 2026. Closing date: 2026-05-15.\n\n"
        "Eligibility\n"
        "Applicants must be no more than 21 years old at enrolment.\n"
        "The selection panel evaluates community initiative.\n\n"
        "Funding\n"
        "Tuition assistance. Currency: GBP.\n\n"
        "Required documents\n"
        "- Academic transcript\n"
        "- University offer\n"
    )
    det = extract_structured_deterministically(snapshot)
    # Simulated incomplete LLM output with a conflicting age + bogus single-doc warning
    llm = StructuredScholarshipExtraction.model_validate(
        {
            "title": "Global Degree Award",
            "provider": "Yayasan Khazanah",
            "application_cycle": None,
            "deadline": None,
            "coverage": {"summary": "Tuition assistance.", "currency": None},
            "requirements": [
                {
                    "type": "age_max",
                    "operator": "lte",
                    "value": 25,
                    "source_excerpt": "Applicants must be no more than 21 years old at enrolment.",
                },
                {
                    "type": "subjective_requirement",
                    "operator": "eq",
                    "value": True,
                    "is_mandatory": False,
                    "is_subjective": True,
                    "source_excerpt": "The selection panel evaluates community initiative.",
                },
            ],
            "required_documents": [{"name": "University offer"}],
            "extraction_warnings": [
                {
                    "code": "CROSS_SOURCE_CONFLICT",
                    "severity": "warning",
                    "field": "study_level_scope",
                    "message": "Spurious single-doc conflict.",
                }
            ],
        }
    )
    merged = merge_deterministic_and_llm_extraction(det, llm, snapshot, is_single_doc=True)
    assert merged.application_cycle == "2026"
    assert merged.deadline is not None and merged.deadline.strftime("%Y-%m-%d") == "2026-05-15"
    assert merged.coverage is not None and merged.coverage.currency == "GBP"
    by_type = {r.type.value: r for r in merged.requirements}
    # Deterministic grounded value (21) wins over LLM mismatch (25) with disagreement warning
    assert by_type["age_max"].value == 21
    # Subjective LLM requirement is preserved
    assert "subjective_requirement" in by_type
    assert {d.name for d in merged.required_documents} == {
        "Academic transcript",
        "University offer",
    }
    warning_codes = {w.code for w in merged.extraction_warnings}
    assert "CROSS_SOURCE_CONFLICT" not in warning_codes
    assert "EXTRACTION_DISAGREEMENT" in warning_codes

    # Resilient fallback on LLM error when requested
    failing_llm = SimpleNamespace(
        extract_scholarship=AsyncMock(side_effect=LLMExtractionError("timeout"))
    )
    fallback = await extract_structured_hybrid(
        snapshot, llm_client=failing_llm, fallback_on_llm_error=True
    )
    assert fallback.application_cycle == "2026"
    assert any(r.type.value == "age_max" and r.value == 21 for r in fallback.requirements)


@pytest.mark.asyncio
async def test_single_marked_document_uses_focused_schema_and_single_doc_prompt():
    marked_single = (
        '<<<SOURCE_DOC hash="abc123" id="doc_main" type="main_html" url="https://ex.my/award">>>\n'
        "Khazanah Global Award\n"
        "Yayasan Khazanah\n"
        "Full scholarship for undergraduate students.\n\n"
        "Intake: 2026.\n\n"
        "Eligibility\n"
        "Applicants must achieve a minimum CGPA of 3.50.\n"
        "All scholars serve a 3-year service bond.\n"
    )
    single_docs = [
        {
            "doc_id": "doc_main",
            "source_type": "main_html",
            "url": "https://ex.my/award",
            "char_start": 0,
            "char_end": len(marked_single),
        }
    ]
    assert "CROSS_SOURCE_CONFLICT" not in _system_instruction_for(
        marked_single, source_documents=single_docs
    )

    seen_schemas: list[type] = []

    async def fake_generate(**kwargs):
        seen_schemas.append(kwargs["config"]["response_schema"])
        return SimpleNamespace(
            text=json.dumps(
                {
                    "title": "Khazanah Global Award",
                    "provider": "Yayasan Khazanah",
                    "description": "Full scholarship for undergraduate students.",
                    "application_cycle": "2026",
                    "deadline": None,
                    "coverage": {
                        "summary": "Full scholarship.",
                        "currency": None,
                        "bond_required": True,
                        "bond_years": 3,
                        "bond_summary": "All scholars serve a 3-year service bond.",
                    },
                    "requirements": [
                        {
                            "type": "academic_cgpa",
                            "operator": "gte",
                            "value": 3.5,
                            "source_excerpt": "Applicants must achieve a minimum CGPA of 3.50.",
                            "source_doc_id": "doc_main",
                            "study_level_scope": ["Undergraduate"],
                        }
                    ],
                    "ambiguous_conditions": [],
                    "required_documents": [
                        {
                            "name": "Academic Transcript",
                            "is_mandatory": True,
                            "format_instructions": "Certified PDF",
                            "source_doc_id": "doc_main",
                            "study_level_scope": ["Undergraduate"],
                        }
                    ],
                }
            )
        )

    sdk = SimpleNamespace(
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=fake_generate))
    )
    client = LLMClient(genai_client=sdk, max_retries=0)
    extracted = await extract_structured_hybrid(
        marked_single,
        llm_client=client,
        source_documents=single_docs,
    )
    assert seen_schemas == [FocusedScholarshipExtraction]
    assert extracted.coverage is not None and extracted.coverage.bond_years == 3
    cgpa_req = next(r for r in extracted.requirements if r.type == RequirementType.ACADEMIC_CGPA)
    assert cgpa_req.source_doc_id == "doc_main"
    assert cgpa_req.study_level_scope == ["Undergraduate"]
    doc = next(d for d in extracted.required_documents if d.name == "Academic Transcript")
    assert doc.format_instructions == "Certified PDF"
    assert doc.source_doc_id == "doc_main"
    assert doc.study_level_scope == ["Undergraduate"]


@pytest.mark.asyncio
async def test_multi_document_bundle_uses_full_schema_and_preserves_provenance():
    doc1 = "Global Merit Award\nIntake: 2026.\nMinimum CGPA of 3.50."
    doc2 = "FAQ\nApplicants must be a Malaysian citizen."
    bundled = (
        f'<<<SOURCE_DOC hash="h1" id="doc_main" type="main_html" url="https://ex.my/main">>>\n{doc1}\n\n'
        f'<<<SOURCE_DOC hash="h2" id="doc_faq_1" type="faq_html" url="https://ex.my/faq">>>\n{doc2}'
    )
    assert "CROSS_SOURCE_CONFLICT" in _system_instruction_for(bundled)

    seen_schemas: list[type] = []

    async def fake_generate(**kwargs):
        seen_schemas.append(kwargs["config"]["response_schema"])
        return SimpleNamespace(
            text=json.dumps(
                {
                    "title": "Global Merit Award",
                    "provider": "Example Foundation",
                    "application_cycle": "2026",
                    "requirements": [
                        {
                            "type": "academic_cgpa",
                            "operator": "gte",
                            "value": 3.5,
                            "source_excerpt": "Minimum CGPA of 3.50.",
                            "source_doc_id": "doc_main",
                        }
                    ],
                }
            )
        )

    sdk = SimpleNamespace(
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=fake_generate))
    )
    client = LLMClient(genai_client=sdk, max_retries=0)
    extracted = await extract_structured_hybrid(bundled, llm_client=client)
    assert seen_schemas == [StructuredScholarshipExtraction]
    by_type = {r.type.value: r for r in extracted.requirements}
    assert by_type["academic_cgpa"].source_doc_id == "doc_main"
    assert by_type["nationality"].source_doc_id == "doc_faq_1"


@pytest.mark.asyncio
async def test_preview_uses_hybrid_focused_schema_and_preserves_explicit_fallback():
    snapshot = (
        "Preview Merit Grant\n"
        "Example Foundation\n"
        "Funding for undergraduate students.\n\n"
        "Intake: 2026. Closing date: 2026-06-30.\n\n"
        "Eligibility\n"
        "Applicants must be a Malaysian citizen.\n"
        "The panel assesses community dedication.\n"
    )
    seen_schemas: list[type] = []

    async def fake_generate(**kwargs):
        seen_schemas.append(kwargs["config"]["response_schema"])
        return SimpleNamespace(
            text=json.dumps(
                {
                    "title": "Preview Merit Grant",
                    "provider": "Example Foundation",
                    "description": "Funding for undergraduate students.",
                    "application_cycle": None,
                    "deadline": None,
                    "coverage": None,
                    "requirements": [
                        {
                            "type": "subjective_requirement",
                            "operator": "eq",
                            "value": True,
                            "is_mandatory": False,
                            "is_subjective": True,
                            "source_excerpt": "The panel assesses community dedication.",
                        }
                    ],
                    "ambiguous_conditions": [],
                    "required_documents": [],
                }
            )
        )

    sdk = SimpleNamespace(
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=fake_generate))
    )
    service = ExtractionReviewService(llm_client=LLMClient(genai_client=sdk, max_retries=0))
    preview = await service.preview_extraction_from_text(
        snapshot,
        filename="brochure.pdf",
        source_type="pdf_attachment",
        content_hash="deadbeef1234",
        provider="auto",
    )
    assert seen_schemas == [FocusedScholarshipExtraction]
    assert preview.application_cycle == "2026"
    assert preview.deadline is not None and preview.deadline.strftime("%Y-%m-%d") == "2026-06-30"
    assert {r.type.value for r in preview.requirements} >= {"nationality", "subjective_requirement"}

    # Explicit fallback label preserved on auto provider failure; explicit provider fails closed
    failing_sdk = SimpleNamespace(
        aio=SimpleNamespace(
            models=SimpleNamespace(generate_content=AsyncMock(side_effect=RuntimeError("down")))
        )
    )
    failing_client = LLMClient(genai_client=failing_sdk, max_retries=0)
    auto_fallback = await service.preview_extraction_from_text(
        snapshot,
        filename="brochure.pdf",
        source_type="pdf_attachment",
        content_hash="deadbeef1234",
        provider="auto",
        llm_client=failing_client,
    )
    assert auto_fallback.provider_used == "offline"
    assert any("offline deterministic extractor" in w for w in auto_fallback.warnings)

    with pytest.raises(LLMExtractionError):
        await service.preview_extraction_from_text(
            snapshot,
            filename="brochure.pdf",
            source_type="pdf_attachment",
            content_hash="deadbeef1234",
            provider="ollama",
            llm_client=failing_client,
        )


@pytest.mark.parametrize(
    "sentence",
    [
        "Applicants need not be Malaysian citizens.",
        "Non-Malaysian citizens may apply.",
        "Pemohon tidak perlu menjadi warganegara Malaysia.",
        "Bukan warganegara Malaysia boleh memohon.",
    ],
)
def test_contextual_negated_nationality_blocked_in_deterministic_and_hybrid(sentence):
    snapshot = (
        "Open International Grant\nExample Foundation\n\nIntake: 2026.\n\n"
        f"Eligibility\n{sentence}\n"
    )
    det = extract_structured_deterministically(snapshot)
    assert not any(r.type == RequirementType.NATIONALITY for r in det.requirements)

    # Even if LLM falsely reintroduces mandatory Malaysian nationality, hybrid must reject it
    llm_error = StructuredScholarshipExtraction.model_validate(
        {
            "title": "Open International Grant",
            "provider": "Example Foundation",
            "application_cycle": "2026",
            "requirements": [
                {
                    "type": "nationality",
                    "operator": "eq",
                    "value": "Malaysian",
                    "is_mandatory": True,
                    "source_excerpt": sentence,
                }
            ],
        }
    )
    merged = merge_deterministic_and_llm_extraction(det, llm_error, snapshot, is_single_doc=True)
    assert not any(r.type == RequirementType.NATIONALITY for r in merged.requirements)


@pytest.mark.parametrize(
    "sentence",
    [
        "Minimum CGPA of 3.50 is not required.",
        "PNGK minimum 3.50 tidak diperlukan.",
    ],
)
def test_contextual_waived_cgpa_blocked_in_deterministic_and_hybrid(sentence):
    snapshot = (
        f"Open Access Bursary\nExample Foundation\n\nIntake: 2026.\n\nEligibility\n{sentence}\n"
    )
    det = extract_structured_deterministically(snapshot)
    assert not any(r.type == RequirementType.ACADEMIC_CGPA for r in det.requirements)

    llm_error = StructuredScholarshipExtraction.model_validate(
        {
            "title": "Open Access Bursary",
            "provider": "Example Foundation",
            "application_cycle": "2026",
            "requirements": [
                {
                    "type": "academic_cgpa",
                    "operator": "gte",
                    "value": 3.5,
                    "is_mandatory": True,
                    "source_excerpt": sentence,
                }
            ],
        }
    )
    merged = merge_deterministic_and_llm_extraction(det, llm_error, snapshot, is_single_doc=True)
    assert not any(r.type == RequirementType.ACADEMIC_CGPA for r in merged.requirements)


@pytest.mark.parametrize(
    "sentence",
    [
        "Applicants must have a minimum CGPA of 3.50 or a diploma.",
        "Pemohon mesti mempunyai PNGK minimum 3.50 atau diploma.",
    ],
)
def test_unrepresentable_cgpa_alternative_preserved_as_ambiguous_not_mandatory(sentence):
    snapshot = (
        f"Flexible Pathway Award\nExample Foundation\n\nIntake: 2026.\n\nEligibility\n{sentence}\n"
    )
    det = extract_structured_deterministically(snapshot)
    assert not any(r.type == RequirementType.ACADEMIC_CGPA for r in det.requirements)
    assert any(sentence in cond.source_excerpt for cond in det.ambiguous_conditions)

    llm_error = StructuredScholarshipExtraction.model_validate(
        {
            "title": "Flexible Pathway Award",
            "provider": "Example Foundation",
            "application_cycle": "2026",
            "requirements": [
                {
                    "type": "academic_cgpa",
                    "operator": "gte",
                    "value": 3.5,
                    "is_mandatory": True,
                    "source_excerpt": sentence,
                }
            ],
        }
    )
    merged = merge_deterministic_and_llm_extraction(det, llm_error, snapshot, is_single_doc=True)
    assert not any(r.type == RequirementType.ACADEMIC_CGPA for r in merged.requirements)
    assert any(sentence in cond.source_excerpt for cond in merged.ambiguous_conditions)


def test_contextual_positive_controls_mandatory_rules_and_lt_income():
    snapshot_en = (
        "Merit Control Award\n"
        "Example Foundation\n\n"
        "Intake: 2026.\n\n"
        "Eligibility\n"
        "Applicants must be Malaysian citizens.\n"
        "Applicants must achieve a minimum CGPA of 3.50.\n"
        "Household income below RM5,000 per month.\n"
    )
    det_en = extract_structured_deterministically(snapshot_en)
    by_type_en = {r.type.value: r for r in det_en.requirements}
    assert by_type_en["nationality"].value == "Malaysian"
    assert by_type_en["academic_cgpa"].operator == RequirementOperator.GTE
    assert by_type_en["academic_cgpa"].value == 3.5
    assert by_type_en["household_income_max"].operator == RequirementOperator.LT
    assert by_type_en["household_income_max"].value == 5000

    snapshot_alt = (
        "Dual Pathway Award\n"
        "Example Foundation\n\n"
        "Intake: 2026.\n\n"
        "Eligibility\n"
        "Terbuka kepada warganegara Malaysia sahaja.\n"
        "Pemohon mesti mempunyai PNGK 3.30 atau tujuh gred A dalam SPM.\n"
        "Pendapatan isi rumah di bawah RM5,000 sebulan.\n"
    )
    det_alt = extract_structured_deterministically(snapshot_alt)
    by_type_alt = {r.type.value: r for r in det_alt.requirements}
    assert by_type_alt["nationality"].value == "Malaysian"
    assert by_type_alt["academic_cgpa_or_spm"].operator == RequirementOperator.GTE
    assert by_type_alt["academic_cgpa_or_spm"].value == {"cgpa": 3.3, "spm_a_count": 7}
    assert "academic_cgpa" not in by_type_alt
    assert by_type_alt["household_income_max"].operator == RequirementOperator.LT
    assert by_type_alt["household_income_max"].value == 5000


def test_reconciliation_preserves_grounded_scope_in_both_orders_and_multi_tier():
    snapshot = (
        "Multi-Tier Scholarship\n"
        "Undergraduate\n"
        "Minimum CGPA of 3.50 for Undergraduate applicants.\n\n"
        "Postgraduate\n"
        "Minimum CGPA of 3.50 for Postgraduate applicants.\n"
    )
    pg_req = ExtractedRequirement(
        type=RequirementType.ACADEMIC_CGPA,
        operator=RequirementOperator.GTE,
        value=3.5,
        source_excerpt="Minimum CGPA of 3.50 for Postgraduate applicants.",
        source_doc_id="doc_main",
        study_level_scope=["Postgraduate"],
    )
    unscoped_req = ExtractedRequirement(
        type=RequirementType.ACADEMIC_CGPA,
        operator=RequirementOperator.GTE,
        value=3.5,
        source_excerpt="Minimum CGPA of 3.50 for Postgraduate applicants.",
        study_level_scope=None,
    )
    base = {"title": "Multi-Tier Scholarship", "provider": "Example Foundation"}

    # Order 1: det has Postgraduate scope, llm is unscoped -> MUST stay Postgraduate (not global!)
    det1 = StructuredScholarshipExtraction(**base, requirements=[pg_req])
    llm1 = StructuredScholarshipExtraction(**base, requirements=[unscoped_req])
    merged1 = merge_deterministic_and_llm_extraction(det1, llm1, snapshot, is_single_doc=True)
    assert len(merged1.requirements) == 1
    assert merged1.requirements[0].study_level_scope == ["Postgraduate"]
    assert merged1.requirements[0].source_doc_id == "doc_main"

    # Order 2: det is unscoped, llm has Postgraduate scope -> MUST stay Postgraduate (not global!)
    det2 = StructuredScholarshipExtraction(**base, requirements=[unscoped_req])
    llm2 = StructuredScholarshipExtraction(**base, requirements=[pg_req])
    merged2 = merge_deterministic_and_llm_extraction(det2, llm2, snapshot, is_single_doc=True)
    assert len(merged2.requirements) == 1
    assert merged2.requirements[0].study_level_scope == ["Postgraduate"]
    assert merged2.requirements[0].source_doc_id == "doc_main"

    # Multi-tier: Undergraduate 3.50 + Postgraduate 3.70 with unscoped LLM 3.50 -> both tiers kept
    ug_req = ExtractedRequirement(
        type=RequirementType.ACADEMIC_CGPA,
        operator=RequirementOperator.GTE,
        value=3.5,
        source_excerpt="Minimum CGPA of 3.50 for Undergraduate applicants.",
        source_doc_id="doc_main",
        study_level_scope=["Undergraduate"],
    )
    pg_37 = ExtractedRequirement(
        type=RequirementType.ACADEMIC_CGPA,
        operator=RequirementOperator.GTE,
        value=3.7,
        source_excerpt="Minimum CGPA of 3.50 for Postgraduate applicants.",
        source_doc_id="doc_main",
        study_level_scope=["Postgraduate"],
    )
    det_multi = StructuredScholarshipExtraction(**base, requirements=[ug_req, pg_37])
    llm_unscoped_ug = StructuredScholarshipExtraction(
        **base,
        requirements=[
            ExtractedRequirement(
                type=RequirementType.ACADEMIC_CGPA,
                operator=RequirementOperator.GTE,
                value=3.5,
                source_excerpt="Minimum CGPA of 3.50 for Undergraduate applicants.",
                study_level_scope=None,
            )
        ],
    )
    merged_multi = merge_deterministic_and_llm_extraction(
        det_multi, llm_unscoped_ug, snapshot, is_single_doc=True
    )
    scopes = {tuple(r.study_level_scope or ()): r.value for r in merged_multi.requirements}
    assert scopes == {("Undergraduate",): 3.5, ("Postgraduate",): 3.7}

    # Conflicting explicit scopes on the same excerpt -> retain grounded scope + flag warning
    llm_conflict_scope = StructuredScholarshipExtraction(
        **base,
        requirements=[
            ExtractedRequirement(
                type=RequirementType.ACADEMIC_CGPA,
                operator=RequirementOperator.GTE,
                value=3.5,
                source_excerpt="Minimum CGPA of 3.50 for Postgraduate applicants.",
                study_level_scope=["Undergraduate"],
            )
        ],
    )
    merged_conflict = merge_deterministic_and_llm_extraction(
        det1, llm_conflict_scope, snapshot, is_single_doc=True
    )
    assert any(r.study_level_scope == ["Postgraduate"] for r in merged_conflict.requirements)
    assert any(w.code == "EXTRACTION_DISAGREEMENT" for w in merged_conflict.extraction_warnings)


@pytest.mark.parametrize("order", ["scoped_first", "global_first", "both_unscoped"])
def test_duplicate_llm_quotes_do_not_create_global_cgpa(order):
    quote = "Minimum CGPA of 3.50."
    snapshot = f"Postgraduate\n{quote}\nAll applicants require a CGPA of 3.50."
    scoped = ExtractedRequirement(
        type=RequirementType.ACADEMIC_CGPA,
        operator=RequirementOperator.GTE,
        value=3.5,
        source_excerpt=quote,
        source_doc_id="main",
        study_level_scope=["Postgraduate"],
    )
    unscoped = scoped.model_copy(update={"study_level_scope": None, "source_doc_id": None})
    candidates = {
        "scoped_first": [scoped, unscoped],
        "global_first": [unscoped, scoped],
        "both_unscoped": [unscoped, unscoped],
    }[order]
    det = StructuredScholarshipExtraction(
        title="Award", provider="Foundation", requirements=[scoped]
    )
    llm = det.model_copy(update={"requirements": candidates})
    result = merge_deterministic_and_llm_extraction(det, llm, snapshot)
    assert [(r.study_level_scope, r.source_doc_id) for r in result.requirements] == [
        (["Postgraduate"], "main")
    ]

    # An independent global rule with the same threshold must survive deduplication.
    separate = unscoped.model_copy(update={"source_excerpt": snapshot.splitlines()[-1]})
    llm = llm.model_copy(update={"requirements": [*candidates, separate]})
    result = merge_deterministic_and_llm_extraction(det, llm, snapshot)
    assert [r.source_excerpt for r in result.requirements] == [quote, separate.source_excerpt]


def test_reconciliation_preserves_distinct_scoped_and_mandatory_optional_documents():
    snapshot = "Academic Transcript required for Undergraduate and optional for Postgraduate."
    base = {"title": "Doc Scope Award", "provider": "Example Foundation"}
    det = StructuredScholarshipExtraction(
        **base,
        required_documents=[
            ExtractedRequiredDocument(
                name="Academic Transcript",
                is_mandatory=True,
                study_level_scope=["Undergraduate"],
                source_doc_id="doc_main",
                source_excerpt="Academic Transcript required for Undergraduate",
            ),
            ExtractedRequiredDocument(
                name="Personal Statement",
                is_mandatory=True,
                study_level_scope=None,
                source_doc_id="doc_main",
            ),
        ],
    )
    llm = StructuredScholarshipExtraction(
        **base,
        required_documents=[
            ExtractedRequiredDocument(
                name="Academic Transcript",
                is_mandatory=False,
                study_level_scope=["Postgraduate"],
                source_doc_id="doc_pdf_1",
                source_excerpt="optional for Postgraduate.",
            ),
            ExtractedRequiredDocument(
                name="Personal Statement",
                is_mandatory=False,
                study_level_scope=None,
                source_doc_id="doc_faq_1",
            ),
        ],
    )
    merged = merge_deterministic_and_llm_extraction(det, llm, snapshot, is_single_doc=False)
    transcripts = [d for d in merged.required_documents if d.name == "Academic Transcript"]
    assert len(transcripts) == 2
    assert {
        (tuple(d.study_level_scope or ()), d.is_mandatory, d.source_doc_id) for d in transcripts
    } == {
        (("Undergraduate",), True, "doc_main"),
        (("Postgraduate",), False, "doc_pdf_1"),
    }
    statements = [d for d in merged.required_documents if d.name == "Personal Statement"]
    assert len(statements) == 2
    assert {(d.is_mandatory, d.source_doc_id) for d in statements} == {
        (True, "doc_main"),
        (False, "doc_faq_1"),
    }


@pytest.mark.asyncio
async def test_retrieval_preview_and_hybrid_parity_plus_legacy_mode(async_db):
    from datetime import UTC, datetime

    from app.domain.scholarship_discovery.models import Source
    from app.domain.scholarship_discovery.schemas import RetrievalIngestRequest, RetrievalStatus
    from app.services.ingestion import ingestion_service

    snapshot = (
        "Parity Merit Scholarship\n"
        "Example Foundation\n"
        "Support for Malaysian undergraduate students.\n\n"
        "Intake: 2026. Closing date: 2026-08-31.\n\n"
        "Eligibility\n"
        "Applicants must be a Malaysian citizen.\n"
        "Applicants must achieve a minimum CGPA of 3.50.\n"
        "The panel assesses community impact.\n"
    )
    focused_payload = {
        "title": "Parity Merit Scholarship",
        "provider": "Example Foundation",
        "description": "Support for Malaysian undergraduate students.",
        "application_cycle": None,
        "deadline": None,
        "coverage": None,
        "requirements": [
            {
                "type": "subjective_requirement",
                "operator": "eq",
                "value": True,
                "is_mandatory": False,
                "is_subjective": True,
                "source_excerpt": "The panel assesses community impact.",
            }
        ],
        "ambiguous_conditions": [],
        "required_documents": [],
    }
    seen_schemas: list[type] = []

    async def fake_generate(**kwargs):
        seen_schemas.append(kwargs["config"]["response_schema"])
        return SimpleNamespace(text=json.dumps(focused_payload))

    sdk = SimpleNamespace(
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=fake_generate))
    )
    client = LLMClient(genai_client=sdk, max_retries=0)
    service = ExtractionReviewService(llm_client=client)

    async with async_db() as db:
        db.add(
            Source(
                id="src-parity-test",
                name="Example Foundation",
                base_url="https://example.org",
                config={"spider_name": "generic_malaysia"},
                schedule="0 4 * * *",
                is_active=True,
            )
        )
        await db.flush()
        ret = await ingestion_service.record_retrieval(
            db,
            RetrievalIngestRequest(
                source_id="src-parity-test",
                url="https://example.org/parity-merit",
                status=RetrievalStatus.SUCCESS,
                http_status_code=200,
                cleaned_snapshot=snapshot,
                retrieved_at=datetime(2026, 4, 1, 8, 0, tzinfo=UTC),
            ),
        )

        # 1. Default hybrid retrieval
        retrieval_res = await service.extract_from_retrieval(db, ret.id, llm_client=client)
        # 2. Preview on equivalent text
        preview_res = await service.preview_extraction_from_text(
            snapshot,
            filename="parity.txt",
            source_type="text",
            content_hash="abc123456789",
            provider="auto",
            default_provider="Example Foundation",
            llm_client=client,
        )
        # 3. Direct hybrid helper (used by benchmark)
        direct_res = await extract_structured_hybrid(
            snapshot,
            llm_client=client,
            default_provider="Example Foundation",
            fallback_on_llm_error=False,
            use_focused_schema=True,
        )

        assert seen_schemas == [
            FocusedScholarshipExtraction,
            FocusedScholarshipExtraction,
            FocusedScholarshipExtraction,
        ]
        retrieval_types = {r.type for r in retrieval_res.requirements}
        preview_types = {r.type.value for r in preview_res.requirements}
        direct_types = {r.type.value for r in direct_res.requirements}
        assert retrieval_types == preview_types == direct_types
        assert {"nationality", "academic_cgpa", "subjective_requirement"} <= retrieval_types
        assert retrieval_res.version is not None
        assert retrieval_res.version.application_cycle == preview_res.application_cycle == "2026"
        assert retrieval_res.version.deadline is not None
        assert preview_res.deadline is not None
        assert (
            retrieval_res.version.deadline.strftime("%Y-%m-%d")
            == preview_res.deadline.strftime("%Y-%m-%d")
            == direct_res.deadline.strftime("%Y-%m-%d")
            == "2026-08-31"
        )

        # 4. Legacy non-hybrid mode (hybrid=False) uses StructuredScholarshipExtraction directly
        legacy_seen: list[type] = []

        async def fake_legacy(**kwargs):
            legacy_seen.append(kwargs["config"]["response_schema"])
            return SimpleNamespace(
                text=json.dumps(
                    {
                        "title": "Parity Merit Scholarship",
                        "provider": "Example Foundation",
                        "application_cycle": "2026",
                        "requirements": [
                            {
                                "type": "subjective_requirement",
                                "operator": "eq",
                                "value": True,
                                "is_mandatory": False,
                                "is_subjective": True,
                                "source_excerpt": "The panel assesses community impact.",
                            }
                        ],
                    }
                )
            )

        legacy_sdk = SimpleNamespace(
            aio=SimpleNamespace(models=SimpleNamespace(generate_content=fake_legacy))
        )
        legacy_client = LLMClient(genai_client=legacy_sdk, max_retries=0)
        legacy_res = await service.extract_from_retrieval(
            db, ret.id, llm_client=legacy_client, hybrid=False
        )
        assert legacy_seen == [StructuredScholarshipExtraction]
        assert {r.type for r in legacy_res.requirements} == {"subjective_requirement"}


@pytest.mark.parametrize(
    ("det_kinds", "llm_kinds"),
    [
        (["scoped"], ["unscoped", "scoped"]),
        (["scoped"], ["scoped", "unscoped"]),
        (["unscoped"], ["unscoped", "scoped"]),
        (["unscoped"], ["scoped", "unscoped"]),
        ([], ["unscoped", "scoped"]),
        ([], ["scoped", "unscoped"]),
    ],
)
def test_order_independent_scope_reconciliation_all_six_permutations(det_kinds, llm_kinds):
    snapshot = "Postgraduate\nMinimum CGPA 3.50.\n"
    scoped = ExtractedRequirement(
        type=RequirementType.ACADEMIC_CGPA,
        operator=RequirementOperator.GTE,
        value=3.5,
        source_excerpt="Minimum CGPA 3.50.",
        study_level_scope=["Postgraduate"],
    )
    unscoped = ExtractedRequirement(
        type=RequirementType.ACADEMIC_CGPA,
        operator=RequirementOperator.GTE,
        value=3.5,
        source_excerpt="Minimum CGPA 3.50.",
        study_level_scope=None,
    )
    pool = {"scoped": scoped, "unscoped": unscoped}
    det = StructuredScholarshipExtraction(
        title="Award",
        provider="Foundation",
        requirements=[pool[k] for k in det_kinds],
    )
    llm = StructuredScholarshipExtraction(
        title="Award",
        provider="Foundation",
        requirements=[pool[k] for k in llm_kinds],
    )
    merged = merge_deterministic_and_llm_extraction(det, llm, snapshot, is_single_doc=True)
    assert [(r.type, r.operator, r.value, r.study_level_scope) for r in merged.requirements] == [
        (RequirementType.ACADEMIC_CGPA, RequirementOperator.GTE, 3.5, ["Postgraduate"])
    ]


def test_reconciliation_duplicates_identical_tiers_distinct_docs_and_conflicts():
    base = {"title": "Award", "provider": "Foundation"}

    # 1. Multiple identical unscoped duplicates and multiple equivalent scoped duplicates
    snap_dup = "Postgraduate\nMinimum CGPA 3.50.\n"
    unscoped = ExtractedRequirement(
        type=RequirementType.ACADEMIC_CGPA,
        operator=RequirementOperator.GTE,
        value=3.5,
        source_excerpt="Minimum CGPA 3.50.",
        source_doc_id="doc_main",
        study_level_scope=None,
    )
    scoped = unscoped.model_copy(update={"study_level_scope": ["Postgraduate"]})

    dup_unscoped = merge_deterministic_and_llm_extraction(
        StructuredScholarshipExtraction(**base, requirements=[unscoped]),
        StructuredScholarshipExtraction(**base, requirements=[unscoped, unscoped]),
        snap_dup,
    )
    assert len(dup_unscoped.requirements) == 1
    assert dup_unscoped.requirements[0].study_level_scope is None

    dup_scoped = merge_deterministic_and_llm_extraction(
        StructuredScholarshipExtraction(**base, requirements=[]),
        StructuredScholarshipExtraction(**base, requirements=[scoped, scoped]),
        snap_dup,
    )
    assert len(dup_scoped.requirements) == 1
    assert dup_scoped.requirements[0].study_level_scope == ["Postgraduate"]

    # 2. Undergraduate and Postgraduate with identical numerical thresholds (3.50) — both orders
    snap_tiers = (
        "Undergraduate\nUndergraduate applicants need minimum CGPA 3.50.\n\n"
        "Postgraduate\nPostgraduate applicants need minimum CGPA 3.50.\n"
    )
    ug = ExtractedRequirement(
        type=RequirementType.ACADEMIC_CGPA,
        operator=RequirementOperator.GTE,
        value=3.5,
        source_excerpt="Undergraduate applicants need minimum CGPA 3.50.",
        source_doc_id="doc_main",
        study_level_scope=["Undergraduate"],
    )
    pg = ExtractedRequirement(
        type=RequirementType.ACADEMIC_CGPA,
        operator=RequirementOperator.GTE,
        value=3.5,
        source_excerpt="Postgraduate applicants need minimum CGPA 3.50.",
        source_doc_id="doc_main",
        study_level_scope=["Postgraduate"],
    )
    pg_unscoped = pg.model_copy(update={"study_level_scope": None, "source_doc_id": None})
    tier_a = merge_deterministic_and_llm_extraction(
        StructuredScholarshipExtraction(**base, requirements=[ug, pg]),
        StructuredScholarshipExtraction(**base, requirements=[pg_unscoped, ug]),
        snap_tiers,
    )
    tier_b = merge_deterministic_and_llm_extraction(
        StructuredScholarshipExtraction(**base, requirements=[pg, ug]),
        StructuredScholarshipExtraction(**base, requirements=[ug, pg_unscoped]),
        snap_tiers,
    )
    sig_a = {
        (tuple(r.study_level_scope or ()), r.value, r.source_excerpt, r.source_doc_id)
        for r in tier_a.requirements
    }
    sig_b = {
        (tuple(r.study_level_scope or ()), r.value, r.source_excerpt, r.source_doc_id)
        for r in tier_b.requirements
    }
    assert (
        sig_a
        == sig_b
        == {
            (("Undergraduate",), 3.5, ug.source_excerpt, "doc_main"),
            (("Postgraduate",), 3.5, pg.source_excerpt, "doc_main"),
        }
    )

    # 3. Independent global + scoped supported by different sentences — both orders
    snap_indep = (
        "Postgraduate\nMinimum CGPA 3.50 for Postgraduate applicants.\n"
        "All applicants must hold a minimum CGPA of 3.50.\n"
    )
    pg_indep = ExtractedRequirement(
        type=RequirementType.ACADEMIC_CGPA,
        operator=RequirementOperator.GTE,
        value=3.5,
        source_excerpt="Minimum CGPA 3.50 for Postgraduate applicants.",
        source_doc_id="doc_main",
        study_level_scope=["Postgraduate"],
    )
    global_indep = ExtractedRequirement(
        type=RequirementType.ACADEMIC_CGPA,
        operator=RequirementOperator.GTE,
        value=3.5,
        source_excerpt="All applicants must hold a minimum CGPA of 3.50.",
        source_doc_id="doc_main",
        study_level_scope=None,
    )
    indep_1 = merge_deterministic_and_llm_extraction(
        StructuredScholarshipExtraction(**base, requirements=[pg_indep]),
        StructuredScholarshipExtraction(**base, requirements=[global_indep, pg_indep]),
        snap_indep,
    )
    indep_2 = merge_deterministic_and_llm_extraction(
        StructuredScholarshipExtraction(**base, requirements=[pg_indep]),
        StructuredScholarshipExtraction(**base, requirements=[pg_indep, global_indep]),
        snap_indep,
    )
    assert (
        {(tuple(r.study_level_scope or ()), r.source_excerpt) for r in indep_1.requirements}
        == {(tuple(r.study_level_scope or ()), r.source_excerpt) for r in indep_2.requirements}
        == {
            (("Postgraduate",), pg_indep.source_excerpt),
            ((), global_indep.source_excerpt),
        }
    )

    # 4. Identical quotations originating from DISTINCT source documents must be preserved
    doc_a = ExtractedRequirement(
        type=RequirementType.ACADEMIC_CGPA,
        operator=RequirementOperator.GTE,
        value=3.5,
        source_excerpt="Minimum CGPA 3.50.",
        source_doc_id="doc_main",
        study_level_scope=None,
    )
    doc_b = doc_a.model_copy(update={"source_doc_id": "doc_pdf_1"})
    distinct_docs = merge_deterministic_and_llm_extraction(
        StructuredScholarshipExtraction(**base, requirements=[doc_a]),
        StructuredScholarshipExtraction(**base, requirements=[doc_b]),
        snap_dup,
        is_single_doc=False,
    )
    assert {r.source_doc_id for r in distinct_docs.requirements} == {"doc_main", "doc_pdf_1"}

    # 5. Conflicting numerical thresholds with duplicated LLM candidates -> 1 warning, no duplicates
    llm_bad = scoped.model_copy(update={"value": 3.8, "study_level_scope": None})
    conflict_res = merge_deterministic_and_llm_extraction(
        StructuredScholarshipExtraction(**base, requirements=[scoped]),
        StructuredScholarshipExtraction(**base, requirements=[llm_bad, llm_bad]),
        snap_dup,
    )
    assert len(conflict_res.requirements) == 1
    assert conflict_res.requirements[0].value == 3.5
    assert conflict_res.requirements[0].study_level_scope == ["Postgraduate"]
    assert conflict_res.requirements[0].source_doc_id == "doc_main"
    disagree_warnings = [
        w for w in conflict_res.extraction_warnings if w.code == "EXTRACTION_DISAGREEMENT"
    ]
    assert len(disagree_warnings) == 1


def test_precision_guards_preferences_descriptions_and_valid_llm_only_requirements():
    base = {"title": "Merit Horizon Grant", "provider": "Horizon Foundation"}

    # 1. Preferred CGPA -> ambiguous_conditions (NOT mandatory academic_cgpa)
    pref_cgpa_snap = (
        "Merit Horizon Grant\nHorizon Foundation\n\nIntake: 2026.\n\nEligibility\n"
        "Applicants with a minimum CGPA of 3.50 are preferred.\n"
    )
    det_pref = extract_structured_deterministically(pref_cgpa_snap)
    assert not any(r.type == RequirementType.ACADEMIC_CGPA for r in det_pref.requirements)
    assert any("preferred" in c.source_excerpt.lower() for c in det_pref.ambiguous_conditions)

    llm_pref_err = StructuredScholarshipExtraction.model_validate(
        {
            **base,
            "requirements": [
                {
                    "type": "academic_cgpa",
                    "operator": "gte",
                    "value": 3.5,
                    "is_mandatory": True,
                    "source_excerpt": "Applicants with a minimum CGPA of 3.50 are preferred.",
                }
            ],
        }
    )
    merged_pref = merge_deterministic_and_llm_extraction(det_pref, llm_pref_err, pref_cgpa_snap)
    assert not any(r.type == RequirementType.ACADEMIC_CGPA for r in merged_pref.requirements)
    assert any("preferred" in c.source_excerpt.lower() for c in merged_pref.ambiguous_conditions)

    # 2. Qualitative financial preference (EN + BM) -> ambiguous_conditions, not requirement
    for pref_sentence in (
        "Priority is given to applicants from financially constrained families.",
        "Keutamaan diberi kepada calon daripada keluarga berpendapatan rendah.",
    ):
        snap = (
            f"Access Grant\nHorizon Foundation\n\nIntake: 2026.\n\nEligibility\n{pref_sentence}\n"
        )
        det = extract_structured_deterministically(snap)
        llm = StructuredScholarshipExtraction.model_validate(
            {
                **base,
                "requirements": [
                    {
                        "type": "nationality",
                        "operator": "eq",
                        "value": "Malaysian",
                        "source_excerpt": pref_sentence,
                    },
                    {
                        "type": "subjective_requirement",
                        "operator": "eq",
                        "value": True,
                        "is_mandatory": False,
                        "is_subjective": True,
                        "source_excerpt": pref_sentence,
                    },
                ],
            }
        )
        merged = merge_deterministic_and_llm_extraction(det, llm, snap)
        assert merged.requirements == []
        assert any(pref_sentence in c.source_excerpt for c in merged.ambiguous_conditions)

    # 3. Community involvement assessment (valid LLM-only subjective_requirement) preserved
    comm_snap = (
        "Civic Builders Grant\nHorizon Foundation\n\nIntake: 2026.\n\nEligibility\n"
        "The review panel evaluates civic volunteerism and neighbourhood initiative.\n"
    )
    det_comm = extract_structured_deterministically(comm_snap)
    llm_comm = StructuredScholarshipExtraction.model_validate(
        {
            **base,
            "requirements": [
                {
                    "type": "subjective_requirement",
                    "operator": "eq",
                    "value": True,
                    "is_mandatory": False,
                    "is_subjective": True,
                    "source_excerpt": (
                        "The review panel evaluates civic volunteerism and "
                        "neighbourhood initiative."
                    ),
                }
            ],
        }
    )
    merged_comm = merge_deterministic_and_llm_extraction(det_comm, llm_comm, comm_snap)
    assert len(merged_comm.requirements) == 1
    assert merged_comm.requirements[0].type == RequirementType.SUBJECTIVE_REQUIREMENT
    assert merged_comm.requirements[0].is_subjective is True

    # 4. Interview leadership criterion: specific leadership_assessment beats generic subjective_req
    lead_snap = (
        "Future Leaders Grant\nHorizon Foundation\n\nIntake: 2026.\n\nEligibility\n"
        "The interview panel assesses leadership potential and teamwork.\n"
    )
    det_lead = extract_structured_deterministically(lead_snap)
    llm_lead = StructuredScholarshipExtraction.model_validate(
        {
            **base,
            "requirements": [
                {
                    "type": "subjective_requirement",
                    "operator": "eq",
                    "value": True,
                    "is_mandatory": False,
                    "is_subjective": True,
                    "source_excerpt": (
                        "The interview panel assesses leadership potential and teamwork."
                    ),
                }
            ],
        }
    )
    merged_lead = merge_deterministic_and_llm_extraction(det_lead, llm_lead, lead_snap)
    assert [r.type for r in merged_lead.requirements] == [RequirementType.LEADERSHIP_ASSESSMENT]

    # 5. Valid LLM-only field_of_study kept; hallucinated field & description subjective blocked
    valid_field_snap = (
        "Ocean Research Fellowship\nHorizon Foundation\n"
        "Supporting students interested in sustainable transport innovation.\n\n"
        "Intake: 2026.\n\nEligibility\n"
        "Applicants must enrol in Biotechnology or Marine Science programmes.\n"
    )
    det_vf = extract_structured_deterministically(valid_field_snap)
    llm_vf = StructuredScholarshipExtraction.model_validate(
        {
            **base,
            "requirements": [
                {
                    "type": "field_of_study",
                    "operator": "in",
                    "value": ["Biotechnology", "Marine Science"],
                    "source_excerpt": (
                        "Applicants must enrol in Biotechnology or Marine Science programmes."
                    ),
                },
                {
                    "type": "field_of_study",
                    "operator": "eq",
                    "value": "Engineering",
                    "source_excerpt": (
                        "Supporting students interested in sustainable transport innovation."
                    ),
                },
                {
                    "type": "subjective_requirement",
                    "operator": "eq",
                    "value": True,
                    "is_mandatory": False,
                    "is_subjective": True,
                    "source_excerpt": (
                        "Supporting students interested in sustainable transport innovation."
                    ),
                },
            ],
        }
    )
    merged_vf = merge_deterministic_and_llm_extraction(det_vf, llm_vf, valid_field_snap)
    assert [(r.type, r.value) for r in merged_vf.requirements] == [
        (RequirementType.FIELD_OF_STUDY, ["Biotechnology", "Marine Science"])
    ]


def test_precision_guards_multilingual_unsupported_types_compound_and_study_level():
    base = {"title": "Program Biasiswa Negeri", "provider": "Yayasan Negeri"}

    # 1. Multilingual BM state/field sentences must NOT emit unsupported nationality or study_level
    bm_snap = (
        "Program Biasiswa Perubatan Melaka\nYayasan Negeri\n\nAmbilan: 2026.\n\nSyarat\n"
        "Pemohon mestilah berasal dari Melaka.\n"
        "Pemohon mestilah mengikuti pengajian perubatan.\n"
    )
    det_bm = extract_structured_deterministically(bm_snap)
    llm_bm = StructuredScholarshipExtraction.model_validate(
        {
            **base,
            "requirements": [
                {
                    "type": "nationality",
                    "operator": "eq",
                    "value": "Malaysian",
                    "source_excerpt": "Pemohon mestilah berasal dari Melaka.",
                },
                {
                    "type": "study_level",
                    "operator": "eq",
                    "value": "Undergraduate",
                    "source_excerpt": "Pemohon mestilah mengikuti pengajian perubatan.",
                },
                {
                    "type": "subjective_requirement",
                    "operator": "eq",
                    "value": True,
                    "is_mandatory": False,
                    "is_subjective": True,
                    "source_excerpt": "Pemohon mestilah mengikuti pengajian perubatan.",
                },
                {
                    "type": "academic_cgpa_or_spm",
                    "operator": "gte",
                    "value": {"cgpa": None, "spm_a_count": 0},
                    "source_excerpt": "Pemohon mestilah mengikuti pengajian perubatan.",
                },
            ],
        }
    )
    merged_bm = merge_deterministic_and_llm_extraction(det_bm, llm_bm, bm_snap)
    assert {(r.type, r.value) for r in merged_bm.requirements} == {
        (RequirementType.STATE_OF_ORIGIN, "Melaka"),
        (RequirementType.FIELD_OF_STUDY, "Medicine"),
    }

    # 2. Single-metric academic_cgpa_or_spm deduplicates against academic_spm / academic_cgpa
    spm_snap = (
        "Anugerah Cemerlang\nYayasan Negeri\n\nAmbilan: 2026.\n\nSyarat\n"
        "Pemohon mesti memperoleh sekurang-kurangnya lapan gred A dalam SPM.\n"
    )
    det_spm = extract_structured_deterministically(spm_snap)
    llm_spm_dup = StructuredScholarshipExtraction.model_validate(
        {
            **base,
            "requirements": [
                {
                    "type": "academic_cgpa_or_spm",
                    "operator": "gte",
                    "value": {"spm_a_count": 8},
                    "source_excerpt": (
                        "Pemohon mesti memperoleh sekurang-kurangnya lapan gred A dalam SPM."
                    ),
                }
            ],
        }
    )
    merged_spm = merge_deterministic_and_llm_extraction(det_spm, llm_spm_dup, spm_snap)
    assert [(r.type, r.value) for r in merged_spm.requirements] == [
        (RequirementType.ACADEMIC_SPM, 8)
    ]

    # 3. STEM field deduplicates redundant LLM field_of_study == 'STEM'
    stem_snap = (
        "Tech Scholars Award\nHorizon Foundation\n\nIntake: 2026.\n\nEligibility\n"
        "Funding is restricted to STEM fields.\n"
    )
    det_stem = extract_structured_deterministically(stem_snap)
    llm_stem_dup = StructuredScholarshipExtraction.model_validate(
        {
            **base,
            "requirements": [
                {
                    "type": "field_of_study",
                    "operator": "eq",
                    "value": "STEM",
                    "source_excerpt": "Funding is restricted to STEM fields.",
                }
            ],
        }
    )
    merged_stem = merge_deterministic_and_llm_extraction(det_stem, llm_stem_dup, stem_snap)
    assert [(r.type, r.value) for r in merged_stem.requirements] == [
        (RequirementType.STEM_FIELD, True)
    ]

    # 4. Exclusive study_level restriction in Eligibility overrides title-based IN ['Undergraduate']
    sl_snap = (
        "Merit Undergraduate Bursary\nHorizon Foundation\n\nIntake: 2026.\n\nEligibility\n"
        "Funding is available only for undergraduate degrees.\n"
    )
    det_sl = extract_structured_deterministically(sl_snap)
    assert [(r.type, r.operator, r.value) for r in det_sl.requirements] == [
        (RequirementType.STUDY_LEVEL, RequirementOperator.EQ, "Undergraduate")
    ]
    llm_sl = StructuredScholarshipExtraction.model_validate(
        {
            **base,
            "requirements": [
                {
                    "type": "study_level",
                    "operator": "eq",
                    "value": "Undergraduate",
                    "source_excerpt": "Funding is available only for undergraduate degrees.",
                }
            ],
        }
    )
    det_sl_in = StructuredScholarshipExtraction.model_validate(
        {
            **base,
            "requirements": [
                {
                    "type": "study_level",
                    "operator": "in",
                    "value": ["Undergraduate"],
                    "source_excerpt": "Merit Undergraduate Bursary",
                }
            ],
        }
    )
    merged_sl = merge_deterministic_and_llm_extraction(det_sl_in, llm_sl, sl_snap)
    assert [(r.type, r.operator, r.value) for r in merged_sl.requirements] == [
        (RequirementType.STUDY_LEVEL, RequirementOperator.EQ, "Undergraduate")
    ]


@pytest.mark.asyncio
async def test_invalid_academic_cgpa_or_spm_retry_feedback_and_fail_closed():
    snap = (
        "Community Impact Award\nHorizon Foundation\n\nIntake: 2026.\n\nEligibility\n"
        "The interview panel assesses civic dedication and resilience.\n"
    )
    bad_payload = {
        "title": "Community Impact Award",
        "provider": "Horizon Foundation",
        "description": None,
        "application_cycle": "2026",
        "deadline": None,
        "coverage": None,
        "requirements": [
            {
                "type": "academic_cgpa_or_spm",
                "operator": "gte",
                "value": {"cgpa": None, "spm_a_count": None},
                "source_excerpt": "The interview panel assesses civic dedication and resilience.",
            }
        ],
        "ambiguous_conditions": [],
        "required_documents": [],
    }
    good_payload = {
        **bad_payload,
        "requirements": [
            {
                "type": "subjective_requirement",
                "operator": "eq",
                "value": True,
                "is_mandatory": False,
                "is_subjective": True,
                "source_excerpt": "The interview panel assesses civic dedication and resilience.",
            }
        ],
    }

    prompts_seen: list[str] = []

    async def fake_generate(**kwargs):
        prompts_seen.append(kwargs["contents"])
        payload = bad_payload if len(prompts_seen) == 1 else good_payload
        return SimpleNamespace(text=json.dumps(payload))

    sdk = SimpleNamespace(
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=fake_generate))
    )
    client = LLMClient(genai_client=sdk, max_retries=2)
    result = await client.extract_scholarship(snap)
    assert len(prompts_seen) == 2
    assert "academic_cgpa_or_spm" in prompts_seen[1]
    assert "ambiguous_conditions" in prompts_seen[1]
    assert result.requirements[0].type == RequirementType.SUBJECTIVE_REQUIREMENT

    # Persistent invalid output across retries fails closed without silent deterministic fallback
    always_bad = AsyncMock(return_value=SimpleNamespace(text=json.dumps(bad_payload)))
    bad_sdk = SimpleNamespace(
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=always_bad))
    )
    bad_client = LLMClient(genai_client=bad_sdk, max_retries=2)
    with pytest.raises(LLMExtractionError):
        await extract_structured_hybrid(
            snap,
            llm_client=bad_client,
            fallback_on_llm_error=False,
            use_focused_schema=True,
        )
    assert always_bad.await_count == 3
