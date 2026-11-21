from __future__ import annotations

import asyncio
import dataclasses
from pathlib import Path

import pytest

from session_bot.bounded import (
    BoundedCaller,
    ChatMessage,
    CompletionClient,
    CompletionRequest,
    CompletionResponse,
    PaidWorkDisabled,
    ProviderError,
    WorkLimitExceeded,
    estimate_input_tokens,
)
from session_bot.config import Profile
from session_bot.state import InvocationKey, StateRunner
from tests.fakes import (
    BOT_ID,
    CHANNEL_ID,
    GUILD_ID,
    USER_ID,
    FakeClock,
    FakeProvider,
    HangingProvider,
    make_profile,
)

LIMITS = make_profile(Path("unused.db")).limits


def request(max_output_tokens: int = 500, text: str = "q") -> CompletionRequest:
    return CompletionRequest(
        kind="answer",
        model="google/gemini-3.8-flash",
        messages=(ChatMessage("user", text),),
        max_output_tokens=max_output_tokens,
    )


async def open_caller(
    profile: Profile, provider: CompletionClient, clock: FakeClock, *, deadline_in: float = 90
) -> tuple[BoundedCaller, StateRunner, int]:
    state = await StateRunner.open(profile.state_path)
    key = InvocationKey(BOT_ID, GUILD_ID, CHANNEL_ID, 1)
    invocation_id = await state.call(lambda s: s.claim_invocation(key, USER_ID, clock.now()))
    assert invocation_id is not None
    caller = BoundedCaller(
        provider=provider,
        state=state,
        invocation_id=invocation_id,
        limits=profile.limits,
        paid_enabled=profile.paid_enabled,
        count_input_tokens=lambda r: sum(len(m.content) for m in r.messages),
        deadline=clock.monotonic() + deadline_in,
        monotonic=clock.monotonic,
        now=clock.now,
    )
    return caller, state, invocation_id


def test_attempt_is_recorded_before_dispatch(tmp_path: Path) -> None:
    seen: list[list[tuple[str, str]]] = []

    async def scenario() -> None:
        async def check_state(_: CompletionRequest) -> None:
            seen.append(await state.call(lambda s: s.attempts_for(invocation_id)))

        caller, state, invocation_id = await open_caller(
            make_profile(tmp_path / "s.db"), FakeProvider(on_call=check_state), FakeClock()
        )
        await caller.call(request())
        assert await state.call(lambda s: s.attempts_for(invocation_id)) == [
            ("answer", "completed")
        ]
        await state.close()

    asyncio.run(scenario())
    assert seen == [[("answer", "dispatched")]]


def test_call_limit_cannot_be_exceeded(tmp_path: Path) -> None:
    provider = FakeProvider()

    async def scenario() -> None:
        profile = make_profile(tmp_path / "s.db", max_paid_calls_per_request=3)
        caller, state, _ = await open_caller(profile, provider, FakeClock())
        for _ in range(3):
            await caller.call(request())
        with pytest.raises(WorkLimitExceeded):
            await caller.call(request())
        await state.close()

    asyncio.run(scenario())
    assert len(provider.calls) == 3


def test_stalled_call_times_out_and_is_recorded_as_unknown_billing(tmp_path: Path) -> None:
    provider = HangingProvider()

    async def scenario() -> None:
        profile = make_profile(tmp_path / "s.db", min_seconds_to_dispatch=1)
        caller, state, invocation_id = await open_caller(
            profile, provider, FakeClock(), deadline_in=1.05
        )
        with pytest.raises(TimeoutError):
            await caller.call(request())
        assert await state.call(lambda s: s.attempts_for(invocation_id)) == [("answer", "unknown")]
        await state.close()

    asyncio.run(scenario())
    assert provider.calls == 1


@pytest.mark.parametrize(
    ("paid_enabled", "req", "deadline_in", "error"),
    [
        pytest.param(False, request(), 90, PaidWorkDisabled, id="paid-mode-off"),
        pytest.param(
            True,
            request(max_output_tokens=LIMITS.max_output_tokens_per_call + 1),
            90,
            WorkLimitExceeded,
            id="output-token-cap",
        ),
        pytest.param(
            True,
            request(text="x" * (3 * LIMITS.max_input_tokens_per_call + 3)),
            90,
            WorkLimitExceeded,
            id="input-token-cap",
        ),
        pytest.param(True, request(), 9, WorkLimitExceeded, id="too-close-to-deadline"),
    ],
)
def test_refused_calls_never_reach_the_provider_or_ledger(
    tmp_path: Path,
    paid_enabled: bool,
    req: CompletionRequest,
    deadline_in: float,
    error: type[Exception],
) -> None:
    provider = FakeProvider()

    async def scenario() -> None:
        profile = make_profile(tmp_path / "s.db", paid_enabled=paid_enabled)
        caller, state, invocation_id = await open_caller(
            profile, provider, FakeClock(), deadline_in=deadline_in
        )
        with pytest.raises(error):
            await caller.call(req)
        assert await state.call(lambda s: s.attempts_for(invocation_id)) == []
        await state.close()

    asyncio.run(scenario())
    assert provider.calls == []


class RateLimitedProvider:
    def __init__(self, failures: int, retry_after: float | None = 30) -> None:
        self.calls = 0
        self._failures = failures
        self._retry_after = retry_after

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        self.calls += 1
        if self.calls <= self._failures:
            raise ProviderError(
                "429",
                ambiguous=False,
                rate_limited=True,
                retry_after=self._retry_after,
                retryable=True,
            )
        return CompletionResponse("ok")


@pytest.mark.parametrize(
    ("failures", "deadline_in", "provider_calls", "attempts", "succeeds"),
    [
        pytest.param(
            1, 90, 2, [("answer", "failed"), ("answer", "completed")], True, id="retried-once"
        ),
        pytest.param(
            2, 90, 2, [("answer", "failed"), ("answer", "failed")], False, id="not-retried-twice"
        ),
        pytest.param(
            1, 14, 1, [("answer", "failed")], False, id="no-retry-near-deadline"
        ),
    ],
)
def test_rate_limited_call_gets_one_bounded_retry(
    tmp_path: Path,
    failures: int,
    deadline_in: float,
    provider_calls: int,
    attempts: list[tuple[str, str]],
    succeeds: bool,
) -> None:
    provider = RateLimitedProvider(failures)
    waits: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        waits.append(seconds)

    async def scenario() -> None:
        caller, state, invocation_id = await open_caller(
            make_profile(tmp_path / "s.db"), provider, FakeClock(), deadline_in=deadline_in
        )
        caller._sleep = fake_sleep
        if succeeds:
            await caller.call(request())
        else:
            with pytest.raises(ProviderError):
                await caller.call(request())
        assert await state.call(lambda s: s.attempts_for(invocation_id)) == attempts
        await state.close()

    asyncio.run(scenario())
    assert provider.calls == provider_calls
    assert waits == ([5.0] if provider_calls == 2 else [])


def test_estimate_input_tokens_trips_cap_and_includes_tool_overhead() -> None:
    big = request(text="word " * 6000)
    assert estimate_input_tokens(big) > 10000

    plain = request(text="q")
    with_tools = dataclasses.replace(plain, tools=({"type": "function"},))
    assert estimate_input_tokens(with_tools) - estimate_input_tokens(plain) >= 325
