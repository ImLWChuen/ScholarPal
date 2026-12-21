"""Jev (TypeSafe System One) and deterministic-only Layer 3 evidence verifiers."""

from __future__ import annotations

from collections.abc import Sequence

from app.clients.jev.client import (
    JevChoiceQuestion,
    JevClient,
    JevClientError,
    JevUnavailableError,
    get_shared_jev_client,
    normalize_evidence_label,
)
from app.domain.shared_enums import EvidenceLabel

from .base import (
    EvidenceVerifierError,
    EvidenceVerifierUnavailableError,
    VerificationClaim,
    VerificationOutcome,
    canonicalize_probabilities,
)


def _build_choice_question(claim: VerificationClaim) -> JevChoiceQuestion:
    scope_prefix = f"For programme '{claim.programme_scope}', " if claim.programme_scope else ""
    summary = f"{claim.req_type} {claim.operator} {claim.value}"
    excerpt_hint = f' Cited excerpt: "{claim.source_excerpt}"' if claim.source_excerpt else ""
    instructions = (
        f"{scope_prefix}does the scholarship source text support, contradict, or leave unclear "
        f"the extracted requirement ({summary}; mandatory={claim.is_mandatory}; "
        f"subjective={claim.is_subjective})?{excerpt_hint}"
    )
    return JevChoiceQuestion(
        question_id=claim.claim_id,
        instructions=instructions,
        claim_summary=summary,
    )


class JevEvidenceVerifier:
    provider_name = "jev"

    def __init__(self, client: JevClient | None = None) -> None:
        self.client = client or get_shared_jev_client()

    async def verify_batch(
        self, *, snapshot: str, claims: Sequence[VerificationClaim]
    ) -> dict[str, VerificationOutcome]:
        if not claims:
            return {}
        questions = [_build_choice_question(claim) for claim in claims]
        try:
            batch = await self.client.verify_evidence_batch(state=snapshot, questions=questions)
        except JevUnavailableError as exc:
            raise EvidenceVerifierUnavailableError(str(exc)) from exc
        except JevClientError as exc:
            raise EvidenceVerifierError(str(exc)) from exc
        except Exception as exc:
            raise EvidenceVerifierError(f"Jev verification failed: {exc}") from exc

        outcomes: dict[str, VerificationOutcome] = {}
        for claim in claims:
            res = batch.results.get(claim.claim_id)
            if res is None:
                raise EvidenceVerifierError(f"Missing System One result for claim {claim.claim_id}")
            label = normalize_evidence_label(res.verdict)
            probs, conf = canonicalize_probabilities(res.probabilities, label, res.confidence_score)
            outcomes[claim.claim_id] = VerificationOutcome(
                claim_id=claim.claim_id,
                label=label,
                probabilities=probs,
                confidence=conf,
                provider_name=self.provider_name,
                model_id=res.model_id or batch.model_id,
                layer_used="layer3_semantic",
                explanation=res.reasoning or "",
            )
        return outcomes


class DeterministicOnlyVerifier:
    provider_name = "deterministic_only"

    async def verify_batch(
        self, *, snapshot: str, claims: Sequence[VerificationClaim]
    ) -> dict[str, VerificationOutcome]:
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
