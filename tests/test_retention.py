from __future__ import annotations

from datetime import UTC, datetime

import pytest

from session_bot.retention import conversation_expiry


@pytest.mark.parametrize(
    ("posted", "expires"),
    [
        pytest.param((2026, 10, 3), (2026, 12, 3), id="ordinary"),
        pytest.param((2026, 11, 30), (2027, 1, 30), id="crosses-year"),
        pytest.param((2026, 12, 31), (2027, 2, 28), id="clamps-to-february"),
        pytest.param((2027, 12, 31), (2028, 2, 29), id="clamps-to-leap-day"),
    ],
)
def test_conversation_expires_two_calendar_months_after_answer(
    posted: tuple[int, int, int], expires: tuple[int, int, int]
) -> None:
    at = datetime(*posted, 15, 30, tzinfo=UTC)
    assert conversation_expiry(at) == datetime(*expires, 15, 30, tzinfo=UTC)
