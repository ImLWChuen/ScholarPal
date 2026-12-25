from __future__ import annotations

import asyncio
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Literal

from app.core.config import settings


class ChatStateError(RuntimeError):
    pass


class ChatSessionBusy(RuntimeError):
    pass


@dataclass
class ChatSession:
    id: str
    user_id: str
    touched_at: float
    messages: deque[str] = field(default_factory=deque)
    versions: dict[str, str | None] = field(default_factory=dict)
    last_check_scope: str | None = None
    last_scholarship_id: str | None = None
    previous_cgpa_scope: tuple[Literal["named", "saved", "all"], str | None] | None = None
    last_intent: str | None = None
    last_slots: dict[str, str | None] = field(default_factory=dict)
    pending_clarification: dict[str, Any] | None = None
    consecutive_clarifications: int = 0
    last_proposal_id: str | None = None
    turn_count: int = 0
    turn_limit_reset_notice: bool = False
    session_expired_reset: bool = False
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class ChatStateStore:
    """
    In-memory conversational session store (TTL + per-user/global bounds).

    Single-worker assumption: session state is process-local. When a caller presents
    an unrecognized or expired ``session_id`` (for example after a serverless cold start
    or instance switch), ``get_or_create`` starts a fresh session and sets
    ``session_expired_reset=True`` rather than failing with 404. Active sessions owned
    by a different user still raise ``ChatStateError`` (HTTP 404).
    """

    def __init__(
        self,
        *,
        ttl_seconds: int | None = None,
        per_user_limit: int = 3,
        global_limit: int = 10_000,
        turns_limit: int = 20,
        clock=time.monotonic,
    ) -> None:
        self.ttl_seconds = ttl_seconds or settings.CHAT_SESSION_TTL_S
        self.per_user_limit = per_user_limit
        self.global_limit = global_limit
        self.turns_limit = turns_limit
        self.clock = clock
        self._sessions: dict[str, ChatSession] = {}
        self._guard = asyncio.Lock()

    async def get_or_create(self, user_id: str, session_id: str | None) -> ChatSession:
        async with self._guard:
            self._expire()
            turn_limit_reset = False
            expired_reset = False
            if session_id:
                session = self._sessions.get(session_id)
                if session is not None:
                    if session.user_id != user_id:
                        raise ChatStateError("Chat session not found")
                    if session.turn_count < self.turns_limit:
                        session.touched_at = self.clock()
                        return session
                    self._sessions.pop(session_id, None)
                    turn_limit_reset = True
                else:
                    expired_reset = True
            owned = sorted(
                (item for item in self._sessions.values() if item.user_id == user_id),
                key=lambda item: item.touched_at,
            )
            if len(owned) >= self.per_user_limit:
                self._sessions.pop(owned[0].id, None)
            if len(self._sessions) >= self.global_limit:
                oldest = min(self._sessions.values(), key=lambda item: item.touched_at)
                self._sessions.pop(oldest.id, None)
            session = ChatSession(
                uuid.uuid4().hex,
                user_id,
                self.clock(),
                turn_limit_reset_notice=turn_limit_reset,
                session_expired_reset=expired_reset,
            )
            self._sessions[session.id] = session
            return session

    async def delete(self, user_id: str, session_id: str) -> None:
        async with self._guard:
            self._expire()
            session = self._sessions.get(session_id)
            if session is None or session.user_id != user_id:
                raise ChatStateError("Chat session not found")
            self._sessions.pop(session_id, None)

    async def acquire(self, session: ChatSession, timeout: float = 0.05) -> None:
        try:
            await asyncio.wait_for(session.lock.acquire(), timeout=timeout)
        except TimeoutError as exc:
            raise ChatSessionBusy from exc

    def _expire(self) -> None:
        cutoff = self.clock() - self.ttl_seconds
        for session_id in [key for key, item in self._sessions.items() if item.touched_at < cutoff]:
            self._sessions.pop(session_id, None)


class ChatRateLimiter:
    def __init__(
        self, *, per_minute: int | None = None, per_day: int | None = None, clock=time.monotonic
    ):
        self.per_minute = per_minute or settings.CHAT_RATE_PER_MIN
        self.per_day = per_day or settings.CHAT_RATE_PER_DAY
        self.clock = clock
        self._events: dict[str, deque[float]] = {}
        self._lock = asyncio.Lock()

    async def check(self, user_id: str) -> int | None:
        now = self.clock()
        async with self._lock:
            # Bound per-user bookkeeping as well as each user's event history.
            for stale_user in [
                key
                for key, values in self._events.items()
                if not values or values[-1] <= now - 86400
            ]:
                self._events.pop(stale_user, None)
            events = self._events.setdefault(user_id, deque())
            while events and events[0] <= now - 86400:
                events.popleft()
            per_minute = sum(event > now - 60 for event in events)
            if per_minute >= self.per_minute:
                return max(1, int(events[-self.per_minute] + 60 - now + 0.999))
            if len(events) >= self.per_day:
                return max(1, int(events[0] + 86400 - now + 0.999))
            events.append(now)
            return None


chat_state_store = ChatStateStore()
chat_rate_limiter = ChatRateLimiter()
