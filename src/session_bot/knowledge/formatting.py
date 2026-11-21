"""Ping-safe Discord citation and source formatting from trusted SQLite metadata."""

from __future__ import annotations

import re
from collections.abc import Sequence

_MENTION_RE = re.compile(r"@(everyone|here)", re.IGNORECASE)
_DATE_PREFIX_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")


def escape_mentions(text: str) -> str:
    """Neutralize Discord pings (`@everyone`, `@here`, `<@`) with zero-width spaces."""
    text = _MENTION_RE.sub("@\u200b\\1", text)
    return text.replace("<@", "<@\u200b")


def recap_jump_url(
    guild_id: int | None,
    recap_channel_id: str | None,
    recap_message_id: str | None,
) -> str | None:
    """Build a Discord recap jump URL when trusted guild/channel/message IDs exist."""
    if guild_id is None or guild_id <= 0:
        return None
    if not recap_channel_id or not recap_message_id:
        return None
    chan = recap_channel_id.strip()
    msg = recap_message_id.strip()
    if not (chan.isdigit() and msg.isdigit()):
        return None
    return f"https://discord.com/channels/{guild_id}/{chan}/{msg}"


def session_label(
    session_num: int | None,
    session_id: str,
    started_at_utc: str = "",
) -> str:
    """Format `Session N (YYYY-MM-DD)` or fallback to `session_id`."""
    base = f"Session {session_num}" if session_num is not None else session_id
    match = _DATE_PREFIX_RE.match(started_at_utc.strip())
    if match:
        return f"{base} ({match.group(1)})" if base else match.group(1)
    return base


def format_source_citation(
    *,
    item_id: str,
    kind: str,
    session_id: str = "",
    session_num: int | None = None,
    started_at_utc: str = "",
    start_ts: str | None = None,
    end_ts: str | None = None,
    style_name: str | None = None,
    heading: str | None = None,
    scene_title: str | None = None,
    guild_id: int | None = None,
    recap_channel_id: str | None = None,
    recap_message_id: str | None = None,
) -> str:
    """Render one `- ... [ID] <url>` source line purely from trusted SQLite metadata."""
    safe_id = escape_mentions(item_id)
    if kind == "campaign_state":
        if session_num is not None:
            return f"- Campaign State (as of Session {session_num}) [{safe_id}]"
        return f"- Campaign State [{safe_id}]"

    label = escape_mentions(session_label(session_num, session_id, started_at_utc))
    url = recap_jump_url(guild_id, recap_channel_id, recap_message_id)
    link = f" <{url}>" if url else ""

    if kind == "summary":
        parts = [escape_mentions(p.strip()) for p in (style_name, heading) if p and p.strip()]
        summary_desc = f" {' \u2014 '.join(parts)}" if parts else ""
        return f"- {label}{summary_desc} [{safe_id}]{link}"

    if start_ts and end_ts:
        ts_part = f" {start_ts}\u2013{end_ts}"
    elif start_ts:
        ts_part = f" {start_ts}"
    else:
        ts_part = ""
    scene_part = (
        f" ({escape_mentions(scene_title.strip())})" if kind == "scene" and scene_title else ""
    )
    return f"- {label}{ts_part}{scene_part} [{safe_id}]{link}"


def format_sources_block(lines: Sequence[str]) -> str:
    """Join deduplicated source lines under a `Sources` section."""
    cleaned = [line for line in lines if line]
    if not cleaned:
        return ""
    return "Sources\n" + "\n".join(cleaned)
