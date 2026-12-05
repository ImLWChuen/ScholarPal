from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError

from app.clients.chat_llm.base import InvalidProviderOutput, ProviderTimeout, ProviderUnavailable
from app.core.config import settings


class GeminiProvider:
    name = "gemini"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.api_key = api_key if api_key is not None else settings.GEMINI_API_KEY
        self.model = model or settings.GEMINI_MODEL
        self.timeout = timeout or settings.CHAT_LLM_TIMEOUT_S
        self.client = client

    async def parse(self, messages: Sequence[dict[str, str]], schema: type[BaseModel]) -> BaseModel:
        if not settings.CHAT_ALLOW_EXTERNAL_LLM or not self.api_key:
            raise ProviderUnavailable("External chat provider is disabled")
        system_text = "\n".join(
            message["content"] for message in messages if message["role"] == "system"
        )
        contents = [
            {
                "role": "user" if message["role"] == "user" else "model",
                "parts": [{"text": message["content"]}],
            }
            for message in messages
            if message["role"] != "system"
        ]
        payload = {
            "contents": contents,
            "systemInstruction": {"parts": [{"text": system_text}]},
            "generationConfig": {
                "temperature": 0,
                "maxOutputTokens": 256,
                "responseMimeType": "application/json",
                "responseJsonSchema": schema.model_json_schema(),
            },
        }
        endpoint = (
            f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        )
        try:
            if self.client:
                response = await self.client.post(
                    endpoint,
                    json=payload,
                    headers={"x-goog-api-key": self.api_key},
                    timeout=self.timeout,
                )
            else:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    response = await client.post(
                        endpoint, json=payload, headers={"x-goog-api-key": self.api_key}
                    )
            response.raise_for_status()
            envelope: Any = response.json()
            raw = envelope["candidates"][0]["content"]["parts"][0]["text"]
        except httpx.TimeoutException as exc:
            raise ProviderTimeout("Gemini request timed out") from exc
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as exc:
            raise ProviderUnavailable("Gemini is unavailable") from exc
        try:
            return schema.model_validate(json.loads(raw))
        except (ValueError, ValidationError, TypeError) as exc:
            raise InvalidProviderOutput("Gemini returned invalid structured output") from exc
