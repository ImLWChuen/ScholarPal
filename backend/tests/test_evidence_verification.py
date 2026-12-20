import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app.clients.evidence_verifier import (
    EvidenceVerifierUnavailableError,
    GeminiFlashJudgeVerifier,
    OllamaEvidenceVerifier,
    VerificationClaim,
    create_evidence_verifier,
)
from app.core.config import settings
from app.domain.eligibility_impact.models import Requirement
from app.domain.extraction_review.schemas import EvidenceVerificationHandoff
from app.domain.scholarship_discovery.models import (
    Retrieval,
    Scholarship,
    ScholarshipVersion,
    Source,
)
from app.repositories.review_repository import review_repository
from app.services.evidence_verification import evidence_verification_service as service

FIXTURE = (
    Path(__file__).resolve().parents[2]
    / "crawler/tests/fixtures/yayasan_khazanah_global_cleaned.txt"
)
QUOTE = (
    "Not exceeding 21 years of age as at the enrolment date for the Bachelor’s Degree Programme."
)


async def test_empty_batch_skips_provider_calls():
    generate = AsyncMock()
    flash = GeminiFlashJudgeVerifier(
        genai_client=SimpleNamespace(models=SimpleNamespace(generate_content=generate))
    )
    http_client = AsyncMock(spec=httpx.AsyncClient)
    ollama = OllamaEvidenceVerifier(http_client=http_client)

    assert await flash.verify_batch(snapshot="s", claims=[]) == {}
    assert await ollama.verify_batch(snapshot="s", claims=[]) == {}
    generate.assert_not_called()
    http_client.post.assert_not_called()


def handoff(kind, operator, value, quote):
    return EvidenceVerificationHandoff(
        fixture_path=str(FIXTURE),
        programme_scope="Undergraduate",
        requirement={"type": kind, "operator": operator, "value": value, "source_excerpt": quote},
    )


async def test_khazanah_layers():
    outcomes = await service.verify_handoffs(
        snapshot=FIXTURE.read_text(encoding="utf-8"),
        handoffs=[
            handoff("age_max", "lte", v, q) for v, q in [(21, QUOTE), (18, QUOTE), (21, None)]
        ],
    )
    assert [(o.label.value, o.layer_used) for o in outcomes] == [
        ("supported", "layer2_numeric"),
        ("contradicted", "layer2_numeric"),
        ("unclear", "layer1_locator"),
    ]
    assert outcomes[0].qualifier_warning
    text = " ".join(outcomes[0].qualifiers).lower()
    assert "enrolment date" in text and "bachelor" in text
    assert outcomes[0].evidence_excerpt == QUOTE


async def test_decision_batch():
    answers = {}
    for i in range(2):
        answers[f"claim_{i}__verdict"] = SimpleNamespace(
            choice="supported",
            confidence=0.8,
            probabilities={"supported": 0.8, "Refuted": 0.1, "neutral": 0.1},
        )
        answers[f"claim_{i}__qualifier"] = SimpleNamespace(noul=0.5 if i else 0.1)
    create = AsyncMock(return_value=SimpleNamespace(answers=answers))
    verifier = create_evidence_verifier(
        "gemini_decision", decision_client=SimpleNamespace(decisions=SimpleNamespace(create=create))
    )
    snapshot = "Open to Engineering and allied fields. Demonstrated leadership."
    outcomes = await service.verify_handoffs(
        snapshot=snapshot,
        handoffs=[
            handoff(
                "field_of_study",
                "contains",
                "Engineering",
                "Open to Engineering and allied fields.",
            ),
            handoff("leadership_assessment", "eq", "leadership", "Demonstrated leadership."),
        ],
        verifier=verifier,
    )
    create.assert_awaited_once()
    args = create.await_args.kwargs
    assert args["input"] == snapshot
    assert {k: v["type"] for k, v in args["questions"].items()} == {
        f"claim_{i}__{suffix}": kind
        for i in range(2)
        for suffix, kind in [("verdict", "choice"), ("qualifier", "noul")]
    }
    assert [o.qualifier_warning for o in outcomes] == [False, True]
    assert outcomes[0].probabilities == {"supported": 0.8, "contradicted": 0.1, "unclear": 0.1}


CLAIM = VerificationClaim(claim_id="c", req_type="nationality", operator="eq", value="Malaysian")
JSON_RESULT = json.dumps(
    {
        "judgments": [
            {
                "claim_id": "c",
                "label": "supported",
                "confidence": 0.9,
                "explanation": "Citizenship stated",
                "qualifier_warning": True,
            }
        ]
    }
)


async def test_json_judges():
    generate = AsyncMock(return_value=SimpleNamespace(text=JSON_RESULT))
    flash = create_evidence_verifier(
        "gemini_flash",
        genai_client=SimpleNamespace(models=SimpleNamespace(generate_content=generate)),
    )

    def respond(req):
        data = json.loads(req.content)
        assert req.url.path == "/api/chat" and data["stream"] is False and data["format"]
        return httpx.Response(200, json={"message": {"content": JSON_RESULT}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        for adapter in [flash, create_evidence_verifier("ollama", http_client=client)]:
            outcome = (await adapter.verify_batch(snapshot="Malaysian", claims=[CLAIM]))["c"]
            assert outcome.qualifier_warning and outcome.confidence == 0.9
            assert outcome.explanation == "Citizenship stated"


@pytest.mark.parametrize(
    "winner,label",
    [("entailment", "supported"), ("contradiction", "contradicted"), ("neutral", "unclear")],
)
async def test_nli_temperature(winner, label):
    def score(premise, hypothesis):
        return {k: float(k == winner) for k in ("entailment", "contradiction", "neutral")}

    values = []
    for t in [1, 2]:
        adapter = create_evidence_verifier("local_nli", score_fn=score, temperature=t)
        outcome = (await adapter.verify_batch(snapshot="source", claims=[CLAIM]))["c"]
        assert outcome.label == label
        values.append(outcome.confidence)
    assert values[0] > values[1]


async def test_unavailable_and_baseline(monkeypatch):
    monkeypatch.setattr(settings, "GEMINI_API_KEY", None)
    monkeypatch.setattr(settings, "LLM_API_KEY", "your-llm-api-key-here")
    monkeypatch.setattr(settings, "JEV_API_KEY", None)
    monkeypatch.setitem(sys.modules, "transformers", None)
    monkeypatch.setitem(sys.modules, "torch", None)
    for provider in ("gemini_decision", "gemini_flash", "jev", "local_nli"):
        with pytest.raises(EvidenceVerifierUnavailableError):
            await create_evidence_verifier(provider).verify_batch(snapshot="s", claims=[CLAIM])
    h = handoff("nationality", "eq", "Malaysian", "Malaysian")
    for provider, layer in [
        ("gemini_decision", "fallback_unavailable"),
        ("deterministic_only", "layer3_semantic"),
    ]:
        (outcome,) = await service.verify_handoffs(
            snapshot="Malaysian", handoffs=[h], verifier=create_evidence_verifier(provider)
        )
        assert outcome.label == "unclear" and outcome.confidence == 0
        assert outcome.layer_used == layer and outcome.evidence_excerpt == "Malaysian"
    with pytest.raises(ValueError):
        create_evidence_verifier("missing")


async def test_version_review(async_db, monkeypatch):
    async with async_db() as db:
        url = "https://example.test"
        db.add_all(
            [
                Source(id="s", name="K", base_url=url),
                Retrieval(
                    id="r",
                    source_id="s",
                    url=url,
                    status="success",
                    cleaned_snapshot=FIXTURE.read_text(encoding="utf-8"),
                ),
                Scholarship(
                    id="p", source_id="s", title="K", provider="K", official_portal_url=url
                ),
                ScholarshipVersion(
                    id="v",
                    scholarship_id="p",
                    retrieval_id="r",
                    application_cycle="2027",
                    title="Undergraduate",
                    status="draft",
                ),
                Requirement(
                    id="a",
                    scholarship_version_id="v",
                    type="age_max",
                    operator="lte",
                    value=21,
                    source_excerpt=QUOTE,
                ),
                Requirement(
                    id="b",
                    scholarship_version_id="v",
                    type="nationality",
                    operator="eq",
                    value="Malaysian",
                    source_excerpt="Malaysian",
                ),
            ]
        )
        await db.commit()
        verifier = create_evidence_verifier("deterministic_only")
        rows = await service.verify_version(db, "v", verifier=verifier)
        assert [(r.requirement_id, r.scholarship_version_id, r.retrieval_id) for r in rows] == [
            ("a", "v", "r"),
            ("b", "v", "r"),
        ]
        ids = [r.id for r in rows]
        rows[0].admin_verdict = "accepted"
        rows[0].admin_notes = "Verified by admin"
        await db.commit()
        rows = await service.verify_version(db, "v", verifier=verifier)
        assert [r.id for r in rows] == ids
        assert (rows[0].admin_verdict, rows[0].admin_notes) == ("accepted", "Verified by admin")
        assert (await db.get(ScholarshipVersion, "v")).status == "draft"
        for raw, label in [
            ("insufficient_evidence", "unclear"),
            ("Refuted", "contradicted"),
            ("Supported", "supported"),
            ("Insufficient_Evidence", "unclear"),
        ]:
            for row in rows:
                row.jev_label = raw
            await db.commit()
            (item,) = await review_repository.list_review_queue(db)
            detail = await review_repository.get_review_detail(db, "v")
            assert item.latest_jev_verdict == label
            assert all(c.jev_label == label for c in detail.evidence_checks)
            assert all(row.jev_label == raw for row in rows)

        original = service.verify_handoffs

        async def edit_during_verification(**kwargs):
            assert not db.in_transaction()
            async with async_db() as other:
                req = await other.get(Requirement, "a")
                req.value = 22
                await other.commit()
            return await original(**kwargs)

        monkeypatch.setattr(service, "verify_handoffs", edit_during_verification)
        checked = await service.verify_version(db, "v", verifier=verifier)
        assert [row.requirement_id for row in checked] == ["b"]


def test_layer2_deterministic_cgpa_scale_spm_nationality_and_study_level():
    from app.services.numeric_verifier import verify_numeric_claim

    # 1. CGPA scale suffixes ('/ 4.00' and 'out of 4.00') ignore the 4.00 denominator
    cgpa_slash = verify_numeric_claim(
        req_type="academic_cgpa",
        operator="gte",
        value=3.5,
        source_excerpt="Obtained a minimum of 3.50 / 4.00 in semester exam.",
    )
    assert cgpa_slash.verdict is not None and cgpa_slash.verdict.value == "supported"

    cgpa_out_of = verify_numeric_claim(
        req_type="academic_cgpa",
        operator="gte",
        value=3.5,
        source_excerpt="Minimum CGPA of 3.50 out of 4.00 required.",
    )
    assert cgpa_out_of.verdict is not None and cgpa_out_of.verdict.value == "supported"

    cgpa_mismatch = verify_numeric_claim(
        req_type="academic_cgpa",
        operator="gte",
        value=3.8,
        source_excerpt="Minimum CGPA of 3.50 / 4.00 required.",
    )
    assert cgpa_mismatch.verdict is not None and cgpa_mismatch.verdict.value == "contradicted"

    # 2. SPM A-count thresholds (8As, 9A+, mismatch contradiction)
    spm_ok = verify_numeric_claim(
        req_type="academic_spm",
        operator="gte",
        value=8,
        source_excerpt="Obtained a minimum of 8As (combination of A and A+) in the recent SPM.",
    )
    assert spm_ok.verdict is not None and spm_ok.verdict.value == "supported"

    spm_aplus = verify_numeric_claim(
        req_type="academic_spm",
        operator="gte",
        value=9,
        source_excerpt="Minimum 9A+ in SPM examination.",
    )
    assert spm_aplus.verdict is not None and spm_aplus.verdict.value == "supported"

    spm_bad = verify_numeric_claim(
        req_type="academic_spm",
        operator="gte",
        value=10,
        source_excerpt="Obtained a minimum of 8As in SPM.",
    )
    assert spm_bad.verdict is not None and spm_bad.verdict.value == "contradicted"

    # 3. Nationality (EN + BM supported; non-Malaysian / exclusion guarded)
    nat_en = verify_numeric_claim(
        req_type="nationality",
        operator="eq",
        value="Malaysian",
        source_excerpt="Applicants must be a Malaysian citizen.",
    )
    assert nat_en.verdict is not None and nat_en.verdict.value == "supported"

    nat_bm = verify_numeric_claim(
        req_type="nationality",
        operator="eq",
        value="Malaysian",
        source_excerpt="Terbuka kepada Warganegara Malaysia sahaja.",
    )
    assert nat_bm.verdict is not None and nat_bm.verdict.value == "supported"

    nat_non = verify_numeric_claim(
        req_type="nationality",
        operator="eq",
        value="Malaysian",
        source_excerpt="Open to non-Malaysian and international students.",
    )
    assert nat_non.verdict is None

    # 4. Study levels (Foundation/A-Level, Undergraduate/Bachelor, Master/PhD + contradiction)
    lvl_multi = verify_numeric_claim(
        req_type="study_level",
        operator="in",
        value=["Pre-University", "Undergraduate", "Postgraduate"],
        source_excerpt="Offered for A-Level, direct undergraduate studies, and Master's/PhD.",
    )
    assert lvl_multi.verdict is not None and lvl_multi.verdict.value == "supported"

    lvl_contra = verify_numeric_claim(
        req_type="study_level",
        operator="eq",
        value="Pre-University",
        source_excerpt="This fellowship supports Doctorate (PhD) candidates only.",
    )
    assert lvl_contra.verdict is not None and lvl_contra.verdict.value == "contradicted"


def test_locate_excerpt_disambiguates_duplicate_quotes_with_section_hint():
    from app.services.source_excerpt import locate_excerpt

    snapshot = (
        "Foundation Studies\n"
        "Obtained a minimum CGPA of 3.50 for entry.\n\n"
        "Undergraduate (Bachelor's Degree)\n"
        "Obtained a minimum CGPA of 3.50 for entry.\n\n"
        "Master's Degree\n"
        "Obtained a minimum CGPA of 3.50 for entry.\n"
    )
    quote = "Obtained a minimum CGPA of 3.50 for entry."

    # Without a hint, duplicate quotes remain ambiguous
    no_hint = locate_excerpt(snapshot, quote)
    assert no_hint["status"] == "ambiguous_match"

    # With a section_hint matching Master's Degree, locates the 3rd occurrence cleanly
    with_hint = locate_excerpt(snapshot, quote, section_hint="Master's Degree")
    assert with_hint["status"] == "located"
    assert "disambiguated_by_section_hint" in with_hint["warnings"]
    assert with_hint["start"] > snapshot.index("Master's Degree")
    assert snapshot[with_hint["start"] : with_hint["end"]] == quote

    # Unmatched hint stays safely ambiguous
    bad_hint = locate_excerpt(snapshot, quote, section_hint="Nonexistent Section")
    assert bad_hint["status"] == "ambiguous_match"


@pytest.mark.asyncio
async def test_multi_doc_bundle_resolves_evidence_check_provenance_and_legacy_null_fallback(
    async_db,
):
    from app.domain.eligibility_impact.models import Requirement
    from app.domain.scholarship_discovery.models import (
        Retrieval,
        Scholarship,
        ScholarshipVersion,
        Source,
    )
    from app.services.evidence_verification import evidence_verification_service
    from app.services.ingestion import compute_content_hash

    main_url = "https://www.yayasankhazanah.com.my/scholarship-programmes/khazanah-global"
    faq_url = "https://www.yayasankhazanah.com.my/faq"
    pdf_url = "https://www.yayasankhazanah.com.my/docs/global-brochure.pdf"

    main_text = "Khazanah Global Scholarship\nMinimum CGPA of 3.50 / 4.00 for Undergraduate."
    faq_text = "Frequently Asked Questions\nApplicants must be a Malaysian citizen."
    pdf_text = "Official Brochure PDF\nNot exceeding 21 years of age at enrolment."

    main_hash = compute_content_hash(main_text)
    faq_hash = compute_content_hash(faq_text)
    pdf_hash = compute_content_hash(pdf_text)

    hdr_main = (
        f'<<<SOURCE_DOC hash="{main_hash}" id="doc_main" type="main_html" url="{main_url}">>>\n'
    )
    hdr_faq = f'<<<SOURCE_DOC hash="{faq_hash}" id="doc_faq_1" type="faq_html" url="{faq_url}">>>\n'
    hdr_pdf = (
        f'<<<SOURCE_DOC hash="{pdf_hash}" id="doc_pdf_1" type="pdf_attachment" url="{pdf_url}">>>\n'
    )

    bundled = f"{hdr_main}{main_text}\n\n{hdr_faq}{faq_text}\n\n{hdr_pdf}{pdf_text}"
    m_start = bundled.index(main_text)
    f_start = bundled.index(faq_text)
    p_start = bundled.index(pdf_text)
    manifest = [
        {
            "doc_id": "doc_main",
            "source_type": "main_html",
            "url": main_url,
            "content_hash": main_hash,
            "char_start": m_start,
            "char_end": m_start + len(main_text),
        },
        {
            "doc_id": "doc_faq_1",
            "source_type": "faq_html",
            "url": faq_url,
            "content_hash": faq_hash,
            "char_start": f_start,
            "char_end": f_start + len(faq_text),
        },
        {
            "doc_id": "doc_pdf_1",
            "source_type": "pdf_attachment",
            "url": pdf_url,
            "content_hash": pdf_hash,
            "char_start": p_start,
            "char_end": p_start + len(pdf_text),
        },
    ]

    async with async_db() as db:
        db.add(
            Source(
                id="src-prov",
                name="Yayasan Khazanah",
                base_url="https://www.yayasankhazanah.com.my",
            )
        )
        db.add(
            Scholarship(
                id="sch-prov",
                source_id="src-prov",
                title="Khazanah Global",
                provider="Yayasan Khazanah",
                programme_key="khazanah-global",
                official_portal_url=main_url,
            )
        )
        db.add(
            Retrieval(
                id="ret-prov-multi",
                source_id="src-prov",
                url=main_url,
                status="success",
                http_status_code=200,
                content_hash=compute_content_hash(bundled),
                cleaned_snapshot=bundled,
                source_documents=manifest,
            )
        )
        db.add(
            ScholarshipVersion(
                id="ver-prov-multi",
                scholarship_id="sch-prov",
                retrieval_id="ret-prov-multi",
                application_cycle="2027",
                version_number=1,
                title="Khazanah Global",
                status="draft",
            )
        )
        db.add_all(
            [
                Requirement(
                    id="req-prov-main",
                    scholarship_version_id="ver-prov-multi",
                    type="academic_cgpa",
                    operator="gte",
                    value=3.5,
                    source_excerpt="Minimum CGPA of 3.50 / 4.00 for Undergraduate.",
                ),
                Requirement(
                    id="req-prov-faq",
                    scholarship_version_id="ver-prov-multi",
                    type="nationality",
                    operator="eq",
                    value="Malaysian",
                    source_excerpt="Applicants must be a Malaysian citizen.",
                ),
                Requirement(
                    id="req-prov-pdf",
                    scholarship_version_id="ver-prov-multi",
                    type="age_max",
                    operator="lte",
                    value=21,
                    source_excerpt="Not exceeding 21 years of age at enrolment.",
                ),
            ]
        )
        # Legacy retrieval with source_documents = None
        legacy_snap = "Minimum CGPA of 3.50 / 4.00 required."
        legacy_hash = compute_content_hash(legacy_snap)
        db.add(
            Retrieval(
                id="ret-prov-legacy",
                source_id="src-prov",
                url=main_url,
                status="success",
                http_status_code=200,
                content_hash=legacy_hash,
                cleaned_snapshot=legacy_snap,
                source_documents=None,
            )
        )
        db.add(
            ScholarshipVersion(
                id="ver-prov-legacy",
                scholarship_id="sch-prov",
                retrieval_id="ret-prov-legacy",
                application_cycle="2026",
                version_number=1,
                title="Khazanah Global Legacy",
                status="draft",
            )
        )
        db.add(
            Requirement(
                id="req-prov-legacy",
                scholarship_version_id="ver-prov-legacy",
                type="academic_cgpa",
                operator="gte",
                value=3.5,
                source_excerpt="Minimum CGPA of 3.50 / 4.00 required.",
            )
        )
        await db.commit()

    async with async_db() as db:
        checks = await evidence_verification_service.verify_version(db, "ver-prov-multi")
        by_req = {c.requirement_id: c for c in checks}
        assert by_req["req-prov-main"].source_doc_id == "doc_main"
        assert by_req["req-prov-main"].source_type == "main_html"
        assert by_req["req-prov-main"].source_url == main_url
        assert by_req["req-prov-main"].source_doc_hash == main_hash

        assert by_req["req-prov-faq"].source_doc_id == "doc_faq_1"
        assert by_req["req-prov-faq"].source_type == "faq_html"
        assert by_req["req-prov-faq"].source_url == faq_url
        assert by_req["req-prov-faq"].source_doc_hash == faq_hash

        assert by_req["req-prov-pdf"].source_doc_id == "doc_pdf_1"
        assert by_req["req-prov-pdf"].source_type == "pdf_attachment"
        assert by_req["req-prov-pdf"].source_url == pdf_url
        assert by_req["req-prov-pdf"].source_doc_hash == pdf_hash

        legacy_checks = await evidence_verification_service.verify_version(db, "ver-prov-legacy")
        assert len(legacy_checks) == 1
        assert legacy_checks[0].source_doc_id == "doc_main"
        assert legacy_checks[0].source_type == "main_html"
        assert legacy_checks[0].source_url == main_url
        assert legacy_checks[0].source_doc_hash == legacy_hash


def test_uec_and_chinese_deterministic_verifier_support():
    from app.services.numeric_verifier import verify_numeric_claim

    # Chinese nationality supported; negated Chinese nationality deferred
    zh_nat = verify_numeric_claim(
        req_type="nationality",
        operator="eq",
        value="Malaysian",
        source_excerpt="申请人必须为马来西亚公民（大马公民）。",
    )
    assert zh_nat.verdict is not None and zh_nat.verdict.value == "supported"

    zh_non = verify_numeric_claim(
        req_type="nationality",
        operator="eq",
        value="Malaysian",
        source_excerpt="非马来西亚公民不具申请资格。",
    )
    assert zh_non.verdict is None

    # Chinese age caps (both prefix 不超过 and suffix 岁以下)
    zh_age_lte = verify_numeric_claim(
        req_type="age_max",
        operator="lte",
        value=25,
        source_excerpt="申请者年龄不超过25岁。",
    )
    assert zh_age_lte.verdict is not None and zh_age_lte.verdict.value == "supported"

    zh_age_lt = verify_numeric_claim(
        req_type="age_max",
        operator="lt",
        value=23,
        source_excerpt="年龄23岁以下者优先。",
    )
    assert zh_age_lt.verdict is not None and zh_age_lt.verdict.value == "supported"

    # Chinese exclusion guard prevents false support
    zh_excl_nat = verify_numeric_claim(
        req_type="nationality",
        operator="eq",
        value="Malaysian",
        source_excerpt="不接受马来西亚公民申请。",
    )
    assert zh_excl_nat.verdict is None

    zh_excl_lvl = verify_numeric_claim(
        req_type="study_level",
        operator="eq",
        value="Undergraduate",
        source_excerpt="不接受本科申请。",
    )
    assert zh_excl_lvl.verdict is None

    # Pre-University funded study level supported (UEC entry qualification is not funded Pre-U)
    preu_lvl = verify_numeric_claim(
        req_type="study_level",
        operator="eq",
        value="Pre-University",
        source_excerpt="Open to Foundation, STPM, and A-Level programmes.",
    )
    assert preu_lvl.verdict is not None and preu_lvl.verdict.value == "supported"

    # Unrelated comparator before SPM grade does not falsely support academic_spm
    spm_unrelated = verify_numeric_claim(
        req_type="academic_spm",
        operator="gte",
        value=8,
        source_excerpt=(
            "At least one parent must be employed by the company; 8As in SPM is preferred."
        ),
    )
    assert spm_unrelated.verdict is None

    # Chinese deadline verification
    zh_dl = verify_numeric_claim(
        req_type="deadline",
        operator="eq",
        value="2026-05-31",
        source_excerpt="申请截止日期：2026年5月31日。",
    )
    assert zh_dl.verdict is not None and zh_dl.verdict.value == "supported"
