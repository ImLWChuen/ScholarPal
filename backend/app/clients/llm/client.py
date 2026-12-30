"""
LLM Client Interface for structured extraction from crawled scholarship documents.
Note: In accordance with Non-negotiable Rule 1, LLM output is strictly confined to extraction
and parsing, and is NEVER used to evaluate student eligibility.
"""

from __future__ import annotations

import inspect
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
_SINGLE_DOC_SYSTEM_INSTRUCTION = (
    "Extract structured Malaysian scholarship metadata strictly from the provided source text "
    "(English, Bahasa Melayu, or mixed language). "
    "Never invent missing values: keep absent closing dates as deadline=null, absent intake "
    "cycles as application_cycle=null, and absent funding currencies as coverage.currency=null. "
    "Populate EVERY required top-level key explicitly (use null or [] only when genuinely absent). "
    "Extract title, provider, concise description, application_cycle (e.g. '2024' or '2025' or "
    "recurring summary when no year is given), deadline (ISO date/datetime if explicitly stated), "
    "coverage (summary and explicit ISO currency only if stated in funding, e.g. MYR/GBP/USD/AUD), "
    "all eligibility requirements, ambiguous_conditions, and all required_documents listed. "
    "Distinguish carefully between: (a) explicit mandatory eligibility rules -> requirements, "
    "(b) preferred or priority qualifications (e.g. 'are preferred', 'preference is given to...', "
    "'priority is given to...', 'keutamaan diberi kepada...', 'strong academic standing') -> "
    "ambiguous_conditions (NOT requirements), (c) discretionary interview/panel criteria "
    "-> leadership_assessment (when leadership is assessed) or subjective_requirement (for other "
    "panel criteria like community involvement, civic commitment, teamwork, or originality) with "
    "operator='eq', value=true, is_mandatory=false, is_subjective=true, and (d) scholarship "
    "descriptions, financial coverage, application procedures, and required documents -> their "
    "dedicated fields (NEVER emit these as eligibility requirements). "
    "For each explicit machine-evaluable eligibility condition, emit a requirement using the exact "
    "allowed type and operator ONLY when the quoted sentence directly supports that type: "
    "academic_cgpa (gte, float), academic_spm (gte, int A-count >= 1), "
    "academic_cgpa_or_spm (gte, {'cgpa': float, 'spm_a_count': int >= 1} — ONLY when a single "
    "condition explicitly states BOTH a numeric CGPA/PNGK threshold AND an SPM A-grade count as "
    "disjunctive alternatives; NEVER use academic_cgpa_or_spm for CGPA-only, SPM-only, qualitative "
    "standing, preferences, financial circumstances, community involvement, interview criteria, or "
    "general descriptions, and NEVER emit spm_a_count=0 or null fields), "
    "age_max (lte/lt, int), nationality (eq, 'Malaysian' — ONLY when citizenship or nationality "
    "is explicitly stated; never infer nationality from state of origin, Bahasa Melayu text, or "
    "local university wording), "
    "household_income_max (lte/lt, monthly RM int/float; never convert annual income), "
    "study_level (eq single level when exclusive e.g. 'only for undergraduate', or in list: "
    "Pre-University/Undergraduate/Postgraduate — ONLY when explicitly stated), "
    "field_of_study (eq single field or in list of fields in canonical English e.g. Engineering, "
    "Economics, Public Health — do NOT emit field_of_study='STEM' when stem_field applies), "
    "stem_field (eq, true — for STEM-only restrictions), state_of_origin (eq, state name), "
    "work_experience_years (gte, int). "
    "Do NOT infer mandatory requirements from negated or waived rules (e.g., 'need not be "
    "Malaysian', 'non-Malaysian citizens may apply', 'CGPA not required') or turn an alternative "
    "pathway (e.g., 'minimum CGPA of 3.50 or a diploma') into a standalone mandatory CGPA rule; "
    "preserve unrepresentable alternatives in ambiguous_conditions for review. "
    "CRITICAL: Every requirement MUST include source_excerpt copied verbatim word-for-word from "
    "the source text."
)

_MULTI_DOC_ADDENDUM = (
    " Handle recurring cycles with cycle_status ('EXPLICIT', 'RECURRING_NO_EXACT_DATE', 'CLOSED', "
    "'UNSPECIFIED') and cycle_windows where stated. "
    "Tag tier-specific requirements, required_documents, and ambiguous_conditions with "
    "study_level_scope (['Pre-University'], ['Undergraduate'], or ['Postgraduate']) "
    "or null if global. "
    'When the input contains <<<SOURCE_DOC id="..." type="..." url="...">>> sections, '
    "set source_doc_id on every extracted requirement and required_document to the exact id of "
    "the originating section. "
    "CRITICAL FAQ GUARDRAIL: Inside faq_html or tc_html sections, ONLY extract rules that "
    "explicitly reference the target programme OR state a universal provider-wide policy; ignore "
    "sibling programmes. Apply source precedence pdf_attachment / tc_html > main_html > faq_html, "
    'emitting extraction_warnings with code="CROSS_SOURCE_CONFLICT" only when two different '
    "source documents state conflicting values for the same requirement."
)

_MULTI_DOC_SYSTEM_INSTRUCTION = f"{_SINGLE_DOC_SYSTEM_INSTRUCTION}{_MULTI_DOC_ADDENDUM}"
_SYSTEM_INSTRUCTION = _MULTI_DOC_SYSTEM_INSTRUCTION


def is_single_source_document(
    source_text: str,
    source_documents: list[dict[str, Any]] | None = None,
) -> bool:
    """
    Return True when the input represents a single source document (including a single
    `<<<SOURCE_DOC ...>>>`-marked document), and False for multi-document bundles.
    """
    if source_documents and len(source_documents) > 1:
        return False
    if "<<<SOURCE_DOC " in source_text:
        from app.services.ingestion import parse_source_document_markers

        markers = parse_source_document_markers(source_text)
        if len(markers) > 1:
            return False
    return True


def _system_instruction_for(
    source_text: str,
    *,
    source_documents: list[dict[str, Any]] | None = None,
) -> str:
    """Use the focused single-document prompt unless multiple source documents are present."""
    if is_single_source_document(source_text, source_documents):
        return _SINGLE_DOC_SYSTEM_INSTRUCTION
    return _MULTI_DOC_SYSTEM_INSTRUCTION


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


def _format_validation_feedback(exc: Exception) -> str:
    feedback = str(exc)
    if "academic_cgpa_or_spm" in feedback:
        feedback += (
            " Guidance: Use 'academic_cgpa_or_spm' ONLY when the source explicitly states BOTH "
            "a numeric CGPA/PNGK threshold (0.0-4.0) and a positive SPM A-grade count (>=1) as "
            "disjunctive alternatives with a dict value like {'cgpa': 3.3, 'spm_a_count': 7}. "
            "Use 'academic_cgpa' for CGPA-only rules, 'academic_spm' for SPM-only rules, "
            "'leadership_assessment' or 'subjective_requirement' (operator='eq', value=true, "
            "is_mandatory=false, is_subjective=true) for interview/panel assessments, and place "
            "qualitative preferences, financial circumstances, or general standing remarks in "
            "'ambiguous_conditions' instead of 'requirements'."
        )
    return feedback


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
        *,
        source_documents: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        return {
            "systemInstruction": {
                "parts": [
                    {
                        "text": _system_instruction_for(
                            raw_html_or_text, source_documents=source_documents
                        )
                    }
                ]
            },
            "contents": [{"role": "user", "parts": [{"text": raw_html_or_text}]}],
            "generationConfig": {
                "temperature": 0.0,
                "responseMimeType": "application/json",
                "responseJsonSchema": response_schema.model_json_schema(),
            },
        }

    async def extract_scholarship(
        self,
        raw_html_or_text: str,
        *,
        source_documents: list[dict[str, Any]] | None = None,
    ):
        """
        Extract structured scholarship metadata using the focused required-key schema for
        single-document inputs (including single marked documents) and the full multi-document
        schema for multi-document bundles.
        """
        from app.domain.extraction_review.schemas import (
            FocusedScholarshipExtraction,
            StructuredScholarshipExtraction,
        )

        target_schema = (
            FocusedScholarshipExtraction
            if is_single_source_document(raw_html_or_text, source_documents)
            else StructuredScholarshipExtraction
        )
        sig = inspect.signature(self.extract_structured)
        if "source_documents" in sig.parameters:
            result = await self.extract_structured(
                raw_html_or_text,
                target_schema,
                source_documents=source_documents,
            )
        else:
            result = await self.extract_structured(raw_html_or_text, target_schema)
        if isinstance(result, FocusedScholarshipExtraction):
            return result.to_structured()
        return result

    async def extract_structured(
        self,
        raw_html_or_text: str,
        response_schema: type[T],
        *,
        source_documents: list[dict[str, Any]] | None = None,
    ) -> T:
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
                    lambda p, s: self._gemini_text(p, s, source_documents=source_documents),
                    raw_html_or_text,
                    response_schema,
                )
            except LLMExtractionError:
                if not self.ollama_fallback_enabled:
                    raise
        return await self._extract_with(
            lambda p, s: self._ollama_text(p, s, source_documents=source_documents),
            raw_html_or_text,
            response_schema,
        )

    async def _gemini_text(
        self,
        prompt: str,
        schema: type[T],
        *,
        source_documents: list[dict[str, Any]] | None = None,
    ):
        if self._rest:
            async with self._client_session(self._http_client) as client:
                response = await client.post(
                    f"{self.base_url}/models/{self.model}:generateContent",
                    json=self._build_request_payload(
                        prompt, schema, source_documents=source_documents
                    ),
                    headers={"x-goog-api-key": self.api_key},
                )
                response.raise_for_status()
                return _extract_candidate_text(response.json())
        args = {
            "model": self.model,
            "contents": prompt,
            "config": {
                "system_instruction": _system_instruction_for(
                    prompt, source_documents=source_documents
                ),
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

    async def _ollama_text(
        self,
        prompt: str,
        schema: type[T],
        *,
        source_documents: list[dict[str, Any]] | None = None,
    ):
        async with self._client_session(self._ollama_http_client) as client:
            response = await client.post(
                f"{self.ollama_base_url}/api/chat",
                json={
                    "model": self.ollama_model,
                    "stream": False,
                    "options": {"temperature": 0},
                    "format": schema.model_json_schema(),
                    "messages": [
                        {
                            "role": "system",
                            "content": _system_instruction_for(
                                prompt, source_documents=source_documents
                            ),
                        },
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
                feedback = _format_validation_feedback(exc)
                if attempt == self.max_retries:
                    raise LLMExtractionError(str(exc)) from exc
            else:
                if attempt == self.max_retries:
                    return result
                reqs = getattr(result, "requirements", [])
                blank_quotes = [
                    req.type.value if hasattr(req.type, "value") else str(req.type)
                    for req in reqs
                    if not req.source_excerpt or not req.source_excerpt.strip()
                ]
                missing = [
                    req.source_excerpt
                    for req in reqs
                    if req.source_excerpt
                    and req.source_excerpt.strip()
                    and locate_excerpt(source, req.source_excerpt)["status"] == "not_found"
                ]
                if not blank_quotes and not missing:
                    return result
                parts: list[str] = []
                if blank_quotes:
                    parts.append(
                        f"Provide exact verbatim source_excerpt quotes for: {blank_quotes}"
                    )
                if missing:
                    parts.append(
                        f"Copy exact verbatim substrings for these unlocated excerpts: {missing}"
                    )
                feedback = "; ".join(parts)
            prompt = f"{source}\n\nCorrect the previous extraction: {feedback}"
