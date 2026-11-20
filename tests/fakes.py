"""Fake Discord, provider, and clock helpers for Stage 3 offline tests."""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import itertools
import tomllib
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from session_bot.config import Profile, parse_profile
from session_bot.gate import IncomingMessage
from session_bot.providers.openrouter import CompletionRequest, CompletionResponse

EXAMPLE_PROFILE = Path(__file__).parent.parent / "config" / "examples" / "profile.example.toml"

BOT_ID = 111111111111111111
GUILD_ID = 222222222222222222
CHANNEL_ID = 333333333333333333
ROLE_ID = 444444444444444444
USER_ID = 555555555555555555
START = datetime(2026, 10, 3, 12, 0, tzinfo=UTC)


def example_raw() -> dict[str, object]:
    with EXAMPLE_PROFILE.open("rb") as fh:
        return tomllib.load(fh)


def make_profile(state_path: Path, *, paid_enabled: bool = True, **limits: int) -> Profile:
    profile = parse_profile(example_raw())
    return dataclasses.replace(
        profile,
        state_path=state_path,
        paid_enabled=paid_enabled,
        limits=dataclasses.replace(profile.limits, **limits),
    )


_message_ids = itertools.count(900000000000000000)


def make_message(
    content: str = f"<@{BOT_ID}> What happened in Session 73?", /, **overrides: object
) -> IncomingMessage:
    fields: dict[str, object] = {
        "message_id": next(_message_ids),
        "guild_id": GUILD_ID,
        "channel_id": CHANNEL_ID,
        "author_id": USER_ID,
        "author_is_bot": False,
        "webhook_id": None,
        "author_role_ids": frozenset({ROLE_ID}),
        "mentioned_user_ids": frozenset({BOT_ID}),
        "content": content,
        "created_at": START,
        "reference_message_id": None,
    }
    fields.update(overrides)
    return IncomingMessage(**fields)  # type: ignore[arg-type]


class FakeClock:
    def __init__(self) -> None:
        self.wall = START
        self.mono = 1000.0

    def now(self) -> datetime:
        return self.wall

    def monotonic(self) -> float:
        return self.mono

    def advance(self, seconds: float) -> None:
        self.wall += timedelta(seconds=seconds)
        self.mono += seconds


class FakeSender:
    def __init__(self) -> None:
        self.sent: list[tuple[int, int, str]] = []
        self.events: list[str] = []
        self._ids = itertools.count(800000000000000000)

    async def send(self, channel_id: int, reply_to_message_id: int, text: str) -> list[int]:
        self.sent.append((channel_id, reply_to_message_id, text))
        self.events.append("send")
        return [next(self._ids)]

    @contextlib.asynccontextmanager
    async def typing(self, channel_id: int) -> AsyncIterator[None]:
        self.events.append("typing-start")
        try:
            yield
        finally:
            self.events.append("typing-stop")

    @property
    def texts(self) -> list[str]:
        return [text for _, _, text in self.sent]


class FakeProvider:
    def __init__(
        self,
        reply: str = "The party made a truce with the kobolds in Session 73.",
        on_call: Callable[[CompletionRequest], Awaitable[None]] | None = None,
    ) -> None:
        self.calls: list[CompletionRequest] = []
        self._reply = reply
        self._on_call = on_call

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        self.calls.append(request)
        if self._on_call is not None:
            await self._on_call(request)
        return CompletionResponse(self._reply, input_tokens=10, output_tokens=5, cost_usd=0.0001)


class HangingProvider:
    """Accepts the request and never answers, simulating a stall after dispatch."""

    def __init__(self) -> None:
        self.calls = 0

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        self.calls += 1
        await asyncio.Event().wait()
        raise AssertionError("unreachable")
