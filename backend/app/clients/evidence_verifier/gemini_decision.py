from contextlib import asynccontextmanager
from typing import Any

from google import genai

from app.clients.jev.client import normalize_evidence_label
from app.core.config import settings

from .base import EvidenceVerifierError, EvidenceVerifierUnavailableError, Judgment


@asynccontextmanager
async def google_client(injected):
    if injected is not None:
        yield injected
        return
    key = settings.resolved_gemini_api_key
    if not key:
        raise EvidenceVerifierUnavailableError("Gemini API key is missing")
    async with genai.Client(
        api_key=key,
        http_options={
            "api_version": "v1beta",
            "timeout": int(settings.EVIDENCE_VERIFIER_TIMEOUT_SECONDS * 1000),
        },
    ).aio as client:
        yield client


class GeminiDecisionVerifier:
    provider_name = "gemini_decision"

    def __init__(self, decision_client: Any | None = None, model: str | None = None):
        self.client = decision_client
        self.model = model or settings.GEMINI_DECISION_MODEL

    async def verify_batch(self, *, snapshot, claims):
        if not claims:
            return {}
        questions = {}
        for claim in claims:
            context = claim.model_dump_json()
            questions[f"{claim.claim_id}__verdict"] = {
                "type": "choice",
                "instructions": "Assess the extracted claim against the source: " + context,
                "criteria": {
                    "supported": "The source supports this exact value, condition and programme.",
                    "contradicted": "The threshold, operator or scope conflicts with the source.",
                    "unclear": "Evidence is insufficient, ambiguous or unverifiable.",
                },
            }
            questions[f"{claim.claim_id}__qualifier"] = {
                "type": "noul",
                "instructions": "Does the excerpt contain a timing, degree-track or "
                "scope qualifier missing from the flat type, operator and value? " + context,
            }
        try:
            async with google_client(self.client) as client:
                result = await client.decisions.create(
                    model=self.model, input=snapshot, questions=questions
                )
            outcomes = {}
            for claim in claims:
                verdict = result.answers[f"{claim.claim_id}__verdict"]
                qualifier = result.answers[f"{claim.claim_id}__qualifier"].noul
                if not 0 <= qualifier <= 1:
                    raise ValueError("Invalid qualifier probability")
                outcomes[claim.claim_id] = Judgment(
                    claim_id=claim.claim_id,
                    label=normalize_evidence_label(verdict.choice),
                    confidence=verdict.confidence,
                    probabilities=verdict.probabilities,
                    qualifier_warning=qualifier >= 0.5,
                ).outcome(self.provider_name)
            return outcomes
        except EvidenceVerifierError:
            raise
        except Exception as exc:
            raise EvidenceVerifierError("Gemini Decision request or response failed") from exc
