import asyncio
import math

from .base import EvidenceVerifierError, EvidenceVerifierUnavailableError, Judgment

_LABELS = {"entailment": "supported", "contradiction": "contradicted", "neutral": "unclear"}


class LocalNLIVerifier:
    provider_name = "local_nli"

    def __init__(self, temperature: float = 1.0, score_fn=None):
        if not math.isfinite(temperature) or temperature <= 0:
            raise ValueError("Temperature must be finite and positive")
        self.temperature = temperature
        self.score_fn = score_fn

    def _load(self):
        try:
            import torch
            from transformers import AutoModelForSequenceClassification, AutoTokenizer

            name = "MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7"
            tokenizer = AutoTokenizer.from_pretrained(name, local_files_only=True)
            model = AutoModelForSequenceClassification.from_pretrained(name, local_files_only=True)
            model.eval()
        except (ImportError, OSError, RuntimeError) as exc:
            raise EvidenceVerifierUnavailableError(
                "Local NLI packages or model unavailable"
            ) from exc

        def score(premise, hypothesis):
            inputs = tokenizer(premise, hypothesis, return_tensors="pt", truncation="only_first")
            with torch.inference_mode():
                logits = model(**inputs).logits[0].tolist()
            return {model.config.id2label[i].lower(): v for i, v in enumerate(logits)}

        return score

    def _verify(self, snapshot, claims):
        if self.score_fn is None:
            self.score_fn = self._load()
        outcomes = {}
        for claim in claims:
            hypothesis = (
                f"For {claim.programme_scope or 'this programme'}, "
                f"{claim.req_type} {claim.operator} {claim.value}. "
                f"{claim.contextual_claim or ''}"
            )
            logits = self.score_fn(claim.source_excerpt or snapshot, hypothesis)
            if set(logits) != set(_LABELS) or not all(map(math.isfinite, logits.values())):
                raise ValueError("Invalid NLI logits")
            peak = max(logits.values())
            weights = {
                _LABELS[k]: math.exp((v - peak) / self.temperature) for k, v in logits.items()
            }
            total = sum(weights.values())
            probs = {k: v / total for k, v in weights.items()}
            label = max(probs, key=probs.get)
            outcomes[claim.claim_id] = Judgment(
                claim_id=claim.claim_id, label=label, probabilities=probs, confidence=probs[label]
            ).outcome(self.provider_name)
        return outcomes

    async def verify_batch(self, *, snapshot, claims):
        try:
            return await asyncio.to_thread(self._verify, snapshot, claims)
        except EvidenceVerifierError:
            raise
        except Exception as exc:
            raise EvidenceVerifierError("Local NLI inference failed") from exc
