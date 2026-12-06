from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError

from app.clients.chat_llm.base import InvalidProviderOutput, ProviderTimeout, ProviderUnavailable
from app.core.config import settings


class OllamaProvider:
    name = "ollama"

    def __init__(
        self,
        *,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
        keep_alive: str | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = (base_url or settings.OLLAMA_BASE_URL).rstrip("/")
        self.model = model or settings.OLLAMA_MODEL
        self.timeout = timeout or settings.CHAT_LLM_TIMEOUT_S
        self.keep_alive = keep_alive if keep_alive is not None else settings.OLLAMA_KEEP_ALIVE
        self.client = client

    async def warmup(self, *, timeout: float = 120.0) -> bool:
        """Load the model into memory without blocking startup."""
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": "hi"}],
            "stream": False,
            "keep_alive": self.keep_alive,
            "options": {"num_predict": 1},
        }
        try:
            if self.client:
                response = await self.client.post(
                    f"{self.base_url}/api/chat", json=payload, timeout=timeout
                )
            else:
                async with httpx.AsyncClient(timeout=timeout) as client:
                    response = await client.post(f"{self.base_url}/api/chat", json=payload)
            response.raise_for_status()
            return True
        except (httpx.HTTPError, ValueError):
            return False

    async def parse(self, messages: Sequence[dict[str, str]], schema: type[BaseModel]) -> BaseModel:
        payload = {
            "model": self.model,
            "messages": list(messages),
            "stream": False,
            "format": schema.model_json_schema(),
            "keep_alive": self.keep_alive,
            "options": {"temperature": 0, "num_predict": 256},
        }
        try:
            if self.client:
                response = await self.client.post(
                    f"{self.base_url}/api/chat", json=payload, timeout=self.timeout
                )
            else:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    response = await client.post(f"{self.base_url}/api/chat", json=payload)
            response.raise_for_status()
            envelope: Any = response.json()
            raw = envelope.get("message", {}).get("content") if isinstance(envelope, dict) else None
        except httpx.TimeoutException as exc:
            raise ProviderTimeout("Ollama request timed out") from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderUnavailable("Ollama is unavailable") from exc
        try:
            if not isinstance(raw, str):
                raise ValueError("Missing content")
            return schema.model_validate(json.loads(raw))
        except (ValueError, ValidationError, TypeError) as exc:
            raise InvalidProviderOutput("Ollama returned invalid structured output") from exc
