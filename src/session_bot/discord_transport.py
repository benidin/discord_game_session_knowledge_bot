"""Discord adapter: minimal intents, no message/member caches, no history access, no pings.

Only the event's own data is used. The bot never fetches channel history or referenced
messages; a reply is linked to a conversation only through locally stored answer IDs (D8).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import sys
import traceback
from collections.abc import AsyncIterator
from typing import Any

import aiohttp
import discord

from session_bot.config import Profile
from session_bot.gate import IncomingMessage
from session_bot.pipeline import PartialSend, Pipeline

log = logging.getLogger("session_bot.discord")

MESSAGE_LIMIT = 2000
TYPING_REFRESH_SECONDS = 8  # one Discord typing indicator lasts ~10 s
_HANDLED_TYPES = frozenset({discord.MessageType.default, discord.MessageType.reply})


def build_intents() -> discord.Intents:
    """Return minimal intents (`guilds` and `guild_messages` only; Message Content OFF)."""
    intents = discord.Intents.none()
    intents.guilds = True
    intents.guild_messages = True
    return intents


def to_incoming(message: discord.Message) -> IncomingMessage | None:
    """Map a Discord message to `IncomingMessage`, or None for unsupported system messages."""
    if message.type not in _HANDLED_TYPES:
        return None
    reference_id = None
    ref = message.reference
    # Forwards and cross-channel references never carry context.
    if (
        ref is not None
        and ref.type is discord.MessageReferenceType.default
        and ref.channel_id == message.channel.id
    ):
        reference_id = ref.message_id
    author = message.author
    roles = getattr(author, "roles", None) or []
    return IncomingMessage(
        message_id=message.id,
        guild_id=message.guild.id if message.guild is not None else None,
        channel_id=message.channel.id,
        author_id=author.id,
        author_is_bot=author.bot,
        webhook_id=message.webhook_id,
        author_role_ids=frozenset(role.id for role in roles),
        mentioned_user_ids=frozenset(user.id for user in message.mentions),
        content=message.content,
        created_at=message.created_at,
        reference_message_id=reference_id,
    )


def split_message(text: str, limit: int = MESSAGE_LIMIT) -> list[str]:
    """Split text into parts of at most `limit` chars, preferring paragraph/line/word breaks."""
    parts: list[str] = []
    rest = text.strip()
    while len(rest) > limit:
        for separator in ("\n\n", "\n", " "):
            cut = rest.rfind(separator, 0, limit)
            if cut > 0:
                break
        else:
            cut = limit
        parts.append(rest[:cut].rstrip())
        rest = rest[cut:].lstrip()
    if rest:
        parts.append(rest)
    return parts


class DiscordSender:
    """Posts replies with all pings disabled and link previews suppressed."""

    def __init__(self, client: discord.Client) -> None:
        self._client = client

    async def send(self, channel_id: int, reply_to_message_id: int, text: str) -> list[int]:
        channel = self._client.get_partial_messageable(channel_id)
        sent: list[int] = []
        reply_to = discord.MessageReference(
            message_id=reply_to_message_id, channel_id=channel_id, fail_if_not_exists=False
        )
        for index, part in enumerate(split_message(text)):
            try:
                # discord.py handles rate-limit/gateway retries; other failures are not retried
                # here so a part is never posted twice.
                if index == 0:
                    posted = await channel.send(
                        part,
                        reference=reply_to,
                        allowed_mentions=discord.AllowedMentions.none(),
                        mention_author=False,
                        suppress_embeds=True,
                    )
                else:
                    posted = await channel.send(
                        part,
                        allowed_mentions=discord.AllowedMentions.none(),
                        mention_author=False,
                        suppress_embeds=True,
                    )
            except (discord.HTTPException, aiohttp.ClientError, TimeoutError) as exc:
                log.warning(
                    "send failed after %d of the answer's parts: %s",
                    len(sent),
                    type(exc).__name__,
                )
                raise PartialSend(sent) from None
            sent.append(posted.id)
        return sent

    @contextlib.asynccontextmanager
    async def typing(self, channel_id: int) -> AsyncIterator[None]:
        """Show typing indicator while answering; best-effort and never raises."""
        channel = self._client.get_partial_messageable(channel_id)

        async def keep_typing() -> None:
            while True:
                try:
                    await channel.typing()
                except (discord.HTTPException, aiohttp.ClientError, TimeoutError):
                    return
                await asyncio.sleep(TYPING_REFRESH_SECONDS)

        task = asyncio.create_task(keep_typing())
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


class RoleChecker:
    """Re-reads one member's current roles with a single REST lookup. Fails closed."""

    def __init__(self, client: discord.Client, profile: Profile) -> None:
        self._client = client
        self._profile = profile

    async def __call__(self, message: IncomingMessage) -> bool:
        guild = self._client.get_guild(self._profile.guild_id)
        if guild is None:
            return False
        try:
            member = await guild.fetch_member(message.author_id)
        except (discord.HTTPException, aiohttp.ClientError, TimeoutError) as exc:
            log.warning("role recheck failed: %s", type(exc).__name__)
            return False
        return bool({role.id for role in member.roles} & self._profile.role_ids)


class SessionBotClient(discord.Client):
    """Minimal-intent, cacheless Discord client wired to a single campaign Profile."""

    def __init__(self, profile: Profile) -> None:
        super().__init__(
            intents=build_intents(),
            max_messages=None,
            member_cache_flags=discord.MemberCacheFlags.none(),
            chunk_guilds_at_startup=False,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        self.profile = profile
        self.pipeline: Pipeline | None = None
        self.identity_ok = False

    async def on_ready(self) -> None:
        user = self.user
        if user is None or user.id != self.profile.bot_user_id:
            self.identity_ok = False
            log.error("logged in as a different bot than the profile expects; shutting down")
            await self.close()
            return
        if self.get_guild(self._profile_guild_id) is None:
            log.warning("the bot is not in this profile's server")
        others = sum(1 for g in self.guilds if g.id != self.profile.guild_id)
        if others:
            log.warning("the bot is in %d other server(s); their messages are ignored", others)
        self.identity_ok = True
        log.info("ready as profile %s", self.profile.profile_id)

    @property
    def _profile_guild_id(self) -> int:
        return self.profile.guild_id

    async def on_message(self, message: discord.Message) -> None:
        if not self.identity_ok or self.pipeline is None:
            return
        incoming = to_incoming(message)
        if incoming is not None:
            await self.pipeline.handle(incoming)

    async def on_error(self, event_method: str, /, *args: Any, **kwargs: Any) -> None:
        # Log exception type and stack only; never log event arguments or message content.
        error = sys.exc_info()[1]
        stack = "".join(traceback.format_tb(error.__traceback__)) if error else ""
        log.error("error in %s: %s\n%s", event_method, type(error).__name__, stack)
