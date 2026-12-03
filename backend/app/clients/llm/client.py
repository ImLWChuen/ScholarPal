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
from pydantic import BaseModel, ValidationError

from app.core.config import settings

T = TypeVar("T", bound=BaseModel)

_PLACEHOLDER_LLM_KEY = "your-llm-api-key-here"
_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL | re.IGNORECASE)
_SYSTEM_INSTRUCTION = (
    "Extract structured Malaysian scholarship metadata strictly from the provided source text. "
    "Never invent missing values: represent absent optional fields such as deadline or "
    "application_cycle as null. Translate only explicit conditions into deterministic "
    "requirements using allowed types and operators (eq, gte, lte, in, contains) with a "
    "verbatim source_excerpt. Preserve qualitative or thresholdless conditions in "
    "ambiguous_conditions without fabricating numeric cutoffs."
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
    ) -> None:
        self.api_key = api_key if api_key is not None else settings.LLM_API_KEY
        self.model = model or settings.LLM_MODEL
        self.base_url = (base_url or settings.LLM_API_BASE_URL).rstrip("/")
        self.timeout_seconds = (
            timeout_seconds if timeout_seconds is not None else settings.LLM_TIMEOUT_SECONDS
        )
        self._http_client = http_client

    @asynccontextmanager
    async def _client_session(self):
        if self._http_client is not None:
            yield self._http_client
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
        if not self.api_key or self.api_key == _PLACEHOLDER_LLM_KEY:
            raise LLMConfigurationError("LLM_API_KEY is not configured for structured extraction.")

        endpoint = f"{self.base_url}/models/{self.model}:generateContent"
        payload = self._build_request_payload(raw_html_or_text, response_schema)
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self.api_key,
        }

        try:
            async with self._client_session() as client:
                response = await client.post(endpoint, json=payload, headers=headers)
                response.raise_for_status()
                response_data = response.json()
        except httpx.HTTPError as exc:
            raise LLMExtractionError(f"LLM API request failed: {exc}") from exc
        except ValueError as exc:
            raise LLMExtractionError(f"LLM API returned invalid JSON envelope: {exc}") from exc

        raw_output = _extract_candidate_text(response_data)
        try:
            parsed_json = json.loads(_strip_json_fences(raw_output))
        except json.JSONDecodeError as exc:
            raise LLMExtractionError(f"LLM output is not valid JSON: {exc}") from exc

        try:
            return response_schema.model_validate(parsed_json)
        except ValidationError as exc:
            raise LLMExtractionError(f"LLM output failed schema validation: {exc}") from exc
