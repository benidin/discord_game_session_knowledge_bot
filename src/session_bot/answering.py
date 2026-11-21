"""Session Q&A engine: scope gate, deterministic seeding, 1-round planner, cited JSON & repair.

Adapted from `discord_rpg_rules_bot/src/rules_bot/answering.py` for player-facing RPG
session history and table rulings (D4, D9-D11, D13, D15, D16).
"""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from typing import Any

from session_bot.bounded import (
    BoundedCaller,
    ChatMessage,
    CompletionRequest,
    ProviderError,
    WorkLimitExceeded,
    estimate_input_tokens,
)
from session_bot.config import Profile, WorkLimits
from session_bot.knowledge.corpus import CorpusInfo
from session_bot.knowledge.formatting import (
    escape_mentions,
    format_source_citation,
    format_sources_block,
)
from session_bot.knowledge.retrieval import (
    CampaignState,
    EntityHit,
    EventHit,
    EvidenceRecords,
    FirstPassResult,
    PassageHit,
    SceneRow,
    SessionSummaryRow,
    SummaryHit,
    TranscriptSegment,
    WarningItem,
    first_pass_scan,
    get_campaign_state,
    get_entity_timeline,
    get_evidence_by_ids,
    get_evidence_segments,
    get_session_overview,
    get_session_warnings,
    get_transcript_context,
    list_sessions,
    search_events,
    search_summaries,
    search_transcript,
)
from session_bot.pipeline import AnswerRequest, AnswerResult, AuditInfo
from session_bot.prompts import answer_system, classifier_system, planner_system
from session_bot.scope import (
    CLASSIFIER_OUTPUT_TOKENS,
    CLASSIFIER_SCHEMA,
    Scope,
    classifier_decision,
    local_screen,
)

PLANNER_OUTPUT_TOKENS = 400
PLANNER_TOOL_OPS = 6
CARRIED_EVIDENCE = 8
PRIOR_ANSWER_CHARS = 600
CLARIFY_MAX_CHARS = 200
MAX_ENTITY_SEED = 4
MAX_SCAN_FULL = 12
SEARCH_FULL = 4
SEARCH_LISTED = 4
PREVIEW_CHARS = 280

OUT_OF_SCOPE_REPLY = (
    "I only answer questions about what happened in our recorded sessions and our table rulings."
)
GENERIC_RULES_REPLY = (
    "I cover our campaign's session history and house rules/table rulings rather than general "
    "published rulebook mechanics or character builds. Ask the rules bot for general system rules!"
)
SPOILER_REPLY = (
    "I only answer from player-visible session history\u2014"
    "no GM notes or future adventure spoilers."
)
CLARIFY_REPLY = (
    "Could you ask a more specific question about a session, character, event, or table ruling? "
    'For example: "What did we agree to in Session 73?"'
)
INSUFFICIENT_EVIDENCE_REPLY = (
    "I couldn't find enough evidence in the recorded sessions or summaries to answer that."
)
UNVERIFIED_REPLY = (
    "I couldn't verify an answer directly against the session records, so I'm not posting one. "
    "Try asking about a specific session or event."
)

_STATUSES = ("complete", "insufficient_evidence", "clarify", "out_of_scope")
_STRING: dict[str, Any] = {"type": "string"}
ANSWER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "analysis": _STRING,
        "answer": _STRING,
        "citations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": _STRING, "quote": _STRING},
                "required": ["id", "quote"],
                "additionalProperties": False,
            },
        },
        "uncertainty_note": _STRING,
        "status": {"type": "string", "enum": list(_STATUSES)},
        "clarification_question": _STRING,
    },
    "required": [
        "analysis",
        "answer",
        "citations",
        "uncertainty_note",
        "status",
        "clarification_question",
    ],
    "additionalProperties": False,
}

_KIND_ORDER = {
    "event": 0,
    "segment": 1,
    "campaign_state": 2,
    "summary": 3,
    "passage": 4,
    "scene": 5,
}
_NORM_RE = re.compile(r"[^a-z0-9]+")


def _tool(
    name: str,
    description: str,
    properties: dict[str, Any],
    required: list[str],
) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
            },
        },
    }


def tool_specs() -> tuple[dict[str, Any], ...]:
    """Read-only SQLite lookup tools exposed to the 1-round planner."""
    int_t: dict[str, Any] = {"type": "integer"}
    return (
        _tool(
            "list_sessions",
            "List campaign sessions chronologically (optional recent limit and session range).",
            {
                "limit": int_t,
                "after_session": int_t,
                "before_session": int_t,
            },
            [],
        ),
        _tool(
            "get_campaign_state",
            "Load the rolling campaign snapshot (location, objective, active threads, "
            "faction standings, active house rules, outstanding items).",
            {},
            [],
        ),
        _tool(
            "search_events",
            "Search structured session events via FTS5 or structured filters "
            "(empty query returns all matching events in chronological order).",
            {
                "query": _STRING,
                "session_from": int_t,
                "session_to": int_t,
                "category": _STRING,
                "status": _STRING,
                "entity_id": _STRING,
                "limit": int_t,
            },
            ["query"],
        ),
        _tool(
            "get_entity_timeline",
            "Resolve an entity by ID, canonical name, or alias and return its event timeline.",
            {"entity_name_or_id": _STRING, "limit": int_t},
            ["entity_name_or_id"],
        ),
        _tool(
            "get_session_overview",
            "Load scenes, events, participants, warnings, and summary sections for one session.",
            {"session_num": int_t},
            ["session_num"],
        ),
        _tool(
            "search_summaries",
            "Search allowlisted player-facing session summaries via FTS5.",
            {
                "query": _STRING,
                "session_from": int_t,
                "session_to": int_t,
                "limit": int_t,
            },
            ["query"],
        ),
        _tool(
            "search_transcript",
            "Search windowed spoken transcript passages via FTS5 (optional session/speaker).",
            {
                "query": _STRING,
                "session_num": int_t,
                "speaker": _STRING,
                "limit": int_t,
            },
            ["query"],
        ),
        _tool(
            "get_transcript_context",
            "Load exact timestamped transcript segments and warnings around start_us.",
            {
                "session_num": int_t,
                "start_us": int_t,
                "window_seconds": int_t,
            },
            ["session_num", "start_us"],
        ),
    )


@dataclass(frozen=True)
class Models:
    answer: str
    classifier: str
    answer_temperature: float | None = None
    classifier_temperature: float | None = None
    answer_reasoning: str | None = None

    @classmethod
    def from_profile(cls, profile: Profile) -> Models:
        return cls(
            answer=profile.answer_model,
            classifier=profile.classifier_model,
            answer_temperature=profile.answer_temperature,
            classifier_temperature=profile.classifier_temperature,
            answer_reasoning=profile.answer_reasoning,
        )


@dataclass(frozen=True)
class EvidenceItem:
    id: str
    kind: str
    session_id: str
    session_num: int | None
    started_at_utc: str
    text: str
    start_ts: str | None = None
    end_ts: str | None = None
    category: str | None = None
    status: str | None = None
    overlaps_gap: bool = False
    confidence: str | None = None
    style_name: str | None = None
    heading: str | None = None
    scene_title: str | None = None
    speaker_label: str | None = None
    entity_names: tuple[str, ...] = ()
    recap_channel_id: str | None = None
    recap_message_id: str | None = None


@dataclass
class _Trail:
    model_replies: list[str] = field(default_factory=list)
    lookups: list[dict[str, object]] = field(default_factory=list)
    evidence: list[dict[str, object]] = field(default_factory=list)

    def info(self, reason: str) -> AuditInfo:
        return AuditInfo(
            reason,
            tuple(self.model_replies),
            tuple(self.evidence),
            tuple(self.lookups),
        )


def _xml_attr(value: str) -> str:
    return value.replace("&", "&amp;").replace('"', "&quot;").replace("\n", " ")


def _format_campaign_state(state: CampaignState) -> str:
    lines = [
        f"As of Session: {state.as_of_session_num}",
        f"Party Location: {state.party_location or '(unknown)'}",
        f"Immediate Objective: {state.immediate_objective or '(none)'}",
    ]
    if state.active_threads:
        lines.append("Active Threads:")
        for item in state.active_threads:
            lines.append("- " + json.dumps(item, ensure_ascii=False))
    if state.faction_standings:
        lines.append("Faction Standings:")
        for item in state.faction_standings:
            lines.append("- " + json.dumps(item, ensure_ascii=False))
    if state.active_house_rules:
        lines.append("Active House Rules:")
        for item in state.active_house_rules:
            lines.append("- " + json.dumps(item, ensure_ascii=False))
    if state.outstanding_items:
        lines.append("Outstanding Items:")
        for item in state.outstanding_items:
            lines.append("- " + json.dumps(item, ensure_ascii=False))
    return "\n".join(lines)


class EvidencePacket:
    """Budgeted evidence packet carrying corpus items, warnings, and exhaustive scan notes."""

    def __init__(self, sessions: Mapping[str, SessionSummaryRow] | None = None) -> None:
        self.sessions: dict[str, SessionSummaryRow] = dict(sessions or {})
        self.items: dict[str, tuple[EvidenceItem, bool]] = {}
        self.warnings: dict[tuple[str, str], tuple[int | None, WarningItem]] = {}
        self.exhaustive_scans: list[str] = []
        self.notes: list[str] = []

    def _session_meta(self, session_id: str) -> tuple[str, str | None, str | None]:
        sess = self.sessions.get(session_id)
        if sess is None:
            return "", None, None
        return sess.started_at_utc, sess.recap_channel_id, sess.recap_message_id

    def add_item(self, item: EvidenceItem, *, full: bool) -> None:
        held = self.items.get(item.id)
        if held is None or (full and not held[1]):
            self.items[item.id] = (item, full)

    def add_note(self, note: str) -> None:
        if note and note not in self.notes:
            self.notes.append(note)

    def add_scan_note(self, note: str) -> None:
        if note and note not in self.exhaustive_scans:
            self.exhaustive_scans.append(note)

    def add_warning(self, session_id: str, session_num: int | None, warn: WarningItem) -> None:
        self.warnings[(session_id, warn.warning_id)] = (session_num, warn)

    def add_segment(self, seg: TranscriptSegment, *, full: bool = True) -> None:
        started_at, r_chan, r_msg = self._session_meta(seg.session_id)
        self.add_item(
            EvidenceItem(
                id=seg.segment_id,
                kind="segment",
                session_id=seg.session_id,
                session_num=seg.session_num,
                started_at_utc=started_at,
                text=f"{seg.speaker_label}: {seg.text}",
                start_ts=seg.start_ts,
                end_ts=seg.end_ts,
                speaker_label=seg.speaker_label,
                recap_channel_id=r_chan,
                recap_message_id=r_msg,
            ),
            full=full,
        )

    def add_event_hit(
        self,
        con: sqlite3.Connection,
        ev: EventHit,
        *,
        full: bool,
    ) -> None:
        started_at, r_chan, r_msg = self._session_meta(ev.session_id)
        self.add_item(
            EvidenceItem(
                id=ev.event_id,
                kind="event",
                session_id=ev.session_id,
                session_num=ev.session_num,
                started_at_utc=ev.started_at_utc or started_at,
                text=ev.summary,
                start_ts=ev.start_ts,
                end_ts=ev.end_ts,
                category=ev.category,
                status=ev.status,
                overlaps_gap=ev.overlaps_gap,
                confidence=ev.confidence,
                scene_title=ev.scene_title,
                entity_names=ev.entity_names,
                recap_channel_id=r_chan,
                recap_message_id=r_msg,
            ),
            full=full,
        )
        if full and ev.evidence_segment_ids:
            missing = [
                sid
                for sid in ev.evidence_segment_ids
                if sid not in self.items or not self.items[sid][1]
            ]
            if missing:
                for seg in get_evidence_segments(con, missing):
                    self.add_segment(seg, full=True)
        if ev.overlaps_gap:
            for warn in get_session_warnings(con, [ev.session_id]).get(ev.session_id, ()):
                self.add_warning(ev.session_id, ev.session_num, warn)

    def add_passage(self, pas: PassageHit, *, full: bool) -> None:
        started_at, r_chan, r_msg = self._session_meta(pas.session_id)
        self.add_item(
            EvidenceItem(
                id=pas.passage_id,
                kind="passage",
                session_id=pas.session_id,
                session_num=pas.session_num,
                started_at_utc=pas.started_at_utc or started_at,
                text=pas.text,
                start_ts=pas.start_ts,
                end_ts=pas.end_ts,
                recap_channel_id=r_chan,
                recap_message_id=r_msg,
            ),
            full=full,
        )

    def add_summary(self, summary: SummaryHit, *, full: bool) -> None:
        started_at, r_chan, r_msg = self._session_meta(summary.session_id)
        self.add_item(
            EvidenceItem(
                id=summary.section_id,
                kind="summary",
                session_id=summary.session_id,
                session_num=summary.session_num,
                started_at_utc=summary.started_at_utc or started_at,
                text=f"{summary.heading}\n{summary.body}",
                style_name=summary.style_name,
                heading=summary.heading,
                recap_channel_id=r_chan,
                recap_message_id=r_msg,
            ),
            full=full,
        )

    def add_scene(self, scene: SceneRow, *, full: bool = False) -> None:
        started_at, r_chan, r_msg = self._session_meta(scene.session_id)
        self.add_item(
            EvidenceItem(
                id=scene.scene_id,
                kind="scene",
                session_id=scene.session_id,
                session_num=scene.session_num,
                started_at_utc=started_at,
                text=f"{scene.title} ({scene.location}): {scene.synopsis}",
                start_ts=scene.start_ts,
                end_ts=scene.end_ts,
                scene_title=scene.title,
                recap_channel_id=r_chan,
                recap_message_id=r_msg,
            ),
            full=full,
        )

    def add_campaign_state(self, con: sqlite3.Connection, state: CampaignState) -> None:
        self.add_item(
            EvidenceItem(
                id="CAMPAIGN-STATE",
                kind="campaign_state",
                session_id="",
                session_num=state.as_of_session_num,
                started_at_utc="",
                text=_format_campaign_state(state),
            ),
            full=True,
        )
        ref_ids: list[str] = []
        for group in (state.active_threads, state.active_house_rules, state.outstanding_items):
            for entry in group:
                ev_id = entry.get("event_id")
                if isinstance(ev_id, str) and ev_id.strip():
                    ref_ids.append(ev_id.strip())
        if ref_ids:
            self.add_records(con, get_evidence_by_ids(con, ref_ids[:12]), full=True)

    def add_records(
        self,
        con: sqlite3.Connection,
        records: EvidenceRecords,
        *,
        full: bool = True,
    ) -> None:
        for ev in records.events:
            self.add_event_hit(con, ev, full=full)
        for sc in records.scenes:
            self.add_scene(sc, full=full)
        for seg in records.segments:
            self.add_segment(seg, full=full)
        for pas in records.passages:
            self.add_passage(pas, full=full)
        for summary in records.summaries:
            self.add_summary(summary, full=full)

    def render(self, budget_chars: int) -> tuple[str, dict[str, EvidenceItem]]:
        """Render prioritized evidence blocks within `budget_chars`."""
        used: dict[str, EvidenceItem] = {}
        parts: list[str] = []
        total = 0

        ordered = sorted(
            self.items.values(),
            key=lambda pair: (not pair[1], _KIND_ORDER.get(pair[0].kind, 9)),
        )
        for item, full in ordered:
            text = item.text if full else item.text[:PREVIEW_CHARS]
            attrs = [f'id="{_xml_attr(item.id)}"', f'kind="{_xml_attr(item.kind)}"']
            if item.session_num is not None:
                attrs.append(f'session="{item.session_num}"')
            elif item.session_id:
                attrs.append(f'session_id="{_xml_attr(item.session_id)}"')
            if item.started_at_utc:
                attrs.append(f'date="{_xml_attr(item.started_at_utc[:10])}"')
            if item.start_ts and item.end_ts:
                attrs.append(f'time="{item.start_ts}\u2013{item.end_ts}"')
            if item.category:
                attrs.append(f'category="{_xml_attr(item.category)}"')
            if item.status:
                attrs.append(f'status="{_xml_attr(item.status)}"')
            if item.confidence:
                attrs.append(f'confidence="{_xml_attr(item.confidence)}"')
            if item.overlaps_gap:
                attrs.append('overlaps_gap="true"')
            if item.style_name:
                attrs.append(f'style="{_xml_attr(item.style_name)}"')
            if item.heading:
                attrs.append(f'heading="{_xml_attr(item.heading)}"')
            if item.scene_title and item.kind != "scene":
                attrs.append(f'scene="{_xml_attr(item.scene_title)}"')
            if item.entity_names:
                attrs.append(f'entities="{_xml_attr(", ".join(item.entity_names))}"')
            if not full:
                attrs.append('listing_only="true"')
            block = f"<evidence {' '.join(attrs)}>\n{text}\n</evidence>"
            if total + len(block) > budget_chars:
                continue
            parts.append(block)
            used[item.id] = item if full else replace(item, text=text)
            total += len(block)

        if self.exhaustive_scans:
            parts.append(
                "EXHAUSTIVE SCANS (complete across the stated session range):\n"
                + "\n".join(self.exhaustive_scans)
            )
        if self.warnings:
            warn_lines = []
            for (_sid, wid), (snum, w) in sorted(self.warnings.items()):
                slabel = f"Session {snum}" if snum is not None else _sid
                warn_lines.append(
                    f"- {slabel} [{wid}] ({w.source_kind} / {w.warning_type}): {w.detail}"
                )
            parts.append(
                "WARNINGS (capture gaps / missing or trimmed audio):\n" + "\n".join(warn_lines)
            )
        if self.notes:
            parts.append("CONTEXT NOTES:\n" + "\n".join(self.notes))
        return "\n\n".join(parts), used


def _norm(text: str) -> str:
    return _NORM_RE.sub(" ", text.lower()).strip()


def validate_citations(
    result: Mapping[str, Any],
    evidence: Mapping[str, EvidenceItem],
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Verify every citation refers to rendered evidence and carries a verbatim substring quote."""
    ok: list[dict[str, str]] = []
    bad: list[dict[str, str]] = []
    citations = result.get("citations")
    for c in citations if isinstance(citations, list) else []:
        if not isinstance(c, dict):
            continue
        cid = str(c.get("id", "")).strip()
        quote = str(c.get("quote", "")).strip()
        item = evidence.get(cid)
        if item is None:
            bad.append({"id": cid, "reason": "not in the evidence"})
        elif len(_norm(quote)) < 12:
            bad.append({"id": cid, "reason": "quote too short"})
        elif _norm(quote) not in _norm(item.text):
            bad.append({"id": cid, "reason": "quote not found in that evidence item"})
        else:
            ok.append({"id": cid, "quote": quote})
    return ok, bad


def parse_json(text: str) -> dict[str, Any] | None:
    cleaned = (text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.DOTALL).strip()
    try:
        parsed = json.loads(cleaned)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def clarifying_question(result: Mapping[str, Any]) -> str:
    """Return a single-line question ending in `?`, or empty if invalid."""
    question = str(result.get("clarification_question", "")).strip()
    if (
        not question
        or len(question) > CLARIFY_MAX_CHARS
        or "\n" in question
        or not question.endswith("?")
        or question.count("?") != 1
        or re.search(r"[.!?]\s", question)
    ):
        return ""
    return escape_mentions(question)


def render_answer(
    result: Mapping[str, Any],
    valid: list[dict[str, str]],
    evidence: Mapping[str, EvidenceItem],
    *,
    guild_id: int | None = None,
) -> tuple[str, str]:
    """Render `(kind, text)` with ping-safe trusted Sources. Never posts uncited prose."""
    raw_status = result.get("status")
    status = raw_status if raw_status in _STATUSES else "complete"
    question = clarifying_question(result)
    if not valid:
        if status == "clarify":
            return "clarification", question or CLARIFY_REPLY
        return "insufficient", INSUFFICIENT_EVIDENCE_REPLY

    parts = [escape_mentions(str(result.get("answer", "")).strip())]
    raw_note = str(result.get("uncertainty_note", ""))
    note = re.sub(
        r"^(\s*(?:uncertainty(?:_note)?|note)\s*[:\-–—]\s*)+",
        "",
        raw_note,
        flags=re.IGNORECASE,
    ).strip()
    if note and note.lower() not in ("none", "n/a", "no"):
        parts.append("Note: " + escape_mentions(note))
    if status == "clarify" and question:
        parts.append(question)

    source_lines: list[str] = []
    for cid in dict.fromkeys(c["id"] for c in valid):
        item = evidence[cid]
        source_lines.append(
            format_source_citation(
                item_id=item.id,
                kind=item.kind,
                session_id=item.session_id,
                session_num=item.session_num,
                started_at_utc=item.started_at_utc,
                start_ts=item.start_ts,
                end_ts=item.end_ts,
                style_name=item.style_name,
                heading=item.heading,
                scene_title=item.scene_title,
                guild_id=guild_id,
                recap_channel_id=item.recap_channel_id,
                recap_message_id=item.recap_message_id,
            )
        )
    sources_block = format_sources_block(source_lines)
    if sources_block:
        parts.append(sources_block)
    kind = {
        "complete": "answer",
        "insufficient_evidence": "insufficient",
        "clarify": "clarification",
    }.get(str(status), "answer")
    return kind, "\n\n".join(p for p in parts if p)


def _opt_int(args: Mapping[str, Any], key: str) -> int | None:
    val = args.get(key)
    return val if type(val) is int else None


def _opt_str(args: Mapping[str, Any], key: str) -> str | None:
    val = args.get(key)
    if isinstance(val, str):
        cleaned = val.strip()
        return cleaned if cleaned else None
    return None


class SessionAnswerEngine:
    """Offline/online Q&A engine orchestrating local SQLite retrieval and BoundedCaller calls."""

    def __init__(
        self,
        con: sqlite3.Connection,
        info: CorpusInfo,
        models: Models,
        limits: WorkLimits,
        *,
        guild_id: int | None = None,
    ) -> None:
        self._con = con
        self._info = info
        self._models = models
        self._limits = limits
        self._guild_id = guild_id
        self._tools = tool_specs()
        self._classifier_system = classifier_system(info.campaign_name)
        self._planner_system = planner_system(info.campaign_name)
        self._answer_system = answer_system(info.campaign_name)
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="corpus")
        self._sessions_by_id: dict[str, SessionSummaryRow] | None = None

    async def _run[T](self, fn: Callable[..., T], *args: Any) -> T:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._executor, fn, *args)

    def close(self) -> None:
        self._executor.shutdown(wait=False)

    def _sessions(self) -> dict[str, SessionSummaryRow]:
        if self._sessions_by_id is None:
            self._sessions_by_id = {s.session_id: s for s in list_sessions(self._con)}
        return self._sessions_by_id

    async def __call__(self, request: AnswerRequest, caller: BoundedCaller) -> AnswerResult:
        trail = _Trail()
        current = await self._run(first_pass_scan, self._con, request.question)
        decision = local_screen(
            request.question,
            current,
            has_history=bool(request.history),
        )
        source = "local"
        if decision is Scope.AMBIGUOUS:
            decision = await self._classify(request, caller, trail)
            source = "classifier"
        if decision is not Scope.ALLOW:
            reply = {
                Scope.GENERIC_RULES: GENERIC_RULES_REPLY,
                Scope.SPOILER: SPOILER_REPLY,
                Scope.CLARIFY: CLARIFY_REPLY,
            }.get(decision, OUT_OF_SCOPE_REPLY)
            return AnswerResult(
                "refusal",
                reply,
                audit=trail.info(f"scope:{source}-{decision.value}"),
            )

        first = current
        if request.history:
            hist_text = "\n".join(t.question for t in reversed(request.history))
            hist = await self._run(first_pass_scan, self._con, hist_text)
            seen_eids = {e.entity_id for e in current.entities}
            merged_entities = current.entities + tuple(
                e for e in hist.entities if e.entity_id not in seen_eids
            )
            session_nums = current.session_nums
            if (
                not session_nums
                and current.session_from is None
                and current.session_to is None
                and not current.entities
            ):
                last_scan = await self._run(
                    first_pass_scan, self._con, request.history[-1].question
                )
                session_nums = last_scan.session_nums
            first = replace(
                current,
                entities=merged_entities,
                session_nums=session_nums,
            )

        packet = await self._run(self._build_seeded_packet, request, first)
        await self._plan(request, first, packet, caller, trail)
        return await self._answer(request, packet, caller, trail)

    def _build_seeded_packet(
        self,
        request: AnswerRequest,
        first: FirstPassResult,
    ) -> EvidencePacket:
        con = self._con
        packet = EvidencePacket(self._sessions())

        # Reload prior turn citations directly from the current corpus (never trust prior prose).
        carried = list(
            dict.fromkeys(eid for t in reversed(request.history) for eid in t.evidence_ids)
        )
        if carried:
            carried_slice = carried[:CARRIED_EVIDENCE]
            packet.add_records(con, get_evidence_by_ids(con, carried_slice), full=True)
            if "CAMPAIGN-STATE" in carried_slice and not first.wants_campaign_state:
                packet.add_campaign_state(con, get_campaign_state(con))

        if first.wants_campaign_state:
            packet.add_campaign_state(con, get_campaign_state(con))

        for scan in first.exhaustive_scans:
            packet.add_scan_note(scan.coverage_note)
            for idx, ev in enumerate(scan.events):
                packet.add_event_hit(con, ev, full=idx < MAX_SCAN_FULL)

        for ent in first.entities[:MAX_ENTITY_SEED]:
            self._add_entity_note(packet, ent)
            ent_events = search_events(
                con,
                "",
                session_from=first.session_from,
                session_to=first.session_to,
                entity_id=ent.entity_id,
                limit=8,
            )
            for idx, ev in enumerate(ent_events):
                packet.add_event_hit(con, ev, full=idx < 4)

        target_sessions: list[int] = list(first.session_nums[:2])
        if (
            first.wants_latest_session
            and not target_sessions
            and first.latest_session_num is not None
        ):
            target_sessions.append(first.latest_session_num)
        for snum in target_sessions:
            overview = get_session_overview(con, session_num=snum)
            if overview is not None:
                self._ingest_overview(packet, overview, full_limit=6)

        if not packet.items:
            for ev in search_events(
                con,
                request.question,
                session_from=first.session_from,
                session_to=first.session_to,
                limit=4,
            ):
                packet.add_event_hit(con, ev, full=False)
            for summary in search_summaries(
                con,
                request.question,
                session_from=first.session_from,
                session_to=first.session_to,
                limit=3,
            ):
                packet.add_summary(summary, full=False)

        return packet

    def _add_entity_note(self, packet: EvidencePacket, ent: EntityHit) -> None:
        alias_str = f" (aliases: {', '.join(ent.aliases)})" if ent.aliases else ""
        span = ""
        if ent.first_session_num is not None:
            span = f" [sessions {ent.first_session_num}..{ent.last_session_num}]"
        packet.add_note(
            f"- Entity {ent.entity_id}: {ent.canonical_name} [{ent.kind}]{alias_str}{span}"
            f" \u2014 {ent.short_description}"
        )

    def _ingest_overview(
        self,
        packet: EvidencePacket,
        overview: Any,
        *,
        full_limit: int = 6,
    ) -> None:
        sess: SessionSummaryRow = overview.session
        slabel = f"Session {sess.session_num}" if sess.session_num is not None else sess.session_id
        if overview.stopping_point:
            packet.add_note(f"- {slabel} stopping point: {overview.stopping_point}")
        for warn in overview.warnings:
            packet.add_warning(sess.session_id, sess.session_num, warn)
        for scene in overview.scenes:
            packet.add_scene(scene, full=True)
        for idx, ev in enumerate(overview.events):
            packet.add_event_hit(self._con, ev, full=idx < full_limit)
        for idx, summary in enumerate(overview.summary_sections):
            packet.add_summary(summary, full=idx < 3)

    async def _classify(
        self,
        request: AnswerRequest,
        caller: BoundedCaller,
        trail: _Trail,
    ) -> Scope:
        context = ""
        if request.history:
            context = f"Previous question in this conversation: {request.history[-1].question}\n"
        response = await caller.call(
            CompletionRequest(
                kind="classifier",
                model=self._models.classifier,
                messages=(
                    ChatMessage("system", self._classifier_system),
                    ChatMessage("user", f"{context}Message: {request.question}"),
                ),
                max_output_tokens=CLASSIFIER_OUTPUT_TOKENS,
                temperature=self._models.classifier_temperature,
                response_schema=CLASSIFIER_SCHEMA,
            )
        )
        trail.model_replies.append(response.text)
        return classifier_decision(response.text)

    def _conversation(self, request: AnswerRequest) -> str:
        if not request.history:
            return f"QUESTION: {request.question}"
        lines = [
            "CONVERSATION (context only; earlier bot answers are not campaign evidence):"
        ]
        for turn in request.history:
            lines.append(f"User: {turn.question}")
            lines.append(f"Bot: {turn.answer[:PRIOR_ANSWER_CHARS]}")
        return "\n".join(lines) + f"\n\nCURRENT QUESTION: {request.question}"

    async def _plan(
        self,
        request: AnswerRequest,
        first: FirstPassResult,
        packet: EvidencePacket,
        caller: BoundedCaller,
        trail: _Trail,
    ) -> None:
        loaded = [
            f"- {item.id} | {item.kind} | session={item.session_num}"
            for item, full in packet.items.values()
            if full
        ]
        listed = [
            f"- {item.id} | {item.kind} | session={item.session_num}"
            for item, full in packet.items.values()
            if not full
        ]
        hints: list[str] = []
        if first.entities:
            hints.append(
                "Spotted entities: "
                + ", ".join(f"{e.canonical_name} ({e.entity_id})" for e in first.entities)
            )
        if first.session_nums:
            hints.append(
                "Mentioned session(s): " + ", ".join(str(n) for n in first.session_nums)
            )
        if first.exhaustive_scans:
            hints.append(
                "Pre-run exhaustive scans:\n"
                + "\n".join(s.coverage_note for s in first.exhaustive_scans)
            )

        seed = (
            "Already loaded in full:\n"
            + ("\n".join(loaded[:40]) or "(none)")
            + "\n\nOther candidates (preview only):\n"
            + ("\n".join(listed[:40]) or "(none)")
            + ("\n\n" + "\n".join(hints) if hints else "")
        )
        planner_tokens = (
            PLANNER_OUTPUT_TOKENS
            if self._models.answer_reasoning is None
            else self._limits.max_output_tokens_per_call
        )
        response = await caller.call(
            CompletionRequest(
                kind="planner",
                model=self._models.answer,
                messages=(
                    ChatMessage("system", self._planner_system),
                    ChatMessage("user", f"{self._conversation(request)}\n\n{seed}"),
                ),
                max_output_tokens=planner_tokens,
                temperature=self._models.answer_temperature,
                reasoning_effort=self._models.answer_reasoning,
                tools=self._tools,
            )
        )
        for call in response.tool_calls[:PLANNER_TOOL_OPS]:
            trail.lookups.append({"name": call.name, "arguments": call.arguments[:300]})
            args = parse_json(call.arguments) or {}
            await self._run(self._dispatch, call.name, args, packet)

    def _dispatch(self, name: str, args: dict[str, Any], packet: EvidencePacket) -> None:
        """Execute one planner-requested read-only SQLite lookup on the corpus thread."""
        con = self._con
        if name == "list_sessions":
            limit = _opt_int(args, "limit")
            after_s = _opt_int(args, "after_session")
            before_s = _opt_int(args, "before_session")
            rows = list_sessions(
                con,
                limit=max(1, min(limit, 50)) if limit is not None else 25,
                after_session=after_s,
                before_session=before_s,
            )
            for row in rows:
                stop = f" | stopping_point: {row.stopping_point}" if row.stopping_point else ""
                packet.add_note(
                    f"- Session {row.session_num} ({row.started_at_utc[:10]}) "
                    f"[{row.session_id}]: {row.title or '(untitled)'}{stop}"
                )
        elif name == "get_campaign_state":
            packet.add_campaign_state(con, get_campaign_state(con))
        elif name == "search_events":
            raw_query = args.get("query")
            query = raw_query if isinstance(raw_query, str) else ""
            raw_limit = _opt_int(args, "limit")
            limit = max(1, min(raw_limit, 50)) if raw_limit is not None else 12
            hits = search_events(
                con,
                query,
                session_from=_opt_int(args, "session_from"),
                session_to=_opt_int(args, "session_to"),
                category=_opt_str(args, "category"),
                status=_opt_str(args, "status"),
                entity_id=_opt_str(args, "entity_id"),
                limit=limit,
            )
            for idx, ev in enumerate(hits[: SEARCH_FULL + SEARCH_LISTED]):
                packet.add_event_hit(con, ev, full=idx < SEARCH_FULL)
        elif name == "get_entity_timeline":
            target = _opt_str(args, "entity_name_or_id")
            if target is None:
                return
            raw_limit = _opt_int(args, "limit")
            limit = max(1, min(raw_limit, 50)) if raw_limit is not None else 20
            timeline = get_entity_timeline(con, target, limit=limit)
            if timeline is not None:
                self._add_entity_note(packet, timeline.entity)
                for idx, ev in enumerate(timeline.events):
                    packet.add_event_hit(con, ev, full=idx < 6)
        elif name == "get_session_overview":
            snum = _opt_int(args, "session_num")
            if snum is None:
                return
            overview = get_session_overview(con, session_num=snum)
            if overview is not None:
                self._ingest_overview(packet, overview, full_limit=8)
        elif name == "search_summaries":
            sum_query = _opt_str(args, "query")
            if sum_query is None:
                return
            raw_limit = _opt_int(args, "limit")
            limit = max(1, min(raw_limit, 20)) if raw_limit is not None else 8
            sum_hits = search_summaries(
                con,
                sum_query,
                session_from=_opt_int(args, "session_from"),
                session_to=_opt_int(args, "session_to"),
                limit=limit,
            )
            for idx, hit in enumerate(sum_hits[: SEARCH_FULL + SEARCH_LISTED]):
                packet.add_summary(hit, full=idx < SEARCH_FULL)
        elif name == "search_transcript":
            pas_query = _opt_str(args, "query")
            if pas_query is None:
                return
            raw_limit = _opt_int(args, "limit")
            limit = max(1, min(raw_limit, 20)) if raw_limit is not None else 8
            pas_hits = search_transcript(
                con,
                pas_query,
                session_num=_opt_int(args, "session_num"),
                speaker=_opt_str(args, "speaker"),
                limit=limit,
            )
            for idx, pas in enumerate(pas_hits[: SEARCH_FULL + SEARCH_LISTED]):
                packet.add_passage(pas, full=idx < SEARCH_FULL)
        elif name == "get_transcript_context":
            snum = _opt_int(args, "session_num")
            start_us = _opt_int(args, "start_us")
            if snum is None or start_us is None:
                return
            raw_win = _opt_int(args, "window_seconds")
            win = max(10, min(raw_win, 180)) if raw_win is not None else 90
            ctx = get_transcript_context(
                con,
                session_num=snum,
                center_us=start_us,
                window_seconds=win,
            )
            if ctx is not None:
                for seg in ctx.segments:
                    packet.add_segment(seg, full=True)
                for warn in ctx.warnings:
                    packet.add_warning(ctx.session_id, ctx.session_num, warn)

    def _answer_request(
        self,
        request: AnswerRequest,
        packet: EvidencePacket,
        budget_chars: int,
    ) -> tuple[CompletionRequest, dict[str, EvidenceItem]]:
        evidence_text, used = packet.render(budget_chars)
        return (
            CompletionRequest(
                kind="answer",
                model=self._models.answer,
                messages=(
                    ChatMessage("system", self._answer_system),
                    ChatMessage(
                        "user",
                        f"EVIDENCE:\n{evidence_text}\n\n{self._conversation(request)}",
                    ),
                ),
                max_output_tokens=self._limits.max_output_tokens_per_call,
                temperature=self._models.answer_temperature,
                reasoning_effort=self._models.answer_reasoning,
                response_schema=ANSWER_SCHEMA,
            ),
            used,
        )

    async def _answer(
        self,
        request: AnswerRequest,
        packet: EvidencePacket,
        caller: BoundedCaller,
        trail: _Trail,
    ) -> AnswerResult:
        # Leave headroom under max_input_tokens_per_call for one repair turn.
        cap = (
            self._limits.max_input_tokens_per_call
            - (self._limits.max_output_tokens_per_call * 3) // 2
            - 250
        )
        empty, _ = self._answer_request(request, packet, 0)
        budget_chars = max(0, (cap - estimate_input_tokens(empty)) * 3)
        model_request, evidence = self._answer_request(request, packet, budget_chars)
        while budget_chars > 0 and estimate_input_tokens(model_request) > cap:
            excess_tokens = estimate_input_tokens(model_request) - cap
            budget_chars = max(0, budget_chars - excess_tokens * 3 - 50)
            model_request, evidence = self._answer_request(request, packet, budget_chars)

        trail.evidence = [
            {
                "id": item_id,
                "kind": item.kind,
                "session_num": item.session_num,
                "full": packet.items[item_id][1],
            }
            for item_id, item in evidence.items()
        ]

        response = await caller.call(model_request)
        trail.model_replies.append(response.text)
        result = parse_json(response.text) or {}
        if result.get("status") == "out_of_scope":
            return AnswerResult("refusal", OUT_OF_SCOPE_REPLY, audit=trail.info("scope:model"))

        ok, bad = validate_citations(result, evidence)
        if bad:
            fix_lines = [f"- {str(b['id'])[:64]}: {b['reason']}" for b in bad[:8]]
            if len(bad) > 8:
                fix_lines.append(f"- ... ({len(bad) - 8} more invalid citations)")
            fix = (
                "Your previous answer had invalid citations:\n"
                + "\n".join(fix_lines)
                + "\nAnswer again. Cite only IDs present in EVIDENCE and copy exact "
                "verbatim substrings as quotes."
            )

            def _build_repair(req: CompletionRequest) -> CompletionRequest:
                return CompletionRequest(
                    kind="repair",
                    model=self._models.answer,
                    messages=(
                        *req.messages,
                        ChatMessage("assistant", response.text),
                        ChatMessage("user", fix),
                    ),
                    max_output_tokens=self._limits.max_output_tokens_per_call,
                    temperature=self._models.answer_temperature,
                    reasoning_effort=self._models.answer_reasoning,
                    response_schema=ANSWER_SCHEMA,
                )

            repair = _build_repair(model_request)
            repair_budget = budget_chars
            while (
                repair_budget > 0
                and estimate_input_tokens(repair) > self._limits.max_input_tokens_per_call
            ):
                excess_tokens = (
                    estimate_input_tokens(repair) - self._limits.max_input_tokens_per_call
                )
                repair_budget = max(0, repair_budget - excess_tokens * 3 - 50)
                trimmed_request, evidence = self._answer_request(request, packet, repair_budget)
                repair = _build_repair(trimmed_request)
            try:
                response = await caller.call(repair)
            except (WorkLimitExceeded, ProviderError, TimeoutError) as exc:
                return AnswerResult(
                    "unverified",
                    UNVERIFIED_REPLY,
                    audit=trail.info(f"repair-unavailable:{type(exc).__name__}"),
                )
            trail.model_replies.append(response.text)
            result = parse_json(response.text) or {}
            ok, bad = validate_citations(result, evidence)

        if bad:
            return AnswerResult(
                "unverified",
                UNVERIFIED_REPLY,
                audit=trail.info("citations-invalid"),
            )
        if not result or (not ok and result.get("status") == "complete"):
            return AnswerResult(
                "unverified",
                UNVERIFIED_REPLY,
                audit=trail.info("no-usable-reply"),
            )
        kind, text = render_answer(result, ok, evidence, guild_id=self._guild_id)
        if not text:
            return AnswerResult("unverified", UNVERIFIED_REPLY, audit=trail.info("empty-reply"))
        return AnswerResult(
            kind,
            text,
            tuple(dict.fromkeys(c["id"] for c in ok)),
            audit=trail.info("answered" if ok else "uncited"),
        )
