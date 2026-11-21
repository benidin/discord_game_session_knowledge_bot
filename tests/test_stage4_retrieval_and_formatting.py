"""Tests for Stage 4 retrieval extensions, first_pass_scan, and Discord citation formatting."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from session_bot.ingest.builder import build_corpus
from session_bot.ingest.extractor import (
    EXTRACTOR_VERSION,
    ExtractedAlias,
    ExtractedEntity,
    ExtractedEvent,
    ExtractedScene,
    SessionExtraction,
    TokenUsage,
    save_sidecar,
)
from session_bot.ingest.overrides import CampaignConfig, OverridesConfig, PlayerMapping
from session_bot.knowledge.corpus import CorpusInfo, open_corpus
from session_bot.knowledge.formatting import (
    escape_mentions,
    format_source_citation,
    format_sources_block,
    recap_jump_url,
    session_label,
)
from session_bot.knowledge.retrieval import (
    first_pass_scan,
    get_evidence_by_ids,
    list_sessions,
    search_summaries,
    search_transcript,
)
from session_bot.knowledge.schema import SCHEMA_VERSION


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
    summary_md: str,
    recap_post: tuple[str, str] | None = None,
    warnings: list[dict[str, object]] | None = None,
) -> None:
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
    (rdir / "generated.md").write_text(summary_md, encoding="utf-8")
    if recap_post is not None:
        chan_id, msg_id = recap_post
        _write_json(
            rdir / "discord-posts.json",
            [
                {
                    "channelID": chan_id,
                    "messageIDs": [msg_id],
                    "completedAt": started_at,
                    "textHash": "abc",
                }
            ],
        )


def _build_three_session_corpus(tmp_path: Path) -> tuple[sqlite3.Connection, CorpusInfo]:
    capture_root = tmp_path / "captures"
    sidecars = tmp_path / "sidecars"

    _make_session(
        capture_root,
        "session-71",
        session_id="sess-71",
        started_at="2026-10-01T20:00:00Z",
        lines=[
            (1_000_000, 3_000_000, "p1", "Session seventy-one begins at the tavern."),
            (4_000_000, 8_000_000, "p2", "We agreed flanking uses the standard +2 bonus."),
        ],
        summary_md="# Tavern Prep\nAgreed on flanking house rule +2.",
        warnings=[
            {"type": "warning", "detail": "Audio glitch at 00:00:05", "startUs": 4_000_000}
        ],
    )
    _make_session(
        capture_root,
        "session-72",
        session_id="sess-72",
        started_at="2026-10-08T20:00:00Z",
        lines=[
            (1_000_000, 3_000_000, "p1", "Session 72 enters Gauntlight upper level."),
            (4_000_000, 8_000_000, "p2", "Lantern oil found in the guardroom."),
        ],
        summary_md="# Gauntlight Entry\nFound lantern oil in the guardroom.",
    )
    _make_session(
        capture_root,
        "session-73",
        session_id="sess-73",
        started_at="2026-10-15T20:00:00Z",
        lines=[
            (1_000_000, 3_000_000, "p1", "Session 73 descends to the kobold warrens."),
            (
                4_000_000,
                9_000_000,
                "p1",
                "The Kobolds offered us the iron key if we clear the Orcs.",
            ),
            (10_000_000, 14_000_000, "p2", "Ball Strong promised safe passage through level two."),
            (15_000_000, 20_000_000, "p2", "Hero points can reroll failed death saves."),
            (130_000_000, 135_000_000, "p1", "Only Kaelen spotted the silver goblet alone."),
        ],
        summary_md="# Kobold Truce\nThe Kobolds promised the iron key for clearing the Orcs.",
        recap_post=("333333333333333333", "777777777777777777"),
    )

    save_sidecar(
        sidecars / "sess-71.json",
        SessionExtraction(
            schema_version=SCHEMA_VERSION,
            extractor_version=EXTRACTOR_VERSION,
            campaign_id="abomination-vaults",
            session_id="sess-71",
            session_num=71,
            source_hash="h71",
            model_id="google/gemini-3.8-flash",
            extracted_at_utc="2026-10-01T23:00:00Z",
            token_usage=TokenUsage(),
            stopping_point="Outside Otari gate",
            party_location="Otari",
            immediate_objective="Enter Gauntlight",
            entities=(
                ExtractedEntity(
                    local_id="r1",
                    kind="rule_topic",
                    canonical_name="Flanking Bonus",
                    short_description="What flanking grants in melee combat",
                    aliases=(),
                    evidence_segment_ids=("S71-T0002",),
                ),
            ),
            scenes=(
                ExtractedScene(
                    seq=1,
                    title="Tavern Discussion",
                    location="Otari",
                    synopsis="Agreed on flanking rule.",
                    start_segment_id="S71-T0001",
                    end_segment_id="S71-T0002",
                    start_us=1_000_000,
                    end_us=8_000_000,
                ),
            ),
            events=(
                ExtractedEvent(
                    seq=1,
                    scene_seq=1,
                    category="table_ruling",
                    status="confirmed",
                    quest_effect="none",
                    summary="Flanking grants a flat +2 bonus.",
                    confidence="high",
                    overlaps_gap=True,
                    entity_refs=("r1",),
                    evidence_segment_ids=("S71-T0002",),
                    start_us=4_000_000,
                    end_us=8_000_000,
                ),
            ),
        ),
    )
    save_sidecar(
        sidecars / "sess-72.json",
        SessionExtraction(
            schema_version=SCHEMA_VERSION,
            extractor_version=EXTRACTOR_VERSION,
            campaign_id="abomination-vaults",
            session_id="sess-72",
            session_num=72,
            source_hash="h72",
            model_id="google/gemini-3.8-flash",
            extracted_at_utc="2026-10-08T23:00:00Z",
            token_usage=TokenUsage(),
            stopping_point="Guardroom stairs",
            party_location="Gauntlight",
            immediate_objective="Explore lower level",
            entities=(
                ExtractedEntity(
                    local_id="i1",
                    kind="item",
                    canonical_name="Lantern Oil",
                    short_description="What the party found in the guardroom",
                    aliases=(),
                    evidence_segment_ids=("S72-T0002",),
                ),
            ),
            scenes=(
                ExtractedScene(
                    seq=1,
                    title="Upper Guardroom",
                    location="Gauntlight",
                    synopsis="Found supplies.",
                    start_segment_id="S72-T0001",
                    end_segment_id="S72-T0002",
                    start_us=1_000_000,
                    end_us=8_000_000,
                ),
            ),
            events=(
                ExtractedEvent(
                    seq=1,
                    scene_seq=1,
                    category="reward_loot",
                    status="confirmed",
                    quest_effect="none",
                    summary="Found three flasks of lantern oil.",
                    confidence="high",
                    overlaps_gap=False,
                    entity_refs=("i1",),
                    evidence_segment_ids=("S72-T0002",),
                    start_us=4_000_000,
                    end_us=8_000_000,
                ),
            ),
        ),
    )
    save_sidecar(
        sidecars / "sess-73.json",
        SessionExtraction(
            schema_version=SCHEMA_VERSION,
            extractor_version=EXTRACTOR_VERSION,
            campaign_id="abomination-vaults",
            session_id="sess-73",
            session_num=73,
            source_hash="h73",
            model_id="google/gemini-3.8-flash",
            extracted_at_utc="2026-10-15T23:00:00Z",
            token_usage=TokenUsage(),
            stopping_point="Beside the kobold barricade",
            party_location="Kobold Warrens",
            immediate_objective="Clear the Orcs on Level 2",
            entities=(
                ExtractedEntity(
                    local_id="f1",
                    kind="faction",
                    canonical_name="Kobolds",
                    short_description="Dungeon tribe holding the iron key",
                    aliases=(),
                    evidence_segment_ids=("S73-T0002",),
                ),
                ExtractedEntity(
                    local_id="f2",
                    kind="faction",
                    canonical_name="Orcs",
                    short_description="Raiders occupying the lower hall",
                    aliases=(),
                    evidence_segment_ids=("S73-T0002",),
                ),
                ExtractedEntity(
                    local_id="n1",
                    kind="npc",
                    canonical_name="Boss Skrawng",
                    short_description="Kobold leader",
                    aliases=(ExtractedAlias("Ball Strong", "asr_variant"),),
                    evidence_segment_ids=("S73-T0003",),
                ),
            ),
            scenes=(
                ExtractedScene(
                    seq=1,
                    title="Kobold Parley",
                    location="Kobold Warrens",
                    synopsis="Struck a deal with Boss Skrawng.",
                    start_segment_id="S73-T0001",
                    end_segment_id="S73-T0004",
                    start_us=1_000_000,
                    end_us=20_000_000,
                ),
            ),
            events=(
                ExtractedEvent(
                    seq=1,
                    scene_seq=1,
                    category="promise_deal",
                    status="unresolved",
                    quest_effect="opened",
                    summary="Kobolds promised the iron key and safe passage for clearing the Orcs.",
                    confidence="high",
                    overlaps_gap=False,
                    entity_refs=("f1", "f2", "n1"),
                    evidence_segment_ids=("S73-T0002", "S73-T0003"),
                    start_us=4_000_000,
                    end_us=14_000_000,
                ),
                ExtractedEvent(
                    seq=2,
                    scene_seq=1,
                    category="table_ruling",
                    status="proposed",
                    quest_effect="none",
                    summary="Proposed that hero points reroll death saves.",
                    confidence="medium",
                    overlaps_gap=False,
                    entity_refs=(),
                    evidence_segment_ids=("S73-T0004",),
                    start_us=15_000_000,
                    end_us=20_000_000,
                ),
            ),
        ),
    )

    cfg = CampaignConfig(
        schema_version=1,
        campaign_id="abomination-vaults",
        campaign_name="Abomination Vaults",
        capture_root=capture_root,
        audience="player",
        allowed_summary_styles=("deep-session-notes",),
        players=(
            PlayerMapping(character_name="Kaelen", discord_user_id="1001", display_name="Alex"),
            PlayerMapping(character_name="Lyra", discord_user_id="1002", display_name="Sam"),
        ),
    )
    out = tmp_path / "corpus.sqlite"
    build_corpus(cfg, out, extracted_dir=sidecars, overrides=OverridesConfig())
    return open_corpus(out)


def test_list_sessions_filters_range_limit_and_populates_stopping_point(tmp_path: Path) -> None:
    con, _ = _build_three_session_corpus(tmp_path)
    try:
        all_rows = list_sessions(con)
        assert [r.session_num for r in all_rows] == [71, 72, 73]
        assert all_rows[-1].stopping_point == "Beside the kobold barricade"

        recent_two = list_sessions(con, limit=2)
        assert [r.session_num for r in recent_two] == [72, 73]

        ranged = list_sessions(con, after_session=71, before_session=72, limit=1)
        assert [r.session_num for r in ranged] == [72]
    finally:
        con.close()


def test_search_summaries_range_and_search_transcript_speaker_filter(tmp_path: Path) -> None:
    con, _ = _build_three_session_corpus(tmp_path)
    try:
        assert [
            h.session_num for h in search_summaries(con, "flanking lantern", session_from=72)
        ] == [72]
        assert [
            h.session_num for h in search_summaries(con, "flanking lantern", session_to=71)
        ] == [71]
        assert [h.session_num for h in search_summaries(con, "key", session_num=73)] == [73]

        kaelen_hits = search_transcript(con, "silver goblet", speaker="Kaelen")
        assert len(kaelen_hits) == 1
        assert "silver goblet" in kaelen_hits[0].text
        assert search_transcript(con, "silver goblet", speaker="Lyra") == []
        lyra_hits = search_transcript(con, "Ball Strong", speaker="Lyra")
        assert len(lyra_hits) == 1
    finally:
        con.close()


def test_get_evidence_by_ids_reloads_all_record_types(tmp_path: Path) -> None:
    con, _ = _build_three_session_corpus(tmp_path)
    try:
        records = get_evidence_by_ids(
            con,
            ["S73-E001", "S73-SC01", "S73-T0002", "S73-P0001", "S73-SUM-01", "S99-NOPE"],
        )
        assert [e.event_id for e in records.events] == ["S73-E001"]
        assert [sc.scene_id for sc in records.scenes] == ["S73-SC01"]
        assert [s.segment_id for s in records.segments] == ["S73-T0002"]
        assert [p.passage_id for p in records.passages] == ["S73-P0001"]
        assert [ss.section_id for ss in records.summaries] == ["S73-SUM-01"]
    finally:
        con.close()


def test_first_pass_scan_resolves_entities_aliases_sessions_and_exhaustive_scans(
    tmp_path: Path,
) -> None:
    con, _ = _build_three_session_corpus(tmp_path)
    try:
        fp1 = first_pass_scan(
            con,
            "What did the Kobolds promise us for clearing the Orcs in Session 73?",
        )
        names1 = {e.canonical_name for e in fp1.entities}
        assert names1 == {"Kobolds", "Orcs"}
        assert "Flanking Bonus" not in names1
        assert "Lantern Oil" not in names1
        assert fp1.session_nums == (73,)
        assert (fp1.session_from, fp1.session_to) == (73, 73)

        fp_alias = first_pass_scan(con, "What did Ball Strong offer?")
        assert [e.canonical_name for e in fp_alias.entities] == ["Boss Skrawng"]

        fp_trigram = first_pass_scan(con, "What did Skraw say?")
        assert [e.canonical_name for e in fp_trigram.entities] == ["Boss Skrawng"]

        fp_range = first_pass_scan(con, "Summarize sessions 71-73 and where did we leave off?")
        assert fp_range.session_nums == (71, 72, 73)
        assert fp_range.wants_latest_session is True
        assert fp_range.wants_campaign_state is True
        assert fp_range.latest_session_num == 73

        fp_rulings = first_pass_scan(con, "List all our house rules")
        assert fp_rulings.exhaustive_intent == "table_rulings"
        assert len(fp_rulings.exhaustive_scans) == 1
        scan = fp_rulings.exhaustive_scans[0]
        # Only confirmed table_ruling (S71-E001); proposed S73-E002 is excluded from confirmed scan.
        assert [e.event_id for e in scan.events] == ["S71-E001"]
        assert scan.session_count == 3
        assert (scan.earliest_session_num, scan.latest_session_num) == (71, 73)
        assert scan.sessions_with_gaps == 1
        assert "3 session(s) scanned, 1 with capture gaps" in scan.coverage_note

        fp_unres = first_pass_scan(con, "What are our open quests and unresolved deals?")
        assert fp_unres.exhaustive_intent == "unresolved"
        assert [e.event_id for e in fp_unres.exhaustive_scans[0].events] == ["S73-E001"]

        fp_list = first_pass_scan(con, "Compare Sessions 71 and 73")
        assert fp_list.session_nums == (71, 73)
        assert (fp_list.session_from, fp_list.session_to) == (None, None)
    finally:
        con.close()


def test_unnumbered_session_included_in_scan_coverage_note(tmp_path: Path) -> None:
    capture_root = tmp_path / "captures"
    sidecars = tmp_path / "sidecars"
    _make_session(
        capture_root,
        "session-71",
        session_id="sess-71",
        started_at="2026-10-01T20:00:00Z",
        lines=[(1_000_000, 3_000_000, "p1", "Session 71 tavern.")],
        summary_md="# Tavern\nFlanking +2.",
    )
    _make_session(
        capture_root,
        "session-72",
        session_id="sess-72",
        started_at="2026-10-08T20:00:00Z",
        lines=[(1_000_000, 3_000_000, "p1", "Session 72 dungeon.")],
        summary_md="# Dungeon\nEntered.",
    )
    _make_session(
        capture_root,
        "session-73",
        session_id="sess-73",
        started_at="2026-10-15T20:00:00Z",
        lines=[(1_000_000, 3_000_000, "p1", "Session 73 warrens.")],
        summary_md="# Warrens\nParley.",
    )
    _make_session(
        capture_root,
        "bonus-one-shot",
        session_id="sess-bonus",
        started_at="2026-10-22T20:00:00Z",
        lines=[(1_000_000, 3_000_000, "p1", "Bonus one-shot session.")],
        summary_md="# Bonus\nSide quest.",
    )
    cfg = CampaignConfig(
        schema_version=1,
        campaign_id="camp-1",
        campaign_name="Abomination Vaults",
        capture_root=capture_root,
        audience="player",
        allowed_summary_styles=("deep-session-notes",),
        players=(
            PlayerMapping(character_name="Kaelen", discord_user_id="1001", display_name="Alex"),
        ),
    )
    out = tmp_path / "corpus.sqlite"
    build_corpus(cfg, out, extracted_dir=sidecars, overrides=OverridesConfig())
    con, _ = open_corpus(out)
    try:
        fp = first_pass_scan(con, "List all our house rules")
        assert (
            "Sessions 71-73 + 1 unnumbered; 4 session(s) scanned"
            in fp.exhaustive_scans[0].coverage_note
        )
    finally:
        con.close()


def test_formatting_neutralizes_mentions_and_formats_trusted_sources() -> None:
    assert (
        escape_mentions("@everyone <@12345> @here")
        == "@\u200beveryone <@\u200b12345> @\u200bhere"
    )
    assert (
        recap_jump_url(222222222222222222, "333333333333333333", "777777777777777777")
        == "https://discord.com/channels/222222222222222222/333333333333333333/777777777777777777"
    )
    assert recap_jump_url(222222222222222222, None, "777") is None
    assert session_label(None, "sess-abc", "2026-10-15T20:00:00Z") == "sess-abc (2026-10-15)"

    ev_line = format_source_citation(
        item_id="S73-E001",
        kind="event",
        session_id="sess-73",
        session_num=73,
        started_at_utc="2026-10-15T20:00:00Z",
        start_ts="00:00:04",
        end_ts="00:00:14",
        guild_id=222222222222222222,
        recap_channel_id="333333333333333333",
        recap_message_id="777777777777777777",
    )
    assert ev_line == (
        "- Session 73 (2026-10-15) 00:00:04\u201300:00:14 [S73-E001] "
        "<https://discord.com/channels/222222222222222222/333333333333333333/777777777777777777>"
    )

    sum_line = format_source_citation(
        item_id="S72-SUM-01",
        kind="summary",
        session_id="sess-72",
        session_num=72,
        started_at_utc="2026-10-08T20:00:00Z",
        style_name="Deep Session Notes",
        heading="Gauntlight Entry",
    )
    assert (
        sum_line
        == "- Session 72 (2026-10-08) Deep Session Notes \u2014 Gauntlight Entry [S72-SUM-01]"
    )
    assert format_sources_block([ev_line, sum_line]).startswith("Sources\n- Session 73")
