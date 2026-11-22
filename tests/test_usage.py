from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

import pytest

from session_bot.providers.openrouter import KeyUsageService
from session_bot.usage import UsageUnavailable, format_usage, parse_key_response
from tests.fakes import START

SECRET_LABEL = "sk-or-v1-abc...xyz"  # gitleaks:allow - fake key label


class _FakeResponse:
    def __init__(self, status: int, body: Any) -> None:
        self.status = status
        self._text = body if isinstance(body, str) else json.dumps(body)

    async def __aenter__(self) -> _FakeResponse:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def text(self) -> str:
        return self._text


class _FakeSession:
    def __init__(self, *outcomes: tuple[int, Any]) -> None:
        self.urls: list[str] = []
        self._outcomes = list(outcomes)

    def post(self, url: str, *, json: Any, headers: Mapping[str, str]) -> Any:
        raise NotImplementedError

    def get(self, url: str, *, headers: Mapping[str, str]) -> _FakeResponse:
        self.urls.append(url)
        status, body = self._outcomes.pop(0)
        return _FakeResponse(status, body)


def test_capped_key_shows_remaining_and_never_the_key_label() -> None:
    payload = {
        "data": {
            "label": SECRET_LABEL,
            "usage": 4.5,
            "usage_daily": 0.25,
            "usage_monthly": 1.2,
            "limit": 10,
            "limit_remaining": 8.8,
            "limit_reset": "monthly",
            "is_free_tier": False,
        }
    }
    text = format_usage(parse_key_response(payload), START)
    assert "Key limit: $10.00, resets monthly" in text
    assert "Remaining on this key: $8.80" in text
    assert SECRET_LABEL not in text


def test_missing_values_are_never_shown_as_zero() -> None:
    no_limit = format_usage(parse_key_response({"data": {"usage": 3, "limit": None}}), START)
    assert "No key spending limit configured." in no_limit
    assert "This month (since <t:1790812800:f>): unavailable" in no_limit

    capped = {"data": {"usage": 3, "limit": 10, "limit_remaining": None}}
    assert "Remaining on this key: unavailable" in format_usage(parse_key_response(capped), START)


def test_times_show_in_each_readers_time_zone_but_periods_follow_utc() -> None:
    payload = {"data": {"usage": 0.84, "usage_daily": 0.01, "usage_monthly": 0.84}}
    text = format_usage(parse_key_response(payload), datetime(2026, 10, 5, 0, 2, tzinfo=UTC))
    assert "(retrieved <t:1791158520:f>)" in text
    assert "Today (since <t:1791158400:f>): $0.01" in text
    assert "This month (since <t:1790812800:f>): $0.84" in text
    assert "UTC" not in text


@pytest.mark.parametrize("payload", [None, [], {"error": "x"}, {"data": "x"}])
def test_unexpected_response_is_unavailable(payload: object) -> None:
    with pytest.raises(UsageUnavailable):
        parse_key_response(payload)


def test_key_usage_service_reads_only_this_key_and_caches_for_a_minute() -> None:
    clock = [0.0]
    key_info = (
        200,
        {
            "data": {
                "label": SECRET_LABEL,
                "usage": 1.5,
                "usage_monthly": 1.0,
                "limit": 5,
                "limit_remaining": 3.5,
                "limit_reset": "monthly",
            }
        },
    )
    session = _FakeSession(key_info, key_info)
    service = KeyUsageService(session, "fake-key", monotonic=lambda: clock[0])

    async def scenario() -> None:
        first, _ = await service.lookup()
        clock[0] = 59
        await service.lookup()
        assert len(session.urls) == 1
        clock[0] = 61
        await service.lookup()
        assert first.limit_remaining == 3.5

    asyncio.run(scenario())
    assert session.urls == ["https://openrouter.ai/api/v1/key"] * 2


def test_key_usage_service_raises_unavailable_on_http_error() -> None:
    service = KeyUsageService(_FakeSession((500, {"data": {"usage": 1.0}})), "fake-key")
    with pytest.raises(UsageUnavailable):
        asyncio.run(service.lookup())
