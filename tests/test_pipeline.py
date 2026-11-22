from __future__ import annotations

import asyncio
import dataclasses
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from session_bot.admission import Admission, StaticReplyLimiter
from session_bot.bounded import BoundedCaller, ChatMessage, CompletionRequest, ProviderError
from session_bot.gate import UNAUTHORIZED_REPLY, IncomingMessage
from session_bot.pipeline import (
    ALLOWANCE_REPLY,
    PAUSED_REPLY,
    REPORT_HOW,
    REPORT_THANKS,
    TOO_LONG_REPLY,
    AnswerRequest,
    AnswerResult,
    AuditInfo,
    PartialSend,
    Pipeline,
    Services,
    help_text,
)
from session_bot.state import PriorTurn, StateRunner
from session_bot.testmode import stage3_answerer
from session_bot.usage import KeyUsage
from tests.fakes import (
    BOT_ID,
    CHANNEL_ID,
    GUILD_ID,
    START,
    FakeClock,
    FakeProvider,
    FakeSender,
    make_message,
    make_profile,
)


@dataclass
class Harness:
    pipeline: Pipeline
    state: StateRunner
    sender: FakeSender
    provider: FakeProvider
    clock: FakeClock


async def answer_with_one_call(request: AnswerRequest, caller: BoundedCaller) -> AnswerResult:
    response = await caller.call(
        CompletionRequest(
            kind="answer",
            model="google/gemini-3.8-flash",
            messages=(ChatMessage("user", request.question),),
            max_output_tokens=500,
        )
    )
    return AnswerResult("answer", response.text)


async def always_authorized(_: IncomingMessage) -> bool:
    return True


async def build(
    path: Path,
    *,
    clock: FakeClock | None = None,
    paid_enabled: bool = True,
    still_authorized: Callable[[IncomingMessage], Awaitable[bool]] = always_authorized,
    sender: FakeSender | None = None,
    answerer: Any = answer_with_one_call,
    usage: Any = None,
    audit_enabled: bool = True,
) -> Harness:
    clock = clock or FakeClock()
    profile = dataclasses.replace(
        make_profile(path, paid_enabled=paid_enabled),
        audit_enabled=audit_enabled,
    )
    state = await StateRunner.open(path)
    sender, provider = sender or FakeSender(), FakeProvider()
    services = Services(
        profile=profile,
        state=state,
        admission=Admission(profile.limits, clock.monotonic),
        static_limiter=StaticReplyLimiter(
            profile.limits.static_reply_cooldown_seconds, clock.monotonic
        ),
        provider=provider,
        answerer=answerer,
        still_authorized=still_authorized,
        sender=sender,
        count_input_tokens=lambda r: 100,
        now=clock.now,
        monotonic=clock.monotonic,
        usage=usage,
    )
    return Harness(Pipeline(services), state, sender, provider, clock)


def test_answer_is_posted_and_a_mentioned_reply_continues_the_conversation(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        h = await build(tmp_path / "s.db")
        question = make_message()
        await h.pipeline.handle(question)
        assert h.sender.texts == ["The party made a truce with the kobolds in Session 73."]

        answer_id = 800000000000000000
        h.clock.advance(30)
        follow_up = make_message(
            f"<@{BOT_ID}> what did they ask for in return?",
            created_at=h.clock.now(),
            reference_message_id=answer_id,
        )
        await h.pipeline.handle(follow_up)
        summary = await h.state.call(lambda s: s.conversation_for_message(follow_up.message_id))
        assert summary is not None
        assert summary.turn_count == 2
        await h.state.close()

    asyncio.run(scenario())


def test_unauthorized_mention_gets_fixed_reply_once_and_costs_nothing(tmp_path: Path) -> None:
    async def scenario() -> None:
        h = await build(tmp_path / "s.db")
        for _ in range(3):
            await h.pipeline.handle(make_message(author_role_ids=frozenset()))
        assert h.sender.texts == [UNAUTHORIZED_REPLY]
        assert h.provider.calls == []
        await h.state.close()

    asyncio.run(scenario())


def test_redelivered_message_after_restart_is_not_answered_again(tmp_path: Path) -> None:
    message = make_message()
    path = tmp_path / "s.db"

    async def scenario() -> tuple[int, int]:
        first = await build(path)
        await first.pipeline.handle(message)
        await first.state.close()

        second = await build(path)
        await second.pipeline.handle(message)
        await second.state.close()
        return len(first.provider.calls), len(second.provider.calls)

    assert asyncio.run(scenario()) == (1, 0)


def test_stale_event_is_ignored(tmp_path: Path) -> None:
    async def scenario() -> None:
        clock = FakeClock()
        clock.advance(121)
        h = await build(tmp_path / "s.db", clock=clock)
        await h.pipeline.handle(make_message())
        assert h.provider.calls == []
        assert h.sender.sent == []
        await h.state.close()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("checks", "paid_calls"),
    [
        pytest.param([False], 0, id="revoked-while-queued"),
        pytest.param([True, False], 1, id="revoked-before-posting"),
    ],
)
def test_author_who_lost_the_role_gets_no_answer(
    tmp_path: Path, checks: list[bool], paid_calls: int
) -> None:
    results = iter(checks)

    async def current_roles(_: IncomingMessage) -> bool:
        return next(results)

    async def scenario() -> None:
        h = await build(tmp_path / "s.db", still_authorized=current_roles)
        await h.pipeline.handle(make_message())
        assert len(h.provider.calls) == paid_calls
        assert h.sender.sent == []
        await h.state.close()

    asyncio.run(scenario())


def test_paid_mode_off_and_oversized_questions_never_reach_the_provider(tmp_path: Path) -> None:
    async def scenario() -> None:
        paused = await build(tmp_path / "paused.db", paid_enabled=False)
        await paused.pipeline.handle(make_message())
        assert paused.sender.texts == [PAUSED_REPLY]
        assert paused.provider.calls == []
        await paused.state.close()

        h = await build(tmp_path / "s.db")
        await h.pipeline.handle(make_message(f"<@{BOT_ID}> " + "x" * 1501))
        assert h.sender.texts == [TOO_LONG_REPLY]
        assert h.provider.calls == []
        await h.state.close()

    asyncio.run(scenario())


class FailingSecondSendSender(FakeSender):
    """Posts the first answer; the second answer fails after one part is posted."""

    async def send(self, channel_id: int, reply_to_message_id: int, text: str) -> list[int]:
        if len(self.sent) == 1:
            raise PartialSend([700000000000000001])
        return await super().send(channel_id, reply_to_message_id, text)


def test_partially_sent_answer_keeps_its_parts_linked_but_does_not_renew_retention(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        h = await build(tmp_path / "s.db", sender=FailingSecondSendSender())
        await h.pipeline.handle(make_message())
        first_answer = 800000000000000000

        h.clock.advance(timedelta(days=40).total_seconds())
        follow_up = make_message(
            f"<@{BOT_ID}> and what about the loot?",
            created_at=h.clock.now(),
            reference_message_id=first_answer,
        )
        await h.pipeline.handle(follow_up)

        posted_part = 700000000000000001
        now = h.clock.now()
        found = await h.state.call(
            lambda s: s.find_answer_turn(GUILD_ID, CHANNEL_ID, posted_part, now)
        )
        assert found is not None
        after_original_expiry = START + timedelta(days=62)
        expired = await h.state.call(
            lambda s: s.find_answer_turn(GUILD_ID, CHANNEL_ID, first_answer, after_original_expiry)
        )
        assert expired is None
        await h.state.close()

    asyncio.run(scenario())


class FakeUsage:
    def __init__(self, remaining: float | None) -> None:
        self.lookups = 0
        self._remaining = remaining

    async def lookup(self) -> tuple[KeyUsage, datetime]:
        self.lookups += 1
        return KeyUsage(2.0, 1.0, 0.5, 5.0, self._remaining, "monthly"), START


def test_usage_command_needs_no_model_and_works_while_paused(tmp_path: Path) -> None:
    usage = FakeUsage(remaining=3.0)

    async def scenario() -> None:
        h = await build(tmp_path / "s.db", paid_enabled=False, usage=usage)
        await h.pipeline.handle(make_message(f"<@{BOT_ID}> usage"))
        await h.pipeline.handle(make_message(f"<@{BOT_ID}> usage"))
        assert h.provider.calls == []
        assert usage.lookups == 1
        assert len(h.sender.texts) == 1
        assert "Remaining on this key: $3.00" in h.sender.texts[0]
        await h.state.close()

    asyncio.run(scenario())


def test_help_command_explains_the_bot_without_a_model_call(tmp_path: Path) -> None:
    async def scenario() -> None:
        h = await build(tmp_path / "s.db")
        message = make_message(f"<@{BOT_ID}> Help")
        await h.pipeline.handle(message)
        assert h.provider.calls == []
        assert h.sender.texts == [help_text(BOT_ID)]
        found = await h.state.call(lambda s: s.conversation_for_message(message.message_id))
        assert found is None
        await h.state.close()

    asyncio.run(scenario())


def test_refused_key_pauses_answering_until_usage_shows_allowance(tmp_path: Path) -> None:
    attempts: list[str] = []

    async def refused_then_fine(request: AnswerRequest, caller: BoundedCaller) -> AnswerResult:
        attempts.append(request.question)
        if len(attempts) == 1:
            raise ProviderError("402", ambiguous=False, billing_refused=True)
        return AnswerResult("answer", "fine")

    async def scenario() -> None:
        h = await build(tmp_path / "s.db", answerer=refused_then_fine, usage=FakeUsage(1.0))
        await h.pipeline.handle(make_message())
        h.clock.advance(61)
        await h.pipeline.handle(make_message(created_at=h.clock.now()))
        assert attempts == ["What happened in Session 73?"]
        assert h.sender.texts == [ALLOWANCE_REPLY, ALLOWANCE_REPLY]
        h.clock.advance(61)
        await h.pipeline.handle(make_message(f"<@{BOT_ID}> usage", created_at=h.clock.now()))
        h.clock.advance(61)
        await h.pipeline.handle(make_message(created_at=h.clock.now()))
        assert len(attempts) == 2
        assert h.sender.texts[-1] == "fine"
        await h.state.close()

    asyncio.run(scenario())


def test_refusals_are_sent_but_not_saved(tmp_path: Path) -> None:
    async def refuse(request: AnswerRequest, caller: BoundedCaller) -> AnswerResult:
        return AnswerResult("refusal", "Out of scope.")

    async def scenario() -> None:
        h = await build(tmp_path / "s.db", answerer=refuse)
        message = make_message()
        await h.pipeline.handle(message)
        assert h.sender.texts == ["Out of scope."]
        found = await h.state.call(lambda s: s.conversation_for_message(message.message_id))
        assert found is None
        await h.state.close()

    asyncio.run(scenario())


def test_typing_is_shown_while_the_answer_is_worked_out(tmp_path: Path) -> None:
    sender = FakeSender()

    async def answer(request: AnswerRequest, caller: BoundedCaller) -> AnswerResult:
        sender.events.append("answering")
        return await answer_with_one_call(request, caller)

    async def scenario() -> None:
        h = await build(tmp_path / "s.db", sender=sender, answerer=answer)
        await h.pipeline.handle(make_message())
        await h.state.close()

    asyncio.run(scenario())
    assert sender.events == ["typing-start", "answering", "typing-stop", "send"]


def test_answer_path_replies_are_not_held_back_by_the_static_reply_limit(tmp_path: Path) -> None:
    async def refuse(request: AnswerRequest, caller: BoundedCaller) -> AnswerResult:
        return AnswerResult("refusal", "Out of scope.")

    async def scenario() -> None:
        h = await build(tmp_path / "s.db", answerer=refuse)
        await h.pipeline.handle(make_message())
        h.clock.advance(20)
        await h.pipeline.handle(make_message(created_at=h.clock.now()))
        assert h.sender.texts == ["Out of scope.", "Out of scope."]
        await h.state.close()

    asyncio.run(scenario())


def test_follow_up_receives_its_branch_and_evidence_is_saved(tmp_path: Path) -> None:
    seen: list[AnswerRequest] = []

    async def cited(request: AnswerRequest, caller: BoundedCaller) -> AnswerResult:
        seen.append(request)
        return AnswerResult("answer", f"answer {len(seen)}", (f"S73-E00{len(seen)}",))

    async def scenario() -> None:
        h = await build(tmp_path / "s.db", answerer=cited)
        await h.pipeline.handle(make_message())
        h.clock.advance(30)
        await h.pipeline.handle(
            make_message(
                f"<@{BOT_ID}> and the house rule?",
                created_at=h.clock.now(),
                reference_message_id=800000000000000000,
            )
        )
        await h.state.close()

    asyncio.run(scenario())
    assert seen[0].history == ()
    assert seen[1].history == (
        PriorTurn("What happened in Session 73?", "answer 1", ("S73-E001",)),
    )


async def scripted(request: AnswerRequest, caller: BoundedCaller) -> AnswerResult:
    if "poem" in request.question:
        return AnswerResult("refusal", "Out of scope.", audit=AuditInfo("scope:local-deny"))
    return AnswerResult(
        "answer",
        "The party struck a truce.",
        ("S73-E001",),
        AuditInfo(
            "answered",
            ('{"answer": "raw"}',),
            ({"id": "S73-E001", "summary": "Truce", "full": True},),
            ({"name": "search_events", "arguments": '{"query": "truce"}'},),
        ),
    )


def audit_rows(h: Harness) -> Any:
    now = h.clock.now()
    return h.state.call(lambda s: s.audit_log(now, 50))


def test_audit_records_answers_and_refusals_with_their_reasons(tmp_path: Path) -> None:
    async def scenario() -> list[dict[str, Any]]:
        h = await build(tmp_path / "s.db", answerer=scripted)
        await h.pipeline.handle(make_message())
        h.clock.advance(30)
        await h.pipeline.handle(make_message(f"<@{BOT_ID}> write a poem", created_at=h.clock.now()))
        rows = await audit_rows(h)
        await h.state.close()
        return list(rows)

    refusal, answer = asyncio.run(scenario())
    assert (refusal["question"], refusal["outcome"], refusal["reason"], refusal["posted_text"]) == (
        "write a poem",
        "refusal",
        "scope:local-deny",
        "Out of scope.",
    )
    assert (answer["outcome"], answer["reason"]) == ("answer", "answered")
    assert answer["model_replies"] == ['{"answer": "raw"}']
    assert answer["evidence"] == [{"id": "S73-E001", "summary": "Truce", "full": True}]
    assert answer["lookups"] == [{"name": "search_events", "arguments": '{"query": "truce"}'}]
    assert answer["conversation_id"] is not None


def test_nothing_is_audited_when_audit_mode_is_off(tmp_path: Path) -> None:
    async def scenario() -> Any:
        h = await build(tmp_path / "s.db", answerer=scripted, audit_enabled=False)
        await h.pipeline.handle(make_message())
        rows = await audit_rows(h)
        await h.state.close()
        return rows

    assert asyncio.run(scenario()) == []


def test_messages_from_users_without_the_role_are_never_audited(tmp_path: Path) -> None:
    async def scenario() -> Any:
        h = await build(tmp_path / "s.db", answerer=scripted)
        await h.pipeline.handle(make_message(author_role_ids=frozenset()))
        await h.pipeline.handle(make_message(mentioned_user_ids=frozenset()))
        rows = await audit_rows(h)
        await h.state.close()
        return rows

    assert asyncio.run(scenario()) == []


def test_report_is_saved_even_when_its_reply_is_rate_limited(tmp_path: Path) -> None:
    async def scenario() -> list[dict[str, Any]]:
        h = await build(tmp_path / "s.db")
        await h.pipeline.handle(make_message())
        h.clock.advance(61)
        await h.pipeline.handle(make_message(f"<@{BOT_ID}> usage", created_at=h.clock.now()))
        h.clock.advance(10)
        await h.pipeline.handle(
            make_message(
                f"<@{BOT_ID}> report wrong session number",
                created_at=h.clock.now(),
                reference_message_id=800000000000000000,
            )
        )
        rows = await audit_rows(h)
        await h.state.close()
        return [r for r in rows if r["type"] == "report"]

    reports = asyncio.run(scenario())
    assert [r["reason"] for r in reports] == ["wrong session number"]


def test_report_flags_an_answer_without_a_model_call(tmp_path: Path) -> None:
    async def scenario() -> list[dict[str, Any]]:
        h = await build(tmp_path / "s.db")
        await h.pipeline.handle(make_message())
        h.clock.advance(61)
        await h.pipeline.handle(
            make_message(
                f"<@{BOT_ID}> report wrong session number",
                created_at=h.clock.now(),
                reference_message_id=800000000000000000,
            )
        )
        h.clock.advance(61)
        await h.pipeline.handle(make_message(f"<@{BOT_ID}> report it", created_at=h.clock.now()))
        assert len(h.provider.calls) == 1
        assert h.sender.texts[1:] == [REPORT_THANKS, REPORT_HOW]
        rows = await audit_rows(h)
        await h.state.close()
        return [r for r in rows if r["type"] == "report"]

    (report,) = asyncio.run(scenario())
    assert report["reason"] == "wrong session number"
    assert report["question"] == "What happened in Session 73?"


def test_stage3_testmode_answers_echo_and_support_long_splits_without_ai(tmp_path: Path) -> None:
    async def scenario() -> list[str]:
        h = await build(tmp_path / "s.db", paid_enabled=False, answerer=stage3_answerer)
        await h.pipeline.handle(make_message(f"<@{BOT_ID}> Hello @everyone!"))
        h.clock.advance(20)
        await h.pipeline.handle(make_message(f"<@{BOT_ID}> long test", created_at=h.clock.now()))
        assert h.provider.calls == []
        await h.state.close()
        return h.sender.texts

    short, long_reply = asyncio.run(scenario())
    assert "Stage 3 test mode." in short
    assert "@\u200beveryone" in short
    assert len(long_reply) > 2000
    assert long_reply.startswith("Stage 3 long test answer.")
