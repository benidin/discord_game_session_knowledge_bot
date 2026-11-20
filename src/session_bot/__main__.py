"""Run one campaign session-knowledge bot service.

    uv run python -m session_bot --profile PATH                  # real answers (Stage 4+)
    uv run python -m session_bot --profile PATH --test-answers   # Stage 3 dry-run, no AI/corpus
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sqlite3
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import aiohttp

from session_bot.admission import Admission, StaticReplyLimiter
from session_bot.bounded import (
    BoundedCaller,
    CompletionRequest,
    CompletionResponse,
    estimate_input_tokens,
)
from session_bot.config import Profile, ProfileError, load_profile
from session_bot.credentials import CredentialError, read_credential
from session_bot.discord_transport import DiscordSender, RoleChecker, SessionBotClient
from session_bot.knowledge.corpus import CorpusError, CorpusInfo, open_corpus
from session_bot.knowledge.schema import AUDIENCE_PLAYER
from session_bot.pipeline import (
    Answerer,
    AnswerRequest,
    AnswerResult,
    AuditInfo,
    Pipeline,
    Services,
    UsageLookup,
)
from session_bot.providers.openrouter import CompletionClient, KeyUsageService, OpenRouterProvider
from session_bot.state import StateError, StateRunner
from session_bot.testmode import stage3_answerer

log = logging.getLogger("session_bot")


class NoProvider:
    """Placeholder provider used in `--test-answers` mode (zero paid calls)."""

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        raise RuntimeError("no model provider is configured")


def no_token_counter(request: CompletionRequest) -> int:
    raise RuntimeError("no token counter is configured")


async def _stage3_unwired_answerer(
    request: AnswerRequest, caller: BoundedCaller
) -> AnswerResult:
    """Placeholder until Stage 4 implements the session Q&A engine."""
    return AnswerResult(
        "unverified",
        "Session Q&A engine is not yet enabled (Stage 4 pending).",
        audit=AuditInfo("stage3-qa-unwired"),
    )


def now() -> datetime:
    return datetime.now(UTC)


async def serve(
    profile: Profile,
    token: str,
    openrouter_key: str | None,
    corpus: tuple[sqlite3.Connection, CorpusInfo] | None,
) -> None:
    """Start the Discord bot client and state/provider lifecycle for one profile."""
    state = await StateRunner.open(profile.state_path)
    session: aiohttp.ClientSession | None = None
    try:
        session = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=profile.limits.request_deadline_seconds)
        )
        interrupted, unknown = await state.call(lambda s: s.recover_after_restart(now()))
        if interrupted or unknown:
            log.warning(
                "after restart: %d request(s) interrupted, %d call(s) with unknown "
                "billing; none are replayed",
                interrupted,
                unknown,
            )
        client = SessionBotClient(profile)
        provider: CompletionClient = NoProvider()
        answerer: Answerer = stage3_answerer
        usage: UsageLookup | None = None
        count_tokens = no_token_counter
        corpus_sha, policy_version = "", 0
        if openrouter_key is not None and corpus is not None:
            _con, info = corpus
            provider = OpenRouterProvider(session, openrouter_key)
            answerer = _stage3_unwired_answerer
            usage = KeyUsageService(session, openrouter_key)
            count_tokens = estimate_input_tokens
            corpus_sha, policy_version = info.sha256, info.policy_version

        client.pipeline = Pipeline(
            Services(
                profile=profile,
                state=state,
                admission=Admission(profile.limits, time.monotonic),
                static_limiter=StaticReplyLimiter(
                    profile.limits.static_reply_cooldown_seconds, time.monotonic
                ),
                provider=provider,
                answerer=answerer,
                still_authorized=RoleChecker(client, profile),
                sender=DiscordSender(client),
                count_input_tokens=count_tokens,
                now=now,
                monotonic=time.monotonic,
                usage=usage,
                corpus_sha256=corpus_sha,
                policy_version=policy_version,
            )
        )
        if not profile.paid_enabled:
            log.warning("paid mode is off: questions get the 'answering is turned off' reply")
        async with client:
            await client.start(token)
    finally:
        if session is not None:
            await session.close()
        if corpus is not None:
            corpus[0].close()
        await state.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m session_bot")
    parser.add_argument("--profile", type=Path, required=True, help="profile TOML file")
    parser.add_argument(
        "--test-answers",
        action="store_true",
        help="reply with Stage 3 test answers; no AI calls or corpus",
    )
    args = parser.parse_args(argv)

    try:
        profile = load_profile(args.profile)
    except ProfileError as exc:
        print(f"profile error: {exc}", file=sys.stderr)
        return 2

    openrouter_key: str | None = None
    corpus: tuple[sqlite3.Connection, CorpusInfo] | None = None
    try:
        token = read_credential(profile.discord_token_credential)
        if not args.test_answers:
            openrouter_key = read_credential(profile.openrouter_key_credential)
    except CredentialError as exc:
        print(f"credential error: {exc}", file=sys.stderr)
        return 2

    if not args.test_answers:
        try:
            corpus = open_corpus(
                profile.corpus_path,
                expected_sha256=profile.corpus_sha256,
                expected_campaign_id=profile.campaign_id,
                expected_audience=AUDIENCE_PLAYER,
            )
        except CorpusError as exc:
            print(f"corpus error: {exc}", file=sys.stderr)
            return 2

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    logging.getLogger("discord").setLevel(logging.WARNING)
    try:
        asyncio.run(serve(profile, token, openrouter_key, corpus))
    except StateError as exc:
        if corpus is not None:
            corpus[0].close()
        log.error("state error: %s", exc)
        return 2
    except KeyboardInterrupt:
        if corpus is not None:
            corpus[0].close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
