"""The only runtime path to a paid model call.

Every runtime call (classifier, planner, answer, repair) goes through `BoundedCaller.call`,
which enforces the paid-mode switch, per-request call count, token caps, and deadline, and
records the attempt durably before dispatch. Dollar caps are managed in OpenRouter (D10).
"""

from __future__ import annotations

import asyncio
import json
import math
from collections.abc import Awaitable, Callable
from datetime import datetime

from session_bot.config import WorkLimits
from session_bot.providers.openrouter import (
    ChatMessage,
    CompletionClient,
    CompletionRequest,
    CompletionResponse,
    ProviderError,
    ToolCall,
)
from session_bot.state import StateRunner

__all__ = [
    "RATE_LIMIT_WAIT_DEFAULT",
    "RATE_LIMIT_WAIT_MAX",
    "TOOL_OVERHEAD_TOKENS",
    "BoundedCaller",
    "ChatMessage",
    "CompletionClient",
    "CompletionRequest",
    "CompletionResponse",
    "PaidWorkDisabled",
    "ProviderError",
    "ToolCall",
    "WorkLimitExceeded",
    "estimate_input_tokens",
]

RATE_LIMIT_WAIT_DEFAULT = 2.0
RATE_LIMIT_WAIT_MAX = 5.0
TOOL_OVERHEAD_TOKENS = 600


def estimate_input_tokens(request: CompletionRequest) -> int:
    """Conservative input-token estimate (3 chars/token + message & tool-prompt overhead)."""
    chars = sum(
        len(m.content) + sum(len(c.arguments) + len(c.name) for c in m.tool_calls)
        for m in request.messages
    )
    chars += sum(len(json.dumps(t)) for t in request.tools)
    if request.response_schema is not None:
        chars += len(json.dumps(request.response_schema))
    overhead = TOOL_OVERHEAD_TOKENS if request.tools else 0
    return math.ceil(chars / 3) + 8 * len(request.messages) + overhead


class PaidWorkDisabled(Exception):
    """Paid mode is off for this profile."""


class WorkLimitExceeded(Exception):
    """A call was refused before dispatch because it would exceed a work limit."""


class BoundedCaller:
    """Enforces per-request paid-call, token, and deadline bounds with durable attempt logging."""

    def __init__(
        self,
        *,
        provider: CompletionClient,
        state: StateRunner,
        invocation_id: int,
        limits: WorkLimits,
        paid_enabled: bool,
        count_input_tokens: Callable[[CompletionRequest], int],
        deadline: float,
        monotonic: Callable[[], float],
        now: Callable[[], datetime],
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._provider = provider
        self._sleep = sleep
        self._state = state
        self._invocation_id = invocation_id
        self._limits = limits
        self._paid_enabled = paid_enabled
        self._count_input_tokens = count_input_tokens
        self._deadline = deadline
        self._monotonic = monotonic
        self._now = now

    async def call(self, request: CompletionRequest) -> CompletionResponse:
        """Execute one bounded paid call, retrying HTTP 429 once if time permits."""
        try:
            return await self._attempt(request)
        except ProviderError as exc:
            if not exc.rate_limited:
                raise
            wait = min(exc.retry_after or RATE_LIMIT_WAIT_DEFAULT, RATE_LIMIT_WAIT_MAX)
            if self._deadline - self._monotonic() - wait < self._limits.min_seconds_to_dispatch:
                raise
            await self._sleep(wait)
        return await self._attempt(request)

    async def _attempt(self, request: CompletionRequest) -> CompletionResponse:
        if not self._paid_enabled:
            raise PaidWorkDisabled
        remaining = self._deadline - self._monotonic()
        if remaining < self._limits.min_seconds_to_dispatch:
            raise WorkLimitExceeded("too close to the request deadline")
        if request.max_output_tokens > self._limits.max_output_tokens_per_call:
            raise WorkLimitExceeded("output token cap exceeded")
        if self._count_input_tokens(request) > self._limits.max_input_tokens_per_call:
            raise WorkLimitExceeded("input token cap exceeded")

        invocation_id = self._invocation_id
        kind = request.kind
        max_calls = self._limits.max_paid_calls_per_request
        now = self._now()
        attempt_id = await self._state.call(
            lambda s: s.begin_attempt(invocation_id, kind, max_calls, now)
        )
        if attempt_id is None:
            raise WorkLimitExceeded("paid call limit reached for this request")

        try:
            response = await asyncio.wait_for(self._provider.complete(request), remaining)
        except ProviderError as exc:
            await self._finish(attempt_id, "unknown" if exc.ambiguous else "failed")
            raise
        except BaseException:
            # Timeout, cancellation, or unexpected error after dispatch may have been billed.
            await self._finish(attempt_id, "unknown")
            raise
        await self._finish(attempt_id, "completed", response)
        return response

    async def _finish(
        self, attempt_id: int, status: str, response: CompletionResponse | None = None
    ) -> None:
        now = self._now()
        await self._state.call(
            lambda s: s.finish_attempt(
                attempt_id,
                status,
                now,
                input_tokens=None if response is None else response.input_tokens,
                output_tokens=None if response is None else response.output_tokens,
                cost_usd=None if response is None else response.cost_usd,
                provider_request_id=None if response is None else response.provider_request_id,
            )
        )
