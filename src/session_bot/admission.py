"""In-process admission control: concurrency, queue size, per-user limits, queue expiry.

These limits bound work inside one service. Dollar limits are enforced by OpenRouter (D10).
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import Enum

from session_bot.config import WorkLimits


class AdmissionResult(Enum):
    ADMITTED = "admitted"
    BUSY = "busy"
    USER_OUTSTANDING = "user_outstanding"
    COOLDOWN = "cooldown"


class QueueExpired(Exception):
    """The request waited in the queue longer than allowed and was dropped."""


@dataclass(frozen=True)
class Ticket:
    user_id: int
    enqueued_at: float


class Admission:
    """Bounds active and waiting requests and enforces per-user cooldowns."""

    def __init__(self, limits: WorkLimits, monotonic: Callable[[], float]) -> None:
        self._limits = limits
        self._monotonic = monotonic
        self._slots = asyncio.Semaphore(limits.max_active_requests)
        self._pending = 0  # admitted and not finished: waiting plus active
        self._outstanding: set[int] = set()
        self._last_admitted: dict[int, float] = {}

    def try_admit(self, user_id: int) -> tuple[AdmissionResult, Ticket | None]:
        """Try to admit a request for `user_id`, returning result and optional ticket."""
        now = self._monotonic()
        cooldown = self._limits.user_cooldown_seconds
        self._last_admitted = {u: t for u, t in self._last_admitted.items() if now - t < cooldown}
        if user_id in self._outstanding:
            return AdmissionResult.USER_OUTSTANDING, None
        if user_id in self._last_admitted:
            return AdmissionResult.COOLDOWN, None
        if self._pending >= self._limits.max_active_requests + self._limits.max_waiting_requests:
            return AdmissionResult.BUSY, None
        self._pending += 1
        self._outstanding.add(user_id)
        self._last_admitted[user_id] = now
        return AdmissionResult.ADMITTED, Ticket(user_id, now)

    async def run[T](self, ticket: Ticket, work: Callable[[], Awaitable[T]]) -> T:
        """Wait for a slot, then run `work`. Raises QueueExpired if the wait was too long."""
        try:
            async with self._slots:
                waited = self._monotonic() - ticket.enqueued_at
                if waited > self._limits.queued_expiry_seconds:
                    raise QueueExpired
                return await work()
        finally:
            self._pending -= 1
            self._outstanding.discard(ticket.user_id)


class StaticReplyLimiter:
    """Limits static replies (denials, busy notices) to one per user per cooldown."""

    def __init__(self, cooldown_seconds: int, monotonic: Callable[[], float]) -> None:
        self._cooldown = cooldown_seconds
        self._monotonic = monotonic
        self._last: dict[int, float] = {}

    def allow(self, user_id: int) -> bool:
        """Return True if a static reply may be sent to `user_id` right now."""
        now = self._monotonic()
        self._last = {u: t for u, t in self._last.items() if now - t < self._cooldown}
        if user_id in self._last:
            return False
        self._last[user_id] = now
        return True
