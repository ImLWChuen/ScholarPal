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
    snapshot = "Applicants must be Malaysian. Demonstrated leadership."
    outcomes = await service.verify_handoffs(
        snapshot=snapshot,
        handoffs=[
            handoff("nationality", "eq", "Malaysian", "Applicants must be Malaysian."),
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
