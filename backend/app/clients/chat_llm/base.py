from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from pydantic import BaseModel


class ProviderUnavailable(RuntimeError):
    pass


class ProviderWarmingUp(ProviderUnavailable):
    pass


class ProviderTimeout(ProviderUnavailable):
    pass


class ProviderBusy(ProviderUnavailable):
    pass


class InvalidProviderOutput(RuntimeError):
    pass


class ChatNLUProvider(Protocol):
    name: str

    async def parse(self, messages: Sequence[dict[str, str]], schema: type[BaseModel]) -> BaseModel:
        """Return schema-validated NLU output. The provider receives no student data."""
