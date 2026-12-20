"""
LLM Client Interface for structured extraction from crawled scholarship documents.
Note: In accordance with Non-negotiable Rule 1, LLM output is strictly confined to extraction
and parsing, and is NEVER used to evaluate student eligibility.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from contextlib import asynccontextmanager
from typing import Any, TypeVar

import httpx
from google import genai
from pydantic import BaseModel

from app.core.config import settings

T = TypeVar("T", bound=BaseModel)

_PLACEHOLDER_LLM_KEY = "your-llm-api-key-here"
_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL | re.IGNORECASE)
_SYSTEM_INSTRUCTION = (
    "Extract structured Malaysian scholarship metadata strictly from the provided source text. "
    "Never invent missing values: keep absent closing dates as deadline=null and never fabricate "
    "calendar years or cutoffs. "
    "Handle recurring or annual application cycles explicitly when no calendar year or exact "
    "closing date is published: set application_cycle to a concise recurring summary "
    '(for example, "Annual: March/April (Foundation/A-Level), June (Undergraduate)"), '
    'set deadline to null, set cycle_status to "RECURRING_NO_EXACT_DATE", and populate '
    "cycle_windows per study level where stated. "
    'Use cycle_status "EXPLICIT" when an exact year or intake session (e.g., "2027" or '
    '"2026/2027") is stated, "CLOSED" when only a closed intake is mentioned, and "UNSPECIFIED" '
    "when no schedule is mentioned at all. "
    "NEVER short-circuit or return empty requirements, coverage, or required_documents just "
    "because deadline or an explicit calendar year is missing: always extract all stated study "
    "levels (Pre-University/Foundation, Undergraduate, Postgraduate Master's/PhD), nationality, "
    "age caps, CGPA/SPM/STPM/IB/A-Level thresholds, work experience requirements, coverage "
    "(including bond_required, bond_years, bond_summary), study_destinations, "
    "approved_universities, field_restrictions (eligible_fields, excluded_fields, "
    "excluded_applies_to_levels, exception_note), required_documents, and extraction_warnings. "
    "CRITICAL: Tag tier-specific requirements, required_documents, and ambiguous_conditions with "
    'study_level_scope (e.g. ["Pre-University"], ["Undergraduate"], or ["Postgraduate"]) based '
    "on the section heading they appear under, and leave study_level_scope as null for global "
    "rules applying to all levels. "
    "Translate only explicit conditions into deterministic requirements using allowed types and "
    "operators (eq, gte, lte, lt, gt, in, contains) with a full verbatim sentence or bullet line "
    "copied from the source text in source_excerpt (include the nearest study-level heading "
    "when a similar threshold appears under multiple tiers so quotes remain uniquely locatable). "
    "Preserve qualitative, multi-pathway, or thresholdless conditions in ambiguous_conditions "
    "without fabricating numeric cutoffs. "
    "When the input contains <<<SOURCE_DOC id=\"...\" type=\"...\" url=\"...\">>> sections, "
    "set source_doc_id on every extracted requirement and required_document to the exact id of "
    "the originating section. "
    "CRITICAL FAQ GUARDRAIL: Inside faq_html or tc_html sections, ONLY extract rules that "
    "explicitly reference the target programme (by title or programme key) OR state a universal "
    "provider-wide policy (such as general service bond rules, Malaysian citizenship, or general "
    "application procedures). Ignore FAQ entries clearly belonging to sibling programmes. "
    "PRECEDENCE & CONFLICTS: Apply source precedence pdf_attachment / tc_html > main_html > "
    "faq_html, deduplicating identical requirements across documents. If two different source "
    "documents state conflicting values for the same requirement (type and study_level_scope), "
    "retain the higher-precedence value and emit an extraction_warnings entry with "
    'code="CROSS_SOURCE_CONFLICT", severity="error", field=<requirement_type>, and both '
    "verbatim quotes, values, and source URLs."
)


class LLMExtractionError(RuntimeError):
    """Raised when structured extraction fails or returns invalid schema output."""


class LLMConfigurationError(LLMExtractionError):
    """Raised when required LLM credentials or configuration are missing."""


def _strip_json_fences(raw_text: str) -> str:
    stripped = raw_text.strip()
    match = _CODE_FENCE_RE.match(stripped)
    return match.group(1).strip() if match else stripped


def _extract_candidate_text(response_json: Any) -> str:
    if not isinstance(response_json, Mapping):
        raise LLMExtractionError("LLM response envelope must be a JSON object.")
    candidates = response_json.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raise LLMExtractionError("LLM response contained no candidates.")
    first = candidates[0] if isinstance(candidates[0], dict) else {}
    content = first.get("content") if isinstance(first.get("content"), dict) else {}
    parts = content.get("parts")
    if not isinstance(parts, list):
        raise LLMExtractionError("LLM candidate response contained no content parts.")
    text_chunks = [
        part["text"]
        for part in parts
        if isinstance(part, dict) and isinstance(part.get("text"), str) and part["text"].strip()
    ]
    if not text_chunks:
        raise LLMExtractionError("LLM response parts contained no text output.")
    return "\n".join(text_chunks)


class LLMClient:
    """Async client calling Gemini structured JSON generation and validating with Pydantic v2."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        *,
        base_url: str | None = None,
        timeout_seconds: float | None = None,
        http_client: httpx.AsyncClient | None = None,
        genai_client: Any | None = None,
        max_retries: int | None = None,
        ollama_fallback_enabled: bool | None = None,
        ollama_base_url: str | None = None,
        ollama_model: str | None = None,
        ollama_http_client: httpx.AsyncClient | None = None,
    ) -> None:
        key = api_key
        if key is None:
            key = (settings.LLM_API_KEY or "").strip()
            if not key or key == _PLACEHOLDER_LLM_KEY:
                key = settings.resolved_gemini_api_key
        self.api_key = (key or "").strip()
        if self.api_key == _PLACEHOLDER_LLM_KEY:
            self.api_key = ""
        self.model = model or settings.LLM_MODEL
        self.base_url = (base_url or settings.LLM_API_BASE_URL).rstrip("/")
        self.timeout_seconds = (
            timeout_seconds if timeout_seconds is not None else settings.LLM_TIMEOUT_SECONDS
        )
        self._http_client = http_client
        self._genai_client = genai_client
        self._rest = http_client is not None or (
            genai_client is None and self.base_url != settings.LLM_API_BASE_URL.rstrip("/")
        )
        self.max_retries = settings.LLM_MAX_RETRIES if max_retries is None else max_retries
        if not 0 <= self.max_retries <= 5:
            raise ValueError("max_retries must be between 0 and 5")
        self.ollama_fallback_enabled = (
            settings.LLM_OLLAMA_FALLBACK_ENABLED
            if ollama_fallback_enabled is None
            else ollama_fallback_enabled
        )
        self.ollama_base_url = (ollama_base_url or settings.OLLAMA_BASE_URL).rstrip("/")
        self.ollama_model = ollama_model or settings.OLLAMA_MODEL
        self._ollama_http_client = ollama_http_client

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key or self._genai_client is not None or self.ollama_fallback_enabled)

    @asynccontextmanager
    async def _client_session(self, injected):
        if injected is not None:
            yield injected
            return
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            yield client

    def _build_request_payload(
        self,
        raw_html_or_text: str,
        response_schema: type[T],
    ) -> dict[str, Any]:
        return {
            "systemInstruction": {"parts": [{"text": _SYSTEM_INSTRUCTION}]},
            "contents": [{"role": "user", "parts": [{"text": raw_html_or_text}]}],
            "generationConfig": {
                "temperature": 0.0,
                "responseMimeType": "application/json",
                "responseJsonSchema": response_schema.model_json_schema(),
            },
        }

    async def extract_structured(self, raw_html_or_text: str, response_schema: type[T]) -> T:
        """
        Call the configured LLM API with structured JSON schema enforcement and
        validate the returned payload against `response_schema`.
        """
        if not raw_html_or_text or not raw_html_or_text.strip():
            raise LLMExtractionError("Cannot extract structured data from empty input text.")
        if not self.is_configured:
            raise LLMConfigurationError("LLM_API_KEY is not configured for structured extraction.")
        if self.api_key or self._genai_client is not None:
            try:
                return await self._extract_with(
                    self._gemini_text, raw_html_or_text, response_schema
                )
            except LLMExtractionError:
                if not self.ollama_fallback_enabled:
                    raise
        return await self._extract_with(self._ollama_text, raw_html_or_text, response_schema)

    async def _gemini_text(self, prompt, schema):
        if self._rest:
            async with self._client_session(self._http_client) as client:
                response = await client.post(
                    f"{self.base_url}/models/{self.model}:generateContent",
                    json=self._build_request_payload(prompt, schema),
                    headers={"x-goog-api-key": self.api_key},
                )
                response.raise_for_status()
                return _extract_candidate_text(response.json())
        args = {
            "model": self.model,
            "contents": prompt,
            "config": {
                "system_instruction": _SYSTEM_INSTRUCTION,
                "temperature": 0.0,
                "response_mime_type": "application/json",
                "response_schema": schema,
            },
        }
        try:
            if self._genai_client is not None:
                response = await self._genai_client.aio.models.generate_content(**args)
            else:
                async with genai.Client(
                    api_key=self.api_key, http_options={"timeout": int(self.timeout_seconds * 1000)}
                ).aio as client:
                    response = await client.models.generate_content(**args)
            return response.text
        except Exception as exc:
            raise LLMExtractionError("Gemini structured extraction request failed.") from exc

    async def _ollama_text(self, prompt, schema):
        async with self._client_session(self._ollama_http_client) as client:
            response = await client.post(
                f"{self.ollama_base_url}/api/chat",
                json={
                    "model": self.ollama_model,
                    "stream": False,
                    "options": {"temperature": 0},
                    "format": schema.model_json_schema(),
                    "messages": [
                        {"role": "system", "content": _SYSTEM_INSTRUCTION},
                        {"role": "user", "content": prompt},
                    ],
                },
            )
            response.raise_for_status()
            data = response.json()
            message = data.get("message") if isinstance(data, dict) else None
            return message.get("content") if isinstance(message, dict) else None

    async def _extract_with(self, generate, source: str, schema: type[T]) -> T:
        from app.services.source_excerpt import locate_excerpt

        prompt = source
        for attempt in range(self.max_retries + 1):
            try:
                raw = await generate(prompt, schema)
                if not isinstance(raw, str) or not raw.strip():
                    raise LLMExtractionError("LLM response contained no text output.")
                result = schema.model_validate(json.loads(_strip_json_fences(raw)))
            except httpx.HTTPError as exc:
                raise LLMExtractionError("LLM API request failed.") from exc
            except (ValueError, LLMExtractionError) as exc:
                feedback = str(exc)
                if attempt == self.max_retries:
                    raise LLMExtractionError(feedback) from exc
            else:
                if attempt == self.max_retries:
                    return result
                missing = [
                    req.source_excerpt
                    for req in getattr(result, "requirements", [])
                    if req.source_excerpt
                    and locate_excerpt(source, req.source_excerpt)["status"] == "not_found"
                ]
                if not missing:
                    return result
                feedback = f"Copy exact verbatim substrings for these unlocated excerpts: {missing}"
            prompt = f"{source}\n\nCorrect the previous extraction: {feedback}"
