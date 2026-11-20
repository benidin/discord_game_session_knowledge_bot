"""Conversation and audit retention arithmetic (D9, D13).

A conversation expires two calendar months after its latest successfully posted bot
answer (UTC, clamped to the target month's last day).
"""

from __future__ import annotations

import calendar
from datetime import UTC, datetime

CONVERSATION_RETENTION_MONTHS = 2


def add_calendar_months(when: datetime, months: int) -> datetime:
    """Advance `when` (UTC) by `months` calendar months, clamping to month-end."""
    if when.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    when = when.astimezone(UTC)
    years, month_index = divmod(when.month - 1 + months, 12)
    year = when.year + years
    month = month_index + 1
    day = min(when.day, calendar.monthrange(year, month)[1])
    return when.replace(year=year, month=month, day=day)


def conversation_expiry(last_answer_posted_at: datetime) -> datetime:
    """Compute the UTC expiration timestamp for a conversation or audit entry."""
    return add_calendar_months(last_answer_posted_at, CONVERSATION_RETENTION_MONTHS)
