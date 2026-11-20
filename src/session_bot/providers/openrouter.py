"""Hardcoded-ZDR OpenRouter chat completions client.

Every request enforces `zdr: true`, `data_collection: "deny"`, and
`require_parameters: true` in code (D10), regardless of campaign or bot profile
configuration. Request and response bodies are never logged.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

import aiohttp

from session_bot.usage import KeyUsage, UsageUnavailable, parse_key_response

API_BASE = "https://openrouter.ai/api/v1"
APP_TITLE = "discord-game-session-knowledge-bot"
PROVIDER_PREFERENCES: dict[str, Any] = {
    "zdr": True,
    "data_collection": "deny",
    "require_parameters": True,
}
DEFAULT_TIMEOUT_SECONDS = 120.0
USAGE_CACHE_SECONDS = 60
_BILLING_REFUSED_STATUSES = frozenset({401, 402, 403})


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str


@dataclass(frozen=True)
class ChatMessage:
    role: str
    content: str
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str | None = None


@dataclass(frozen=True)
class CompletionRequest:
    kind: str
    model: str
    messages: tuple[ChatMessage, ...]
    max_output_tokens: int
    temperature: float | None = None
    reasoning_effort: str | None = None
    tools: tuple[Mapping[str, Any], ...] = ()
    response_schema: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class CompletionResponse:
    text: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float | None = None
    provider_request_id: str | None = None
    tool_calls: tuple[ToolCall, ...] = ()
    finish_reason: str | None = None


class ProviderError(RuntimeError):
    """Error raised when calling an LLM provider fails."""

    def __init__(
        self,
        message: str,
        *,
        ambiguous: bool = False,
        billing_refused: bool = False,
        rate_limited: bool = False,
        retry_after: float | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.ambiguous = ambiguous
        self.billing_refused = billing_refused
        self.rate_limited = rate_limited
        self.retry_after = retry_after
        self.retryable = retryable


class HttpSession(Protocol):
    """Minimal aiohttp.ClientSession surface used by OpenRouterProvider."""

    def post(self, url: str, *, json: Any, headers: Mapping[str, str]) -> Any: ...

    def get(self, url: str, *, headers: Mapping[str, str]) -> Any: ...


class CompletionClient(Protocol):
    """Async completion interface implemented by OpenRouterProvider and test fakes."""

    async def complete(self, request: CompletionRequest) -> CompletionResponse: ...


def _serialize_message(msg: ChatMessage) -> dict[str, Any]:
    out: dict[str, Any] = {"role": msg.role, "content": msg.content}
    if msg.tool_calls:
        out["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.name, "arguments": call.arguments},
            }
            for call in msg.tool_calls
        ]
    if msg.tool_call_id is not None:
        out["tool_call_id"] = msg.tool_call_id
    return out


def request_body(request: CompletionRequest) -> dict[str, Any]:
    """Build an OpenRouter request payload with hardcoded ZDR preferences."""
    if not request.model.strip():
        raise ValueError("completion request must specify a non-empty model")
    if request.max_output_tokens < 1:
        raise ValueError("max_output_tokens must be >= 1")
    body: dict[str, Any] = {
        "model": request.model,
        "messages": [_serialize_message(m) for m in request.messages],
        "max_tokens": request.max_output_tokens,
        "usage": {"include": True},
        "provider": dict(PROVIDER_PREFERENCES),
    }
    if request.temperature is not None:
        body["temperature"] = request.temperature
    if request.reasoning_effort is not None:
        body["reasoning"] = {"effort": request.reasoning_effort}
    if request.tools:
        body["tools"] = [dict(t) for t in request.tools]
    if request.response_schema is not None:
        body["response_format"] = {
            "type": "json_schema",
            "json_schema": {
                "name": request.kind,
                "strict": True,
                "schema": dict(request.response_schema),
            },
        }
    return body


def parse_completion(data: Any) -> CompletionResponse:
    """Parse an OpenRouter chat completion JSON payload into a CompletionResponse."""
    if not isinstance(data, dict):
        raise ProviderError("OpenRouter response is not a JSON object", ambiguous=True)
    if data.get("error"):
        raise ProviderError("OpenRouter returned an error object", ambiguous=True)
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise ProviderError("OpenRouter response has no choices", ambiguous=True)
    choice = choices[0]
    if choice.get("error") or choice.get("finish_reason") == "error":
        raise ProviderError("OpenRouter choice returned an error", ambiguous=True)
    message = choice.get("message")
    if not isinstance(message, dict):
        message = {}

    calls: list[ToolCall] = []
    for raw in message.get("tool_calls") or []:
        if not isinstance(raw, dict):
            continue
        fn = raw.get("function") or {}
        if not isinstance(fn, dict):
            fn = {}
        args = fn.get("arguments")
        calls.append(
            ToolCall(
                id=str(raw.get("id", "")),
                name=str(fn.get("name", "")),
                arguments=args if isinstance(args, str) else json.dumps(args or {}),
            )
        )

    usage = data.get("usage")
    if not isinstance(usage, dict):
        usage = {}
    cost = usage.get("cost")

    def _int_count(key: str) -> int | None:
        val = usage.get(key)
        return val if type(val) is int else None

    content = message.get("content")
    text = content if isinstance(content, str) else ""
    req_id = data.get("id")
    finish = choice.get("finish_reason")

    return CompletionResponse(
        text=text,
        input_tokens=_int_count("prompt_tokens"),
        output_tokens=_int_count("completion_tokens"),
        cost_usd=(
            float(cost)
            if isinstance(cost, int | float) and not isinstance(cost, bool)
            else None
        ),
        provider_request_id=req_id if isinstance(req_id, str) else None,
        tool_calls=tuple(calls),
        finish_reason=finish if isinstance(finish, str) else None,
    )


class OpenRouterProvider:
    """Async OpenRouter provider enforcing hardcoded ZDR privacy preferences."""

    def __init__(self, session: HttpSession, api_key: str) -> None:
        if not api_key.strip():
            raise ValueError("OpenRouter api_key must be non-empty")
        self._session = session
        self._headers = {
            "Authorization": f"Bearer {api_key.strip()}",
            "X-Title": APP_TITLE,
        }

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        body = request_body(request)
        try:
            async with self._session.post(
                f"{API_BASE}/chat/completions",
                json=body,
                headers=self._headers,
            ) as response:
                status = int(response.status)
                raw = await response.text()
                headers = getattr(response, "headers", None) or {}
                retry_header = headers.get("Retry-After")
        except aiohttp.ClientConnectorError:
            raise ProviderError(
                "could not connect to OpenRouter",
                ambiguous=False,
                retryable=True,
            ) from None
        except (aiohttp.ClientError, TimeoutError):
            raise ProviderError(
                "OpenRouter connection failed after sending",
                ambiguous=True,
                retryable=True,
            ) from None

        if status in _BILLING_REFUSED_STATUSES:
            raise ProviderError(
                f"OpenRouter refused the key (HTTP {status})",
                ambiguous=False,
                billing_refused=True,
            )
        if status == 429:
            retry_after: float | None = None
            if retry_header is not None:
                try:
                    retry_after = float(retry_header)
                except ValueError:
                    retry_after = None
            raise ProviderError(
                "OpenRouter HTTP 429 rate limited",
                ambiguous=False,
                rate_limited=True,
                retry_after=retry_after,
                retryable=True,
            )
        if status >= 500:
            raise ProviderError(f"OpenRouter HTTP {status}", ambiguous=False, retryable=True)
        if status != 200:
            raise ProviderError(f"OpenRouter HTTP {status}", ambiguous=False)
        try:
            data = json.loads(raw)
        except ValueError:
            raise ProviderError("OpenRouter response was not JSON", ambiguous=True) from None
        return parse_completion(data)


class KeyUsageService:
    """`@bot usage`: reads this campaign's OpenRouter key only (`GET /key`), cached 60 s."""

    def __init__(
        self,
        session: HttpSession,
        api_key: str,
        *,
        monotonic: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if not api_key.strip():
            raise ValueError("OpenRouter api_key must be non-empty")
        self._session = session
        self._headers = {"Authorization": f"Bearer {api_key.strip()}"}
        self._monotonic = monotonic
        self._now = now
        self._cached: tuple[float, KeyUsage, datetime] | None = None

    async def lookup(self) -> tuple[KeyUsage, datetime]:
        if self._cached is not None and self._monotonic() - self._cached[0] < USAGE_CACHE_SECONDS:
            return self._cached[1], self._cached[2]
        try:
            async with self._session.get(f"{API_BASE}/key", headers=self._headers) as response:
                status = int(response.status)
                raw = await response.text()
        except (aiohttp.ClientError, TimeoutError):
            raise UsageUnavailable("could not reach OpenRouter") from None
        if status != 200:
            raise UsageUnavailable(f"OpenRouter HTTP {status}")
        try:
            usage = parse_key_response(json.loads(raw))
        except ValueError:
            raise UsageUnavailable("OpenRouter response was not JSON") from None
        retrieved = self._now()
        self._cached = (self._monotonic(), usage, retrieved)
        return usage, retrieved
