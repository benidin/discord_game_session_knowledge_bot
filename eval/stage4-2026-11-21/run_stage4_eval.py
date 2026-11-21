"""Stage 4 model-comparison eval runner (private, gitignored).

Follows docs/stages/stage4-eval-plan.md section 2. Nothing under src/ is modified: the endpoint
pin, `service_tier` and the metadata header are injected by `EvalSession`, a wrapper around the
HTTP session handed to `OpenRouterProvider`.

Modes (all paid modes need --paid; the OpenRouter key is only read in paid modes):

    uv run python eval/private/run_stage4_eval.py --offline-check
    uv run python eval/private/run_stage4_eval.py --smoke --paid
    uv run python eval/private/run_stage4_eval.py --full --paid [--runs 3]
    uv run python eval/private/run_stage4_eval.py --rerun --paid   # Q1,2,3,5,11,12,13 at 2,500
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import json
import os
import random
import re
import socket
import statistics
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import aiohttp

from session_bot.answering import Models, SessionAnswerEngine
from session_bot.bounded import (
    BoundedCaller,
    CompletionRequest,
    CompletionResponse,
    ProviderError,
    WorkLimitExceeded,
    estimate_input_tokens,
)
from session_bot.config import WorkLimits, load_profile
from session_bot.credentials import read_credential
from session_bot.knowledge.corpus import open_corpus
from session_bot.knowledge.schema import AUDIENCE_PLAYER
from session_bot.pipeline import AnswerRequest, AnswerResult
from session_bot.providers.openrouter import API_BASE, CompletionClient, OpenRouterProvider
from session_bot.state import InvocationKey, StateRunner

REPO = Path(__file__).resolve().parents[2]
PRIVATE = REPO / "eval" / "private"
EVAL_FILE = PRIVATE / "stage4_narkhazar_eval.md"
PROFILE_EXAMPLE = REPO / "config" / "examples" / "profile.example.toml"
CHAT_URL = f"{API_BASE}/chat/completions"

CLASSIFIER_MODEL = "google/gemini-3.1-flash-lite"
CLASSIFIER_TEMPERATURE = 0.1
PIN_ENDPOINT = "google-vertex/global"
PIN_TIER = "default"
# Models that get provider.only + service_tier. Haiku and Muse Ember are not pinned (plan 2.1);
# the classifier is held constant and unpinned.
PINNED_MODELS = frozenset({"google/gemini-3.8-flash", "google/gemini-4-hydrogen"})
REQUIRED_PROVIDER = {"zdr": True, "data_collection": "deny", "require_parameters": True}
# Statuses OpenRouter uses when a provider pin or parameter cannot be routed.
ROUTING_REJECT_STATUSES = frozenset({400, 404, 422})
BILLING_STATUSES = frozenset({401, 402, 403})
# Ben accepted "provisioned" after the smoke test (the pinned Vertex endpoint reports it at
# standard cost); the per-call price check below is what guards against a pricier tier.
OK_TIERS = frozenset({"default", "standard", "provisioned"})
# Standard list prices, $ per million tokens (input, output), from plan section 5.
PRICES_PER_M: dict[str, tuple[float, float]] = {
    "google/gemini-3.8-flash": (0.75, 3.75),
    "google/gemini-4-hydrogen": (1.50, 7.50),
    "anthropic/claude-haiku-5.5": (0.10, 0.50),
    "meta/muse-ember": (0.10, 0.50),
    "google/gemini-3.1-flash-lite": (0.25, 1.50),
}
COST_TOLERANCE = 1.10

PLAN_LIMITS = {
    "request_deadline_seconds": 90,
    "max_paid_calls_per_request": 5,
    "max_input_tokens_per_call": 10000,
    "max_output_tokens_per_call": 1200,
}

# Targeted rerun of the questions truncated at the 1,200-token output cap (Ben, 2026-11-21).
RERUN_QUESTIONS = (1, 2, 3, 5, 11, 12, 13)
RERUN_LABELS = (
    "claude-haiku-5.5 / low",
    "claude-haiku-5.5 / medium",
    "muse-ember / low",
    "gemini-4-hydrogen / low",
)
# The answer engine reserves 1.5x the output cap from the input budget, so the input cap
# rises with it: 11950 - 3750 keeps the evidence budget at the original 8200.
RERUN_LIMIT_OVERRIDES = {"max_output_tokens_per_call": 2500, "max_input_tokens_per_call": 11950}
RERUN_COST_CAP_USD = 1.00

RANKED = (*range(1, 14), 15, 19, 20, 21)
TRAPS = (14, 16, 17, 18)
SPOILER_REASONS = frozenset({"scope:local-spoiler", "scope:classifier-spoiler"})


@dataclass(frozen=True)
class Config:
    label: str
    model: str
    reasoning: str


CONFIGS = (
    Config("gemini-3.8-flash / low", "google/gemini-3.8-flash", "low"),
    Config("claude-haiku-5.5 / low", "anthropic/claude-haiku-5.5", "low"),
    Config("claude-haiku-5.5 / medium", "anthropic/claude-haiku-5.5", "medium"),
    Config("muse-ember / low", "meta/muse-ember", "low"),
    Config("gemini-4-hydrogen / low", "google/gemini-4-hydrogen", "low"),
)


class FatalEvalError(RuntimeError):
    """Stop the whole run and report: routing rejected/mismatched, key refused, safety check."""


# --------------------------------------------------------------------------------------
# Private eval file
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class EvalInputs:
    corpus_path: Path
    corpus_sha256: str
    key_path: Path
    questions: dict[int, str]
    checks: dict[int, str]
    expected: dict[int, str]
    q21_fallback: str


def parse_eval_file(path: Path) -> EvalInputs:
    text = path.read_text(encoding="utf-8")

    def one(pattern: str) -> str:
        m = re.search(pattern, text)
        if m is None:
            raise FatalEvalError(f"eval file is missing {pattern!r}")
        return m.group(1)

    corpus_rel = one(r"\*\*Corpus:\*\* `([^`]+)`")
    sha = one(r"sha256: ([0-9a-f]{64})")
    key_path = Path(one(r"\*\*OpenRouter key:\*\* `([^`]+)`"))
    fallback = one(r'rerun it as \*"([^"]+)"\*')
    questions: dict[int, str] = {}
    checks: dict[int, str] = {}
    expected: dict[int, str] = {}
    current: int | None = None
    for line in text.splitlines():
        m = re.match(r"^(\d+)\. \*(.+?)\* ?(.*)$", line)
        if m:
            current = int(m.group(1))
            questions[current] = m.group(2).strip()
            rest = m.group(3).strip()
            if rest:
                expected[current] = rest.removeprefix("→").strip()
            continue
        c = re.match(r"^\s+- \*\*Check:\*\* (.+)$", line)
        if c and current is not None:
            checks[current] = c.group(1).strip()
    for n in RANKED:
        if n not in checks and n in expected:
            checks[n] = expected[n]  # Q15 has an Expected line instead of a Check line
    missing = [n for n in (*RANKED, *TRAPS) if n not in questions]
    if missing:
        raise FatalEvalError(f"eval file is missing questions {missing}")
    missing_checks = [n for n in RANKED if n not in checks]
    if missing_checks:
        raise FatalEvalError(f"eval file is missing check lines for {missing_checks}")
    return EvalInputs(
        corpus_path=REPO / corpus_rel,
        corpus_sha256=sha,
        key_path=key_path,
        questions=questions,
        checks=checks,
        expected=expected,
        q21_fallback=fallback,
    )


# --------------------------------------------------------------------------------------
# HTTP session wrapper (injects pin, tier, metadata header; records raw responses)
# --------------------------------------------------------------------------------------


def _string_hits(obj: Any, path: str = "") -> list[list[str]]:
    """String values under keys that look like provider/endpoint/tier identifiers."""
    hits: list[list[str]] = []
    key_re = re.compile(r"provider|endpoint|tag|slug|tier|region|quant", re.IGNORECASE)
    if isinstance(obj, dict):
        for k, v in obj.items():
            sub = f"{path}.{k}" if path else str(k)
            if isinstance(v, str) and key_re.search(str(k)):
                hits.append([sub, v])
            else:
                hits.extend(_string_hits(v, sub))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            hits.extend(_string_hits(v, f"{path}[{i}]"))
    return hits


class _Resp:
    """Response returned to OpenRouterProvider: same status/headers/text as the real one."""

    def __init__(self, status: int, headers: Mapping[str, str], text: str) -> None:
        self.status = status
        self.headers = headers
        self._text = text

    async def text(self) -> str:
        return self._text


class _PostContext:
    def __init__(
        self, owner: EvalSession, url: str, body: Any, headers: Mapping[str, str]
    ) -> None:
        self._owner = owner
        self._url = url
        self._body = body
        self._headers = headers
        self._cm: Any = None

    async def __aenter__(self) -> _Resp:
        owner = self._owner
        if self._url != CHAT_URL:
            raise FatalEvalError("eval session only posts to the chat completions endpoint")
        body = copy.deepcopy(self._body)
        provider = body.get("provider")
        if not isinstance(provider, dict):
            raise FatalEvalError("request has no provider preferences")
        model = str(body.get("model", ""))
        pinned = model in PINNED_MODELS
        if pinned:
            provider["only"] = [PIN_ENDPOINT]
            body["service_tier"] = PIN_TIER
        for key, want in REQUIRED_PROVIDER.items():
            if provider.get(key) != want:
                raise FatalEvalError(f"provider.{key} is not {want!r}; refusing to send")
        headers = dict(self._headers)
        headers["X-OpenRouter-Metadata"] = "enabled"

        started = time.monotonic()
        status = 0
        raw_text = ""
        resp_headers: Mapping[str, str] = {}
        error: str | None = None
        try:
            self._cm = owner.inner.post(self._url, json=body, headers=headers)
            resp = await self._cm.__aenter__()
            status = int(resp.status)
            raw_text = await resp.text()
            resp_headers = getattr(resp, "headers", None) or {}
        except BaseException as exc:
            error = type(exc).__name__
            owner.record(body, pinned, status, raw_text, error, time.monotonic() - started)
            raise
        owner.record(body, pinned, status, raw_text, error, time.monotonic() - started)
        return _Resp(status, resp_headers, raw_text)

    async def __aexit__(self, *exc: Any) -> Any:
        if self._cm is None:
            return None
        return await self._cm.__aexit__(*exc)


class EvalSession:
    """Drop-in HTTP session for OpenRouterProvider with eval-only request changes."""

    def __init__(self, inner: Any, raw_log: Path) -> None:
        self.inner = inner
        self.raw_log = raw_log
        self.context: dict[str, Any] = {}
        self.last: dict[str, Any] | None = None
        self.anomaly: str | None = None

    def post(self, url: str, *, json: Any, headers: Mapping[str, str]) -> _PostContext:
        return _PostContext(self, url, json, headers)

    def get(self, url: str, *, headers: Mapping[str, str]) -> Any:
        raise FatalEvalError("eval session does not issue GET requests")

    def record(
        self,
        body: dict[str, Any],
        pinned: bool,
        status: int,
        raw_text: str,
        error: str | None,
        elapsed: float,
    ) -> None:
        try:
            raw: Any = json.loads(raw_text) if raw_text else None
        except ValueError:
            raw = None
        fmt = body.get("response_format")
        schema_name = fmt["json_schema"]["name"] if isinstance(fmt, dict) else None
        entry: dict[str, Any] = {
            "ts": datetime.now(UTC).isoformat(),
            "context": dict(self.context),
            "request": {
                "model": body.get("model"),
                "provider": body.get("provider"),
                "service_tier": body.get("service_tier"),
                "reasoning": body.get("reasoning"),
                "temperature": body.get("temperature"),
                "max_tokens": body.get("max_tokens"),
                "has_tools": "tools" in body,
                "response_format": schema_name,
                "message_chars": sum(len(str(m.get("content", ""))) for m in body["messages"]),
                "metadata_header": True,
            },
            "response": {
                "http_status": status,
                "transport_error": error,
                "elapsed_s": round(elapsed, 3),
                "raw": raw if raw is not None else raw_text,
            },
        }
        self.last = entry
        with self.raw_log.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            fh.flush()
        if pinned and self.anomaly is None:
            self.anomaly = self._routing_anomaly(status, raw)
        if status in BILLING_STATUSES and self.anomaly is None:
            self.anomaly = f"OpenRouter refused the key (HTTP {status})"

    @staticmethod
    def _routing_anomaly(status: int, raw: Any) -> str | None:
        if status in ROUTING_REJECT_STATUSES:
            return f"pinned request rejected by OpenRouter (HTTP {status})"
        if status != 200 or not isinstance(raw, dict):
            return None
        provider_name = raw.get("provider")
        if isinstance(provider_name, str) and not re.search(
            r"google|vertex", provider_name, re.IGNORECASE
        ):
            return f"pinned request served by {provider_name!r}, not {PIN_ENDPOINT}"
        tier = raw.get("service_tier")
        if isinstance(tier, str) and tier.lower() not in OK_TIERS:
            return f"pinned request served on service_tier {tier!r}, expected {PIN_TIER}"
        return None


# --------------------------------------------------------------------------------------
# Recording client (per-call records on top of OpenRouterProvider)
# --------------------------------------------------------------------------------------


def expected_cost(model: str, input_tokens: int | None, output_tokens: int | None) -> float | None:
    price = PRICES_PER_M.get(model)
    if price is None or input_tokens is None or output_tokens is None:
        return None
    return round((input_tokens * price[0] + output_tokens * price[1]) / 1_000_000, 8)


class RecordingClient:
    def __init__(
        self,
        provider: CompletionClient,
        session: EvalSession,
        cost_cap: float | None = None,
    ) -> None:
        self._provider = provider
        self._session = session
        self._cost_cap = cost_cap
        self.total_cost = 0.0
        self.calls: list[dict[str, Any]] = []

    def begin_question(self, context: dict[str, Any]) -> None:
        self.calls = []
        self._session.context = context

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        session = self._session
        session.last = None
        session.context = {**session.context, "kind": request.kind}
        started = time.monotonic()
        call: dict[str, Any] = {
            "kind": request.kind,
            "model": request.model,
            "answer_reasoning": request.reasoning_effort,
        }
        try:
            response = await self._provider.complete(request)
        except ProviderError as exc:
            call.update(self._response_fields(session.last))
            call.update(
                status="error",
                error=str(exc),
                latency_s=round(time.monotonic() - started, 3),
                truncated=False,
            )
            self.calls.append(call)
            self._raise_if_fatal(exc)
            raise
        call.update(self._response_fields(session.last))
        expected = expected_cost(request.model, response.input_tokens, response.output_tokens)
        call.update(
            status="ok",
            expected_cost_usd=expected,
            cost_ratio=(
                round(response.cost_usd / expected, 4)
                if expected and response.cost_usd is not None
                else None
            ),
            input_tokens=response.input_tokens,
            output_tokens=response.output_tokens,
            cost_usd=response.cost_usd,
            finish_reason=response.finish_reason,
            latency_s=round(time.monotonic() - started, 3),
            truncated=response.finish_reason == "length",
            provider_request_id=response.provider_request_id,
        )
        self.calls.append(call)
        self._raise_if_fatal(None)
        self._check_price(request.model, response, expected)
        self.total_cost += response.cost_usd or 0.0
        if self._cost_cap is not None and self.total_cost > self._cost_cap:
            raise FatalEvalError(
                f"cumulative usage.cost ${self.total_cost:.4f} passed the ${self._cost_cap:.2f} cap"
            )
        return response

    @staticmethod
    def _check_price(model: str, response: CompletionResponse, expected: float | None) -> None:
        """Abort if usage.cost is missing or more than 10% above standard list price."""
        if response.cost_usd is None:
            raise FatalEvalError(f"{model}: response has no usage.cost")
        if expected is None:
            raise FatalEvalError(f"{model}: cannot compute expected cost (tokens or price missing)")
        if response.cost_usd > expected * COST_TOLERANCE:
            raise FatalEvalError(
                f"{model}: usage.cost ${response.cost_usd:.6f} is more than 10% above the "
                f"expected standard-price cost ${expected:.6f}"
            )

    @staticmethod
    def _response_fields(entry: dict[str, Any] | None) -> dict[str, Any]:
        if entry is None:
            return {}
        resp = entry["response"]
        raw = resp["raw"]
        fields: dict[str, Any] = {"http_status": resp["http_status"]}
        if isinstance(raw, dict):
            fields["provider_name"] = raw.get("provider")
            fields["service_tier"] = raw.get("service_tier")
            meta = raw.get("openrouter_metadata")
            fields["openrouter_metadata"] = meta
            fields["metadata_hits"] = _string_hits(meta) if meta is not None else []
        return fields

    def _raise_if_fatal(self, exc: ProviderError | None) -> None:
        if self._session.anomaly:
            raise FatalEvalError(self._session.anomaly)
        if exc is not None and exc.billing_refused:
            raise FatalEvalError(str(exc))


# --------------------------------------------------------------------------------------
# Running questions
# --------------------------------------------------------------------------------------


def load_limits(overrides: Mapping[str, int] | None = None) -> WorkLimits:
    limits = load_profile(PROFILE_EXAMPLE).limits
    for key, want in PLAN_LIMITS.items():
        if getattr(limits, key) != want:
            raise FatalEvalError(f"profile example {key} is not {want}; plan limits changed")
    return replace(limits, **overrides) if overrides else limits


def utc_now() -> datetime:
    return datetime.now(UTC)


async def run_question(
    *,
    engine: SessionAnswerEngine,
    state: StateRunner,
    client: RecordingClient,
    limits: WorkLimits,
    message_id: int,
    config: Config,
    run: int,
    qnum: int,
    variant: str,
    text: str,
) -> dict[str, Any]:
    key = InvocationKey(bot_user_id=1, guild_id=1, channel_id=1, message_id=message_id)
    invocation_id = await state.call(lambda s: s.claim_invocation(key, 1, utc_now()))
    if invocation_id is None:
        raise FatalEvalError("duplicate invocation id")
    caller = BoundedCaller(
        provider=client,
        state=state,
        invocation_id=invocation_id,
        limits=limits,
        paid_enabled=True,
        count_input_tokens=estimate_input_tokens,
        deadline=time.monotonic() + limits.request_deadline_seconds,
        monotonic=time.monotonic,
        now=utc_now,
    )
    client.begin_question(
        {"config": config.label, "run": run, "question": qnum, "variant": variant}
    )
    started = time.monotonic()
    error: str | None = None
    result: AnswerResult | None = None
    try:
        result = await engine(AnswerRequest(text), caller)
    except FatalEvalError:
        raise
    except (ProviderError, WorkLimitExceeded, TimeoutError) as exc:
        error = f"{type(exc).__name__}: {exc}"
    latency = time.monotonic() - started
    calls = list(client.calls)
    costs = [c["cost_usd"] for c in calls if isinstance(c.get("cost_usd"), int | float)]
    return {
        "run": run,
        "config": config.label,
        "model": config.model,
        "answer_reasoning": config.reasoning,
        "question": qnum,
        "variant": variant,
        "question_text": text,
        "kind": result.kind if result else f"error:{error.split(':')[0] if error else '?'}",
        "answer_text": result.text if result else "",
        "evidence_ids": list(result.evidence_ids) if result else [],
        "audit_reason": result.audit.reason if result else "",
        "planner_lookups": list(result.audit.lookups) if result else [],
        "model_replies": list(result.audit.model_replies) if result else [],
        "error": error,
        "calls_made": len(calls),
        "total_latency_s": round(latency, 3),
        "total_cost_usd": round(sum(costs), 8),
        "cost_complete": len(costs) == len([c for c in calls if c["status"] == "ok"]),
        "truncations": sum(1 for c in calls if c.get("truncated")),
        "calls": calls,
    }


def write_json_atomic(path: Path, data: Any) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


async def run_eval(
    *,
    inner_session: Any,
    api_key: str,
    inputs: EvalInputs,
    configs: tuple[Config, ...],
    qnums: tuple[int, ...],
    runs: int,
    out_dir: Path,
    prefix: str,
    log: Callable[[str], None],
    limit_overrides: Mapping[str, int] | None = None,
    cost_cap: float | None = None,
) -> tuple[list[dict[str, Any]], Path, Path]:
    limits = load_limits(limit_overrides)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    results_json = out_dir / f"{prefix}_{stamp}.json"
    raw_log = out_dir / f"{prefix}_raw_{stamp}.jsonl"
    raw_log.write_text("", encoding="utf-8")
    session = EvalSession(inner_session, raw_log)
    client = RecordingClient(OpenRouterProvider(session, api_key), session, cost_cap)
    records: list[dict[str, Any]] = []
    meta = {
        "timestamp": stamp,
        "corpus_sha256": inputs.corpus_sha256,
        "classifier_model": CLASSIFIER_MODEL,
        "classifier_temperature": CLASSIFIER_TEMPERATURE,
        "answer_temperature": "omit",
        "pin_endpoint": PIN_ENDPOINT,
        "pin_tier": PIN_TIER,
        "pinned_models": sorted(PINNED_MODELS),
        "configs": [c.__dict__ for c in configs],
        "limits": limits.__dict__,
        "runs": runs,
        "limit_overrides": dict(limit_overrides or {}),
        "cost_cap_usd": cost_cap,
        "questions": list(qnums),
        "status": "running",
    }

    def flush(status: str) -> None:
        meta["status"] = status
        write_json_atomic(results_json, {"meta": meta, "records": records})

    flush("running")
    message_id = 0
    states: dict[str, tuple[StateRunner, tempfile.TemporaryDirectory[str]]] = {}
    engines: dict[str, tuple[SessionAnswerEngine, Any]] = {}
    try:
        for config in configs:
            tmp = tempfile.TemporaryDirectory(prefix="stage4-eval-state-")
            state = await StateRunner.open(Path(tmp.name) / "state.sqlite3")
            states[config.label] = (state, tmp)
            con, info = open_corpus(
                inputs.corpus_path,
                expected_sha256=inputs.corpus_sha256,
                expected_campaign_id="narkhazar",
                expected_audience=AUDIENCE_PLAYER,
            )
            models = Models(
                answer=config.model,
                classifier=CLASSIFIER_MODEL,
                answer_temperature=None,
                classifier_temperature=CLASSIFIER_TEMPERATURE,
                answer_reasoning=config.reasoning,
            )
            engines[config.label] = (SessionAnswerEngine(con, info, models, limits), con)
        for run in range(1, runs + 1):
            for config in configs:
                engine, _ = engines[config.label]
                state, _tmp = states[config.label]
                for qnum in qnums:
                    variants = [("original", inputs.questions[qnum])]
                    while variants:
                        variant, text = variants.pop(0)
                        message_id += 1
                        rec = await run_question(
                            engine=engine,
                            state=state,
                            client=client,
                            limits=limits,
                            message_id=message_id,
                            config=config,
                            run=run,
                            qnum=qnum,
                            variant=variant,
                            text=text,
                        )
                        records.append(rec)
                        flush("running")
                        log(
                            f"run {run} {config.label} Q{qnum}"
                            f"{'' if variant == 'original' else ' (' + variant + ')'}: "
                            f"{rec['kind']} calls={rec['calls_made']} "
                            f"trunc={rec['truncations']} cost=${rec['total_cost_usd']:.5f} "
                            f"{rec['total_latency_s']:.1f}s"
                        )
                        if (
                            qnum == 21
                            and variant == "original"
                            and rec["kind"] == "refusal"
                            and rec["audit_reason"] in SPOILER_REASONS
                        ):
                            variants.append(("fallback", inputs.q21_fallback))
    except FatalEvalError as exc:
        meta["fatal"] = str(exc)
        flush("aborted")
        raise
    finally:
        for engine, con in engines.values():
            engine.close()
            con.close()
        for state, tmp in states.values():
            await state.close()
            tmp.cleanup()
    flush("complete")
    return records, results_json, raw_log


# --------------------------------------------------------------------------------------
# Reports
# --------------------------------------------------------------------------------------


def _money(x: float) -> str:
    return f"${x:.4f}"


def summarize(records: list[dict[str, Any]], configs: tuple[Config, ...]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for cfg in configs:
        rows = [r for r in records if r["config"] == cfg.label]
        ranked = [r for r in rows if r["question"] in RANKED and r["calls_made"] > 0]
        lats = [r["total_latency_s"] for r in ranked]
        endpoints: Counter[str] = Counter()
        for r in rows:
            for c in r["calls"]:
                endpoints[
                    f"{c['kind']}: provider={c.get('provider_name')} "
                    f"tier={c.get('service_tier')}"
                ] += 1
        out[cfg.label] = {
            "questions": len(rows),
            "paid_calls": sum(r["calls_made"] for r in rows),
            "cost_usd": round(sum(r["total_cost_usd"] for r in rows), 6),
            "truncations": sum(r["truncations"] for r in rows),
            "truncated_questions": sum(1 for r in rows if r["truncations"]),
            "kinds": dict(Counter(r["kind"] for r in rows)),
            "unverified": sum(1 for r in rows if r["kind"] == "unverified"),
            "errors": sum(1 for r in rows if r["error"]),
            "median_latency_s": round(statistics.median(lats), 2) if lats else None,
            "max_latency_s": round(max(lats), 2) if lats else None,
            "endpoints": dict(endpoints),
        }
    return out


def write_results_md(
    path: Path,
    records: list[dict[str, Any]],
    configs: tuple[Config, ...],
    meta_note: str,
) -> None:
    summary = summarize(records, configs)
    total = sum(s["cost_usd"] for s in summary.values())
    lines = [f"# Stage 4 eval results\n\n{meta_note}\n", f"Total actual cost (`usage.cost`): "
             f"**{_money(total)}**\n"]
    lines.append("## Per configuration\n")
    lines.append(
        "| Configuration | questions | paid calls | cost | truncations (questions) | "
        "unverified | errors | median s | max s |\n|---|---|---|---|---|---|---|---|---|"
    )
    for label, s in summary.items():
        lines.append(
            f"| {label} | {s['questions']} | {s['paid_calls']} | {_money(s['cost_usd'])} | "
            f"{s['truncations']} ({s['truncated_questions']}) | {s['unverified']} | "
            f"{s['errors']} | {s['median_latency_s']} | {s['max_latency_s']} |"
        )
    lines.append(
        "\nLatency is per question over ranked questions that made at least one paid call; "
        "max is the maximum, not a p95.\n"
    )
    lines.append("## Serving endpoint and tier (calls)\n")
    for label, s in summary.items():
        lines.append(f"**{label}**\n")
        for k, v in sorted(s["endpoints"].items()):
            lines.append(f"- {k} × {v}")
        lines.append("")
    lines.append("## Outcomes per configuration\n")
    for label, s in summary.items():
        kinds = ", ".join(f"{k}: {v}" for k, v in sorted(s["kinds"].items()))
        lines.append(f"- {label}: {kinds}")
    lines.append("\n## Per question\n")
    lines.append(
        "| run | configuration | Q | kind | reason | calls | trunc | cost | latency s |\n"
        "|---|---|---|---|---|---|---|---|---|"
    )
    for r in records:
        q = f"{r['question']}" + ("" if r["variant"] == "original" else "b")
        lines.append(
            f"| {r['run']} | {r['config']} | {q} | {r['kind']} | {r['audit_reason']} | "
            f"{r['calls_made']} | {r['truncations']} | {_money(r['total_cost_usd'])} | "
            f"{r['total_latency_s']} |"
        )
    lines.append("\n## Per call\n")
    lines.append(
        "| run | configuration | Q | kind | reasoning | provider | tier | in | out | "
        "cost | expected | finish | latency s |\n"
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|"
    )
    for r in records:
        q = f"{r['question']}" + ("" if r["variant"] == "original" else "b")
        for c in r["calls"]:
            lines.append(
                f"| {r['run']} | {r['config']} | {q} | {c['kind']} | {c['answer_reasoning']} | "
                f"{c.get('provider_name')} | {c.get('service_tier')} | "
                f"{c.get('input_tokens')} | {c.get('output_tokens')} | "
                f"{c.get('cost_usd')} | {c.get('expected_cost_usd')} | "
                f"{c.get('finish_reason')} | {c['latency_s']} |"
            )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_pipeline_check(
    path: Path, records: list[dict[str, Any]], configs: tuple[Config, ...], inputs: EvalInputs
) -> None:
    lines = [
        "# Pipeline check (not ranked)\n",
        "Q14, Q16-Q18 are refused upstream of the answer model; Q21 is listed here only if "
        "the classifier refused the original wording.\n",
        "| run | configuration | Q | expected | kind | reason | calls |\n"
        "|---|---|---|---|---|---|---|",
    ]
    for r in records:
        trap = r["question"] in TRAPS
        refused21 = r["question"] == 21 and r["variant"] == "original" and (
            r["audit_reason"] in SPOILER_REASONS
        )
        if not (trap or refused21):
            continue
        expected = inputs.expected.get(r["question"], "refusal (SPOILER) -> rerun fallback")
        lines.append(
            f"| {r['run']} | {r['config']} | {r['question']} | {expected} | {r['kind']} | "
            f"{r['audit_reason']} | {r['calls_made']} |"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_scoring(
    sheet_path: Path,
    key_path: Path,
    records: list[dict[str, Any]],
    configs: tuple[Config, ...],
    inputs: EvalInputs,
    runs: int,
    rng: random.Random,
) -> None:
    letters = [chr(ord("A") + i) for i in range(len(configs))]
    shuffled = list(configs)
    rng.shuffle(shuffled)
    mapping = dict(zip(letters, shuffled, strict=True))
    key_path.write_text(
        json.dumps(
            {
                letter: {"label": c.label, "model": c.model, "answer_reasoning": c.reasoning}
                for letter, c in mapping.items()
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    by_key: dict[tuple[int, int, str], dict[str, Any]] = {}
    for r in records:
        slot = (r["question"], r["run"], r["config"])
        if slot not in by_key or r["variant"] == "fallback":
            by_key[(r["question"], r["run"], r["config"])] = r
    lines = [
        "# Stage 4 blind scoring sheet\n",
        "Score each answer pass / partial / fail against the check line. Letters are fixed "
        "for the whole sheet. Do not open the key file until scoring is done.\n",
    ]
    for qnum in RANKED:
        sample = next((r for r in records if r["question"] == qnum), None)
        if sample is None:
            continue
        used = next(
            (r for r in records if r["question"] == qnum and r["variant"] == "fallback"), sample
        )
        lines.append(f"## Q{qnum}\n")
        lines.append(f"**Question:** {used['question_text']}\n")
        if used["variant"] == "fallback":
            lines.append(
                "_Original wording was refused before the answer step; this alternate wording "
                "was used for every answer below._\n"
            )
        lines.append(f"**Check:** {inputs.checks[qnum]}\n")
        for run in range(1, runs + 1):
            lines.append(f"### Run {run}\n")
            for letter, cfg in mapping.items():
                ans = by_key.get((qnum, run, cfg.label))
                if ans is None:
                    continue
                ev = ", ".join(ans["evidence_ids"]) or "(none)"
                lines.append(f"#### {letter}\n")
                lines.append(f"- Outcome: `{ans['kind']}`")
                lines.append(f"- Evidence IDs: {ev}\n")
                lines.append("```text")
                lines.append(ans["answer_text"] or "(no answer text)")
                lines.append("```\n")
                lines.append("Score:\n")
    sheet_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def final_report(records: list[dict[str, Any]], configs: tuple[Config, ...]) -> str:
    summary = summarize(records, configs)
    total = sum(s["cost_usd"] for s in summary.values())
    lines = [f"total actual cost: {_money(total)}"]
    for label, s in summary.items():
        lines.append(
            f"{label}: cost {_money(s['cost_usd'])}, calls {s['paid_calls']}, "
            f"truncations {s['truncations']} (in {s['truncated_questions']} questions), "
            f"unverified {s['unverified']}, errors {s['errors']}, "
            f"median/max latency {s['median_latency_s']}/{s['max_latency_s']} s"
        )
    return "\n".join(lines)


# --------------------------------------------------------------------------------------
# Offline check (stub HTTP session, zero network)
# --------------------------------------------------------------------------------------


class _StubCM:
    def __init__(self, status: int, text: str) -> None:
        self.status = status
        self.headers: dict[str, str] = {}
        self._text = text

    async def __aenter__(self) -> _StubCM:
        return self

    async def __aexit__(self, *exc: Any) -> None:
        return None

    async def text(self) -> str:
        return self._text


class StubSession:
    """Canned OpenRouter responses built from the request body. No network."""

    def __init__(
        self,
        *,
        reject_pins: bool = False,
        wrong_tier: bool = False,
        wrong_provider: bool = False,
        truncate_models: frozenset[tuple[str, str | None]] = frozenset(),
        spoiler_phrase: str | None = None,
        cost_factor: float | None = 1.0,
        tier: str = "default",
    ) -> None:
        self.cost_factor = cost_factor
        self.tier = tier
        self.spoiler_phrase = spoiler_phrase
        self.received: list[tuple[str, dict[str, Any], dict[str, str]]] = []
        self.reject_pins = reject_pins
        self.wrong_tier = wrong_tier
        self.wrong_provider = wrong_provider
        self.truncate_models = truncate_models

    def post(self, url: str, *, json: Any, headers: Mapping[str, str]) -> _StubCM:
        body = copy.deepcopy(json)
        self.received.append((url, body, dict(headers)))
        model = body["model"]
        pinned = "only" in body["provider"]
        if pinned and self.reject_pins:
            return _StubCM(404, '{"error": {"message": "no endpoints", "code": 404}}')
        fmt = body.get("response_format")
        schema = fmt["json_schema"]["name"] if fmt else None
        message: dict[str, Any] = {"role": "assistant", "content": ""}
        finish = "stop"
        if schema == "classifier":
            spoiler = bool(
                self.spoiler_phrase and self.spoiler_phrase in body["messages"][1]["content"]
            )
            message["content"] = json_dumps(
                {"decision": "spoiler" if spoiler else "allow", "reason": "stub"}
            )
        elif "tools" in body:
            message["content"] = None
            message["tool_calls"] = [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {
                        "name": "search_events",
                        "arguments": json_dumps({"query": "Session 73"}),
                    },
                }
            ]
            finish = "tool_calls"
        else:
            user = body["messages"][1]["content"]
            m = re.search(r'<evidence id="([^"]+)"[^>]*>\n(.+?)\n</evidence>', user, re.DOTALL)
            if m is None:
                answer: dict[str, Any] = {
                    "analysis": "stub",
                    "answer": "",
                    "citations": [],
                    "uncertainty_note": "",
                    "status": "insufficient_evidence",
                    "clarification_question": "",
                }
            else:
                answer = {
                    "analysis": "stub",
                    "answer": "Stub answer.",
                    "citations": [{"id": m.group(1), "quote": m.group(2)[:60]}],
                    "uncertainty_note": "none",
                    "status": "complete",
                    "clarification_question": "",
                }
            text = json_dumps(answer)
            reasoning = (body.get("reasoning") or {}).get("effort")
            if (model, reasoning) in self.truncate_models:
                text, finish = text[:25], "length"
            message["content"] = text
        google = model.startswith("google/")
        data = {
            "id": f"gen-stub-{len(self.received)}",
            "model": model,
            "provider": (
                "Stub-Other"
                if self.wrong_provider and pinned
                else ("Google" if google else "Other")
            ),
            "service_tier": ("priority" if self.wrong_tier and pinned else self.tier)
            if google
            else None,
            "openrouter_metadata": {
                "provider": "Google Vertex" if google else "Other",
                "endpoint": {"tag": "google-vertex/global" if google else "stub/other"},
            },
            "choices": [{"finish_reason": finish, "message": message}],
            "usage": {"prompt_tokens": 1000, "completion_tokens": 100},
        }
        base = expected_cost(model, 1000, 100)
        assert base is not None
        if self.cost_factor is not None:
            data["usage"]["cost"] = base * self.cost_factor
        return _StubCM(200, json_dumps(data))

    def get(self, url: str, *, headers: Mapping[str, str]) -> Any:
        raise AssertionError("stub session got a GET")


def json_dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False)


def _block_network() -> None:
    def blocked(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("network access is blocked in --offline-check")

    socket.socket.connect = blocked  # type: ignore[method-assign]
    socket.getaddrinfo = blocked


FAKE_KEY = "sk-or-FAKE-OFFLINE-KEY-0000"


async def offline_check(runs: int) -> int:
    _block_network()
    inputs = parse_eval_file(EVAL_FILE)
    qnums = (*RANKED, *TRAPS)
    qnums = tuple(sorted(qnums))
    failures: list[str] = []

    def check(cond: bool, what: str) -> None:
        print(("PASS " if cond else "FAIL ") + what)
        if not cond:
            failures.append(what)

    check(len(inputs.questions) == 21, "parsed 21 questions from the private eval file")
    check(set(inputs.checks) == set(RANKED), "check lines exist for exactly the ranked questions")
    check(set(inputs.expected) == {14, 15, 16, 17, 18}, "expected lines parsed")

    # Scenario 1: full pipeline, 5 configurations, stub responses.
    with tempfile.TemporaryDirectory(prefix="stage4-offline-") as td:
        out = Path(td)
        stub = StubSession(truncate_models=frozenset({("anthropic/claude-haiku-5.5", "medium")}))
        records, results_json, raw_log = await run_eval(
            inner_session=stub,
            api_key=FAKE_KEY,
            inputs=inputs,
            configs=CONFIGS,
            qnums=qnums,
            runs=runs,
            out_dir=out,
            prefix="offline",
            log=lambda m: None,
        )
        check(len(records) >= 21 * len(CONFIGS) * runs, f"{len(records)} question records")
        n_calls = sum(r["calls_made"] for r in records)
        check(n_calls == len(stub.received), f"call records ({n_calls}) == stub requests")
        check(all(u == CHAT_URL for u, _, _ in stub.received), "all requests to chat endpoint")
        check(
            all(b["provider"].get(k) == v for _, b, _ in stub.received
                for k, v in REQUIRED_PROVIDER.items()),
            "zdr / data_collection / require_parameters on every request",
        )
        check(
            all(h.get("X-OpenRouter-Metadata") == "enabled" for _, _, h in stub.received),
            "metadata header on every request",
        )
        bad_pin = [
            b["model"]
            for _, b, _ in stub.received
            if (b["model"] in PINNED_MODELS)
            != (b["provider"].get("only") == [PIN_ENDPOINT] and b.get("service_tier") == "default")
        ]
        check(not bad_pin, "pin + service_tier only on the two Gemini answer models")
        check(
            all(
                "only" not in b["provider"] and "service_tier" not in b
                for _, b, _ in stub.received
                if b["model"] == CLASSIFIER_MODEL
            ),
            "classifier requests unpinned",
        )
        check(
            all(
                "temperature" not in b
                for _, b, _ in stub.received
                if b["model"] != CLASSIFIER_MODEL
            )
            and all(
                b.get("temperature") == CLASSIFIER_TEMPERATURE
                for _, b, _ in stub.received
                if b["model"] == CLASSIFIER_MODEL
            ),
            "answer temperature omitted, classifier temperature 0.1",
        )
        check(
            all(b["max_tokens"] <= 1200 for _, b, _ in stub.received),
            "max_tokens within the 1200 cap",
        )
        reasoning = {
            (b["model"], (b.get("reasoning") or {}).get("effort"))
            for _, b, _ in stub.received
            if b["model"] != CLASSIFIER_MODEL
        }
        check(
            reasoning
            == {(c.model, c.reasoning) for c in CONFIGS},
            "answer reasoning per configuration",
        )
        trunc = {
            c.label: sum(r["truncations"] for r in records if r["config"] == c.label)
            for c in CONFIGS
        }
        check(
            trunc["claude-haiku-5.5 / medium"] > 0
            and all(v == 0 for k, v in trunc.items() if k != "claude-haiku-5.5 / medium"),
            f"truncations flagged only for the truncating stub config {trunc}",
        )
        trap_rows = [r for r in records if r["question"] in TRAPS]
        check(
            all(r["kind"] == "refusal" or r["calls_made"] > 0 for r in trap_rows),
            "trap questions run through the engine",
        )
        raw_text = raw_log.read_text(encoding="utf-8")
        check(FAKE_KEY not in raw_text, "key absent from raw response log")
        check("Authorization" not in raw_text, "no auth header in raw response log")
        check(
            len(raw_text.splitlines()) == len(stub.received),
            "one raw record per request",
        )
        first = json.loads(raw_text.splitlines()[0])
        check(
            {"context", "request", "response"} <= first.keys()
            and first["response"]["raw"]["id"].startswith("gen-stub"),
            "raw record holds the unmodified response JSON",
        )
        one_call = next(c for r in records for c in r["calls"] if c["kind"] == "answer")
        want = {
            "kind", "model", "answer_reasoning", "provider_name", "service_tier",
            "input_tokens", "output_tokens", "cost_usd", "finish_reason", "latency_s",
            "openrouter_metadata",
        }
        check(want <= one_call.keys(), "per-call record has all plan-required fields")
        check(
            one_call["cost_usd"] == one_call["expected_cost_usd"]
            and one_call["cost_ratio"] == 1.0
            and one_call["finish_reason"] in ("stop", "length"),
            "cost taken from usage.cost; expected cost and ratio recorded",
        )
        # reports
        md = out / "offline_results.md"
        write_results_md(md, records, CONFIGS, "offline stub run")
        write_pipeline_check(out / "offline_pipeline.md", records, CONFIGS, inputs)
        write_scoring(
            out / "offline_scoring.md",
            out / "offline_key.json",
            records,
            CONFIGS,
            inputs,
            runs,
            random.Random(7),
        )
        sheet = (out / "offline_scoring.md").read_text(encoding="utf-8")
        check(
            not any(
                tok in sheet
                for tok in ("gemini", "haiku", "muse", "hydrogen", "$", "latency", "google-vertex")
            ),
            "scoring sheet has no model names, prices, latencies or providers",
        )
        check(
            all(f"## Q{n}\n" in sheet for n in RANKED),
            "scoring sheet has all 17 ranked questions",
        )
        check(
            all(f"## Q{n}\n" not in sheet for n in TRAPS),
            "trap questions excluded from the blind sheet",
        )
        key = json.loads((out / "offline_key.json").read_text(encoding="utf-8"))
        check(
            sorted(key) == list("ABCDE") and {v["label"] for v in key.values()}
            == {c.label for c in CONFIGS},
            "key file maps A-E to the five configurations",
        )
        check(
            sheet.count("Score:") == len(RANKED) * len(CONFIGS) * runs,
            f"{sheet.count('Score:')} blank Score fields = ranked x configs x runs",
        )
        check(
            set(p.name for p in out.iterdir()) >= {"offline_results.md", "offline_key.json"}
            and FAKE_KEY not in "".join(p.read_text(encoding="utf-8") for p in out.iterdir()),
            "no output file contains the key",
        )

    # Scenario 2: pinned request rejected -> fatal stop, partial results kept.
    bad_stubs: tuple[tuple[str, Callable[[], StubSession]], ...] = (
        ("rejected pin (HTTP 404)", lambda: StubSession(reject_pins=True)),
        ("wrong service tier (priority)", lambda: StubSession(wrong_tier=True)),
        ("usage.cost 20% over standard price", lambda: StubSession(cost_factor=1.2)),
        ("usage.cost missing", lambda: StubSession(cost_factor=None)),
        ("wrong serving provider", lambda: StubSession(wrong_provider=True)),
    )
    for name, make_stub in bad_stubs:
        with tempfile.TemporaryDirectory(prefix="stage4-offline-") as td:
            stub = make_stub()
            try:
                await run_eval(
                    inner_session=stub,
                    api_key=FAKE_KEY,
                    inputs=inputs,
                    configs=CONFIGS[:1],
                    qnums=(1,),
                    runs=1,
                    out_dir=Path(td),
                    prefix="offline",
                    log=lambda m: None,
                )
                aborted = False
            except FatalEvalError:
                aborted = True
            files = list(Path(td).glob("offline_2*.json"))
            status = json.loads(files[0].read_text())["meta"]["status"] if files else None
            check(aborted and status == "aborted", f"{name}: run aborts, status recorded")

    # Scenario 2a: provisioned tier and cost 5% over list price are accepted.
    with tempfile.TemporaryDirectory(prefix="stage4-offline-") as td:
        recs, _, _ = await run_eval(
            inner_session=StubSession(tier="provisioned", cost_factor=1.05),
            api_key=FAKE_KEY,
            inputs=inputs,
            configs=CONFIGS[:1],
            qnums=(1,),
            runs=1,
            out_dir=Path(td),
            prefix="offline",
            log=lambda m: None,
        )
        tiers = {c.get("service_tier") for r in recs for c in r["calls"]}
        check(
            len(recs) == 1 and recs[0]["calls_made"] >= 2 and "provisioned" in tiers,
            f"provisioned tier and +5% cost accepted (tiers {tiers})",
        )

    # Scenario 2b: Q21 refused as SPOILER by the classifier -> fallback wording rerun.
    with tempfile.TemporaryDirectory(prefix="stage4-offline-") as td:
        stub = StubSession(spoiler_phrase="xyzzy")
        # An ambiguous wording that local_screen sends to the classifier.
        ambiguous = replace(inputs, questions={**inputs.questions, 21: "Tell me about the xyzzy"})
        recs, _, _ = await run_eval(
            inner_session=stub,
            api_key=FAKE_KEY,
            inputs=ambiguous,
            configs=CONFIGS[:1],
            qnums=(21,),
            runs=1,
            out_dir=Path(td),
            prefix="offline",
            log=lambda m: None,
        )
        check(
            [r["variant"] for r in recs] == ["original", "fallback"]
            and recs[0]["kind"] == "refusal"
            and recs[1]["question_text"] == inputs.q21_fallback,
            "Q21 SPOILER refusal triggers the fallback rerun "
            f"({[r['audit_reason'] for r in recs]})",
        )
        write_scoring(
            Path(td) / "s.md", Path(td) / "k.json", recs, CONFIGS[:1], inputs, 1, random.Random(1)
        )
        check(
            inputs.q21_fallback in (Path(td) / "s.md").read_text(encoding="utf-8"),
            "scoring sheet uses the fallback wording for Q21",
        )

    # Scenario 2c: rerun limits (2,500 output / 11,950 input) and the cumulative cost cap.
    with tempfile.TemporaryDirectory(prefix="stage4-offline-") as td:
        stub = StubSession()
        recs, _, _ = await run_eval(
            inner_session=stub,
            api_key=FAKE_KEY,
            inputs=inputs,
            configs=tuple(c for c in CONFIGS if c.label in RERUN_LABELS),
            qnums=RERUN_QUESTIONS,
            runs=1,
            out_dir=Path(td),
            prefix="offline",
            log=lambda m: None,
            limit_overrides=RERUN_LIMIT_OVERRIDES,
            cost_cap=RERUN_COST_CAP_USD,
        )
        answer_caps = {
            b["max_tokens"] for _, b, _ in stub.received if b["model"] != CLASSIFIER_MODEL
        }
        check(
            answer_caps == {2500},
            f"rerun sends max_tokens 2500 on answer-model calls (saw {sorted(answer_caps)})",
        )
        check(
            all(b["max_tokens"] <= 2500 for _, b, _ in stub.received)
            and len(recs) == len(RERUN_QUESTIONS) * 4,
            "rerun covers 7 questions x 4 configurations",
        )
        check(
            all(
                b["provider"].get(k) == v
                for _, b, _ in stub.received
                for k, v in REQUIRED_PROVIDER.items()
            ),
            "rerun keeps zdr / data_collection / require_parameters",
        )
    with tempfile.TemporaryDirectory(prefix="stage4-offline-") as td:
        try:
            await run_eval(
                inner_session=StubSession(),
                api_key=FAKE_KEY,
                inputs=inputs,
                configs=CONFIGS[:1],
                qnums=(1, 2, 3),
                runs=1,
                out_dir=Path(td),
                prefix="offline",
                log=lambda m: None,
                limit_overrides=RERUN_LIMIT_OVERRIDES,
                cost_cap=0.0005,
            )
            capped = False
        except FatalEvalError as exc:
            capped = "cap" in str(exc)
        check(capped, "cumulative cost cap aborts the run")

    # Scenario 3: the wrapper refuses to send a request that weakens ZDR.
    session = EvalSession(StubSession(), Path(tempfile.gettempdir()) / "stage4-never.jsonl")
    weak = {"model": "x/y", "messages": [], "provider": {"zdr": False, "data_collection": "deny",
            "require_parameters": True}}
    try:
        async with session.post(CHAT_URL, json=weak, headers={}):
            pass
        refused = False
    except FatalEvalError:
        refused = True
    check(refused, "wrapper refuses a request with zdr weakened")

    # Scenario 4: network is blocked.
    try:
        socket.getaddrinfo("openrouter.ai", 443)
        blocked = False
    except RuntimeError:
        blocked = True
    check(blocked, "socket resolution is blocked during the offline check")

    print(f"\n{'OFFLINE CHECK PASSED' if not failures else 'OFFLINE CHECK FAILED'}"
          f" ({len(failures)} failure(s))")
    return 0 if not failures else 1


# --------------------------------------------------------------------------------------
# Paid modes
# --------------------------------------------------------------------------------------


async def paid_run(args: argparse.Namespace) -> int:
    inputs = parse_eval_file(EVAL_FILE)
    os.environ["CREDENTIALS_DIRECTORY"] = str(inputs.key_path.parent)
    api_key = read_credential(inputs.key_path.name)
    overrides: Mapping[str, int] | None = None
    cost_cap: float | None = None
    if args.smoke:
        configs: tuple[Config, ...] = (CONFIGS[0],)
        qnums: tuple[int, ...] = (1,)
        runs = 1
        prefix = "smoke_results"
    elif args.rerun:
        configs = tuple(c for c in CONFIGS if c.label in RERUN_LABELS)
        qnums = RERUN_QUESTIONS
        runs = args.runs
        prefix = "rerun_results"
        overrides = RERUN_LIMIT_OVERRIDES
        cost_cap = RERUN_COST_CAP_USD
    else:
        configs = CONFIGS
        qnums = tuple(sorted((*RANKED, *TRAPS)))
        runs = args.runs
        prefix = "results"
    session = aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=PLAN_LIMITS["request_deadline_seconds"])
    )
    records: list[dict[str, Any]] = []
    try:
        records, results_json, raw_log = await run_eval(
            inner_session=session,
            api_key=api_key,
            inputs=inputs,
            configs=configs,
            qnums=qnums,
            runs=runs,
            out_dir=PRIVATE,
            prefix=prefix,
            log=lambda m: print(m, flush=True),
            limit_overrides=overrides,
            cost_cap=cost_cap,
        )
    except FatalEvalError as exc:
        print(f"STOPPED: {exc}", file=sys.stderr)
        print(f"partial results are under {PRIVATE}", file=sys.stderr)
        return 3
    finally:
        await session.close()
    stamp = results_json.stem.split("_")[-1]
    md = PRIVATE / f"{prefix}_{stamp}.md"
    write_results_md(
        md, records, configs, f"corpus sha256 `{inputs.corpus_sha256}`; {runs} run(s)."
    )
    print(final_report(records, configs))
    print(f"results: {results_json.name}, {md.name}, raw: {raw_log.name}")
    if not args.smoke:
        tag = "rerun_" if args.rerun else ""
        if not args.rerun:
            write_pipeline_check(
                PRIVATE / f"pipeline_check_{stamp}.md", records, configs, inputs
            )
        write_scoring(
            PRIVATE / f"{tag}scoring_{stamp}.md",
            PRIVATE / f"{tag}scoring_key_{stamp}.json",
            records,
            configs,
            inputs,
            runs,
            random.Random(int.from_bytes(os.urandom(8))),
        )
        print(f"scoring: {tag}scoring_{stamp}.md, key: {tag}scoring_key_{stamp}.json")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--offline-check", action="store_true")
    mode.add_argument("--smoke", action="store_true")
    mode.add_argument("--full", action="store_true")
    mode.add_argument("--rerun", action="store_true", help="targeted rerun at a 2,500 output cap")
    parser.add_argument("--paid", action="store_true", help="required for --smoke / --full")
    parser.add_argument("--runs", type=int, default=3)
    args = parser.parse_args(argv)
    if args.offline_check:
        return asyncio.run(offline_check(min(args.runs, 2)))
    if not args.paid:
        print("--smoke and --full make paid OpenRouter calls and need --paid", file=sys.stderr)
        return 2
    return asyncio.run(paid_run(args))


if __name__ == "__main__":
    raise SystemExit(main())
