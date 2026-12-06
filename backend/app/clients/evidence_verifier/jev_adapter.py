from app.clients.jev.client import JevClient, normalize_evidence_label
from app.domain.shared_enums import EvidenceLabel

from .base import (
    EvidenceVerifierError,
    EvidenceVerifierUnavailableError,
    Judgment,
    VerificationOutcome,
)


class JevEvidenceVerifier:
    provider_name = "jev"

    def __init__(self, client=None):
        self.client = client or JevClient()

    async def verify_batch(self, *, snapshot, claims):
        if not self.client.api_key or self.client.api_key == "your-typesafe-ai-jev-key-here":
            raise EvidenceVerifierUnavailableError("Jev API key is missing")
        outcomes = {}
        try:
            for claim in claims:
                result = await self.client.verify_evidence(
                    claim.model_dump_json(), snapshot, [label.value for label in EvidenceLabel]
                )
                outcomes[claim.claim_id] = Judgment(
                    claim_id=claim.claim_id,
                    label=normalize_evidence_label(result.verdict),
                    confidence=result.confidence_score,
                    explanation=result.reasoning or "",
                ).outcome(self.provider_name)
        except NotImplementedError as exc:
            raise EvidenceVerifierUnavailableError("Jev verification is unavailable") from exc
        except Exception as exc:
            raise EvidenceVerifierError("Jev verification failed") from exc
        return outcomes


class DeterministicOnlyVerifier:
    provider_name = "deterministic_only"

    async def verify_batch(self, *, snapshot, claims):
        return {
            c.claim_id: VerificationOutcome(
                claim_id=c.claim_id,
                label=EvidenceLabel.UNCLEAR,
                confidence=0,
                probabilities={"supported": 0, "contradicted": 0, "unclear": 1},
                provider_name=self.provider_name,
                layer_used="layer3_semantic",
            )
            for c in claims
        }
