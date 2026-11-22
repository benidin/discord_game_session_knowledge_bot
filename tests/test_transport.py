from __future__ import annotations

import asyncio
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import discord
import pytest

from session_bot.discord_transport import (
    DiscordSender,
    RoleChecker,
    SessionBotClient,
    build_intents,
    split_message,
    to_incoming,
)
from session_bot.pipeline import PartialSend
from tests.fakes import (
    BOT_ID,
    CHANNEL_ID,
    GUILD_ID,
    ROLE_ID,
    START,
    USER_ID,
    make_message,
    make_profile,
)

SRC = Path(__file__).parent.parent / "src" / "session_bot"


def test_only_guild_and_guild_message_intents_are_enabled() -> None:
    enabled = {name for name, on in build_intents() if on}
    assert enabled == {"guilds", "guild_messages"}


def test_client_keeps_no_message_or_member_cache_and_never_pings(tmp_path: Path) -> None:
    client = SessionBotClient(make_profile(tmp_path / "s.db"))
    assert client._connection.max_messages is None
    assert client._connection.member_cache_flags.value == 0
    mentions = client.allowed_mentions
    assert mentions is not None
    assert not (mentions.everyone)
    assert not (mentions.users)
    assert not (mentions.roles)
    assert not (mentions.replied_user)


FORBIDDEN = [
    r"\.history\(",
    r"fetch_message",
    r"\.resolved\b",
    r"Intents\.(all|default)\(",
    r"message_content\s*=\s*True",
    r"members\s*=\s*True",
    r"presences\s*=\s*True",
]


def test_source_has_no_history_fetch_or_broad_intents() -> None:
    hits = [
        f"{path.relative_to(SRC)}: {pattern}"
        for path in sorted(SRC.rglob("*.py"))
        for pattern in FORBIDDEN
        if re.search(pattern, path.read_text(encoding="utf-8"))
    ]
    assert hits == []


def fake_discord_message(**overrides: Any) -> discord.Message:
    fields: dict[str, Any] = {
        "type": discord.MessageType.default,
        "reference": None,
        "id": 1,
        "guild": SimpleNamespace(id=GUILD_ID),
        "channel": SimpleNamespace(id=CHANNEL_ID),
        "author": SimpleNamespace(id=USER_ID, bot=False, roles=[SimpleNamespace(id=ROLE_ID)]),
        "webhook_id": None,
        "mentions": [SimpleNamespace(id=BOT_ID)],
        "content": f"<@{BOT_ID}> hi",
        "created_at": START,
    }
    fields.update(overrides)
    return cast(discord.Message, SimpleNamespace(**fields))


def reference(kind: discord.MessageReferenceType, channel_id: int = CHANNEL_ID) -> Any:
    return SimpleNamespace(type=kind, message_id=77, channel_id=channel_id)


def test_only_same_channel_replies_carry_a_reference() -> None:
    reply = fake_discord_message(
        type=discord.MessageType.reply,
        reference=reference(discord.MessageReferenceType.default),
    )
    forward = fake_discord_message(reference=reference(discord.MessageReferenceType.forward))
    other_channel = fake_discord_message(
        type=discord.MessageType.reply,
        reference=reference(discord.MessageReferenceType.default, channel_id=CHANNEL_ID + 1),
    )
    assert (incoming := to_incoming(reply)) is not None
    assert incoming.reference_message_id == 77
    assert (incoming := to_incoming(forward)) is not None
    assert incoming.reference_message_id is None
    assert (incoming := to_incoming(other_channel)) is not None
    assert incoming.reference_message_id is None


def test_system_messages_are_dropped_and_roleless_authors_have_no_roles() -> None:
    assert to_incoming(fake_discord_message(type=discord.MessageType.pins_add)) is None
    user = SimpleNamespace(id=USER_ID, bot=False)  # User without .roles
    incoming = to_incoming(fake_discord_message(author=user))
    assert incoming is not None
    assert incoming.author_role_ids == frozenset()


def test_split_respects_the_limit_and_paragraph_boundaries() -> None:
    paragraphs = [f"Paragraph {n}. " + "word " * 150 for n in range(6)]
    text = "\n\n".join(paragraphs)
    parts = split_message(text)
    assert all(len(p) <= 2000 for p in parts)
    assert all(p.startswith("Paragraph") for p in parts)
    assert " ".join(parts).split() == text.split()

    unbroken = split_message("x" * 4500)
    assert [len(p) for p in unbroken] == [2000, 2000, 500]


class FakeChannel:
    def __init__(self, fail_on: int | None = None, typing_fails: bool = False) -> None:
        self.calls: list[dict[str, Any]] = []
        self.typings = 0
        self._fail_on = fail_on
        self._typing_fails = typing_fails

    async def typing(self) -> None:
        if self._typing_fails:
            raise discord.HTTPException(cast(Any, SimpleNamespace(status=403, reason="x")), "x")
        self.typings += 1

    async def send(self, content: str, **kwargs: Any) -> Any:
        if len(self.calls) == self._fail_on:
            raise discord.HTTPException(cast(Any, SimpleNamespace(status=500, reason="x")), "x")
        self.calls.append({"content": content, **kwargs})
        return SimpleNamespace(id=1000 + len(self.calls))


def sender_for(channel: FakeChannel) -> DiscordSender:
    client = SimpleNamespace(get_partial_messageable=lambda channel_id: channel)
    return DiscordSender(cast(discord.Client, client))


def test_sender_replies_once_without_pings_or_previews() -> None:
    channel = FakeChannel()
    ids = asyncio.run(sender_for(channel).send(CHANNEL_ID, 55, "x " * 1500))
    assert ids == [1001, 1002]
    first, second = channel.calls
    assert first["reference"].message_id == 55
    assert "reference" not in second
    for call in channel.calls:
        mentions = call["allowed_mentions"]
        assert not (mentions.everyone)
        assert not (mentions.users)
        assert not (mentions.roles)
        assert not (mentions.replied_user)
        assert call["mention_author"] is False
        assert call["suppress_embeds"] is True


def test_sender_reports_parts_posted_before_a_failure() -> None:
    with pytest.raises(PartialSend) as failure:
        asyncio.run(sender_for(FakeChannel(fail_on=1)).send(CHANNEL_ID, 55, "x " * 1500))
    assert failure.value.sent_ids == [1001]


def test_typing_is_refreshed_until_the_block_ends(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("session_bot.discord_transport.TYPING_REFRESH_SECONDS", 0.01)
    channel = FakeChannel()

    async def scenario() -> tuple[int, int]:
        async with sender_for(channel).typing(CHANNEL_ID):
            await asyncio.sleep(0.05)
        during = channel.typings
        await asyncio.sleep(0.05)
        return during, channel.typings

    during, after = asyncio.run(scenario())
    assert during >= 2
    assert after == during


def test_typing_failure_never_stops_the_answer() -> None:
    async def scenario() -> str:
        async with sender_for(FakeChannel(typing_fails=True)).typing(CHANNEL_ID):
            await asyncio.sleep(0.01)
            return "answered"

    assert asyncio.run(scenario()) == "answered"


class BlockingTypingChannel(FakeChannel):
    def __init__(self) -> None:
        super().__init__()
        self.started = asyncio.Event()
        self.cleaned_up = False

    async def typing(self) -> None:
        self.typings += 1
        self.started.set()
        try:
            await asyncio.Future()
        finally:
            self.cleaned_up = True


def test_typing_context_awaits_task_cancellation_on_exit() -> None:
    channel = BlockingTypingChannel()

    async def scenario() -> tuple[bool, list[asyncio.Task[Any]]]:
        async with sender_for(channel).typing(CHANNEL_ID):
            await channel.started.wait()
        pending = [
            task
            for task in asyncio.all_tasks()
            if task is not asyncio.current_task() and not task.done()
        ]
        return channel.cleaned_up, pending

    cleaned_up, pending = asyncio.run(scenario())
    assert cleaned_up is True
    assert pending == []


def checker(tmp_path: Path, fetch: Any, guild_present: bool = True) -> RoleChecker:
    guild = SimpleNamespace(fetch_member=fetch)
    client = SimpleNamespace(get_guild=lambda guild_id: guild if guild_present else None)
    return RoleChecker(cast(discord.Client, client), make_profile(tmp_path / "s.db"))


def member_with(*role_ids: int) -> Any:
    async def fetch(member_id: int) -> Any:
        return SimpleNamespace(roles=[SimpleNamespace(id=r) for r in role_ids])

    return fetch


async def not_found(member_id: int) -> Any:
    raise discord.NotFound(cast(Any, SimpleNamespace(status=404, reason="Not Found")), "gone")


@pytest.mark.parametrize(
    ("fetch", "guild_present", "expected"),
    [
        pytest.param(member_with(GUILD_ID, ROLE_ID), True, True, id="has-role"),
        pytest.param(member_with(GUILD_ID), True, False, id="role-removed"),
        pytest.param(not_found, True, False, id="left-server"),
        pytest.param(member_with(ROLE_ID), False, False, id="server-unavailable"),
    ],
)
def test_role_recheck_fails_closed(
    tmp_path: Path, fetch: Any, guild_present: bool, expected: bool
) -> None:
    assert asyncio.run(checker(tmp_path, fetch, guild_present)(make_message())) is expected


def test_wrong_bot_identity_shuts_down_and_handles_nothing(tmp_path: Path) -> None:
    client = SessionBotClient(make_profile(tmp_path / "s.db"))
    client._connection.user = cast(Any, SimpleNamespace(id=BOT_ID + 1))
    closed: list[bool] = []

    async def close() -> None:
        closed.append(True)

    handled: list[object] = []

    class RecordingPipeline:
        async def handle(self, message: object) -> None:
            handled.append(message)

    client.close = close  # type: ignore[method-assign]
    client.pipeline = cast(Any, RecordingPipeline())

    async def scenario() -> None:
        await client.on_ready()
        await client.on_message(fake_discord_message())

    asyncio.run(scenario())
    assert closed == [True]
    assert handled == []
