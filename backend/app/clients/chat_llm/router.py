from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel

from app.clients.chat_llm.base import (
    ChatNLUProvider,
    InvalidProviderOutput,
    ProviderBusy,
    ProviderTimeout,
    ProviderUnavailable,
)
from app.clients.chat_llm.gemini import GeminiProvider
from app.clients.chat_llm.ollama import OllamaProvider
from app.core.config import settings


class ProviderRouter:
    def __init__(
        self,
        providers: Sequence[ChatNLUProvider] | None = None,
        *,
        queue_limit: int = 5,
        wait_seconds: float = 8.0,
        clock=time.monotonic,
    ) -> None:
        if providers is None:
            available: dict[str, ChatNLUProvider] = {"ollama": OllamaProvider()}
            if settings.CHAT_ALLOW_EXTERNAL_LLM and settings.GEMINI_API_KEY:
                available["gemini"] = GeminiProvider()
            providers = [
                available[name.strip()]
                for name in settings.CHAT_PROVIDER_ORDER.split(",")
                if name.strip() in available
            ]
        self.providers = list(providers)
        self.queue_limit = queue_limit
        self.wait_seconds = wait_seconds
        self.clock = clock
        self._ollama_semaphore = asyncio.Semaphore(1)
        self._ollama_waiters = 0
        self._failures: dict[str, int] = {}
        self._skip_until: dict[str, float] = {}

    async def parse(self, messages: Sequence[dict[str, str]], schema: type[BaseModel]) -> BaseModel:
        errors: list[Exception] = []
        busy = False
        for provider in self.providers:
            if self._skip_until.get(provider.name, 0) > self.clock():
                continue
            acquired = False
            try:
                if provider.name == "ollama":
                    acquired = await self._acquire_ollama()
                    if not acquired:
                        raise ProviderBusy("Ollama queue is busy")
                for attempt in range(2):
                    try:
                        result = await provider.parse(messages, schema)
                        self._failures[provider.name] = 0
                        self._skip_until.pop(provider.name, None)
                        return result
                    except InvalidProviderOutput:
                        if attempt:
                            raise
                        messages = [
                            *messages,
                            {
                                "role": "user",
                                "content": "Return only valid JSON matching the required schema.",
                            },
                        ]
                raise InvalidProviderOutput("Provider repair failed")
            except ProviderBusy:
                # Continue to an allowed fallback provider before reporting local
                # saturation to the caller.
                busy = True
            except (ProviderUnavailable, ProviderTimeout, InvalidProviderOutput) as exc:
                errors.append(exc)
                self._failures[provider.name] = self._failures.get(provider.name, 0) + 1
                if self._failures[provider.name] >= 3:
                    self._skip_until[provider.name] = self.clock() + 60
            finally:
                if acquired:
                    self._ollama_semaphore.release()
        if errors:
            if len(errors) == 1 and isinstance(errors[0], ProviderBusy):
                raise errors[0]
            if all(isinstance(error, InvalidProviderOutput) for error in errors):
                raise InvalidProviderOutput(
                    "Providers could not return valid NLU output"
                ) from errors[-1]
            raise ProviderUnavailable("All configured chat providers are unavailable") from errors[
                -1
            ]
        if busy:
            raise ProviderBusy("All available chat providers are busy")
        raise ProviderUnavailable("No chat providers are enabled")

    async def _acquire_ollama(self) -> bool:
        if not self._ollama_semaphore.locked():
            await self._ollama_semaphore.acquire()
            return True
        if self._ollama_waiters >= self.queue_limit:
            return False
        self._ollama_waiters += 1
        try:
            await asyncio.wait_for(self._ollama_semaphore.acquire(), timeout=self.wait_seconds)
            return True
        except TimeoutError:
            return False
        finally:
            self._ollama_waiters -= 1


class FakeProvider:
    name = "fake"

    def __init__(self, outputs: Sequence[Any] = (), *, delay: float = 0) -> None:
        self.outputs = deque(outputs)
        self.delay = delay
        self.calls = 0

    async def parse(self, messages: Sequence[dict[str, str]], schema: type[BaseModel]) -> BaseModel:
        self.calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        if not self.outputs:
            raise ProviderUnavailable("Fake provider has no scripted output")
        value = self.outputs.popleft()
        if isinstance(value, Exception):
            raise value
        if isinstance(value, BaseModel):
            return value
        return schema.model_validate(value)
