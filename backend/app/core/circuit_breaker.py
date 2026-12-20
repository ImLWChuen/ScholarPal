"""Lightweight thread-safe circuit breaker for external AI provider resilience (Phase 5)."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

from app.core.config import settings


class CircuitOpenError(RuntimeError):
    """Raised when an external provider circuit breaker is currently open."""


class AsyncCircuitBreaker:
    """
    In-process failure-threshold circuit breaker with automatic cooldown half-open probe.
    Keeps external AI timeouts or 5xx outages from stalling admin review queues.
    """

    def __init__(
        self,
        name: str,
        *,
        failure_threshold: int | None = None,
        cooldown_seconds: float | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.name = name
        self.failure_threshold = failure_threshold or settings.AI_CIRCUIT_BREAKER_THRESHOLD
        self.cooldown_seconds = cooldown_seconds or settings.AI_CIRCUIT_BREAKER_COOLDOWN_SECONDS
        self._clock = clock
        self._failures = 0
        self._opened_until: float | None = None
        self._lock = threading.Lock()

    def is_open(self) -> bool:
        with self._lock:
            if self._opened_until is None:
                return False
            if self._clock() >= self._opened_until:
                # Cooldown elapsed -> allow next probe
                self._opened_until = None
                self._failures = 0
                return False
            return True

    def check(self) -> None:
        if self.is_open():
            raise CircuitOpenError(
                f"Circuit breaker '{self.name}' is open after repeated provider failures."
            )

    def record_success(self) -> None:
        with self._lock:
            self._failures = 0
            self._opened_until = None

    def record_failure(self) -> None:
        with self._lock:
            self._failures += 1
            if self._failures >= self.failure_threshold:
                self._opened_until = self._clock() + self.cooldown_seconds

    def reset(self) -> None:
        with self._lock:
            self._failures = 0
            self._opened_until = None


jev_circuit_breaker = AsyncCircuitBreaker("typesafe_system_one")
llm_circuit_breaker = AsyncCircuitBreaker("llm_extraction")
