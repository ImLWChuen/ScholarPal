"""
Jev Client (TypeSafe AI System One API) for scholarship evidence verification.

Uses TypeSafe's first-party System One Choice primitive (`POST https://api.typesafe.ai/v1/systemone`)
to evaluate whether crawled public scholarship text supports extracted requirements.

Non-negotiable rules:
- Rule 3: Jev results assist the administrator and NEVER auto-publish records.
- Privacy: Only public crawled scholarship text and structured criteria are sent;
  zero student profile or PII data is ever included.
- Explanations: Strict template-based explanations only (no freeform LLM prose).
"""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Mapping, Sequence
from typing import Any

import httpx
from pydantic import BaseModel, Field

from app.core.circuit_breaker import AsyncCircuitBreaker, CircuitOpenError, jev_circuit_breaker
from app.core.config import settings
from app.domain.shared_enums import EvidenceLabel

logger = logging.getLogger(__name__)

DEFAULT_SYSTEM_ONE_URL = "https://api.typesafe.ai/v1/systemone"
_CHOICE_CRITERIA: tuple[dict[str, str], ...] = (
    {
        "value": "supported",
        "description": (
            "The source text explicitly supports the extracted requirement and threshold "
            "for the stated programme and study level."
        ),
    },
    {
        "value": "contradicted",
        "description": (
            "The source text explicitly contradicts the extracted requirement with a different "
            "value, threshold, scope, or exclusion."
        ),
    },
    {
        "value": "unclear",
        "description": (
            "The source text does not state enough information, is ambiguous, or lacks the "
            "qualifier needed to confirm or contradict the claim."
        ),
    },
)


class JevClientError(RuntimeError):
    """Raised on invalid System One response or protocol errors."""


class JevUnavailableError(JevClientError):
    """Raised when TypeSafe System One is unconfigured, rate-limited, timed out, or circuit-open."""


class JevChoiceOption(str):
    SUPPORTED = "supported"
    CONTRADICTED = "contradicted"
    UNCLEAR = "unclear"
    INSUFFICIENT_EVIDENCE = UNCLEAR


def normalize_evidence_label(raw: str | EvidenceLabel) -> EvidenceLabel:
    token = raw.value if isinstance(raw, EvidenceLabel) else str(raw)
    cleaned = token.strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "refuted": "contradicted",
        "not_supported": "contradicted",
        "contradicts": "contradicted",
        "supports": "supported",
        "entailed": "supported",
        "insufficient_evidence": "unclear",
        "neutral": "unclear",
        "ambiguous": "unclear",
        "unknown": "unclear",
    }
    return EvidenceLabel(aliases.get(cleaned, cleaned))


class JevChoiceQuestion(BaseModel):
    """Narrow per-requirement Choice question sent to System One."""

    question_id: str
    instructions: str
    claim_summary: str = ""
    criteria: list[dict[str, str]] = Field(
        default_factory=lambda: [dict(c) for c in _CHOICE_CRITERIA]
    )


class JevVerificationResult(BaseModel):
    """Parsed choice verdict, probability distribution, confidence, and returned versioned model."""

    question_id: str | None = None
    verdict: str  # supported | contradicted | unclear
    confidence_score: float = Field(ge=0.0, le=1.0)
    probabilities: dict[str, float] = Field(default_factory=dict)
    model_id: str | None = None
    supporting_quote: str | None = None
    reasoning: str | None = None  # Strictly template-rendered explanation


class JevBatchVerificationResult(BaseModel):
    """Batch response from a single System One call over shared `state` source text."""

    model_id: str
    results: dict[str, JevVerificationResult]


def _normalize_probabilities(
    raw_probs: Mapping[str, Any] | None,
    verdict: EvidenceLabel,
    confidence: float,
) -> tuple[dict[str, float], float]:
    weights: dict[str, float] = {"supported": 0.0, "contradicted": 0.0, "unclear": 0.0}
    if isinstance(raw_probs, Mapping):
        for k, v in raw_probs.items():
            try:
                num = float(v)
                label = normalize_evidence_label(str(k))
            except (TypeError, ValueError):
                continue
            if math.isfinite(num) and 0.0 <= num <= 1.0:
                weights[label.value] += num
    total = sum(weights.values())
    if total <= 0.0:
        safe_conf = max(0.0, min(1.0, float(confidence)))
        rem = (1.0 - safe_conf) / 2.0
        weights = {k: (safe_conf if k == verdict.value else rem) for k in weights}
        total = 1.0

    normalized = {k: round(w / total, 4) for k, w in weights.items()}
    largest = max(normalized, key=normalized.__getitem__)
    normalized[largest] = round(normalized[largest] + (1.0 - sum(normalized.values())), 4)
    final_conf = (
        max(0.0, min(1.0, float(confidence)))
        if math.isfinite(confidence) and 0.0 <= confidence <= 1.0
        else normalized[verdict.value]
    )
    return normalized, round(final_conf, 4)


def format_template_explanation(
    *,
    verdict: EvidenceLabel,
    confidence: float,
    model_id: str,
    claim_summary: str = "",
) -> str:
    """Deterministic template explanation (never asks Jev for freeform prose)."""
    pct = round(confidence * 100)
    subject = f" for {claim_summary}" if claim_summary else ""
    if verdict == EvidenceLabel.SUPPORTED:
        return (
            f"TypeSafe System One ({model_id}) marked this claim supported "
            f"({pct}% confidence){subject}."
        )
    if verdict == EvidenceLabel.CONTRADICTED:
        return (
            f"TypeSafe System One ({model_id}) flagged a potential contradiction "
            f"({pct}% confidence){subject}; administrator verification required."
        )
    return (
        f"TypeSafe System One ({model_id}) marked evidence unclear "
        f"({pct}% confidence){subject}; administrator review required."
    )


class JevClient:
    """Async HTTP client for TypeSafe AI's System One Choice API."""

    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str | None = None,
        model: str | None = None,
        timeout_seconds: float | None = None,
        max_retries: int = 2,
        http_client: httpx.AsyncClient | None = None,
        circuit_breaker: AsyncCircuitBreaker | None = None,
    ) -> None:
        self.api_key = api_key if api_key is not None else settings.resolved_typesafe_api_key
        self.base_url = (
            base_url or settings.TYPESAFE_SYSTEM_ONE_URL or DEFAULT_SYSTEM_ONE_URL
        ).strip()
        self.model = (model or settings.TYPESAFE_SYSTEM_ONE_MODEL or "system-one").strip()
        self.timeout_seconds = timeout_seconds or settings.TYPESAFE_TIMEOUT_SECONDS
        self.max_retries = max(0, max_retries)
        self._external_client = http_client is not None
        self._client: httpx.AsyncClient | None = http_client
        self._circuit_breaker = circuit_breaker or jev_circuit_breaker

    def _get_http_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(
                    connect=min(10.0, self.timeout_seconds),
                    read=self.timeout_seconds,
                    write=10.0,
                    pool=10.0,
                ),
                headers={"User-Agent": "ScholarPal-EvidenceVerifier/1.0"},
            )
            self._external_client = False
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and not self._external_client and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    def _ensure_ready(self) -> str:
        key = (self.api_key or "").strip()
        if not key or key.lower() in {
            "your-typesafe-ai-jev-key-here",
            "your-typesafe-api-key-here",
        }:
            raise JevUnavailableError("TYPESAFE_API_KEY is not configured.")
        try:
            self._circuit_breaker.check()
        except CircuitOpenError as exc:
            raise JevUnavailableError(str(exc)) from exc
        return key

    async def verify_evidence_batch(
        self,
        *,
        state: str,
        questions: Sequence[JevChoiceQuestion],
    ) -> JevBatchVerificationResult:
        """
        Submit a batch of narrow Choice questions against one shared `state` source text
        to `POST https://api.typesafe.ai/v1/systemone`.
        """
        if not questions:
            return JevBatchVerificationResult(model_id=self.model, results={})

        api_key = self._ensure_ready()
        payload = {
            "state": state,
            "model": self.model,
            "questions": [
                {
                    "id": q.question_id,
                    "type": "choice",
                    "instructions": q.instructions,
                    "criteria": q.criteria,
                }
                for q in questions
            ],
        }
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

        client = self._get_http_client()
        last_error: Exception | None = None
        data: dict[str, Any] | None = None

        for attempt in range(self.max_retries + 1):
            try:
                response = await client.post(self.base_url, json=payload, headers=headers)
                if response.status_code in {429, 500, 502, 503, 504}:
                    last_error = JevUnavailableError(
                        f"TypeSafe System One returned HTTP {response.status_code}."
                    )
                    self._circuit_breaker.record_failure()
                    if attempt < self.max_retries:
                        await asyncio.sleep(min(0.25 * (2**attempt), 2.0))
                        continue
                    raise last_error
                if response.status_code in {401, 403}:
                    self._circuit_breaker.record_failure()
                    raise JevUnavailableError(
                        f"TypeSafe System One authentication failed (HTTP {response.status_code})."
                    )
                if response.status_code >= 400:
                    raise JevClientError(
                        f"TypeSafe System One rejected request (HTTP {response.status_code})."
                    )

                body = response.json()
                if not isinstance(body, dict):
                    raise JevClientError("TypeSafe System One returned a non-object JSON payload.")
                data = body
                self._circuit_breaker.record_success()
                break
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                last_error = JevUnavailableError(f"TypeSafe System One transport failure: {exc}")
                self._circuit_breaker.record_failure()
                if attempt < self.max_retries:
                    await asyncio.sleep(min(0.25 * (2**attempt), 2.0))
                    continue
                raise last_error from exc
            except JevClientError:
                raise
            except ValueError as exc:
                raise JevClientError(f"TypeSafe System One returned invalid JSON: {exc}") from exc

        if data is None:
            raise last_error or JevUnavailableError(
                "TypeSafe System One did not return a response."
            )

        returned_model = str(data.get("model") or self.model).strip()
        raw_items = data.get("answers")
        if raw_items is None:
            raw_items = data.get("results")
        if raw_items is None:
            raw_items = data.get("responses")
        if not isinstance(raw_items, list) or len(raw_items) != len(questions):
            raise JevClientError(
                "TypeSafe System One response count did not match submitted questions."
            )

        q_by_id = {q.question_id: q for q in questions}
        parsed_results: dict[str, JevVerificationResult] = {}
        for idx, raw_item in enumerate(raw_items):
            if not isinstance(raw_item, dict):
                raise JevClientError("TypeSafe System One answer entry is not an object.")
            qid = str(
                raw_item.get("id") or raw_item.get("question_id") or questions[idx].question_id
            )
            if qid not in q_by_id:
                raise JevClientError(f"Unexpected question id '{qid}' from TypeSafe System One.")

            raw_choice = raw_item.get("choice") or raw_item.get("verdict")
            if not raw_choice:
                raise JevClientError(f"Missing choice for question '{qid}'.")
            verdict = normalize_evidence_label(str(raw_choice))

            raw_conf = raw_item.get("confidence", 0.0)
            try:
                conf_float = float(raw_conf)
            except (TypeError, ValueError):
                conf_float = 0.0

            probs, final_conf = _normalize_probabilities(
                raw_item.get("probabilities"), verdict, conf_float
            )
            explanation = format_template_explanation(
                verdict=verdict,
                confidence=final_conf,
                model_id=returned_model,
                claim_summary=q_by_id[qid].claim_summary,
            )
            parsed_results[qid] = JevVerificationResult(
                question_id=qid,
                verdict=verdict.value,
                confidence_score=final_conf,
                probabilities=probs,
                model_id=returned_model,
                supporting_quote=None,
                reasoning=explanation,
            )

        logger.info(
            "TypeSafe System One verified %d claim(s) using model '%s'",
            len(parsed_results),
            returned_model,
        )
        return JevBatchVerificationResult(model_id=returned_model, results=parsed_results)

    async def verify_evidence(
        self,
        claim: str,
        source_evidence: str,
        choices: list[str] | None = None,
    ) -> JevVerificationResult:
        """
        Verify a single extracted factual claim against crawled source text via
        TypeSafe System One Choice primitive.
        """
        criteria = (
            [
                {
                    "value": normalize_evidence_label(c).value,
                    "description": next(
                        (
                            item["description"]
                            for item in _CHOICE_CRITERIA
                            if item["value"] == normalize_evidence_label(c).value
                        ),
                        f"Select '{c}' if supported by the source text.",
                    ),
                }
                for c in choices
            ]
            if choices
            else [dict(c) for c in _CHOICE_CRITERIA]
        )
        question = JevChoiceQuestion(
            question_id="single_claim",
            instructions=(
                "Evaluate whether the scholarship source text supports, contradicts, "
                f"or is unclear about this extracted requirement claim: {claim}"
            ),
            claim_summary=claim[:160],
            criteria=criteria,
        )
        batch = await self.verify_evidence_batch(state=source_evidence, questions=[question])
        return batch.results["single_claim"]


_shared_jev_client: JevClient | None = None


def get_shared_jev_client() -> JevClient:
    """Return one long-lived JevClient reusing its underlying httpx.AsyncClient."""
    global _shared_jev_client
    if _shared_jev_client is None:
        _shared_jev_client = JevClient()
    return _shared_jev_client


async def close_shared_jev_client() -> None:
    """Gracefully close the shared long-lived httpx.AsyncClient on application shutdown."""
    global _shared_jev_client
    if _shared_jev_client is not None:
        await _shared_jev_client.aclose()
        _shared_jev_client = None
