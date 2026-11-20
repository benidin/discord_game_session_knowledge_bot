"""Contract for `@bot usage`: parse OpenRouter's current-key response and format a reply.

Only allowlisted numeric fields are read. Key labels, raw JSON, and account-wide balances
are never shown. Missing or null values are reported as unavailable or "no limit", never zero.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime


class UsageUnavailable(Exception):
    """The OpenRouter key usage response was unavailable or malformed."""


@dataclass(frozen=True)
class KeyUsage:
    usage_total: float | None
    usage_monthly: float | None
    usage_daily: float | None
    limit: float | None
    limit_remaining: float | None
    limit_reset: str | None


def _number(data: dict[str, object], key: str) -> float | None:
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def parse_key_response(payload: object) -> KeyUsage:
    """Parse allowlisted numeric fields from OpenRouter `GET /api/v1/key` JSON."""
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
        raise UsageUnavailable("unexpected response shape")
    data: dict[str, object] = payload["data"]
    reset = data.get("limit_reset")
    return KeyUsage(
        usage_total=_number(data, "usage"),
        usage_monthly=_number(data, "usage_monthly"),
        usage_daily=_number(data, "usage_daily"),
        limit=_number(data, "limit"),
        limit_remaining=_number(data, "limit_remaining"),
        limit_reset=reset if isinstance(reset, str) and reset.isalpha() else None,
    )


def _usd(value: float | None) -> str:
    return "unavailable" if value is None else f"${value:,.2f}"


def _local(moment: datetime) -> str:
    """Return a Discord timestamp rendered in each reader's own time zone."""
    return f"<t:{int(moment.timestamp())}:f>"


def format_usage(usage: KeyUsage, retrieved_at: datetime) -> str:
    """Format allowlisted key usage details for Discord."""
    now = retrieved_at.astimezone(UTC)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month_start = day_start.replace(day=1)
    lines = [
        f"OpenRouter usage for this campaign's key (retrieved {_local(now)}):",
        f"Today (since {_local(day_start)}): {_usd(usage.usage_daily)}",
        f"This month (since {_local(month_start)}): {_usd(usage.usage_monthly)}",
        f"All time on this key: {_usd(usage.usage_total)}",
    ]
    if usage.limit is None:
        lines.append("No key spending limit configured.")
    else:
        reset = f", resets {usage.limit_reset}" if usage.limit_reset else ""
        lines.append(f"Key limit: {_usd(usage.limit)}{reset}")
        lines.append(f"Remaining on this key: {_usd(usage.limit_remaining)}")
    return "\n".join(lines)
