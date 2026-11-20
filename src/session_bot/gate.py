"""First, free check on every incoming message: ignore it, deny it, or admit it.

Uses only IDs from the event. Role and @everyone mentions never activate the bot; only a
direct user mention of this bot's ID does (D7, D8).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from session_bot.config import Profile

# Decision D7: fixed reply to a mention from a user without the configured role.
UNAUTHORIZED_REPLY = "get rekt bitch"


class GateDecision(Enum):
    IGNORE = "ignore"
    DENY = "deny"
    ADMIT = "admit"


@dataclass(frozen=True)
class IncomingMessage:
    """Transport-neutral view of a Discord message built by the Discord adapter."""

    message_id: int
    guild_id: int | None
    channel_id: int
    author_id: int
    author_is_bot: bool
    webhook_id: int | None
    author_role_ids: frozenset[int]
    mentioned_user_ids: frozenset[int]
    content: str
    created_at: datetime
    reference_message_id: int | None = None


def gate(message: IncomingMessage, profile: Profile) -> GateDecision:
    """Decide whether an incoming Discord message is ignored, denied, or admitted."""
    if message.author_is_bot or message.webhook_id is not None:
        return GateDecision.IGNORE
    if message.author_id == profile.bot_user_id:
        return GateDecision.IGNORE
    if message.guild_id != profile.guild_id:
        return GateDecision.IGNORE
    if message.channel_id not in profile.channel_ids:
        return GateDecision.IGNORE
    if profile.bot_user_id not in message.mentioned_user_ids:
        return GateDecision.IGNORE
    if not message.author_role_ids & profile.role_ids:
        return GateDecision.DENY
    return GateDecision.ADMIT


def question_text(message: IncomingMessage, bot_user_id: int) -> str:
    """Return message text with this bot's mention tokens stripped."""
    return re.sub(rf"<@!?{bot_user_id}>", " ", message.content).strip()
