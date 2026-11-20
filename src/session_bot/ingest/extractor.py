"""Incremental OpenRouter ZDR event, scene, ruling, and entity extractor."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from session_bot.ingest.overrides import (
    CampaignConfig,
    OverridesConfig,
    resolve_character_name,
    slugify_id,
)
from session_bot.ingest.transcription_reader import (
    DiscoveredSession,
    SourceWarning,
    TranscriptLine,
)
from session_bot.knowledge.schema import (
    SCHEMA_VERSION,
    VALID_ALIAS_KINDS,
    VALID_CONFIDENCE_LEVELS,
    VALID_ENTITY_KINDS,
    VALID_EVENT_CATEGORIES,
    VALID_EVENT_STATUSES,
    VALID_QUEST_EFFECTS,
    format_timestamp_us,
    session_prefix,
)
from session_bot.providers.openrouter import (
    ChatMessage,
    CompletionClient,
    CompletionRequest,
    CompletionResponse,
    ProviderError,
)

EXTRACTOR_VERSION = 1
CAMPAIGN_NAMES_FILENAME = "campaign-names.json"
LEVEL_DETECTION_WINDOW_US = 10 * 60 * 1_000_000
CHUNK_OVERLAP_SEGMENTS = 5
MAX_REPAIR_ATTEMPTS = 1
MAX_TRANSIENT_RETRIES = 2
MAX_RETRY_DELAY_SECONDS = 15.0

VALID_REVIEW_FLAG_KINDS: frozenset[str] = frozenset(
    {
        "uncertain_name",
        "uncertain_number",
        "uncertain_ruling",
        "conflict",
        "capture_gap",
        "other",
    }
)

_NUMBER_WORDS: tuple[str, ...] = (
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
    "twenty",
)
_LEVEL_NUMBER_PATTERN = r"(\d{1,2}|" + "|".join(_NUMBER_WORDS) + r")"
_QUALIFIED_LEVEL_PATTERNS = (
    re.compile(rf"\b(?:dungeon|vaults?|floor)\s+level\s+{_LEVEL_NUMBER_PATTERN}\b", re.I),
    re.compile(
        rf"\blevel\s+{_LEVEL_NUMBER_PATTERN}\s+of\s+the\s+(?:dungeon|vaults?|abomination\s+vaults)\b",
        re.I,
    ),
    re.compile(rf"\bchapter\s+{_LEVEL_NUMBER_PATTERN}\b", re.I),
)
_BARE_LEVEL_PATTERN = re.compile(rf"\blevel\s+{_LEVEL_NUMBER_PATTERN}\b", re.I)


class ExtractionError(RuntimeError):
    """Raised when session extraction fails or exhausts retries."""


class ExtractionValidationError(ExtractionError):
    """Raised when extracted output fails deterministic evidence/schema validation."""


@dataclass(frozen=True)
class CampaignNameGroup:
    id: str
    label: str
    chapter: int | None
    names: tuple[str, ...]


@dataclass(frozen=True)
class CampaignNamesGuide:
    adventure: str
    groups: tuple[CampaignNameGroup, ...]


@dataclass(frozen=True)
class IndexedSegment:
    segment_id: str
    seq: int
    source_kind: str
    start_us: int
    end_us: int
    speaker_label: str
    text: str


@dataclass(frozen=True)
class ExtractedAlias:
    alias: str
    alias_kind: str


@dataclass(frozen=True)
class ExtractedEntity:
    local_id: str
    kind: str
    canonical_name: str
    short_description: str
    aliases: tuple[ExtractedAlias, ...]
    evidence_segment_ids: tuple[str, ...]
    uncertain: bool = False


@dataclass(frozen=True)
class ExtractedScene:
    seq: int
    title: str
    location: str
    synopsis: str
    start_segment_id: str
    end_segment_id: str
    start_us: int
    end_us: int


@dataclass(frozen=True)
class ExtractedEvent:
    seq: int
    scene_seq: int | None
    category: str
    status: str
    quest_effect: str
    summary: str
    confidence: str
    overlaps_gap: bool
    entity_refs: tuple[str, ...]
    evidence_segment_ids: tuple[str, ...]
    start_us: int
    end_us: int
    uncertain_reason: str = ""


@dataclass(frozen=True)
class ReviewFlag:
    kind: str
    detail: str
    segment_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    calls: int = 0


@dataclass(frozen=True)
class SessionExtraction:
    schema_version: int
    extractor_version: int
    campaign_id: str
    session_id: str
    session_num: int | None
    source_hash: str
    model_id: str
    extracted_at_utc: str
    token_usage: TokenUsage
    stopping_point: str
    party_location: str
    immediate_objective: str
    entities: tuple[ExtractedEntity, ...]
    scenes: tuple[ExtractedScene, ...]
    events: tuple[ExtractedEvent, ...]
    review_flags: tuple[ReviewFlag, ...] = ()


@dataclass(frozen=True)
class ExtractionBatchSummary:
    extracted_sessions: tuple[str, ...]
    reused_sessions: tuple[str, ...]
    total_calls: int
    total_input_tokens: int
    total_output_tokens: int
    total_cost_usd: float
    sidecars: dict[str, SessionExtraction]


@dataclass(frozen=True)
class ReviewItem:
    session_label: str
    session_id: str
    kind: str
    detail: str
    event_seq: int | None = None
    segment_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class ReviewReport:
    campaign_id: str
    session_count: int
    capture_gaps: tuple[ReviewItem, ...]
    uncertain_items: tuple[ReviewItem, ...]
    table_rulings: tuple[ReviewItem, ...]
    conflicts: tuple[ReviewItem, ...]


EXTRACTION_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "stopping_point",
        "party_location",
        "immediate_objective",
        "entities",
        "scenes",
        "events",
        "review_flags",
    ],
    "properties": {
        "stopping_point": {"type": "string"},
        "party_location": {"type": "string"},
        "immediate_objective": {"type": "string"},
        "entities": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "local_id",
                    "kind",
                    "canonical_name",
                    "short_description",
                    "aliases",
                    "evidence_segment_ids",
                    "uncertain",
                ],
                "properties": {
                    "local_id": {"type": "string"},
                    "kind": {"type": "string", "enum": sorted(VALID_ENTITY_KINDS)},
                    "canonical_name": {"type": "string"},
                    "short_description": {"type": "string"},
                    "aliases": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["alias", "alias_kind"],
                            "properties": {
                                "alias": {"type": "string"},
                                "alias_kind": {
                                    "type": "string",
                                    "enum": sorted(VALID_ALIAS_KINDS),
                                },
                            },
                        },
                    },
                    "evidence_segment_ids": {"type": "array", "items": {"type": "string"}},
                    "uncertain": {"type": "boolean"},
                },
            },
        },
        "scenes": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "seq",
                    "title",
                    "location",
                    "synopsis",
                    "start_segment_id",
                    "end_segment_id",
                ],
                "properties": {
                    "seq": {"type": "integer"},
                    "title": {"type": "string"},
                    "location": {"type": "string"},
                    "synopsis": {"type": "string"},
                    "start_segment_id": {"type": "string"},
                    "end_segment_id": {"type": "string"},
                },
            },
        },
        "events": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "seq",
                    "scene_seq",
                    "category",
                    "status",
                    "quest_effect",
                    "summary",
                    "confidence",
                    "entity_refs",
                    "evidence_segment_ids",
                    "uncertain_reason",
                ],
                "properties": {
                    "seq": {"type": "integer"},
                    "scene_seq": {"type": "integer"},
                    "category": {"type": "string", "enum": sorted(VALID_EVENT_CATEGORIES)},
                    "status": {"type": "string", "enum": sorted(VALID_EVENT_STATUSES)},
                    "quest_effect": {"type": "string", "enum": sorted(VALID_QUEST_EFFECTS)},
                    "summary": {"type": "string"},
                    "confidence": {"type": "string", "enum": sorted(VALID_CONFIDENCE_LEVELS)},
                    "entity_refs": {"type": "array", "items": {"type": "string"}},
                    "evidence_segment_ids": {"type": "array", "items": {"type": "string"}},
                    "uncertain_reason": {"type": "string"},
                },
            },
        },
        "review_flags": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["kind", "detail", "segment_ids"],
                "properties": {
                    "kind": {"type": "string", "enum": sorted(VALID_REVIEW_FLAG_KINDS)},
                    "detail": {"type": "string"},
                    "segment_ids": {"type": "array", "items": {"type": "string"}},
                },
            },
        },
    },
}


def load_campaign_names(capture_root: Path) -> CampaignNamesGuide | None:
    """Load capture_root/campaign-names.json strictly read-only for offline spelling aid."""
    names_path = capture_root / CAMPAIGN_NAMES_FILENAME
    if not names_path.is_file():
        return None
    try:
        raw = json.loads(names_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ExtractionError(f"cannot read {names_path}: {exc}") from None
    if not isinstance(raw, dict):
        raise ExtractionError(f"{names_path} must be a JSON object")
    source = raw.get("source")
    adventure = (
        str(source.get("adventure") or "").strip()
        if isinstance(source, dict)
        else ""
    )
    raw_groups = raw.get("groups")
    if not isinstance(raw_groups, list):
        raise ExtractionError(f"{names_path} groups must be a list")

    groups: list[CampaignNameGroup] = []
    for idx, grp in enumerate(raw_groups):
        if not isinstance(grp, dict):
            raise ExtractionError(f"{names_path} groups[{idx}] must be an object")
        gid = str(grp.get("id") or f"group-{idx}")
        label = str(grp.get("label") or gid).strip()
        chapter_raw = grp.get("chapter")
        chapter = chapter_raw if type(chapter_raw) is int else None
        raw_names = grp.get("names")
        if not isinstance(raw_names, list):
            raise ExtractionError(f"{names_path} groups[{idx}].names must be a list")
        names = tuple(
            n.strip() for n in raw_names if isinstance(n, str) and n.strip()
        )
        if names:
            groups.append(
                CampaignNameGroup(id=gid, label=label, chapter=chapter, names=names)
            )
    if not groups:
        return None
    return CampaignNamesGuide(adventure=adventure or "Campaign", groups=tuple(groups))


def detect_opening_level(lines: Sequence[TranscriptLine]) -> int | None:
    """Detect spoken dungeon level/chapter in the first 10 minutes of transcript."""
    opening = sorted(
        (line for line in lines if 0 <= line.start_us < LEVEL_DETECTION_WINDOW_US),
        key=lambda item: (item.start_us, item.seq),
    )

    def _first(patterns: Sequence[re.Pattern[str]]) -> int | None:
        for line in opening:
            matches: list[tuple[int, int]] = []
            for pat in patterns:
                for m in pat.finditer(line.text):
                    tok = m.group(1).lower()
                    val = int(tok) if tok.isdigit() else (
                        _NUMBER_WORDS.index(tok) + 1 if tok in _NUMBER_WORDS else 0
                    )
                    if val > 0:
                        matches.append((m.start(), val))
            if matches:
                matches.sort(key=lambda pair: pair[0])
                return matches[0][1]
        return None

    return _first(_QUALIFIED_LEVEL_PATTERNS) or _first((_BARE_LEVEL_PATTERN,))


def format_campaign_names_aid(
    guide: CampaignNamesGuide | None,
    *,
    lines: Sequence[TranscriptLine],
    pc_names: Sequence[str] = (),
) -> str:
    """Format offline spelling-aid prompt block without asserting unvisited canon."""
    if guide is None:
        return ""
    chapters = {g.chapter: g for g in guide.groups if g.chapter is not None}
    detected = detect_opening_level(lines)
    chosen: list[CampaignNameGroup]
    note: str
    if detected is not None and detected in chapters:
        chosen = [
            chapters[lvl]
            for lvl in (detected, detected - 1, detected + 1)
            if lvl in chapters
        ]
        chosen.extend(g for g in guide.groups if g.chapter is None)
        note = (
            f"Detected level/chapter {detected} in opening transcript; "
            "prioritizing that chapter, neighboring chapters, and adventure-wide names."
        )
    else:
        chosen = list(guide.groups)
        note = f"Adventure reference: {guide.adventure}."

    pc_lower = {p.casefold() for p in pc_names if p.strip()}
    lines_out = [
        "Reference names (SPELLING AID ONLY — NOT EVIDENCE):",
        (
            "The transcript uses automatic speech recognition (ASR), which often mishears "
            "fantasy names. Use a listed spelling ONLY when the transcript clearly refers to "
            "that name in context, and record any misheard spoken form as an `asr_variant` alias. "
            "This list does NOT show that any listed name appeared in this session; NEVER invent "
            "an entity or event from this list unless transcript segments support it. Keep "
            "doubtful matches marked `uncertain = true`."
        ),
        note,
    ]
    for grp in chosen:
        filtered = [n for n in grp.names if n.casefold() not in pc_lower]
        if filtered:
            lines_out.append(f"- {grp.label}: {'; '.join(filtered)}")
    return "\n".join(lines_out)


def index_session_segments(
    session: DiscoveredSession,
    config: CampaignConfig,
    *,
    duplicate_nums: set[int] | frozenset[int] = frozenset(),
) -> list[IndexedSegment]:
    """Build exact canonical segment IDs matching builder.py ordering."""
    prefix = session_prefix(session.session_num, session.session_id, duplicate_nums)
    char_by_pid: dict[str, str] = {}
    for part in session.participants:
        char = resolve_character_name(
            config.players,
            discord_user_id=part.discord_user_id,
            display_name=part.display_name,
            session_num=session.session_num,
        )
        if char is not None:
            char_by_pid[part.participant_id] = char

    by_kind: dict[str, list[TranscriptLine]] = {}
    for line in session.transcript_lines:
        by_kind.setdefault(line.source_kind, []).append(line)

    indexed: list[IndexedSegment] = []
    seq = 0
    for kind in ("recorder", "obs"):
        for line in by_kind.get(kind, []):
            seq += 1
            seg_id = f"{prefix}-T{seq:04d}"
            char = char_by_pid.get(line.participant_id)
            speaker_label = (
                f"{line.speaker_label} ({char})"
                if char is not None and line.source_kind == "recorder"
                else line.speaker_label
            )
            indexed.append(
                IndexedSegment(
                    segment_id=seg_id,
                    seq=seq,
                    source_kind=line.source_kind,
                    start_us=line.start_us,
                    end_us=line.end_us,
                    speaker_label=speaker_label,
                    text=line.text,
                )
            )
    return indexed


def warning_overlaps_range(
    warnings: Sequence[SourceWarning],
    *,
    start_us: int,
    end_us: int,
    cited_source_kinds: set[str] | frozenset[str],
) -> bool:
    """Return True if any capture-gap or partial-transcript warning overlaps [start_us, end_us]."""
    for w in warnings:
        is_gap = w.warning_type.startswith("capture-") or w.warning_type in (
            "skipped",
            "trimmed-audio",
            "recorder-partial",
            "recorder-unavailable",
        )
        if not is_gap:
            continue
        if w.start_us is None:
            if w.warning_type == "recorder-unavailable":
                if not cited_source_kinds or "obs" in cited_source_kinds:
                    return True
            else:
                return True
            continue
        w_end = w.end_us if w.end_us is not None else w.start_us
        if w.start_us <= end_us and w_end >= start_us:
            return True
    return False


def _chunk_segments(
    segments: Sequence[IndexedSegment],
    *,
    max_chunk_chars: int,
    max_chunks: int,
) -> list[list[IndexedSegment]]:
    if not segments:
        return []
    chunks: list[list[IndexedSegment]] = []
    total = len(segments)
    idx = 0
    while idx < total:
        end_idx = idx
        chars = 0
        current: list[IndexedSegment] = []
        while end_idx < total:
            seg = segments[end_idx]
            rendered = (
                f"[{seg.segment_id} {format_timestamp_us(seg.start_us)}] "
                f"{seg.speaker_label}: {seg.text}"
            )
            added = len(rendered) + (1 if current else 0)
            if current and chars + added > max_chunk_chars:
                break
            current.append(seg)
            chars += added
            end_idx += 1
        chunks.append(current)
        if len(chunks) > max_chunks:
            raise ExtractionError(
                f"session transcript exceeds max_chunks_per_session ({max_chunks})"
            )
        if end_idx >= total:
            break
        next_idx = max(idx + 1, end_idx - CHUNK_OVERLAP_SEGMENTS)
        idx = next_idx
    return chunks


def _dedupe_strs(items: Sequence[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return tuple(out)


def _validate_and_build_chunk(
    raw: Any,
    *,
    seg_map: dict[str, IndexedSegment],
    warnings: Sequence[SourceWarning],
) -> tuple[
    str,
    str,
    str,
    list[ExtractedEntity],
    list[ExtractedScene],
    list[ExtractedEvent],
    list[ReviewFlag],
]:
    if not isinstance(raw, dict):
        raise ExtractionValidationError("model output must be a JSON object")

    stopping_point = str(raw.get("stopping_point") or "").strip()
    party_location = str(raw.get("party_location") or "").strip()
    immediate_objective = str(raw.get("immediate_objective") or "").strip()

    raw_entities = raw.get("entities")
    raw_scenes = raw.get("scenes")
    raw_events = raw.get("events")
    raw_flags = raw.get("review_flags")
    if (
        not isinstance(raw_entities, list)
        or not isinstance(raw_scenes, list)
        or not isinstance(raw_events, list)
        or not isinstance(raw_flags, list)
    ):
        raise ExtractionValidationError("entities, scenes, events, and review_flags must be lists")

    entities: list[ExtractedEntity] = []
    entity_ids: set[str] = set()
    for idx, item in enumerate(raw_entities):
        if not isinstance(item, dict):
            raise ExtractionValidationError(f"entities[{idx}] must be an object")
        lid = str(item.get("local_id") or "").strip()
        if not lid:
            raise ExtractionValidationError(f"entities[{idx}].local_id must be non-empty")
        if lid in entity_ids:
            raise ExtractionValidationError(f"duplicate entity local_id {lid!r}")
        kind = str(item.get("kind") or "").strip()
        if kind not in VALID_ENTITY_KINDS:
            raise ExtractionValidationError(f"entities[{idx}].kind {kind!r} is invalid")
        cname = str(item.get("canonical_name") or "").strip()
        if not cname:
            raise ExtractionValidationError(f"entities[{idx}].canonical_name must be non-empty")
        desc = str(item.get("short_description") or "").strip()
        raw_aliases = item.get("aliases")
        if not isinstance(raw_aliases, list):
            raise ExtractionValidationError(f"entities[{idx}].aliases must be a list")
        aliases: list[ExtractedAlias] = []
        for aidx, al in enumerate(raw_aliases):
            if not isinstance(al, dict):
                raise ExtractionValidationError(f"entities[{idx}].aliases[{aidx}] must be object")
            atext = str(al.get("alias") or "").strip()
            akind = str(al.get("alias_kind") or "").strip()
            if not atext:
                raise ExtractionValidationError(
                    f"entities[{idx}].aliases[{aidx}].alias must be non-empty"
                )
            if akind not in VALID_ALIAS_KINDS:
                raise ExtractionValidationError(
                    f"entities[{idx}].aliases[{aidx}].alias_kind {akind!r} is invalid"
                )
            aliases.append(ExtractedAlias(alias=atext, alias_kind=akind))

        raw_ev_ids = item.get("evidence_segment_ids")
        if not isinstance(raw_ev_ids, list):
            raise ExtractionValidationError(
                f"entities[{idx}].evidence_segment_ids must be a list"
            )
        ev_ids: list[str] = []
        for sid in raw_ev_ids:
            s_str = str(sid).strip()
            if s_str not in seg_map:
                raise ExtractionValidationError(
                    f"entities[{idx}] cites unknown segment_id {s_str!r}"
                )
            ev_ids.append(s_str)

        uncertain = bool(item.get("uncertain", False))
        entity_ids.add(lid)
        entities.append(
            ExtractedEntity(
                local_id=lid,
                kind=kind,
                canonical_name=cname,
                short_description=desc,
                aliases=tuple(aliases),
                evidence_segment_ids=_dedupe_strs(ev_ids),
                uncertain=uncertain,
            )
        )

    scenes: list[ExtractedScene] = []
    scene_seqs: set[int] = set()
    for idx, item in enumerate(raw_scenes):
        if not isinstance(item, dict):
            raise ExtractionValidationError(f"scenes[{idx}] must be an object")
        seq = item.get("seq")
        if type(seq) is not int or seq < 1:
            raise ExtractionValidationError(f"scenes[{idx}].seq must be >= 1")
        if seq in scene_seqs:
            raise ExtractionValidationError(f"duplicate scene seq {seq}")
        title = str(item.get("title") or "").strip()
        if not title:
            raise ExtractionValidationError(f"scenes[{idx}].title must be non-empty")
        location = str(item.get("location") or "").strip()
        synopsis = str(item.get("synopsis") or "").strip()
        start_id = str(item.get("start_segment_id") or "").strip()
        end_id = str(item.get("end_segment_id") or "").strip()
        if start_id not in seg_map:
            raise ExtractionValidationError(
                f"scenes[{idx}] cites unknown start_segment_id {start_id!r}"
            )
        if end_id not in seg_map:
            raise ExtractionValidationError(
                f"scenes[{idx}] cites unknown end_segment_id {end_id!r}"
            )
        start_seg = seg_map[start_id]
        end_seg = seg_map[end_id]
        if end_seg.seq < start_seg.seq:
            raise ExtractionValidationError(
                f"scenes[{idx}] end_segment_id {end_id!r} precedes start_segment_id {start_id!r}"
            )
        scene_seqs.add(seq)
        scenes.append(
            ExtractedScene(
                seq=seq,
                title=title,
                location=location,
                synopsis=synopsis,
                start_segment_id=start_id,
                end_segment_id=end_id,
                start_us=start_seg.start_us,
                end_us=end_seg.end_us,
            )
        )

    events: list[ExtractedEvent] = []
    event_seqs: set[int] = set()
    referenced_entities: set[str] = set()
    for idx, item in enumerate(raw_events):
        if not isinstance(item, dict):
            raise ExtractionValidationError(f"events[{idx}] must be an object")
        seq = item.get("seq")
        if type(seq) is not int or seq < 1:
            raise ExtractionValidationError(f"events[{idx}].seq must be >= 1")
        if seq in event_seqs:
            raise ExtractionValidationError(f"duplicate event seq {seq}")
        event_seqs.add(seq)
        raw_scene_seq = item.get("scene_seq")
        if raw_scene_seq is None or raw_scene_seq == 0:
            scene_seq: int | None = None
        elif type(raw_scene_seq) is int and raw_scene_seq in scene_seqs:
            scene_seq = raw_scene_seq
        else:
            raise ExtractionValidationError(
                f"events[{idx}].scene_seq {raw_scene_seq!r} does not match any scene"
            )
        category = str(item.get("category") or "").strip()
        if category not in VALID_EVENT_CATEGORIES:
            raise ExtractionValidationError(f"events[{idx}].category {category!r} is invalid")
        status = str(item.get("status") or "").strip()
        if status not in VALID_EVENT_STATUSES:
            raise ExtractionValidationError(f"events[{idx}].status {status!r} is invalid")
        quest_effect = str(item.get("quest_effect") or "none").strip()
        if quest_effect not in VALID_QUEST_EFFECTS:
            raise ExtractionValidationError(
                f"events[{idx}].quest_effect {quest_effect!r} is invalid"
            )
        summary = str(item.get("summary") or "").strip()
        if not summary:
            raise ExtractionValidationError(f"events[{idx}].summary must be non-empty")
        confidence = str(item.get("confidence") or "").strip()
        if confidence not in VALID_CONFIDENCE_LEVELS:
            raise ExtractionValidationError(
                f"events[{idx}].confidence {confidence!r} is invalid"
            )
        raw_refs = item.get("entity_refs")
        if not isinstance(raw_refs, list):
            raise ExtractionValidationError(f"events[{idx}].entity_refs must be a list")
        refs: list[str] = []
        for ref in raw_refs:
            r_str = str(ref).strip()
            if r_str not in entity_ids:
                raise ExtractionValidationError(
                    f"events[{idx}] references unknown entity local_id {r_str!r}"
                )
            refs.append(r_str)
            referenced_entities.add(r_str)

        raw_ev_ids = item.get("evidence_segment_ids")
        if not isinstance(raw_ev_ids, list) or not raw_ev_ids:
            raise ExtractionValidationError(
                f"events[{idx}] must cite at least one evidence_segment_id"
            )
        ev_ids = []
        for sid in raw_ev_ids:
            s_str = str(sid).strip()
            if s_str not in seg_map:
                raise ExtractionValidationError(
                    f"events[{idx}] cites unknown segment_id {s_str!r}"
                )
            ev_ids.append(s_str)
        deduped_ev = _dedupe_strs(ev_ids)
        cited_segs = [seg_map[sid] for sid in deduped_ev]
        ev_start_us = min(s.start_us for s in cited_segs)
        ev_end_us = max(s.end_us for s in cited_segs)
        overlaps = warning_overlaps_range(
            warnings,
            start_us=ev_start_us,
            end_us=ev_end_us,
            cited_source_kinds={s.source_kind for s in cited_segs},
        )
        uncertain_reason = str(item.get("uncertain_reason") or "").strip()
        events.append(
            ExtractedEvent(
                seq=seq,
                scene_seq=scene_seq,
                category=category,
                status=status,
                quest_effect=quest_effect,
                summary=summary,
                confidence=confidence,
                overlaps_gap=overlaps,
                entity_refs=_dedupe_strs(refs),
                evidence_segment_ids=deduped_ev,
                start_us=ev_start_us,
                end_us=ev_end_us,
                uncertain_reason=uncertain_reason,
            )
        )

    # Anti-hallucination guard (D4): every extracted entity must be anchored in session evidence.
    for ent in entities:
        if ent.local_id not in referenced_entities and not ent.evidence_segment_ids:
            raise ExtractionValidationError(
                f"entity {ent.canonical_name!r} ({ent.local_id}) has no event reference "
                "or transcript evidence_segment_ids"
            )

    flags: list[ReviewFlag] = []
    for idx, item in enumerate(raw_flags):
        if not isinstance(item, dict):
            raise ExtractionValidationError(f"review_flags[{idx}] must be an object")
        fkind = str(item.get("kind") or "").strip()
        if fkind not in VALID_REVIEW_FLAG_KINDS:
            raise ExtractionValidationError(f"review_flags[{idx}].kind {fkind!r} is invalid")
        detail = str(item.get("detail") or "").strip()
        if not detail:
            raise ExtractionValidationError(f"review_flags[{idx}].detail must be non-empty")
        raw_sids = item.get("segment_ids")
        if not isinstance(raw_sids, list):
            raise ExtractionValidationError(f"review_flags[{idx}].segment_ids must be a list")
        f_sids: list[str] = []
        for sid in raw_sids:
            s_str = str(sid).strip()
            if s_str not in seg_map:
                raise ExtractionValidationError(
                    f"review_flags[{idx}] cites unknown segment_id {s_str!r}"
                )
            f_sids.append(s_str)
        flags.append(
            ReviewFlag(kind=fkind, detail=detail, segment_ids=_dedupe_strs(f_sids))
        )

    return (
        stopping_point,
        party_location,
        immediate_objective,
        entities,
        scenes,
        events,
        flags,
    )


def validate_session_extraction(
    ext: SessionExtraction,
    *,
    valid_segment_ids: set[str] | frozenset[str],
    warnings: Sequence[SourceWarning] = (),
    segment_map: dict[str, IndexedSegment] | None = None,
) -> None:
    """Validate an already-constructed SessionExtraction deterministically."""
    if ext.schema_version != SCHEMA_VERSION:
        raise ExtractionValidationError(
            f"unsupported sidecar schema_version {ext.schema_version}"
        )
    if ext.extractor_version != EXTRACTOR_VERSION:
        raise ExtractionValidationError(
            f"unsupported extractor_version {ext.extractor_version}"
        )
    entity_ids: set[str] = set()
    for ent in ext.entities:
        if not ent.local_id or ent.local_id in entity_ids:
            raise ExtractionValidationError(
                f"invalid or duplicate entity local_id {ent.local_id!r}"
            )
        if ent.kind not in VALID_ENTITY_KINDS:
            raise ExtractionValidationError(f"invalid entity kind {ent.kind!r}")
        if not ent.canonical_name.strip():
            raise ExtractionValidationError("entity canonical_name must be non-empty")
        for al in ent.aliases:
            if not al.alias.strip() or al.alias_kind not in VALID_ALIAS_KINDS:
                raise ExtractionValidationError(f"invalid alias {al!r}")
        for sid in ent.evidence_segment_ids:
            if sid not in valid_segment_ids:
                raise ExtractionValidationError(
                    f"entity {ent.local_id!r} cites unknown segment_id {sid!r}"
                )
        entity_ids.add(ent.local_id)

    scene_seqs: set[int] = set()
    for sc in ext.scenes:
        if sc.seq < 1 or sc.seq in scene_seqs:
            raise ExtractionValidationError(f"invalid or duplicate scene seq {sc.seq}")
        if sc.start_segment_id not in valid_segment_ids:
            raise ExtractionValidationError(
                f"scene {sc.seq} start_segment_id {sc.start_segment_id!r} not in session"
            )
        if sc.end_segment_id not in valid_segment_ids:
            raise ExtractionValidationError(
                f"scene {sc.seq} end_segment_id {sc.end_segment_id!r} not in session"
            )
        if (
            segment_map is not None
            and segment_map[sc.end_segment_id].seq < segment_map[sc.start_segment_id].seq
        ):
            raise ExtractionValidationError(
                f"scene {sc.seq} end precedes start segment"
            )
        scene_seqs.add(sc.seq)

    event_seqs: set[int] = set()
    referenced: set[str] = set()
    for ev in ext.events:
        if ev.seq < 1 or ev.seq in event_seqs:
            raise ExtractionValidationError(f"invalid or duplicate event seq {ev.seq}")
        event_seqs.add(ev.seq)
        if ev.category not in VALID_EVENT_CATEGORIES:
            raise ExtractionValidationError(f"invalid event category {ev.category!r}")
        if ev.status not in VALID_EVENT_STATUSES:
            raise ExtractionValidationError(f"invalid event status {ev.status!r}")
        if ev.quest_effect not in VALID_QUEST_EFFECTS:
            raise ExtractionValidationError(f"invalid quest_effect {ev.quest_effect!r}")
        if ev.confidence not in VALID_CONFIDENCE_LEVELS:
            raise ExtractionValidationError(f"invalid confidence {ev.confidence!r}")
        if not ev.summary.strip():
            raise ExtractionValidationError("event summary must be non-empty")
        if ev.scene_seq is not None and ev.scene_seq not in scene_seqs:
            raise ExtractionValidationError(
                f"event {ev.seq} references missing scene {ev.scene_seq}"
            )
        if not ev.evidence_segment_ids:
            raise ExtractionValidationError(
                f"event {ev.seq} ({ev.category}) has no evidence_segment_ids"
            )
        for sid in ev.evidence_segment_ids:
            if sid not in valid_segment_ids:
                raise ExtractionValidationError(
                    f"event {ev.seq} cites unknown segment_id {sid!r}"
                )
        for ref in ev.entity_refs:
            if ref not in entity_ids:
                raise ExtractionValidationError(
                    f"event {ev.seq} references unknown entity {ref!r}"
                )
            referenced.add(ref)
        if segment_map is not None and warnings:
            kinds = {segment_map[sid].source_kind for sid in ev.evidence_segment_ids}
            expected_gap = warning_overlaps_range(
                warnings,
                start_us=ev.start_us,
                end_us=ev.end_us,
                cited_source_kinds=kinds,
            )
            if expected_gap and not ev.overlaps_gap:
                raise ExtractionValidationError(
                    f"event {ev.seq} overlaps a capture gap without overlaps_gap=True"
                )

    for ent in ext.entities:
        if ent.local_id not in referenced and not ent.evidence_segment_ids:
            raise ExtractionValidationError(
                f"entity {ent.canonical_name!r} has no event reference or segment evidence"
            )

    for flag in ext.review_flags:
        if flag.kind not in VALID_REVIEW_FLAG_KINDS:
            raise ExtractionValidationError(f"invalid review flag kind {flag.kind!r}")
        for sid in flag.segment_ids:
            if sid not in valid_segment_ids:
                raise ExtractionValidationError(
                    f"review flag cites unknown segment_id {sid!r}"
                )


def sidecar_to_dict(ext: SessionExtraction) -> dict[str, Any]:
    return {
        "schema_version": ext.schema_version,
        "extractor_version": ext.extractor_version,
        "campaign_id": ext.campaign_id,
        "session_id": ext.session_id,
        "session_num": ext.session_num,
        "source_hash": ext.source_hash,
        "model_id": ext.model_id,
        "extracted_at_utc": ext.extracted_at_utc,
        "token_usage": {
            "input_tokens": ext.token_usage.input_tokens,
            "output_tokens": ext.token_usage.output_tokens,
            "cost_usd": ext.token_usage.cost_usd,
            "calls": ext.token_usage.calls,
        },
        "stopping_point": ext.stopping_point,
        "party_location": ext.party_location,
        "immediate_objective": ext.immediate_objective,
        "entities": [
            {
                "local_id": e.local_id,
                "kind": e.kind,
                "canonical_name": e.canonical_name,
                "short_description": e.short_description,
                "aliases": [
                    {"alias": a.alias, "alias_kind": a.alias_kind} for a in e.aliases
                ],
                "evidence_segment_ids": list(e.evidence_segment_ids),
                "uncertain": e.uncertain,
            }
            for e in ext.entities
        ],
        "scenes": [
            {
                "seq": s.seq,
                "title": s.title,
                "location": s.location,
                "synopsis": s.synopsis,
                "start_segment_id": s.start_segment_id,
                "end_segment_id": s.end_segment_id,
                "start_us": s.start_us,
                "end_us": s.end_us,
            }
            for s in ext.scenes
        ],
        "events": [
            {
                "seq": ev.seq,
                "scene_seq": ev.scene_seq,
                "category": ev.category,
                "status": ev.status,
                "quest_effect": ev.quest_effect,
                "summary": ev.summary,
                "confidence": ev.confidence,
                "overlaps_gap": ev.overlaps_gap,
                "entity_refs": list(ev.entity_refs),
                "evidence_segment_ids": list(ev.evidence_segment_ids),
                "start_us": ev.start_us,
                "end_us": ev.end_us,
                "uncertain_reason": ev.uncertain_reason,
            }
            for ev in ext.events
        ],
        "review_flags": [
            {
                "kind": f.kind,
                "detail": f.detail,
                "segment_ids": list(f.segment_ids),
            }
            for f in ext.review_flags
        ],
    }


def sidecar_from_dict(raw: Any) -> SessionExtraction:
    if not isinstance(raw, dict):
        raise ExtractionValidationError("sidecar must be a JSON object")
    schema_version = raw.get("schema_version")
    extractor_version = raw.get("extractor_version")
    if type(schema_version) is not int or type(extractor_version) is not int:
        raise ExtractionValidationError("sidecar missing schema_version/extractor_version")
    tu = raw.get("token_usage") or {}
    if not isinstance(tu, dict):
        raise ExtractionValidationError("sidecar token_usage must be an object")
    token_usage = TokenUsage(
        input_tokens=int(tu.get("input_tokens") or 0),
        output_tokens=int(tu.get("output_tokens") or 0),
        cost_usd=float(tu.get("cost_usd") or 0.0),
        calls=int(tu.get("calls") or 0),
    )

    entities: list[ExtractedEntity] = []
    for e in raw.get("entities") or []:
        if not isinstance(e, dict):
            raise ExtractionValidationError("sidecar entity entry must be an object")
        aliases = tuple(
            ExtractedAlias(alias=str(a["alias"]), alias_kind=str(a["alias_kind"]))
            for a in (e.get("aliases") or [])
        )
        entities.append(
            ExtractedEntity(
                local_id=str(e["local_id"]),
                kind=str(e["kind"]),
                canonical_name=str(e["canonical_name"]),
                short_description=str(e.get("short_description") or ""),
                aliases=aliases,
                evidence_segment_ids=tuple(str(s) for s in (e.get("evidence_segment_ids") or [])),
                uncertain=bool(e.get("uncertain", False)),
            )
        )

    scenes: list[ExtractedScene] = []
    for s in raw.get("scenes") or []:
        if not isinstance(s, dict):
            raise ExtractionValidationError("sidecar scene entry must be an object")
        scenes.append(
            ExtractedScene(
                seq=int(s["seq"]),
                title=str(s["title"]),
                location=str(s.get("location") or ""),
                synopsis=str(s.get("synopsis") or ""),
                start_segment_id=str(s["start_segment_id"]),
                end_segment_id=str(s["end_segment_id"]),
                start_us=int(s["start_us"]),
                end_us=int(s["end_us"]),
            )
        )

    events: list[ExtractedEvent] = []
    for ev in raw.get("events") or []:
        if not isinstance(ev, dict):
            raise ExtractionValidationError("sidecar event entry must be an object")
        sseq = ev.get("scene_seq")
        events.append(
            ExtractedEvent(
                seq=int(ev["seq"]),
                scene_seq=int(sseq) if type(sseq) is int and sseq > 0 else None,
                category=str(ev["category"]),
                status=str(ev["status"]),
                quest_effect=str(ev.get("quest_effect") or "none"),
                summary=str(ev["summary"]),
                confidence=str(ev["confidence"]),
                overlaps_gap=bool(ev.get("overlaps_gap", False)),
                entity_refs=tuple(str(r) for r in (ev.get("entity_refs") or [])),
                evidence_segment_ids=tuple(str(s) for s in (ev.get("evidence_segment_ids") or [])),
                start_us=int(ev["start_us"]),
                end_us=int(ev["end_us"]),
                uncertain_reason=str(ev.get("uncertain_reason") or ""),
            )
        )

    flags: list[ReviewFlag] = []
    for f in raw.get("review_flags") or []:
        if not isinstance(f, dict):
            raise ExtractionValidationError("sidecar review_flag entry must be an object")
        flags.append(
            ReviewFlag(
                kind=str(f["kind"]),
                detail=str(f["detail"]),
                segment_ids=tuple(str(s) for s in (f.get("segment_ids") or [])),
            )
        )

    snum = raw.get("session_num")
    return SessionExtraction(
        schema_version=schema_version,
        extractor_version=extractor_version,
        campaign_id=str(raw["campaign_id"]),
        session_id=str(raw["session_id"]),
        session_num=snum if type(snum) is int else None,
        source_hash=str(raw["source_hash"]),
        model_id=str(raw["model_id"]),
        extracted_at_utc=str(raw.get("extracted_at_utc") or ""),
        token_usage=token_usage,
        stopping_point=str(raw.get("stopping_point") or ""),
        party_location=str(raw.get("party_location") or ""),
        immediate_objective=str(raw.get("immediate_objective") or ""),
        entities=tuple(entities),
        scenes=tuple(scenes),
        events=tuple(events),
        review_flags=tuple(flags),
    )


def load_sidecar(path: Path) -> SessionExtraction:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ExtractionValidationError(f"cannot read sidecar {path}: {exc}") from None
    try:
        return sidecar_from_dict(raw)
    except KeyError as exc:
        raise ExtractionValidationError(f"missing field {exc} in sidecar {path}") from None


def save_sidecar(path: Path, ext: SessionExtraction) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(sidecar_to_dict(ext), indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def sidecar_matches_session(
    ext: SessionExtraction,
    *,
    session: DiscoveredSession,
    model_id: str,
    campaign_id: str,
) -> bool:
    return (
        ext.schema_version == SCHEMA_VERSION
        and ext.extractor_version == EXTRACTOR_VERSION
        and ext.campaign_id == campaign_id
        and ext.session_id == session.session_id
        and ext.source_hash == session.source_hash
        and ext.model_id == model_id
    )


def _merge_chunk_results(
    chunk_results: Sequence[
        tuple[
            str,
            str,
            str,
            list[ExtractedEntity],
            list[ExtractedScene],
            list[ExtractedEvent],
            list[ReviewFlag],
        ]
    ],
) -> tuple[
    str,
    str,
    str,
    tuple[ExtractedEntity, ...],
    tuple[ExtractedScene, ...],
    tuple[ExtractedEvent, ...],
    tuple[ReviewFlag, ...],
]:
    stopping_point = ""
    party_location = ""
    immediate_objective = ""

    merged_entities: dict[tuple[str, str], dict[str, Any]] = {}
    local_remap: list[dict[str, str]] = []
    next_ent_num = 0

    for sp, pl, io, ents, _, _, _ in chunk_results:
        if sp:
            stopping_point = sp
        if pl:
            party_location = pl
        if io:
            immediate_objective = io

        chunk_map: dict[str, str] = {}
        for ent in ents:
            key = (ent.kind, ent.canonical_name.strip().casefold())
            existing = merged_entities.get(key)
            if existing is None:
                next_ent_num += 1
                new_id = f"ent-{next_ent_num}"
                merged_entities[key] = {
                    "local_id": new_id,
                    "kind": ent.kind,
                    "canonical_name": ent.canonical_name,
                    "short_description": ent.short_description,
                    "aliases": set((a.alias, a.alias_kind) for a in ent.aliases),
                    "evidence": list(ent.evidence_segment_ids),
                    "uncertain": ent.uncertain,
                }
            else:
                new_id = str(existing["local_id"])
                if len(ent.short_description) > len(str(existing["short_description"])):
                    existing["short_description"] = ent.short_description
                existing["aliases"].update((a.alias, a.alias_kind) for a in ent.aliases)
                existing["evidence"].extend(ent.evidence_segment_ids)
                existing["uncertain"] = bool(existing["uncertain"] or ent.uncertain)
            chunk_map[ent.local_id] = new_id
        local_remap.append(chunk_map)

    final_entities = tuple(
        ExtractedEntity(
            local_id=str(v["local_id"]),
            kind=str(v["kind"]),
            canonical_name=str(v["canonical_name"]),
            short_description=str(v["short_description"]),
            aliases=tuple(
                ExtractedAlias(alias=a, alias_kind=k) for a, k in sorted(v["aliases"])
            ),
            evidence_segment_ids=_dedupe_strs(v["evidence"]),
            uncertain=bool(v["uncertain"]),
        )
        for v in merged_entities.values()
    )

    all_scenes: list[ExtractedScene] = []
    scene_remap: list[dict[int, int]] = []
    for _, _, _, _, scenes, _, _ in chunk_results:
        smap: dict[int, int] = {}
        for sc in scenes:
            # Deduplicate identical scene title overlapping existing scene range.
            dup_seq: int | None = None
            for prev in all_scenes:
                if (
                    prev.title.casefold() == sc.title.casefold()
                    and sc.start_us <= prev.end_us
                    and sc.end_us >= prev.start_us
                ):
                    dup_seq = prev.seq
                    break
            if dup_seq is not None:
                smap[sc.seq] = dup_seq
            else:
                new_seq = len(all_scenes) + 1
                all_scenes.append(
                    ExtractedScene(
                        seq=new_seq,
                        title=sc.title,
                        location=sc.location,
                        synopsis=sc.synopsis,
                        start_segment_id=sc.start_segment_id,
                        end_segment_id=sc.end_segment_id,
                        start_us=sc.start_us,
                        end_us=sc.end_us,
                    )
                )
                smap[sc.seq] = new_seq
        scene_remap.append(smap)

    raw_events_combined: list[ExtractedEvent] = []
    seen_event_keys: set[tuple[str, tuple[str, ...], str]] = set()
    last_chunk_idx = len(chunk_results) - 1
    for cidx, (_, _, _, _, _, events, _) in enumerate(chunk_results):
        emap = local_remap[cidx]
        smap = scene_remap[cidx]
        for ev in events:
            # Never carry a chunk-boundary false stopping_point from an earlier chunk.
            if cidx < last_chunk_idx and ev.category == "stopping_point":
                continue
            remapped_refs = _dedupe_strs([emap[r] for r in ev.entity_refs])
            dedupe_key = (ev.category, ev.evidence_segment_ids, ev.summary.casefold())
            if dedupe_key in seen_event_keys:
                continue
            seen_event_keys.add(dedupe_key)
            raw_events_combined.append(
                ExtractedEvent(
                    seq=ev.seq,
                    scene_seq=smap.get(ev.scene_seq) if ev.scene_seq is not None else None,
                    category=ev.category,
                    status=ev.status,
                    quest_effect=ev.quest_effect,
                    summary=ev.summary,
                    confidence=ev.confidence,
                    overlaps_gap=ev.overlaps_gap,
                    entity_refs=remapped_refs,
                    evidence_segment_ids=ev.evidence_segment_ids,
                    start_us=ev.start_us,
                    end_us=ev.end_us,
                    uncertain_reason=ev.uncertain_reason,
                )
            )

    raw_events_combined.sort(key=lambda e: (e.start_us, e.seq))
    final_events = tuple(
        ExtractedEvent(
            seq=idx,
            scene_seq=ev.scene_seq,
            category=ev.category,
            status=ev.status,
            quest_effect=ev.quest_effect,
            summary=ev.summary,
            confidence=ev.confidence,
            overlaps_gap=ev.overlaps_gap,
            entity_refs=ev.entity_refs,
            evidence_segment_ids=ev.evidence_segment_ids,
            start_us=ev.start_us,
            end_us=ev.end_us,
            uncertain_reason=ev.uncertain_reason,
        )
        for idx, ev in enumerate(raw_events_combined, start=1)
    )

    seen_flags: set[tuple[str, str, tuple[str, ...]]] = set()
    final_flags: list[ReviewFlag] = []
    for _, _, _, _, _, _, flags in chunk_results:
        for flag in flags:
            flag_key = (flag.kind, flag.detail, flag.segment_ids)
            if flag_key not in seen_flags:
                seen_flags.add(flag_key)
                final_flags.append(flag)

    return (
        stopping_point,
        party_location,
        immediate_objective,
        final_entities,
        tuple(all_scenes),
        final_events,
        tuple(final_flags),
    )


def _build_extraction_messages(
    *,
    config: CampaignConfig,
    session: DiscoveredSession,
    chunk: Sequence[IndexedSegment],
    chunk_index: int,
    total_chunks: int,
    spelling_aid: str,
    prior_entities: Sequence[ExtractedEntity] = (),
) -> tuple[ChatMessage, ChatMessage]:
    session_label = (
        f"Session {session.session_num}"
        if session.session_num is not None
        else f"Session ({session.session_id})"
    )
    pc_lines = []
    for pm in config.players:
        aliases = f" (aliases: {', '.join(pm.aliases)})" if pm.aliases else ""
        player = f" played by {pm.display_name}" if pm.display_name else ""
        pc_lines.append(f"- {pm.character_name}{player}{aliases}")
    pc_block = "\n".join(pc_lines) if pc_lines else "(none configured)"

    summary_blocks = []
    for art in session.summaries:
        summary_blocks.append(f"### {art.style_name} ({art.style_id})\n{art.markdown_text[:6000]}")
    summary_context = "\n\n".join(summary_blocks) if summary_blocks else "(none)"

    transcript_text = "\n".join(
        f"[{seg.segment_id} {format_timestamp_us(seg.start_us)}] {seg.speaker_label}: {seg.text}"
        for seg in chunk
    )

    is_final_chunk = chunk_index + 1 >= total_chunks
    chunk_boundary_rule = (
        "8. This is the final chunk of the session: record the end-of-session `stopping_point` "
        "and `immediate_objective`."
        if is_final_chunk
        else "8. This is NOT the final chunk of the session: leave `stopping_point` empty (\"\") "
        "and do NOT emit `category = \"stopping_point\"` events at the chunk boundary."
    )

    system_prompt = (
        "You extract structured player-facing TTRPG session knowledge from a recorded "
        "session transcript.\n"
        "Rules:\n"
        "1. Every material event MUST cite one or more exact transcript `segment_id` values "
        "from the transcript lines provided (e.g. `S73-T0042`). NEVER invent segment IDs.\n"
        "2. Preserve strict epistemic status (`status`):\n"
        "   - `confirmed`: explicitly decided, agreed, or happened.\n"
        "   - `proposed`: suggested or discussed, not yet adopted.\n"
        "   - `rejected`: proposed and turned down.\n"
        "   - `rumor_npc_claim`: claimed by an NPC or hearsay, not independently verified.\n"
        "   - `unresolved`: open quest, promise, deal, debt, or unanswered mystery.\n"
        "   - `superseded`: older fact/ruling explicitly replaced later in the session.\n"
        "   - `uncertain`: audio, numbers, names, or outcome are unclear.\n"
        "3. Extract house rules and ad-hoc table rulings made during play with "
        "`category = \"table_ruling\"` and link a `rule_topic` entity when helpful.\n"
        "4. Record ASR mishearings as `asr_variant` aliases on the canonical entity.\n"
        "5. For `quest_update` or `promise_deal`, set `quest_effect` to `opened`, `updated`, "
        "`completed`, or `failed` (otherwise `none`).\n"
        "6. Set `scene_seq = 0` only if an event does not belong to a scene.\n"
        "7. Flag uncertain names, numbers, rulings, conflicts, or gaps in `review_flags`.\n"
        f"{chunk_boundary_rule}"
    )

    user_parts = [
        f"Campaign: {config.campaign_name} ({config.campaign_id})",
        f"{session_label} | Date: {session.started_at_utc[:10]} | "
        f"Chunk {chunk_index + 1} of {total_chunks}",
        f"Player characters:\n{pc_block}",
    ]
    if prior_entities:
        prior_lines = [
            f"- {e.kind}: {e.canonical_name}"
            + (
                f" (aliases: {', '.join(a.alias for a in e.aliases)})"
                if e.aliases
                else ""
            )
            for e in prior_entities
        ]
        user_parts.append(
            "Entities already identified in earlier chunks of this session "
            "(reuse the exact canonical_name when the same entity reappears):\n"
            + "\n".join(prior_lines)
        )
    if spelling_aid:
        user_parts.append(spelling_aid)
    user_parts.append(
        "Allowlisted player summary context (use for clarity only; material events "
        f"must still cite transcript segment_ids):\n{summary_context}"
    )
    user_parts.append(f"Transcript segments:\n{transcript_text}")

    return (
        ChatMessage(role="system", content=system_prompt),
        ChatMessage(role="user", content="\n\n".join(user_parts)),
    )


async def _complete_with_retries(
    client: CompletionClient,
    request: CompletionRequest,
    *,
    sleep_fn: Callable[[float], Any] = asyncio.sleep,
) -> CompletionResponse:
    attempt = 0
    while True:
        try:
            return await client.complete(request)
        except ProviderError as exc:
            if exc.billing_refused or not exc.retryable or attempt >= MAX_TRANSIENT_RETRIES:
                raise ExtractionError(str(exc)) from exc
            delay = min(
                MAX_RETRY_DELAY_SECONDS,
                exc.retry_after if exc.retry_after is not None else float(2**attempt),
            )
            if delay > 0:
                await sleep_fn(delay)
            attempt += 1


def _remap_sid_by_suffix(
    sid: str,
    *,
    valid_segment_ids: frozenset[str],
    seg_by_suffix: dict[str, str],
) -> str:
    if sid in valid_segment_ids:
        return sid
    if "-" in sid:
        suffix = sid.rsplit("-", 1)[-1]
        if suffix.startswith("T") and suffix[1:].isdigit() and suffix in seg_by_suffix:
            return seg_by_suffix[suffix]
    return sid


def _remap_sidecar_prefix(
    ext: SessionExtraction,
    *,
    session_num: int | None,
    valid_segment_ids: frozenset[str],
    seg_by_suffix: dict[str, str],
) -> tuple[SessionExtraction, bool]:
    """Remap -T<NNNN> segment IDs and session_num when session_num is pinned after extraction."""

    def _remap_tuple(sids: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(
            _remap_sid_by_suffix(
                sid,
                valid_segment_ids=valid_segment_ids,
                seg_by_suffix=seg_by_suffix,
            )
            for sid in sids
        )

    remapped = SessionExtraction(
        schema_version=ext.schema_version,
        extractor_version=ext.extractor_version,
        campaign_id=ext.campaign_id,
        session_id=ext.session_id,
        session_num=session_num,
        source_hash=ext.source_hash,
        model_id=ext.model_id,
        extracted_at_utc=ext.extracted_at_utc,
        token_usage=ext.token_usage,
        stopping_point=ext.stopping_point,
        party_location=ext.party_location,
        immediate_objective=ext.immediate_objective,
        entities=tuple(
            ExtractedEntity(
                local_id=ent.local_id,
                kind=ent.kind,
                canonical_name=ent.canonical_name,
                short_description=ent.short_description,
                aliases=ent.aliases,
                evidence_segment_ids=_remap_tuple(ent.evidence_segment_ids),
                uncertain=ent.uncertain,
            )
            for ent in ext.entities
        ),
        scenes=tuple(
            ExtractedScene(
                seq=sc.seq,
                title=sc.title,
                location=sc.location,
                synopsis=sc.synopsis,
                start_segment_id=_remap_sid_by_suffix(
                    sc.start_segment_id,
                    valid_segment_ids=valid_segment_ids,
                    seg_by_suffix=seg_by_suffix,
                ),
                end_segment_id=_remap_sid_by_suffix(
                    sc.end_segment_id,
                    valid_segment_ids=valid_segment_ids,
                    seg_by_suffix=seg_by_suffix,
                ),
                start_us=sc.start_us,
                end_us=sc.end_us,
            )
            for sc in ext.scenes
        ),
        events=tuple(
            ExtractedEvent(
                seq=ev.seq,
                scene_seq=ev.scene_seq,
                category=ev.category,
                status=ev.status,
                quest_effect=ev.quest_effect,
                summary=ev.summary,
                confidence=ev.confidence,
                overlaps_gap=ev.overlaps_gap,
                entity_refs=ev.entity_refs,
                evidence_segment_ids=_remap_tuple(ev.evidence_segment_ids),
                start_us=ev.start_us,
                end_us=ev.end_us,
                uncertain_reason=ev.uncertain_reason,
            )
            for ev in ext.events
        ),
        review_flags=tuple(
            ReviewFlag(
                kind=flag.kind,
                detail=flag.detail,
                segment_ids=_remap_tuple(flag.segment_ids),
            )
            for flag in ext.review_flags
        ),
    )
    return remapped, remapped != ext


async def extract_session(
    *,
    config: CampaignConfig,
    session: DiscoveredSession,
    client: CompletionClient,
    sidecars_dir: Path,
    model_id: str | None = None,
    duplicate_nums: set[int] | frozenset[int] = frozenset(),
    campaign_names: CampaignNamesGuide | None = None,
    force: bool = False,
    now_fn: Callable[[], dt.datetime] | None = None,
    sleep_fn: Callable[[float], Any] = asyncio.sleep,
) -> tuple[SessionExtraction, bool]:
    """Extract one session incrementally, returning (extraction, reused_from_cache)."""
    resolved_model = (model_id or config.extraction.model).strip()
    if not resolved_model:
        raise ExtractionError("extraction model_id must be non-empty")

    segments = index_session_segments(session, config, duplicate_nums=duplicate_nums)
    if not segments:
        raise ExtractionError(f"session {session.session_id} has no transcript segments")
    seg_map = {s.segment_id: s for s in segments}
    valid_ids = frozenset(seg_map)

    sidecar_path = sidecars_dir / f"{session.session_id}.json"
    if not force and sidecar_path.is_file():
        try:
            cached = load_sidecar(sidecar_path)
            if sidecar_matches_session(
                cached,
                session=session,
                model_id=resolved_model,
                campaign_id=config.campaign_id,
            ):
                seg_by_suffix = {
                    s.segment_id.rsplit("-", 1)[-1]: s.segment_id for s in segments
                }
                remapped, changed = _remap_sidecar_prefix(
                    cached,
                    session_num=session.session_num,
                    valid_segment_ids=valid_ids,
                    seg_by_suffix=seg_by_suffix,
                )
                validate_session_extraction(
                    remapped,
                    valid_segment_ids=valid_ids,
                    warnings=session.warnings,
                    segment_map=seg_map,
                )
                if changed:
                    save_sidecar(sidecar_path, remapped)
                return remapped, True
        except ExtractionValidationError:
            # Invalid/stale cache falls through to re-extraction.
            pass

    pc_names = [pm.character_name for pm in config.players]
    spelling_aid = format_campaign_names_aid(
        campaign_names,
        lines=session.transcript_lines,
        pc_names=pc_names,
    )
    chunks = _chunk_segments(
        segments,
        max_chunk_chars=config.extraction.max_chunk_chars,
        max_chunks=config.extraction.max_chunks_per_session,
    )

    chunk_results = []
    prior_entities: list[ExtractedEntity] = []
    seen_prior_keys: set[tuple[str, str]] = set()
    total_in = 0
    total_out = 0
    total_cost = 0.0
    total_calls = 0

    for cidx, chunk in enumerate(chunks):
        chunk_seg_map = {s.segment_id: s for s in chunk}
        sys_msg, user_msg = _build_extraction_messages(
            config=config,
            session=session,
            chunk=chunk,
            chunk_index=cidx,
            total_chunks=len(chunks),
            spelling_aid=spelling_aid,
            prior_entities=prior_entities,
        )
        messages: list[ChatMessage] = [sys_msg, user_msg]
        repair_attempts = 0
        while True:
            req = CompletionRequest(
                kind="session_extraction",
                model=resolved_model,
                messages=tuple(messages),
                max_output_tokens=config.extraction.max_output_tokens,
                temperature=config.extraction.temperature,
                reasoning_effort=config.extraction.reasoning_effort,
                response_schema=EXTRACTION_JSON_SCHEMA,
            )
            resp = await _complete_with_retries(client, req, sleep_fn=sleep_fn)
            total_calls += 1
            total_in += resp.input_tokens or 0
            total_out += resp.output_tokens or 0
            total_cost += resp.cost_usd or 0.0

            if resp.finish_reason == "length":
                err_msg = "model output was truncated (finish_reason=length)"
            else:
                try:
                    parsed = json.loads(resp.text)
                except ValueError as exc:
                    err_msg = f"response was not valid JSON: {exc}"
                else:
                    try:
                        validated = _validate_and_build_chunk(
                            parsed,
                            seg_map=chunk_seg_map,
                            warnings=session.warnings,
                        )
                    except ExtractionValidationError as exc:
                        err_msg = str(exc)
                    else:
                        chunk_results.append(validated)
                        for ent in validated[3]:
                            pkey = (ent.kind, ent.canonical_name.casefold())
                            if pkey not in seen_prior_keys:
                                seen_prior_keys.add(pkey)
                                prior_entities.append(ent)
                        break

            if repair_attempts >= MAX_REPAIR_ATTEMPTS:
                raise ExtractionValidationError(
                    f"session {session.session_id} chunk {cidx + 1} failed validation: {err_msg}"
                )
            repair_attempts += 1
            messages.append(ChatMessage(role="assistant", content=resp.text))
            messages.append(
                ChatMessage(
                    role="user",
                    content=(
                        f"Validation error: {err_msg}. Fix the JSON using only exact "
                        "segment_ids present in the provided transcript chunk and ensure every "
                        "event cites valid evidence_segment_ids."
                    ),
                )
            )

    (
        stopping_point,
        party_location,
        immediate_objective,
        entities,
        scenes,
        events,
        review_flags,
    ) = _merge_chunk_results(chunk_results)

    now = (now_fn() if now_fn is not None else dt.datetime.now(dt.UTC)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    extraction = SessionExtraction(
        schema_version=SCHEMA_VERSION,
        extractor_version=EXTRACTOR_VERSION,
        campaign_id=config.campaign_id,
        session_id=session.session_id,
        session_num=session.session_num,
        source_hash=session.source_hash,
        model_id=resolved_model,
        extracted_at_utc=now,
        token_usage=TokenUsage(
            input_tokens=total_in,
            output_tokens=total_out,
            cost_usd=round(total_cost, 6),
            calls=total_calls,
        ),
        stopping_point=stopping_point,
        party_location=party_location,
        immediate_objective=immediate_objective,
        entities=entities,
        scenes=scenes,
        events=events,
        review_flags=review_flags,
    )
    validate_session_extraction(
        extraction,
        valid_segment_ids=valid_ids,
        warnings=session.warnings,
        segment_map=seg_map,
    )
    save_sidecar(sidecar_path, extraction)
    return extraction, False


async def extract_campaign(
    *,
    config: CampaignConfig,
    sessions: Sequence[DiscoveredSession],
    client: CompletionClient,
    sidecars_dir: Path,
    model_id: str | None = None,
    force: bool = False,
    now_fn: Callable[[], dt.datetime] | None = None,
    sleep_fn: Callable[[float], Any] = asyncio.sleep,
) -> ExtractionBatchSummary:
    """Incrementally extract all discovered sessions that lack a matching valid sidecar."""
    from collections import Counter

    num_counts = Counter(s.session_num for s in sessions if s.session_num is not None)
    duplicate_nums = {num for num, count in num_counts.items() if count > 1}
    campaign_names = load_campaign_names(config.capture_root)

    extracted: list[str] = []
    reused: list[str] = []
    sidecars: dict[str, SessionExtraction] = {}
    calls = 0
    in_tok = 0
    out_tok = 0
    cost = 0.0

    for sess in sessions:
        ext, was_reused = await extract_session(
            config=config,
            session=sess,
            client=client,
            sidecars_dir=sidecars_dir,
            model_id=model_id,
            duplicate_nums=duplicate_nums,
            campaign_names=campaign_names,
            force=force,
            now_fn=now_fn,
            sleep_fn=sleep_fn,
        )
        sidecars[sess.session_id] = ext
        if was_reused:
            reused.append(sess.session_id)
        else:
            extracted.append(sess.session_id)
            calls += ext.token_usage.calls
            in_tok += ext.token_usage.input_tokens
            out_tok += ext.token_usage.output_tokens
            cost += ext.token_usage.cost_usd

    return ExtractionBatchSummary(
        extracted_sessions=tuple(extracted),
        reused_sessions=tuple(reused),
        total_calls=calls,
        total_input_tokens=in_tok,
        total_output_tokens=out_tok,
        total_cost_usd=round(cost, 6),
        sidecars=sidecars,
    )


def extract_campaign_sync(
    *,
    config: CampaignConfig,
    sessions: Sequence[DiscoveredSession],
    client: CompletionClient,
    sidecars_dir: Path,
    model_id: str | None = None,
    force: bool = False,
) -> ExtractionBatchSummary:
    """Synchronous convenience wrapper around extract_campaign()."""
    return asyncio.run(
        extract_campaign(
            config=config,
            sessions=sessions,
            client=client,
            sidecars_dir=sidecars_dir,
            model_id=model_id,
            force=force,
        )
    )


def load_sidecars_from_dir(sidecars_dir: Path) -> dict[str, SessionExtraction]:
    """Load all valid *.json extraction sidecars from a directory."""
    if not sidecars_dir.is_dir():
        return {}
    out: dict[str, SessionExtraction] = {}
    for path in sorted(sidecars_dir.glob("*.json"), key=lambda p: p.name):
        if path.name.endswith(".tmp"):
            continue
        ext = load_sidecar(path)
        out[ext.session_id] = ext
    return out


def build_review_report(
    *,
    campaign_id: str,
    sessions: Sequence[DiscoveredSession],
    sidecars: dict[str, SessionExtraction],
    overrides: OverridesConfig | None = None,
) -> ReviewReport:
    """Produce a concise post-ingest review checklist for uncertain items, rulings, and gaps."""
    gaps: list[ReviewItem] = []
    uncertain: list[ReviewItem] = []
    rulings: list[ReviewItem] = []
    conflicts: list[ReviewItem] = []

    ov_events = overrides.events if overrides is not None else {}
    ruling_seen_topics: dict[str, list[tuple[str, str]]] = {}

    for sess in sessions:
        slabel = f"Session {sess.session_num}" if sess.session_num is not None else sess.session_id
        for w in sess.warnings:
            if w.warning_type.startswith("capture-") or w.warning_type in (
                "skipped",
                "trimmed-audio",
                "recorder-partial",
                "recorder-unavailable",
            ):
                ts = f"@{format_timestamp_us(w.start_us)} " if w.start_us is not None else ""
                gaps.append(
                    ReviewItem(
                        session_label=slabel,
                        session_id=sess.session_id,
                        kind=w.warning_type,
                        detail=f"{ts}{w.detail}",
                    )
                )

        ext = sidecars.get(sess.session_id)
        if ext is None:
            continue

        ent_by_id = {e.local_id: e for e in ext.entities}
        for ent in ext.entities:
            asr_aliases = [a.alias for a in ent.aliases if a.alias_kind == "asr_variant"]
            if ent.uncertain or asr_aliases:
                alias_note = f" (ASR aliases: {', '.join(asr_aliases)})" if asr_aliases else ""
                uncertain.append(
                    ReviewItem(
                        session_label=slabel,
                        session_id=sess.session_id,
                        kind="uncertain_entity" if ent.uncertain else "asr_alias",
                        detail=f"{ent.kind} {ent.canonical_name!r}{alias_note}",
                        segment_ids=ent.evidence_segment_ids,
                    )
                )

        for ev in ext.events:
            if ev.status == "uncertain" or ev.confidence == "low" or ev.overlaps_gap:
                reasons = []
                if ev.status == "uncertain":
                    reasons.append("status=uncertain")
                if ev.confidence == "low":
                    reasons.append("confidence=low")
                if ev.overlaps_gap:
                    reasons.append("overlaps_gap")
                if ev.uncertain_reason:
                    reasons.append(ev.uncertain_reason)
                uncertain.append(
                    ReviewItem(
                        session_label=slabel,
                        session_id=sess.session_id,
                        kind="uncertain_event",
                        detail=f"[{'; '.join(reasons)}] {ev.summary}",
                        event_seq=ev.seq,
                        segment_ids=ev.evidence_segment_ids,
                    )
                )

            if ev.category == "table_ruling":
                rulings.append(
                    ReviewItem(
                        session_label=slabel,
                        session_id=sess.session_id,
                        kind=ev.status,
                        detail=ev.summary,
                        event_seq=ev.seq,
                        segment_ids=ev.evidence_segment_ids,
                    )
                )
                for ref in ev.entity_refs:
                    linked = ent_by_id.get(ref)
                    if linked is not None and linked.kind == "rule_topic":
                        topic_key = slugify_id(linked.canonical_name)
                        ruling_seen_topics.setdefault(topic_key, []).append(
                            (slabel, f"{ev.status}: {ev.summary}")
                        )

        for flag in ext.review_flags:
            target = conflicts if flag.kind == "conflict" else uncertain
            target.append(
                ReviewItem(
                    session_label=slabel,
                    session_id=sess.session_id,
                    kind=flag.kind,
                    detail=flag.detail,
                    segment_ids=flag.segment_ids,
                )
            )

    for topic_key, entries in sorted(ruling_seen_topics.items()):
        statuses = {e[1].split(":", 1)[0] for e in entries}
        if len(entries) > 1 and (
            ("confirmed" in statuses and "rejected" in statuses)
            or ("confirmed" in statuses and "superseded" in statuses)
        ):
            summary_list = "; ".join(f"{sl} ({desc})" for sl, desc in entries)
            conflicts.append(
                ReviewItem(
                    session_label="Cross-session",
                    session_id="",
                    kind="ruling_conflict",
                    detail=f"rule_topic={topic_key}: {summary_list}",
                )
            )

    if ov_events:
        # Surface overridden event count only as context if helpful; no conflict needed.
        pass

    return ReviewReport(
        campaign_id=campaign_id,
        session_count=len(sessions),
        capture_gaps=tuple(gaps),
        uncertain_items=tuple(uncertain),
        table_rulings=tuple(rulings),
        conflicts=tuple(conflicts),
    )


def format_review_report(report: ReviewReport) -> str:
    """Render a concise, human-readable post-ingest review checklist."""
    lines = [
        f"Review Summary — {report.campaign_id} ({report.session_count} session(s))",
        (
            f"  capture_gaps={len(report.capture_gaps)} | "
            f"uncertain_items={len(report.uncertain_items)} | "
            f"table_rulings={len(report.table_rulings)} | "
            f"conflicts={len(report.conflicts)}"
        ),
    ]

    def _section(title: str, items: Sequence[ReviewItem]) -> None:
        if not items:
            return
        lines.append(f"\n{title}:")
        for it in items:
            ev_tag = f" [ev#{it.event_seq}]" if it.event_seq is not None else ""
            seg_tag = f" ({', '.join(it.segment_ids[:4])})" if it.segment_ids else ""
            lines.append(f"  - {it.session_label}{ev_tag} [{it.kind}]: {it.detail}{seg_tag}")

    _section("Capture Gaps & Partial Audio", report.capture_gaps)
    _section("Flagged Uncertain Names, Numbers & Events", report.uncertain_items)
    _section("Table Rulings & House Rules", report.table_rulings)
    _section("Potential Conflicts", report.conflicts)

    if any((report.capture_gaps, report.uncertain_items, report.table_rulings, report.conflicts)):
        lines.append(
            "\nTip: Add manual fixes to overrides.toml and re-run `session-kb build` ($0 API cost)."
        )
    else:
        lines.append("\nNo flagged issues.")
    return "\n".join(lines)
