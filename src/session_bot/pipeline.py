"""Request pipeline: gate, deduplicate, admit, answer through the bounded caller, post.

Discord, the model provider, and the answer logic are injected so Stage 3 runs offline
against fakes. The Discord adapter (`discord_transport.py`) and Stage 4 answer engine plug
in here.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from session_bot.admission import Admission, AdmissionResult, QueueExpired, StaticReplyLimiter
from session_bot.bounded import (
    BoundedCaller,
    CompletionClient,
    CompletionRequest,
    PaidWorkDisabled,
    ProviderError,
    WorkLimitExceeded,
)
from session_bot.config import Profile
from session_bot.gate import UNAUTHORIZED_REPLY, GateDecision, IncomingMessage, gate, question_text
from session_bot.state import AuditEntry, InvocationKey, PriorTurn, StateRunner
from session_bot.usage import KeyUsage, UsageUnavailable, format_usage

log = logging.getLogger("session_bot.pipeline")

TOO_LONG_REPLY = "That question is too long. Please ask a shorter question about the campaign."
BUSY_REPLY = "I'm busy with other questions. Please try again in a minute."
OUTSTANDING_REPLY = "I'm still working on your previous question."
COOLDOWN_REPLY = "Please wait a few seconds before asking again."
PAUSED_REPLY = "Answering is turned off right now."
FAILED_REPLY = "I couldn't answer that right now. Please try again later."
ALLOWANCE_REPLY = (
    "This campaign's AI allowance is used up or the key was refused, so answering "
    "is paused. An admin can check with `usage`."
)
USAGE_UNAVAILABLE_REPLY = "Usage information is unavailable right now."
USAGE_COMMAND = "usage"
HELP_COMMAND = "help"
REPORT_COMMAND = "report"
REPORT_REASON_CHARS = 500
REPORT_THANKS = "Thanks, I've flagged that answer for review."
REPORT_HOW = "To flag an answer, reply to it with a mention, `report`, and a short reason."

MAX_RECENT_TURNS = 6  # D9 / ARCHITECTURE: root plus up to 6 recent turns

_ADMISSION_REPLIES = {
    AdmissionResult.BUSY: BUSY_REPLY,
    AdmissionResult.USER_OUTSTANDING: OUTSTANDING_REPLY,
    AdmissionResult.COOLDOWN: COOLDOWN_REPLY,
}


def help_text(bot_user_id: int) -> str:
    """Return the static `help` reply. Mention renders as bot's name; replies never ping."""
    me = f"<@{bot_user_id}>"
    return (
        "**How to use me**\n"
        f"- **Ask:** mention me with a question about past sessions or table rulings, e.g. {me} "
        "what did we agree to in Session 73?\n"
        "- **Follow up:** reply to my answer with the @ mention turned on.\n"
        "- **What I cover:** player-visible session history, NPCs/deals/loot/quests, and "
        "house rules or table rulings made during play. Not GM prep notes or future spoilers.\n"
        f"- **Flag a bad answer:** reply to it with {me} report and a short reason.\n"
        f"- **Spending:** {me} usage shows this campaign's AI key allowance.\n"
        f"- **This message:** {me} help\n"
        "See the pinned message for what the bot stores."
    )


@dataclass(frozen=True)
class AnswerRequest:
    question: str
    history: tuple[PriorTurn, ...] = ()


@dataclass(frozen=True)
class AuditInfo:
    """Internal outcome metadata recorded when `[audit] enabled = true`. Never posted."""

    reason: str = ""
    model_replies: tuple[str, ...] = ()
    evidence: tuple[dict[str, object], ...] = ()
    lookups: tuple[dict[str, object], ...] = ()


@dataclass(frozen=True)
class AnswerResult:
    kind: str  # "answer", "clarification", "insufficient", "refusal", or "unverified"
    text: str
    evidence_ids: tuple[str, ...] = ()
    audit: AuditInfo = field(default_factory=AuditInfo)

    @property
    def is_session_answer(self) -> bool:
        """True if this result is saved as a conversation turn and renews retention."""
        return self.kind in ("answer", "clarification", "insufficient")


# Answers an admitted question. All paid work goes through BoundedCaller.
Answerer = Callable[[AnswerRequest, BoundedCaller], Awaitable[AnswerResult]]


class UsageLookup(Protocol):
    async def lookup(self) -> tuple[KeyUsage, datetime]: ...


class PartialSend(Exception):
    """Sending failed partway; `sent_ids` are the parts that were posted."""

    def __init__(self, sent_ids: list[int]) -> None:
        super().__init__(f"{len(sent_ids)} part(s) posted before failure")
        self.sent_ids = sent_ids


class Sender(Protocol):
    async def send(self, channel_id: int, reply_to_message_id: int, text: str) -> list[int]:
        """Post text as a reply without pings; returns posted message IDs or raises PartialSend."""
        ...

    def typing(self, channel_id: int) -> AbstractAsyncContextManager[None]:
        """Show typing indicator while the block runs; never raises."""
        ...


@dataclass(frozen=True)
class Services:
    profile: Profile
    state: StateRunner
    admission: Admission
    static_limiter: StaticReplyLimiter
    provider: CompletionClient
    answerer: Answerer
    # Re-reads the author's current roles; False if they no longer qualify.
    still_authorized: Callable[[IncomingMessage], Awaitable[bool]]
    sender: Sender
    count_input_tokens: Callable[[CompletionRequest], int]
    now: Callable[[], datetime]
    monotonic: Callable[[], float]
    usage: UsageLookup | None = None
    corpus_sha256: str = ""
    policy_version: int = 0


class Pipeline:
    """End-to-end Discord request pipeline."""

    def __init__(self, services: Services) -> None:
        self._s = services
        # Set when OpenRouter refuses the key; cleared by a usage check showing remaining allowance.
        self._paid_blocked = False

    async def handle(self, message: IncomingMessage) -> None:
        s = self._s
        profile = s.profile
        decision = gate(message, profile)
        if decision is GateDecision.IGNORE:
            return
        if decision is GateDecision.DENY:
            await self._static(message, UNAUTHORIZED_REPLY)
            return
        assert message.guild_id is not None

        now = s.now()
        if (now - message.created_at).total_seconds() > profile.limits.max_event_age_seconds:
            return
        key = InvocationKey(
            profile.bot_user_id,
            message.guild_id,
            message.channel_id,
            message.message_id,
        )
        invocation_id = await s.state.call(
            lambda st: st.claim_invocation(key, message.author_id, now)
        )
        if invocation_id is None:
            return  # already handled, including before a restart

        question = question_text(message, profile.bot_user_id)
        if not question:
            await self._set_status(invocation_id, "rejected")
            return
        if len(question) > profile.limits.max_input_chars:
            await self._set_status(invocation_id, "rejected")
            await self._audit(message, invocation_id, question, "rejected", "too-long")
            await self._static(message, TOO_LONG_REPLY)
            return
        command = question.lower()
        if command == REPORT_COMMAND or command.startswith(REPORT_COMMAND + " "):
            await self._report(message, question[len(REPORT_COMMAND) :].strip())
            await self._set_status(invocation_id, "completed")
            return
        if command == USAGE_COMMAND:
            await self._usage(message)
            await self._set_status(invocation_id, "completed")
            return
        if command == HELP_COMMAND:
            await self._static(message, help_text(profile.bot_user_id))
            await self._set_status(invocation_id, "completed")
            return
        if self._paid_blocked:
            await self._set_status(invocation_id, "rejected")
            await self._audit(message, invocation_id, question, "rejected", "allowance-paused")
            await self._static(message, ALLOWANCE_REPLY)
            return

        result, ticket = s.admission.try_admit(message.author_id)
        if ticket is None:
            await self._set_status(invocation_id, "rejected")
            await self._audit(
                message, invocation_id, question, "rejected", f"admission:{result.value}"
            )
            await self._static(message, _ADMISSION_REPLIES[result])
            return
        try:
            await s.admission.run(ticket, lambda: self._answer(message, invocation_id, question))
        except QueueExpired:
            await self._set_status(invocation_id, "expired")
            await self._audit(message, invocation_id, question, "expired", "queue-expired")
            await self._static(message, BUSY_REPLY)

    async def _answer(self, message: IncomingMessage, invocation_id: int, question: str) -> None:
        s = self._s
        profile = s.profile
        assert message.guild_id is not None
        guild_id = message.guild_id
        if not await s.still_authorized(message):
            await self._set_status(invocation_id, "rejected")
            await self._audit(message, invocation_id, question, "rejected", "role-revoked")
            return
        await self._set_status(invocation_id, "running")

        parent = None
        if message.reference_message_id is not None:
            ref, now = message.reference_message_id, s.now()
            parent = await s.state.call(
                lambda st: st.find_answer_turn(guild_id, message.channel_id, ref, now)
            )

        history: tuple[PriorTurn, ...] = ()
        if parent is not None:
            branch_end = parent
            history = tuple(
                await s.state.call(lambda st: st.branch(branch_end, MAX_RECENT_TURNS))
            )

        caller = BoundedCaller(
            provider=s.provider,
            state=s.state,
            invocation_id=invocation_id,
            limits=profile.limits,
            paid_enabled=profile.paid_enabled,
            count_input_tokens=s.count_input_tokens,
            deadline=s.monotonic() + profile.limits.request_deadline_seconds,
            monotonic=s.monotonic,
            now=s.now,
        )
        try:
            async with s.sender.typing(message.channel_id):
                outcome = await s.answerer(AnswerRequest(question, history), caller)
        except PaidWorkDisabled:
            await self._set_status(invocation_id, "failed")
            await self._audit(message, invocation_id, question, "failed", "paid-disabled")
            await self._reply(message, PAUSED_REPLY)
            return
        except ProviderError as exc:
            if exc.billing_refused:
                self._paid_blocked = True
                log.warning("OpenRouter refused the key; answering paused for this profile")
            await self._set_status(invocation_id, "failed")
            await self._audit(
                message, invocation_id, question, "failed", f"provider-error:{exc}"
            )
            await self._reply(message, ALLOWANCE_REPLY if exc.billing_refused else FAILED_REPLY)
            return
        except (WorkLimitExceeded, TimeoutError) as exc:
            await self._set_status(invocation_id, "failed")
            await self._audit(
                message,
                invocation_id,
                question,
                "failed",
                f"{type(exc).__name__}:{exc}",
            )
            await self._reply(message, FAILED_REPLY)
            return

        conversation_id = None if parent is None else parent.conversation_id
        if not outcome.is_session_answer:
            # Refusals and unverified results are not saved and never renew retention.
            await self._set_status(
                invocation_id, "rejected" if outcome.kind == "refusal" else "failed"
            )
            await self._audit(
                message,
                invocation_id,
                question,
                outcome.kind,
                outcome.audit.reason,
                outcome.text,
                outcome.audit,
                conversation_id,
            )
            await self._reply(message, outcome.text)
            return
        answer = outcome.text

        if not await s.still_authorized(message):
            await self._set_status(invocation_id, "rejected")
            await self._audit(
                message,
                invocation_id,
                question,
                "rejected",
                "role-revoked-before-posting",
                None,
                outcome.audit,
                conversation_id,
            )
            return

        now = s.now()
        turn = await s.state.call(
            lambda st: st.save_turn(
                guild_id=guild_id,
                channel_id=message.channel_id,
                question_message_id=message.message_id,
                question=question,
                answer=answer,
                parent=parent,
                now=now,
                evidence_ids=outcome.evidence_ids,
                corpus_sha256=s.corpus_sha256,
                policy_version=s.policy_version,
            )
        )
        try:
            posted = await s.sender.send(message.channel_id, message.message_id, answer)
        except PartialSend as exc:
            # Keep replies to posted parts working, but incomplete answers do not renew expiry.
            sent, failed_at = exc.sent_ids, s.now()
            await s.state.call(lambda st: st.record_posted(turn, sent, failed_at, renew=False))
            await self._set_status(invocation_id, "failed")
            await self._audit(
                message,
                invocation_id,
                question,
                outcome.kind,
                "partial-send",
                answer,
                outcome.audit,
                turn.conversation_id,
            )
            return

        posted_at = s.now()
        await s.state.call(lambda st: st.record_posted(turn, posted, posted_at))
        await self._set_status(invocation_id, "completed")
        await self._audit(
            message,
            invocation_id,
            question,
            outcome.kind,
            outcome.audit.reason,
            answer,
            outcome.audit,
            turn.conversation_id,
        )

    async def _audit(
        self,
        message: IncomingMessage,
        invocation_id: int,
        question: str,
        outcome: str,
        reason: str,
        posted: str | None = None,
        info: AuditInfo | None = None,
        conversation_id: int | None = None,
    ) -> None:
        """Audit mode (D13): record an accepted question's outcome when enabled."""
        s = self._s
        if not s.profile.audit_enabled:
            return
        assert message.guild_id is not None
        info = info or AuditInfo()
        entry = AuditEntry(
            guild_id=message.guild_id,
            channel_id=message.channel_id,
            message_id=message.message_id,
            author_id=message.author_id,
            question=question[: s.profile.limits.max_input_chars],
            outcome=outcome,
            reason=reason,
            posted_text=posted,
            model_replies=info.model_replies,
            evidence=info.evidence,
            lookups=info.lookups,
            invocation_id=invocation_id,
            conversation_id=conversation_id,
        )
        now = s.now()
        await s.state.call(lambda st: st.record_audit(entry, now))

    async def _report(self, message: IncomingMessage, reason: str) -> None:
        """`report <reason>` as a reply to a bot answer flags it for review with zero LLM cost."""
        s = self._s
        assert message.guild_id is not None
        guild_id, now = message.guild_id, s.now()
        turn = None
        if message.reference_message_id is not None:
            ref = message.reference_message_id
            turn = await s.state.call(
                lambda st: st.find_answer_turn(guild_id, message.channel_id, ref, now)
            )
        text = REPORT_HOW
        if turn is not None and message.reference_message_id is not None:
            answer_id, found = message.reference_message_id, turn
            await s.state.call(
                lambda st: st.add_report(
                    guild_id=guild_id,
                    channel_id=message.channel_id,
                    reporter_id=message.author_id,
                    answer_message_id=answer_id,
                    turn=found,
                    reason=reason[:REPORT_REASON_CHARS],
                    now=now,
                )
            )
            text = REPORT_THANKS
        if not s.static_limiter.allow(message.author_id):
            return
        try:
            await s.sender.send(message.channel_id, message.message_id, text)
        except PartialSend:
            log.warning("report reply could not be sent")

    async def _usage(self, message: IncomingMessage) -> None:
        """Deterministic `usage` command: zero LLM cost, works while answering is paused."""
        if not self._s.static_limiter.allow(message.author_id):
            return
        text = USAGE_UNAVAILABLE_REPLY
        if self._s.usage is not None:
            try:
                usage, retrieved = await self._s.usage.lookup()
            except UsageUnavailable:
                pass
            else:
                text = format_usage(usage, retrieved)
                if usage.limit_remaining is None or usage.limit_remaining > 0:
                    self._paid_blocked = False
        try:
            await self._s.sender.send(message.channel_id, message.message_id, text)
        except PartialSend:
            log.warning("usage reply could not be sent")

    async def _reply(self, message: IncomingMessage, text: str) -> None:
        """Reply to an admitted question (refusal, clarification, failure)."""
        try:
            await self._s.sender.send(message.channel_id, message.message_id, text)
        except PartialSend:
            log.warning("reply could not be sent")

    async def _static(self, message: IncomingMessage, text: str) -> None:
        if self._s.static_limiter.allow(message.author_id):
            try:
                await self._s.sender.send(message.channel_id, message.message_id, text)
            except PartialSend:
                log.warning("static reply could not be sent")

    async def _set_status(self, invocation_id: int, status: str) -> None:
        now = self._s.now()
        await self._s.state.call(lambda st: st.set_invocation_status(invocation_id, status, now))
