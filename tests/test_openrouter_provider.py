"""Network-free tests for the hardcoded-ZDR OpenRouter provider client."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Mapping
from typing import Any

import aiohttp
import pytest

from session_bot.providers.openrouter import (
    PROVIDER_PREFERENCES,
    ChatMessage,
    CompletionRequest,
    OpenRouterProvider,
    ProviderError,
    request_body,
)


class _FakeResponse:
    def __init__(
        self,
        status: int,
        body: str,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status = status
        self._body = body
        self.headers = headers or {}

    async def text(self) -> str:
        return self._body

    async def __aenter__(self) -> _FakeResponse:
        return self

    async def __aexit__(self, *_args: object) -> None:
        return None


class _FakeSession:
    def __init__(self, outcome: _FakeResponse | Exception) -> None:
        self._outcome = outcome
        self.calls: list[tuple[str, dict[str, Any], dict[str, str]]] = []

    def post(
        self,
        url: str,
        *,
        json: Any,
        headers: Mapping[str, str],
    ) -> _FakeResponse:
        self.calls.append((url, dict(json), dict(headers)))
        if isinstance(self._outcome, Exception):
            raise self._outcome
        return self._outcome

    def get(self, url: str, *, headers: Mapping[str, str]) -> Any:  # pragma: no cover
        raise NotImplementedError


def test_request_body_hardcodes_zdr_and_optional_parameters() -> None:
    req = CompletionRequest(
        kind="session_extraction",
        model="google/gemini-3.8-flash",
        messages=(
            ChatMessage(role="system", content="Extract facts."),
            ChatMessage(role="user", content="Transcript here."),
        ),
        max_output_tokens=4096,
        temperature=None,
        reasoning_effort="low",
        response_schema={"type": "object", "additionalProperties": False, "properties": {}},
    )
    body = request_body(req)
    assert body["provider"] == PROVIDER_PREFERENCES
    assert body["provider"] == {
        "zdr": True,
        "data_collection": "deny",
        "require_parameters": True,
    }
    assert "temperature" not in body
    assert body["reasoning"] == {"effort": "low"}
    assert body["usage"] == {"include": True}
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["strict"] is True


def test_openrouter_provider_parses_usage_and_never_logs_bodies(
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret_prompt = "PRIVATE_FRIEND_TABLE_TRANSCRIPT_SENTINEL"
    secret_reply = '{"ok": true, "secret_echo": "PRIVATE_REPLY_SENTINEL"}'
    payload = {
        "id": "gen-123",
        "choices": [
            {
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": secret_reply},
            }
        ],
        "usage": {"prompt_tokens": 120, "completion_tokens": 45, "cost": 0.00042},
    }
    session = _FakeSession(_FakeResponse(200, json.dumps(payload)))
    provider = OpenRouterProvider(session, "or-fake-key-0000")
    req = CompletionRequest(
        kind="session_extraction",
        model="google/gemini-3.8-flash",
        messages=(ChatMessage(role="user", content=secret_prompt),),
        max_output_tokens=1024,
    )

    with caplog.at_level(logging.DEBUG):
        resp = asyncio.run(provider.complete(req))

    assert resp.text == secret_reply
    assert resp.input_tokens == 120
    assert resp.output_tokens == 45
    assert resp.cost_usd == pytest.approx(0.00042)
    assert resp.provider_request_id == "gen-123"
    assert resp.finish_reason == "stop"
    assert len(session.calls) == 1
    assert session.calls[0][1]["provider"] == PROVIDER_PREFERENCES
    assert secret_prompt not in caplog.text
    assert "PRIVATE_REPLY_SENTINEL" not in caplog.text


@pytest.mark.parametrize(
    ("status", "headers", "expected_flags"),
    [
        (402, {}, {"billing_refused": True, "rate_limited": False, "retryable": False}),
        (401, {}, {"billing_refused": True, "rate_limited": False, "retryable": False}),
        (
            429,
            {"Retry-After": "3.5"},
            {"billing_refused": False, "rate_limited": True, "retryable": True},
        ),
        (503, {}, {"billing_refused": False, "rate_limited": False, "retryable": True}),
    ],
)
def test_openrouter_provider_classifies_http_errors(
    status: int,
    headers: dict[str, str],
    expected_flags: dict[str, bool],
) -> None:
    session = _FakeSession(_FakeResponse(status, "error", headers=headers))
    provider = OpenRouterProvider(session, "or-fake-key-0000")
    req = CompletionRequest(
        kind="session_extraction",
        model="google/gemini-3.8-flash",
        messages=(ChatMessage(role="user", content="hi"),),
        max_output_tokens=128,
    )
    with pytest.raises(ProviderError) as exc_info:
        asyncio.run(provider.complete(req))
    err = exc_info.value
    assert err.billing_refused is expected_flags["billing_refused"]
    assert err.rate_limited is expected_flags["rate_limited"]
    assert err.retryable is expected_flags["retryable"]
    if status == 429:
        assert err.retry_after == pytest.approx(3.5)


def test_openrouter_provider_handles_timeout_as_ambiguous_retryable() -> None:
    session = _FakeSession(aiohttp.ServerTimeoutError("timed out"))
    provider = OpenRouterProvider(session, "or-fake-key-0000")
    req = CompletionRequest(
        kind="session_extraction",
        model="google/gemini-3.8-flash",
        messages=(ChatMessage(role="user", content="hi"),),
        max_output_tokens=128,
    )
    with pytest.raises(ProviderError) as exc_info:
        asyncio.run(provider.complete(req))
    assert exc_info.value.ambiguous is True
    assert exc_info.value.retryable is True
