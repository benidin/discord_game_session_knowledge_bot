"""Network-free tests for incremental event/ruling/entity extraction and validation."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
from collections.abc import Callable
from pathlib import Path

import pytest

from session_bot.ingest.builder import build_corpus
from session_bot.ingest.extractor import (
    EXTRACTOR_VERSION,
    ExtractedEvent,
    ExtractionError,
    ExtractionValidationError,
    SessionExtraction,
    TokenUsage,
    build_review_report,
    extract_campaign,
    format_campaign_names_aid,
    format_review_report,
    load_campaign_names,
    load_sidecar,
    validate_session_extraction,
)
from session_bot.ingest.overrides import (
    CampaignConfig,
    ExtractionConfig,
    PlayerMapping,
    SessionOverride,
)
from session_bot.ingest.transcription_reader import discover_sessions
from session_bot.knowledge.corpus import open_corpus
from session_bot.knowledge.retrieval import resolve_entities
from session_bot.knowledge.schema import SCHEMA_VERSION, session_prefix
from session_bot.providers.openrouter import CompletionRequest, CompletionResponse, ProviderError


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _write_jsonl(path: Path, rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


def _make_session(
    capture_root: Path,
    dir_name: str,
    *,
    session_id: str,
    started_at: str,
    lines: list[tuple[int, int, str, str]],
    warnings: list[dict[str, object]] | None = None,
    summary_md: str | None = None,
) -> Path:
    sdir = capture_root / dir_name
    _write_json(
        sdir / "manifest.json",
        {
            "protocolVersion": 1,
            "sessionId": session_id,
            "startedAtUtc": started_at,
            "endedAtUtc": started_at,
            "participants": [
                {"participantId": "p1", "discordUserId": "1001", "displayName": "Alex"},
                {"participantId": "p2", "discordUserId": "1002", "displayName": "Sam"},
            ],
            "chunks": [],
            "events": warnings or [],
        },
    )
    _write_json(
        sdir / "transcription" / "report.json",
        {"protocol_version": 1, "session_id": session_id, "state": "complete"},
    )
    _write_jsonl(
        sdir / "transcription" / "events.jsonl",
        [
            {
                "protocolVersion": 1,
                "type": "transcript",
                "runId": "run-1",
                "sessionId": session_id,
                "participantId": pid,
                "engine": "apple-speech",
                "startUs": s_us,
                "endUs": e_us,
                "text": text,
                "isFinal": True,
            }
            for s_us, e_us, pid, text in lines
        ],
    )
    if summary_md is not None:
        rdir = sdir / "summaries" / "extended" / "run-001"
        _write_json(
            rdir / "run.json",
            {
                "id": "run-001",
                "state": "completed",
                "styleID": "deep-session-notes",
                "styleName": "Deep Session Notes",
                "createdAt": started_at,
                "completedAt": started_at,
            },
        )
        (rdir / "edited.md").write_text(summary_md, encoding="utf-8")
    return sdir


def _cfg(
    capture_root: Path,
    *,
    max_chunk_chars: int = 40_000,
    model: str = "google/gemini-3.8-flash",
) -> CampaignConfig:
    return CampaignConfig(
        schema_version=1,
        campaign_id="abomination-vaults",
        campaign_name="Abomination Vaults",
        capture_root=capture_root,
        audience="player",
        allowed_summary_styles=("deep-session-notes",),
        players=(
            PlayerMapping(
                character_name="Kaelen",
                discord_user_id="1001",
                display_name="Alex",
            ),
            PlayerMapping(
                character_name="Lyra",
                discord_user_id="1002",
                display_name="Sam",
            ),
        ),
        extraction=ExtractionConfig(
            model=model,
            reasoning_effort="low",
            temperature=None,
            max_output_tokens=4096,
            max_chunk_chars=max_chunk_chars,
            max_chunks_per_session=6,
        ),
    )


class _ScriptedClient:
    def __init__(self, handler: Callable[[CompletionRequest, int], CompletionResponse]) -> None:
        self._handler = handler
        self.requests: list[CompletionRequest] = []

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        self.requests.append(request)
        return self._handler(request, len(self.requests))


def _valid_payload(
    *,
    entities: list[dict[str, object]] | None = None,
    scenes: list[dict[str, object]] | None = None,
    events: list[dict[str, object]] | None = None,
    review_flags: list[dict[str, object]] | None = None,
    stopping_point: str = "Resting outside the ruins",
) -> str:
    return json.dumps(
        {
            "stopping_point": stopping_point,
            "party_location": "Gauntlight Keep",
            "immediate_objective": "Clear the upper barracks",
            "entities": entities or [],
            "scenes": scenes or [],
            "events": events or [],
            "review_flags": review_flags or [],
        }
    )


def test_campaign_names_aid_prioritizes_level_and_never_leaks_unvisited_entities(
    tmp_path: Path,
) -> None:
    captures = tmp_path / "captures"
    _write_json(
        captures / "campaign-names.json",
        {
            "version": 1,
            "source": {"kind": "foundry-adventure", "adventure": "Abomination Vaults"},
            "groups": [
                {"id": "ch1", "label": "Level 1", "chapter": 1, "names": ["Boss Skrawng"]},
                {"id": "ch2", "label": "Level 2", "chapter": 2, "names": ["Yinyasmera"]},
                {
                    "id": "ch4",
                    "label": "Level 4",
                    "chapter": 4,
                    "names": ["SecretFloorFourBoss"],
                },
                {"id": "wide", "label": "Otari", "chapter": None, "names": ["Wrin Sivinxi"]},
            ],
        },
    )
    _make_session(
        captures,
        "session-01",
        session_id="sess-73",
        started_at="2026-09-24T19:00:00Z",
        lines=[
            (1_000_000, 4_000_000, "p1", "Welcome to session 73 on dungeon level 2."),
            (5_000_000, 9_000_000, "p2", "Let us talk to Ball Strong first."),
        ],
    )
    cfg = _cfg(captures)
    discovery = discover_sessions(cfg)
    guide = load_campaign_names(captures)
    aid = format_campaign_names_aid(
        guide,
        lines=discovery.sessions[0].transcript_lines,
        pc_names=["Kaelen", "Lyra"],
    )
    assert "SPELLING AID ONLY" in aid
    assert aid.index("Level 2") < aid.index("Level 1")
    assert "SecretFloorFourBoss" not in aid
    assert "Wrin Sivinxi" in aid

    # Building without extraction must never leak campaign-names.json entries into SQLite.
    out_db = tmp_path / "corpus.sqlite"
    build_corpus(cfg, out_db)
    con, _ = open_corpus(out_db)
    try:
        assert resolve_entities(con, "SecretFloorFourBoss") == []
        assert resolve_entities(con, "Yinyasmera") == []
    finally:
        con.close()

    # Hallucinating an unvisited campaign-names entity with no event or segment evidence fails.
    client = _ScriptedClient(
        lambda _req, _n: CompletionResponse(
            text=_valid_payload(
                entities=[
                    {
                        "local_id": "ent-1",
                        "kind": "npc",
                        "canonical_name": "SecretFloorFourBoss",
                        "short_description": "From module list",
                        "aliases": [],
                        "evidence_segment_ids": [],
                        "uncertain": False,
                    }
                ],
                scenes=[],
                events=[],
            ),
            input_tokens=50,
            output_tokens=20,
            finish_reason="stop",
        )
    )
    with pytest.raises(ExtractionValidationError, match="no event reference"):
        asyncio.run(
            extract_campaign(
                config=cfg,
                sessions=discovery.sessions,
                client=client,
                sidecars_dir=tmp_path / "extracted",
            )
        )


def test_extractor_rejects_unknown_segment_ids_and_supports_single_repair(
    tmp_path: Path,
) -> None:
    captures = tmp_path / "captures"
    _make_session(
        captures,
        "session-01",
        session_id="sess-73",
        started_at="2026-09-24T19:00:00Z",
        lines=[
            (1_000_000, 3_000_000, "p1", "This is session 73."),
            (4_000_000, 8_000_000, "p2", "We agree to clear the orcs for the kobolds."),
        ],
    )
    cfg = _cfg(captures)
    sessions = discover_sessions(cfg).sessions

    # Persistent bad segment_id fails after 1 repair attempt and writes no sidecar.
    bad_payload = _valid_payload(
        events=[
            {
                "seq": 1,
                "scene_seq": 0,
                "category": "promise_deal",
                "status": "unresolved",
                "quest_effect": "opened",
                "summary": "Clear the orcs for the kobolds.",
                "confidence": "high",
                "entity_refs": [],
                "evidence_segment_ids": ["S73-T9999"],
                "uncertain_reason": "",
            }
        ]
    )
    bad_client = _ScriptedClient(
        lambda _req, _n: CompletionResponse(
            text=bad_payload, input_tokens=10, output_tokens=10, finish_reason="stop"
        )
    )
    sidecars_dir = tmp_path / "extracted"
    with pytest.raises(ExtractionValidationError, match="unknown segment_id"):
        asyncio.run(
            extract_campaign(
                config=cfg,
                sessions=sessions,
                client=bad_client,
                sidecars_dir=sidecars_dir,
            )
        )
    assert len(bad_client.requests) == 2  # initial + 1 repair attempt
    assert not (sidecars_dir / "sess-73.json").exists()

    # Empty evidence_segment_ids also fails validation.
    empty_ev_client = _ScriptedClient(
        lambda _req, _n: CompletionResponse(
            text=_valid_payload(
                events=[
                    {
                        "seq": 1,
                        "scene_seq": 0,
                        "category": "fact",
                        "status": "confirmed",
                        "quest_effect": "none",
                        "summary": "Unsourced claim.",
                        "confidence": "high",
                        "entity_refs": [],
                        "evidence_segment_ids": [],
                        "uncertain_reason": "",
                    }
                ]
            ),
            input_tokens=10,
            output_tokens=10,
            finish_reason="stop",
        )
    )
    with pytest.raises(ExtractionValidationError, match="at least one evidence_segment_id"):
        asyncio.run(
            extract_campaign(
                config=cfg,
                sessions=sessions,
                client=empty_ev_client,
                sidecars_dir=sidecars_dir,
            )
        )

    # Repair succeeds when second response fixes segment_id.
    good_payload = _valid_payload(
        events=[
            {
                "seq": 1,
                "scene_seq": 0,
                "category": "promise_deal",
                "status": "unresolved",
                "quest_effect": "opened",
                "summary": "Clear the orcs for the kobolds.",
                "confidence": "high",
                "entity_refs": [],
                "evidence_segment_ids": ["S73-T0002"],
                "uncertain_reason": "",
            }
        ]
    )

    def _repair_handler(_req: CompletionRequest, n: int) -> CompletionResponse:
        return CompletionResponse(
            text=bad_payload if n == 1 else good_payload,
            input_tokens=20,
            output_tokens=15,
            cost_usd=0.0001,
            finish_reason="stop",
        )

    repaired_client = _ScriptedClient(_repair_handler)
    batch = asyncio.run(
        extract_campaign(
            config=cfg,
            sessions=sessions,
            client=repaired_client,
            sidecars_dir=sidecars_dir,
        )
    )
    assert batch.extracted_sessions == ("sess-73",)
    assert batch.total_calls == 2
    saved = load_sidecar(sidecars_dir / "sess-73.json")
    assert saved.extractor_version == EXTRACTOR_VERSION
    assert saved.events[0].evidence_segment_ids == ("S73-T0002",)


def test_extractor_incremental_cache_chunking_and_gap_overlap(tmp_path: Path) -> None:
    captures = tmp_path / "captures"
    long_lines: list[tuple[int, int, str, str]] = [
        (
            1_000_000 + i * 10_000_000,
            6_000_000 + i * 10_000_000,
            "p1" if i % 2 == 0 else "p2",
            f"Session 73 turn {i}: " + ("talking about the vault corridor " * 14),
        )
        for i in range(16)
    ]
    _make_session(
        captures,
        "session-73",
        session_id="sess-73",
        started_at="2026-09-24T19:00:00Z",
        lines=long_lines,
        warnings=[
            {
                "type": "warning",
                "sessionTimeUs": 12_000_000,
                "detail": "Brief audio dropout during turn 1",
            }
        ],
    )
    _make_session(
        captures,
        "session-74",
        session_id="sess-74",
        started_at="2026-10-01T19:00:00Z",
        lines=[(1_000_000, 4_000_000, "p1", "Welcome to session 74.")],
    )
    cfg = _cfg(captures, max_chunk_chars=4000)
    sessions = discover_sessions(cfg).sessions
    sidecars_dir = tmp_path / "extracted"

    def _chunk_handler(req: CompletionRequest, _n: int) -> CompletionResponse:
        user_text = req.messages[1].content
        if "Session 74" in user_text:
            return CompletionResponse(
                text=_valid_payload(
                    events=[
                        {
                            "seq": 1,
                            "scene_seq": 0,
                            "category": "fact",
                            "status": "confirmed",
                            "quest_effect": "none",
                            "summary": "Session 74 began in Otari.",
                            "confidence": "high",
                            "entity_refs": [],
                            "evidence_segment_ids": ["S74-T0001"],
                            "uncertain_reason": "",
                        }
                    ]
                ),
                input_tokens=40,
                output_tokens=20,
                cost_usd=0.0002,
                finish_reason="stop",
            )
        if "S73-T0002" in user_text:
            return CompletionResponse(
                text=_valid_payload(
                    entities=[
                        {
                            "local_id": "e1",
                            "kind": "npc",
                            "canonical_name": "Boss Skrawng",
                            "short_description": "Mitflit chief",
                            "aliases": [{"alias": "Ball Strong", "alias_kind": "asr_variant"}],
                            "evidence_segment_ids": ["S73-T0002"],
                            "uncertain": False,
                        }
                    ],
                    scenes=[
                        {
                            "seq": 1,
                            "title": "Opening Parley",
                            "location": "Upper Ruins",
                            "synopsis": "Met Boss Skrawng.",
                            "start_segment_id": "S73-T0001",
                            "end_segment_id": "S73-T0003",
                        }
                    ],
                    events=[
                        {
                            "seq": 1,
                            "scene_seq": 1,
                            "category": "npc_interaction",
                            "status": "confirmed",
                            "quest_effect": "none",
                            "summary": "Parleyed during audio dropout.",
                            "confidence": "medium",
                            "entity_refs": ["e1"],
                            "evidence_segment_ids": ["S73-T0002"],
                            "uncertain_reason": "",
                        }
                    ],
                ),
                input_tokens=60,
                output_tokens=30,
                cost_usd=0.0003,
                finish_reason="stop",
            )
        # Later chunk for Session 73: pick the last segment ID actually present in this chunk.
        import re

        chunk_sids = re.findall(r"\[(S73-T\d{4})\s", user_text)
        last_sid = chunk_sids[-1]
        is_final = "final chunk of the session" in req.messages[0].content
        ev_list = [
            {
                "seq": 1,
                "scene_seq": 0,
                "category": "table_ruling",
                "status": "confirmed",
                "quest_effect": "none",
                "summary": "Hero points can reroll enemy critical hits.",
                "confidence": "high",
                "entity_refs": [],
                "evidence_segment_ids": [last_sid],
                "uncertain_reason": "",
            }
        ]
        if not is_final:
            # Verify non-final chunk boundary stopping_point is dropped during merge.
            ev_list.append(
                {
                    "seq": 2,
                    "scene_seq": 0,
                    "category": "stopping_point",
                    "status": "confirmed",
                    "quest_effect": "none",
                    "summary": "False mid-session chunk boundary stopping point.",
                    "confidence": "high",
                    "entity_refs": [],
                    "evidence_segment_ids": [last_sid],
                    "uncertain_reason": "",
                }
            )
        return CompletionResponse(
            text=_valid_payload(events=ev_list),
            input_tokens=50,
            output_tokens=25,
            cost_usd=0.0002,
            finish_reason="stop",
        )

    client1 = _ScriptedClient(_chunk_handler)
    batch1 = asyncio.run(
        extract_campaign(
            config=cfg,
            sessions=sessions,
            client=client1,
            sidecars_dir=sidecars_dir,
            now_fn=lambda: dt.datetime(2026, 11, 18, 12, 0, tzinfo=dt.UTC),
        )
    )
    assert set(batch1.extracted_sessions) == {"sess-73", "sess-74"}
    assert batch1.reused_sessions == ()
    assert len(client1.requests) >= 3  # >=2 chunks for sess-73 + 1 for sess-74

    s73_ext = batch1.sidecars["sess-73"]
    assert all(e.category != "stopping_point" for e in s73_ext.events)
    gap_events = [e for e in s73_ext.events if e.overlaps_gap]
    clean_events = [e for e in s73_ext.events if not e.overlaps_gap]
    assert len(gap_events) == 1
    assert gap_events[0].evidence_segment_ids == ("S73-T0002",)
    assert len(clean_events) >= 1
    # Prior-chunk entity (Boss Skrawng) is passed into subsequent chunks of the same session.
    s73_chunk2_req = next(r for r in client1.requests if "Chunk 2 of" in r.messages[1].content)
    assert "Boss Skrawng" in s73_chunk2_req.messages[1].content
    assert "NOT the final chunk" in client1.requests[0].messages[0].content

    # Second run with same source_hash & model_id makes ZERO API calls.
    client2 = _ScriptedClient(_chunk_handler)
    batch2 = asyncio.run(
        extract_campaign(
            config=cfg,
            sessions=sessions,
            client=client2,
            sidecars_dir=sidecars_dir,
        )
    )
    assert batch2.extracted_sessions == ()
    assert set(batch2.reused_sessions) == {"sess-73", "sess-74"}
    assert batch2.total_calls == 0
    assert len(client2.requests) == 0

    # Editing sess-74 summary changes only sess-74's source_hash -> re-extracts ONLY sess-74.
    _make_session(
        captures,
        "session-74",
        session_id="sess-74",
        started_at="2026-10-01T19:00:00Z",
        lines=[(1_000_000, 4_000_000, "p1", "Welcome to session 74.")],
        summary_md="# Recap\nEdited summary text.",
    )
    sessions_updated = discover_sessions(cfg).sessions
    client3 = _ScriptedClient(_chunk_handler)
    batch3 = asyncio.run(
        extract_campaign(
            config=cfg,
            sessions=sessions_updated,
            client=client3,
            sidecars_dir=sidecars_dir,
        )
    )
    assert batch3.extracted_sessions == ("sess-74",)
    assert batch3.reused_sessions == ("sess-73",)
    assert batch3.total_calls == 1


def test_extractor_stops_immediately_on_billing_refusal(tmp_path: Path) -> None:
    captures = tmp_path / "captures"
    _make_session(
        captures,
        "session-01",
        session_id="sess-1",
        started_at="2026-09-01T19:00:00Z",
        lines=[(1_000_000, 3_000_000, "p1", "Session 1 start.")],
    )
    cfg = _cfg(captures)
    sessions = discover_sessions(cfg).sessions

    def _refuse(_req: CompletionRequest, _n: int) -> CompletionResponse:
        raise ProviderError("HTTP 402", billing_refused=True, retryable=False)

    client = _ScriptedClient(_refuse)
    with pytest.raises(ExtractionError, match="HTTP 402"):
        asyncio.run(
            extract_campaign(
                config=cfg,
                sessions=sessions,
                client=client,
                sidecars_dir=tmp_path / "extracted",
            )
        )
    assert len(client.requests) == 1


def test_review_report_highlights_gaps_uncertain_rulings_and_conflicts(tmp_path: Path) -> None:
    captures = tmp_path / "captures"
    _make_session(
        captures,
        "session-72",
        session_id="sess-72",
        started_at="2026-09-17T19:00:00Z",
        lines=[(1_000_000, 4_000_000, "p1", "Session 72 flanking discussion.")],
    )
    _make_session(
        captures,
        "session-73",
        session_id="sess-73",
        started_at="2026-09-24T19:00:00Z",
        lines=[(1_000_000, 4_000_000, "p1", "Session 73 loot and hero point ruling.")],
        warnings=[{"type": "warning", "sessionTimeUs": 2_000_000, "detail": "Audio gap"}],
    )
    cfg = _cfg(captures)
    sessions = discover_sessions(cfg).sessions
    sidecars_dir = tmp_path / "extracted"

    def _handler(req: CompletionRequest, _n: int) -> CompletionResponse:
        if "Session 72" in req.messages[1].content:
            return CompletionResponse(
                text=_valid_payload(
                    entities=[
                        {
                            "local_id": "rt-1",
                            "kind": "rule_topic",
                            "canonical_name": "Flanking",
                            "short_description": "Flanking bonus",
                            "aliases": [],
                            "evidence_segment_ids": ["S72-T0001"],
                            "uncertain": False,
                        }
                    ],
                    events=[
                        {
                            "seq": 1,
                            "scene_seq": 0,
                            "category": "table_ruling",
                            "status": "rejected",
                            "quest_effect": "none",
                            "summary": "Rejected +4 flanking bonus.",
                            "confidence": "high",
                            "entity_refs": ["rt-1"],
                            "evidence_segment_ids": ["S72-T0001"],
                            "uncertain_reason": "",
                        }
                    ],
                ),
                finish_reason="stop",
            )
        return CompletionResponse(
            text=_valid_payload(
                entities=[
                    {
                        "local_id": "rt-1",
                        "kind": "rule_topic",
                        "canonical_name": "Flanking",
                        "short_description": "Flanking bonus",
                        "aliases": [],
                        "evidence_segment_ids": ["S73-T0001"],
                        "uncertain": False,
                    },
                    {
                        "local_id": "npc-1",
                        "kind": "npc",
                        "canonical_name": "Boss Skrawng",
                        "short_description": "Mitflit",
                        "aliases": [{"alias": "Ball Strong", "alias_kind": "asr_variant"}],
                        "evidence_segment_ids": ["S73-T0001"],
                        "uncertain": True,
                    },
                ],
                events=[
                    {
                        "seq": 1,
                        "scene_seq": 0,
                        "category": "table_ruling",
                        "status": "confirmed",
                        "quest_effect": "none",
                        "summary": "Confirmed flanking house rule.",
                        "confidence": "high",
                        "entity_refs": ["rt-1"],
                        "evidence_segment_ids": ["S73-T0001"],
                        "uncertain_reason": "",
                    },
                    {
                        "seq": 2,
                        "scene_seq": 0,
                        "category": "reward_loot",
                        "status": "uncertain",
                        "quest_effect": "none",
                        "summary": "Gold amount sounded like 400 or 40 gp.",
                        "confidence": "low",
                        "entity_refs": ["npc-1"],
                        "evidence_segment_ids": ["S73-T0001"],
                        "uncertain_reason": "Muffled number",
                    },
                ],
                review_flags=[
                    {
                        "kind": "uncertain_number",
                        "detail": "400 vs 40 gp unclear",
                        "segment_ids": ["S73-T0001"],
                    }
                ],
            ),
            finish_reason="stop",
        )

    batch = asyncio.run(
        extract_campaign(
            config=cfg,
            sessions=sessions,
            client=_ScriptedClient(_handler),
            sidecars_dir=sidecars_dir,
        )
    )
    report = build_review_report(
        campaign_id=cfg.campaign_id,
        sessions=sessions,
        sidecars=batch.sidecars,
    )
    text = format_review_report(report)
    assert len(report.capture_gaps) == 1
    assert len(report.table_rulings) == 2
    assert len(report.conflicts) == 1
    assert "400 vs 40 gp" in text
    assert "Ball Strong" in text
    assert "Audio gap" in text
    assert "ruling_conflict" in text


def test_extractor_rejects_duplicate_or_nonpositive_event_seq(tmp_path: Path) -> None:
    captures = tmp_path / "captures"
    _make_session(
        captures,
        "session-73",
        session_id="sess-73",
        started_at="2026-09-24T19:00:00Z",
        lines=[
            (1_000_000, 3_000_000, "p1", "First event."),
            (4_000_000, 6_000_000, "p2", "Second event."),
        ],
    )
    cfg = _cfg(captures)
    sessions = discover_sessions(cfg).sessions
    prefix = session_prefix(sessions[0].session_num, "sess-73")

    def _dup_seq(_req: CompletionRequest, _n: int) -> CompletionResponse:
        return CompletionResponse(
            text=_valid_payload(
                events=[
                    {
                        "seq": 1,
                        "scene_seq": 0,
                        "category": "decision",
                        "status": "confirmed",
                        "quest_effect": "none",
                        "summary": "Event one.",
                        "confidence": "high",
                        "entity_refs": [],
                        "evidence_segment_ids": [f"{prefix}-T0001"],
                        "uncertain_reason": "",
                    },
                    {
                        "seq": 1,
                        "scene_seq": 0,
                        "category": "decision",
                        "status": "confirmed",
                        "quest_effect": "none",
                        "summary": "Event two with duplicate seq.",
                        "confidence": "high",
                        "entity_refs": [],
                        "evidence_segment_ids": [f"{prefix}-T0002"],
                        "uncertain_reason": "",
                    },
                ]
            ),
            finish_reason="stop",
        )

    with pytest.raises(ExtractionValidationError, match="duplicate event seq 1"):
        asyncio.run(
            extract_campaign(
                config=cfg,
                sessions=sessions,
                client=_ScriptedClient(_dup_seq),
                sidecars_dir=tmp_path / "extracted",
            )
        )

    dup_sidecar = SessionExtraction(
        schema_version=SCHEMA_VERSION,
        extractor_version=EXTRACTOR_VERSION,
        campaign_id="abomination-vaults",
        session_id="sess-73",
        session_num=73,
        source_hash="h73",
        model_id="google/gemini-3.8-flash",
        extracted_at_utc="2026-11-20T00:00:00Z",
        token_usage=TokenUsage(),
        stopping_point="",
        party_location="",
        immediate_objective="",
        entities=(),
        scenes=(),
        events=(
            ExtractedEvent(
                seq=1,
                scene_seq=None,
                category="decision",
                status="confirmed",
                quest_effect="none",
                summary="Event A.",
                confidence="high",
                overlaps_gap=False,
                entity_refs=(),
                evidence_segment_ids=("S73-T0001",),
                start_us=1_000_000,
                end_us=3_000_000,
            ),
            ExtractedEvent(
                seq=1,
                scene_seq=None,
                category="decision",
                status="confirmed",
                quest_effect="none",
                summary="Event B.",
                confidence="high",
                overlaps_gap=False,
                entity_refs=(),
                evidence_segment_ids=("S73-T0002",),
                start_us=4_000_000,
                end_us=6_000_000,
            ),
        ),
        review_flags=(),
    )
    with pytest.raises(ExtractionValidationError, match="invalid or duplicate event seq 1"):
        validate_session_extraction(
            dup_sidecar,
            valid_segment_ids=frozenset({"S73-T0001", "S73-T0002"}),
        )


def test_extractor_preserves_cache_hit_when_session_num_pinned(tmp_path: Path) -> None:
    captures = tmp_path / "captures"
    _make_session(
        captures,
        "session-unnumbered",
        session_id="sess-unnumbered",
        started_at="2026-09-24T19:00:00Z",
        lines=[(1_000_000, 4_000_000, "p1", "Pinned later.")],
    )
    cfg = _cfg(captures)
    sessions = discover_sessions(cfg).sessions
    sidecars_dir = tmp_path / "extracted"
    unpinned_prefix = session_prefix(None, "sess-unnumbered")
    unpinned_seg = f"{unpinned_prefix}-T0001"

    def _first(_req: CompletionRequest, _n: int) -> CompletionResponse:
        return CompletionResponse(
            text=_valid_payload(
                entities=[
                    {
                        "local_id": "npc-1",
                        "kind": "npc",
                        "canonical_name": "Skrawng",
                        "short_description": "Kobold",
                        "aliases": [],
                        "evidence_segment_ids": [unpinned_seg],
                        "uncertain": False,
                    }
                ],
                scenes=[
                    {
                        "seq": 1,
                        "title": "Intro",
                        "location": "Vaults",
                        "synopsis": "Met Skrawng.",
                        "start_segment_id": unpinned_seg,
                        "end_segment_id": unpinned_seg,
                    }
                ],
                events=[
                    {
                        "seq": 1,
                        "scene_seq": 1,
                        "category": "npc_interaction",
                        "status": "confirmed",
                        "quest_effect": "none",
                        "summary": "Met Skrawng.",
                        "confidence": "high",
                        "entity_refs": ["npc-1"],
                        "evidence_segment_ids": [unpinned_seg],
                        "uncertain_reason": "",
                    }
                ],
            ),
            finish_reason="stop",
        )

    batch1 = asyncio.run(
        extract_campaign(
            config=cfg,
            sessions=sessions,
            client=_ScriptedClient(_first),
            sidecars_dir=sidecars_dir,
        )
    )
    assert batch1.extracted_sessions == ("sess-unnumbered",)
    assert batch1.total_calls == 1

    # Now pin session_num = 73; cache must hit with 0 LLM calls and persist remapped IDs.
    pinned_sessions = discover_sessions(
        cfg,
        extra_session_overrides={
            "sess-unnumbered": SessionOverride(session_id="sess-unnumbered", session_num=73)
        },
    ).sessions

    def _fail_if_called(_req: CompletionRequest, _n: int) -> CompletionResponse:
        raise AssertionError("LLM should not be called when session_num is pinned")

    batch2 = asyncio.run(
        extract_campaign(
            config=cfg,
            sessions=pinned_sessions,
            client=_ScriptedClient(_fail_if_called),
            sidecars_dir=sidecars_dir,
        )
    )
    assert batch2.reused_sessions == ("sess-unnumbered",)
    assert batch2.total_calls == 0
    remapped = batch2.sidecars["sess-unnumbered"]
    assert remapped.session_num == 73
    assert remapped.entities[0].evidence_segment_ids == ("S73-T0001",)
    assert remapped.scenes[0].start_segment_id == "S73-T0001"
    assert remapped.events[0].evidence_segment_ids == ("S73-T0001",)

    persisted = load_sidecar(sidecars_dir / "sess-unnumbered.json")
    assert persisted.session_num == 73
    assert persisted.events[0].evidence_segment_ids == ("S73-T0001",)
