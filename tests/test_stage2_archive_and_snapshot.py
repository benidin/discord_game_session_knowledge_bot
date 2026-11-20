"""Tests for Stage 2 SQLite build, overrides, backfill snapshot, retrieval, and CLI."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from session_bot.ingest.__main__ import main as cli_main
from session_bot.ingest.builder import BuildError, build_corpus
from session_bot.ingest.extractor import (
    EXTRACTOR_VERSION,
    ExtractedEntity,
    ExtractedEvent,
    ExtractedScene,
    SessionExtraction,
    TokenUsage,
    save_sidecar,
)
from session_bot.ingest.overrides import (
    CampaignConfig,
    CampaignConfigError,
    OverridesConfig,
    PlayerMapping,
    SessionOverride,
    load_campaign_config,
    load_overrides,
)
from session_bot.knowledge.corpus import open_corpus
from session_bot.knowledge.retrieval import (
    get_campaign_state,
    get_entity_timeline,
    get_evidence_segments,
    get_session_overview,
    search_events,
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
    warnings: list[dict[str, object]] | None = None,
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
    return sdir


def _cfg(
    capture_root: Path,
    *,
    session_overrides: dict[str, SessionOverride] | None = None,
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
        session_overrides=session_overrides or {},
    )


def test_campaign_extraction_config_and_event_overrides_validation(tmp_path: Path) -> None:
    cfg_path = tmp_path / "campaign.toml"
    cfg_path.write_text(
        """
        schema_version = 1
        campaign_id = "test-camp"
        campaign_name = "Test"
        capture_root = "/tmp/captures"
        audience = "player"
        allowed_summary_styles = ["deep-session-notes"]

        [extraction]
        model = "google/gemini-3.8-flash"
        reasoning_effort = "none"
        temperature = 0.2
        max_output_tokens = 4096
        max_chunk_chars = 12000
        max_chunks_per_session = 4
        """,
        encoding="utf-8",
    )
    cfg = load_campaign_config(cfg_path)
    assert cfg.extraction.model == "google/gemini-3.8-flash"
    assert cfg.extraction.reasoning_effort is None
    assert cfg.extraction.temperature == pytest.approx(0.2)
    assert cfg.extraction.max_chunk_chars == 12000

    bad_cfg = tmp_path / "bad.toml"
    bad_cfg.write_text(
        """
        schema_version = 1
        campaign_id = "test-camp"
        campaign_name = "Test"
        capture_root = "/tmp/captures"
        audience = "player"
        allowed_summary_styles = ["deep-session-notes"]

        [extraction]
        reasoning_effort = "ultra"
        """,
        encoding="utf-8",
    )
    with pytest.raises(CampaignConfigError, match="reasoning_effort"):
        load_campaign_config(bad_cfg)

    bad_ov = tmp_path / "bad_ov.toml"
    bad_ov.write_text(
        """
        [events."S73-E001"]
        status = "canon_guess"
        """,
        encoding="utf-8",
    )
    with pytest.raises(CampaignConfigError, match="status"):
        load_overrides(bad_ov)


def test_backfill_chronological_snapshot_and_non_destructive_overrides(tmp_path: Path) -> None:
    captures = tmp_path / "captures"
    sidecars_dir = tmp_path / "extracted"
    _make_session(
        captures,
        "session-72",
        session_id="sess-72",
        started_at="2026-09-17T19:00:00Z",
        lines=[
            (1_000_000, 3_000_000, "p1", "Session 72 begins."),
            (4_000_000, 9_000_000, "p2", "We must rescue the Otari miners."),
        ],
    )
    _make_session(
        captures,
        "session-73",
        session_id="sess-73",
        started_at="2026-09-24T19:00:00Z",
        lines=[
            (1_000_000, 3_000_000, "p1", "Session 73 begins."),
            (4_000_000, 8_000_000, "p2", "We rescued the Otari miners!"),
            (10_000_000, 15_000_000, "p1", "Ball Strong offered us the secret door key."),
            (20_000_000, 26_000_000, "p2", "House rule: hero points reroll enemy crits."),
            (30_000_000, 35_000_000, "p1", "Bad hallucinated joke."),
        ],
    )

    save_sidecar(
        sidecars_dir / "sess-72.json",
        SessionExtraction(
            schema_version=SCHEMA_VERSION,
            extractor_version=EXTRACTOR_VERSION,
            campaign_id="abomination-vaults",
            session_id="sess-72",
            session_num=72,
            source_hash="h72",
            model_id="google/gemini-3.8-flash",
            extracted_at_utc="2026-11-18T00:00:00Z",
            token_usage=TokenUsage(),
            stopping_point="Camped outside the mine",
            party_location="Otari Woods",
            immediate_objective="Save the Otari miners",
            entities=(
                ExtractedEntity(
                    local_id="q1",
                    kind="quest",
                    canonical_name="Rescue Otari Miners",
                    short_description="Save trapped miners",
                    aliases=(),
                    evidence_segment_ids=("S72-T0002",),
                ),
            ),
            scenes=(),
            events=(
                ExtractedEvent(
                    seq=1,
                    scene_seq=None,
                    category="quest_update",
                    status="unresolved",
                    quest_effect="opened",
                    summary="Accepted quest to rescue the Otari miners.",
                    confidence="high",
                    overlaps_gap=False,
                    entity_refs=("q1",),
                    evidence_segment_ids=("S72-T0002",),
                    start_us=4_000_000,
                    end_us=9_000_000,
                ),
            ),
        ),
    )
    save_sidecar(
        sidecars_dir / "sess-73.json",
        SessionExtraction(
            schema_version=SCHEMA_VERSION,
            extractor_version=EXTRACTOR_VERSION,
            campaign_id="abomination-vaults",
            session_id="sess-73",
            session_num=73,
            source_hash="h73",
            model_id="google/gemini-3.8-flash",
            extracted_at_utc="2026-11-18T00:00:00Z",
            token_usage=TokenUsage(),
            stopping_point="Outside Gauntlight Level 2",
            party_location="Gauntlight Level 2",
            immediate_objective="Open the secret door",
            entities=(
                ExtractedEntity(
                    local_id="q1",
                    kind="quest",
                    canonical_name="Rescue Otari Miners",
                    short_description="Save trapped miners",
                    aliases=(),
                    evidence_segment_ids=("S73-T0002",),
                ),
                ExtractedEntity(
                    local_id="npc1",
                    kind="npc",
                    canonical_name="Ball Strong",
                    short_description="Mitflit boss",
                    aliases=(),
                    evidence_segment_ids=("S73-T0003",),
                    uncertain=True,
                ),
            ),
            scenes=(
                ExtractedScene(
                    seq=1,
                    title="Mine Rescue & Kobold Deal",
                    location="Gauntlight Level 2",
                    synopsis="Rescued miners and struck a deal.",
                    start_segment_id="S73-T0001",
                    end_segment_id="S73-T0004",
                    start_us=1_000_000,
                    end_us=26_000_000,
                ),
            ),
            events=(
                ExtractedEvent(
                    seq=1,
                    scene_seq=1,
                    category="quest_update",
                    status="confirmed",
                    quest_effect="completed",
                    summary="Rescued the Otari miners safely.",
                    confidence="high",
                    overlaps_gap=False,
                    entity_refs=("q1",),
                    evidence_segment_ids=("S73-T0002",),
                    start_us=4_000_000,
                    end_us=8_000_000,
                ),
                ExtractedEvent(
                    seq=2,
                    scene_seq=1,
                    category="promise_deal",
                    status="unresolved",
                    quest_effect="opened",
                    summary="Promised Boss Skrawng we would clear the morlocks for his key.",
                    confidence="high",
                    overlaps_gap=False,
                    entity_refs=("npc1",),
                    evidence_segment_ids=("S73-T0003",),
                    start_us=10_000_000,
                    end_us=15_000_000,
                ),
                ExtractedEvent(
                    seq=3,
                    scene_seq=1,
                    category="table_ruling",
                    status="proposed",
                    quest_effect="none",
                    summary="Hero points can reroll enemy critical hits.",
                    confidence="high",
                    overlaps_gap=False,
                    entity_refs=(),
                    evidence_segment_ids=("S73-T0004",),
                    start_us=20_000_000,
                    end_us=26_000_000,
                ),
                ExtractedEvent(
                    seq=4,
                    scene_seq=1,
                    category="fact",
                    status="confirmed",
                    quest_effect="none",
                    summary="Bad hallucinated joke event.",
                    confidence="low",
                    overlaps_gap=False,
                    entity_refs=(),
                    evidence_segment_ids=("S73-T0005",),
                    start_us=30_000_000,
                    end_us=35_000_000,
                ),
            ),
        ),
    )

    overrides_path = tmp_path / "overrides.toml"
    overrides_path.write_text(
        """
        [[entities]]
        entity_id = "npc-boss-skrawng"
        kind = "npc"
        canonical_name = "Boss Skrawng"
        short_description = "Mitflit leader on Level 1"
        replaces = ["Ball Strong"]
        aliases = [{ alias = "Ball Strong", alias_kind = "asr_variant" }]

        [events."S73-E003"]
        status = "confirmed"

        [events."S73-E004"]
        exclude = true
        """,
        encoding="utf-8",
    )
    overrides = load_overrides(overrides_path)

    # Now backfill an older Session 10 WITHOUT touching Sessions 72 & 73 sidecars!
    _make_session(
        captures,
        "session-10",
        session_id="sess-10",
        started_at="2026-01-10T19:00:00Z",
        lines=[
            (1_000_000, 3_000_000, "p1", "Session 10 begins."),
            (4_000_000, 8_000_000, "p2", "We met Boss Skrawng and agreed on flank rule."),
        ],
    )
    save_sidecar(
        sidecars_dir / "sess-10.json",
        SessionExtraction(
            schema_version=SCHEMA_VERSION,
            extractor_version=EXTRACTOR_VERSION,
            campaign_id="abomination-vaults",
            session_id="sess-10",
            session_num=10,
            source_hash="h10",
            model_id="google/gemini-3.8-flash",
            extracted_at_utc="2026-11-18T00:00:00Z",
            token_usage=TokenUsage(),
            stopping_point="Resting in Otari",
            party_location="Otari",
            immediate_objective="",
            entities=(
                ExtractedEntity(
                    local_id="npc1",
                    kind="npc",
                    canonical_name="Boss Skrawng",
                    short_description="Mitflit",
                    aliases=(),
                    evidence_segment_ids=("S10-T0002",),
                ),
            ),
            scenes=(),
            events=(
                ExtractedEvent(
                    seq=1,
                    scene_seq=None,
                    category="table_ruling",
                    status="confirmed",
                    quest_effect="none",
                    summary="Flanking gives flat-footed as usual.",
                    confidence="high",
                    overlaps_gap=False,
                    entity_refs=(),
                    evidence_segment_ids=("S10-T0002",),
                    start_us=4_000_000,
                    end_us=8_000_000,
                ),
                ExtractedEvent(
                    seq=2,
                    scene_seq=None,
                    category="npc_interaction",
                    status="confirmed",
                    quest_effect="none",
                    summary="First encountered Boss Skrawng.",
                    confidence="high",
                    overlaps_gap=False,
                    entity_refs=("npc1",),
                    evidence_segment_ids=("S10-T0002",),
                    start_us=4_000_000,
                    end_us=8_000_000,
                ),
            ),
        ),
    )

    out_db = tmp_path / "corpus.sqlite"
    stats = build_corpus(
        _cfg(captures),
        out_db,
        overrides=overrides,
        extracted_dir=sidecars_dir,
    )
    assert stats.session_count == 3
    assert stats.scene_count == 1
    assert stats.event_count == 6  # S73-E004 excluded cleanly
    assert stats.table_ruling_count == 2

    con, _ = open_corpus(out_db)
    try:
        state = get_campaign_state(con)
        assert state.as_of_session_num == 73
        assert state.party_location == "Gauntlight Level 2"
        assert state.immediate_objective == "Open the secret door"
        # "Rescue Otari Miners" was opened in S72 and completed in S73 -> closed!
        assert len(state.active_threads) == 1
        assert state.active_threads[0]["event_id"] == "S73-E002"
        # House rules ordered chronologically: S10 then S73 (promoted from proposed->confirmed).
        assert [r["event_id"] for r in state.active_house_rules] == ["S10-E001", "S73-E003"]

        # Entity timeline resolves ASR alias "Ball Strong" to merged "Boss Skrawng" (S10..S73).
        tl = get_entity_timeline(con, "Ball Strong")
        assert tl is not None
        assert tl.entity.canonical_name == "Boss Skrawng"
        assert tl.entity.first_session_num == 10
        assert tl.entity.last_session_num == 73
        assert [e.session_num for e in tl.events] == [10, 73]

        # Excluded event S73-E004 is absent.
        assert search_events(con, "hallucinated") == []
    finally:
        con.close()


def test_pinning_session_num_after_extraction_remaps_segments_and_rejects_bad_ids(
    tmp_path: Path,
) -> None:
    captures = tmp_path / "captures"
    _make_session(
        captures,
        "session-x",
        session_id="sess-unnumbered",
        started_at="2026-09-24T19:00:00Z",
        lines=[(1_000_000, 4_000_000, "p1", "No spoken number here.")],
    )
    # Extracted before session_num was pinned -> SID-<hash8>-T0001
    sidecar = SessionExtraction(
        schema_version=SCHEMA_VERSION,
        extractor_version=EXTRACTOR_VERSION,
        campaign_id="abomination-vaults",
        session_id="sess-unnumbered",
        session_num=None,
        source_hash="hx",
        model_id="google/gemini-3.8-flash",
        extracted_at_utc="2026-11-18T00:00:00Z",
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
                category="fact",
                status="confirmed",
                quest_effect="none",
                summary="Entered the courtyard.",
                confidence="high",
                overlaps_gap=False,
                entity_refs=(),
                evidence_segment_ids=("SID-deadbeef-T0001",),
                start_us=1_000_000,
                end_us=4_000_000,
            ),
        ),
    )
    cfg = _cfg(
        captures,
        session_overrides={"sess-unnumbered": SessionOverride("sess-unnumbered", session_num=73)},
    )
    out_db = tmp_path / "pinned.sqlite"
    build_corpus(cfg, out_db, sidecars={"sess-unnumbered": sidecar})
    con, _ = open_corpus(out_db)
    try:
        evs = search_events(con, "courtyard")
        assert len(evs) == 1
        assert evs[0].evidence_segment_ids == ("S73-T0001",)
    finally:
        con.close()

    # Unknown segment seq still fails closed with BuildError.
    bad_sidecar = SessionExtraction(
        schema_version=SCHEMA_VERSION,
        extractor_version=EXTRACTOR_VERSION,
        campaign_id="abomination-vaults",
        session_id="sess-unnumbered",
        session_num=73,
        source_hash="hx",
        model_id="google/gemini-3.8-flash",
        extracted_at_utc="2026-11-18T00:00:00Z",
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
                category="fact",
                status="confirmed",
                quest_effect="none",
                summary="Invented segment.",
                confidence="high",
                overlaps_gap=False,
                entity_refs=(),
                evidence_segment_ids=("S73-T9999",),
                start_us=1_000_000,
                end_us=4_000_000,
            ),
        ),
    )
    with pytest.raises(BuildError, match="unknown segment_id"):
        build_corpus(cfg, tmp_path / "bad.sqlite", sidecars={"sess-unnumbered": bad_sidecar})


def test_stage2_retrieval_operations_and_cli_benchmark(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    captures = tmp_path / "captures"
    sidecars_dir = tmp_path / "extracted"
    _make_session(
        captures,
        "session-73",
        session_id="sess-73",
        started_at="2026-09-24T19:00:00Z",
        lines=[
            (1_000_000, 4_000_000, "p1", "Session 73: we are in the Vaults."),
            (5_000_000, 10_000_000, "p2", "The kobolds promise safe passage if we clear the orcs."),
            (12_000_000, 18_000_000, "p1", "We agree: hero points reroll enemy crits."),
            (20_000_000, 25_000_000, "p2", "Should flank give +4? No, rejected."),
            (30_000_000, 35_000_000, "p1", "Rumor says Belcorra's ghost walks level 3."),
        ],
    )
    save_sidecar(
        sidecars_dir / "sess-73.json",
        SessionExtraction(
            schema_version=SCHEMA_VERSION,
            extractor_version=EXTRACTOR_VERSION,
            campaign_id="abomination-vaults",
            session_id="sess-73",
            session_num=73,
            source_hash="h73",
            model_id="google/gemini-3.8-flash",
            extracted_at_utc="2026-11-18T00:00:00Z",
            token_usage=TokenUsage(),
            stopping_point="Camped by the kobold warren",
            party_location="Gauntlight Level 1",
            immediate_objective="Clear the orcs for the kobolds",
            entities=(
                ExtractedEntity(
                    local_id="f1",
                    kind="faction",
                    canonical_name="Kobolds",
                    short_description="Sewer kobold tribe",
                    aliases=(),
                    evidence_segment_ids=("S73-T0002",),
                ),
                ExtractedEntity(
                    local_id="rt1",
                    kind="rule_topic",
                    canonical_name="Hero Points",
                    short_description="Campaign house rules on hero points",
                    aliases=(),
                    evidence_segment_ids=("S73-T0003",),
                ),
            ),
            scenes=(
                ExtractedScene(
                    seq=1,
                    title="Kobold Bargain",
                    location="Gauntlight Level 1",
                    synopsis="Bargained with kobolds and settled hero point house rule.",
                    start_segment_id="S73-T0001",
                    end_segment_id="S73-T0005",
                    start_us=1_000_000,
                    end_us=35_000_000,
                ),
            ),
            events=(
                ExtractedEvent(
                    seq=1,
                    scene_seq=1,
                    category="promise_deal",
                    status="unresolved",
                    quest_effect="opened",
                    summary="Kobolds promised safe passage if the party clears the orcs.",
                    confidence="high",
                    overlaps_gap=False,
                    entity_refs=("f1",),
                    evidence_segment_ids=("S73-T0002",),
                    start_us=5_000_000,
                    end_us=10_000_000,
                ),
                ExtractedEvent(
                    seq=2,
                    scene_seq=1,
                    category="table_ruling",
                    status="confirmed",
                    quest_effect="none",
                    summary="Hero points can be spent to force an enemy crit reroll.",
                    confidence="high",
                    overlaps_gap=False,
                    entity_refs=("rt1",),
                    evidence_segment_ids=("S73-T0003",),
                    start_us=12_000_000,
                    end_us=18_000_000,
                ),
                ExtractedEvent(
                    seq=3,
                    scene_seq=1,
                    category="table_ruling",
                    status="rejected",
                    quest_effect="none",
                    summary="Rejected +4 flanking bonus idea.",
                    confidence="high",
                    overlaps_gap=False,
                    entity_refs=(),
                    evidence_segment_ids=("S73-T0004",),
                    start_us=20_000_000,
                    end_us=25_000_000,
                ),
                ExtractedEvent(
                    seq=4,
                    scene_seq=1,
                    category="discovery",
                    status="rumor_npc_claim",
                    quest_effect="none",
                    summary="Rumor that Belcorra's ghost walks level 3.",
                    confidence="medium",
                    overlaps_gap=False,
                    entity_refs=(),
                    evidence_segment_ids=("S73-T0005",),
                    start_us=30_000_000,
                    end_us=35_000_000,
                ),
            ),
        ),
    )

    cfg_path = tmp_path / "campaign.toml"
    cfg_path.write_text(
        f"""
        schema_version = 1
        campaign_id = "abomination-vaults"
        campaign_name = "Abomination Vaults"
        capture_root = "{captures}"
        audience = "player"
        allowed_summary_styles = ["deep-session-notes"]
        """,
        encoding="utf-8",
    )
    out_db = tmp_path / "corpus.sqlite"
    assert (
        cli_main(
            [
                "build",
                "--campaign",
                str(cfg_path),
                "--extracted-dir",
                str(sidecars_dir),
                "--out",
                str(out_db),
            ]
        )
        == 0
    )

    con, _ = open_corpus(out_db)
    try:
        overview = get_session_overview(con, session_num=73)
        assert overview is not None
        assert overview.stopping_point == "Camped by the kobold warren"
        assert len(overview.scenes) == 1
        assert len(overview.events) == 4

        rulings = search_events(con, "", category="table_ruling", status="confirmed")
        assert len(rulings) == 1
        assert rulings[0].event_id == "S73-E002"
        segs = get_evidence_segments(con, rulings[0].evidence_segment_ids)
        assert len(segs) == 1
        assert segs[0].segment_id == "S73-T0003"

        kobold_hits = search_events(con, "kobolds orcs")
        assert len(kobold_hits) == 1
        assert kobold_hits[0].status == "unresolved"
    finally:
        con.close()

    capsys.readouterr()
    assert cli_main(["state", "--corpus", str(out_db)]) == 0
    state_json = json.loads(capsys.readouterr().out)
    assert state_json["party_location"] == "Gauntlight Level 1"
    assert len(state_json["active_house_rules"]) == 1

    assert (
        cli_main(
            [
                "events",
                "--corpus",
                str(out_db),
                "--category",
                "table_ruling",
                "--status",
                "confirmed",
            ]
        )
        == 0
    )
    assert "Hero points" in capsys.readouterr().out

    assert (
        cli_main(
            [
                "review",
                "--campaign",
                str(cfg_path),
                "--sidecars-dir",
                str(sidecars_dir),
            ]
        )
        == 0
    )
    assert "Review Summary" in capsys.readouterr().out


def test_snapshot_evicts_superseded_rulings_and_resolved_items(tmp_path: Path) -> None:
    captures = tmp_path / "captures"
    _make_session(
        captures,
        "session-01",
        session_id="sess-1",
        started_at="2026-09-01T19:00:00Z",
        lines=[
            (1_000_000, 3_000_000, "p1", "Hero points reroll enemy crits."),
            (4_000_000, 6_000_000, "p1", "Flanking gives +2."),
            (7_000_000, 9_000_000, "p2", "Found a Ruby Key and a Broken Wand."),
        ],
    )
    _make_session(
        captures,
        "session-02",
        session_id="sess-2",
        started_at="2026-09-08T19:00:00Z",
        lines=[
            (1_000_000, 3_000_000, "p1", "Hero points now grant +2 instead."),
            (4_000_000, 6_000_000, "p1", "Drop the +2 flanking house rule."),
            (7_000_000, 9_000_000, "p2", "Ruby Key opened the vault; Broken Wand identified."),
        ],
    )
    cfg = CampaignConfig(
        schema_version=1,
        campaign_id="abomination-vaults",
        campaign_name="Abomination Vaults",
        audience="player",
        capture_root=captures,
        allowed_summary_styles=("player-summary",),
        players=(PlayerMapping(character_name="Valeros", display_name="Player One"),),
    )

    s1 = SessionExtraction(
        schema_version=SCHEMA_VERSION,
        extractor_version=EXTRACTOR_VERSION,
        campaign_id="abomination-vaults",
        session_id="sess-1",
        session_num=1,
        source_hash="h1",
        model_id="google/gemini-3.8-flash",
        extracted_at_utc="2026-11-20T00:00:00Z",
        token_usage=TokenUsage(),
        stopping_point="",
        party_location="",
        immediate_objective="",
        entities=(
            ExtractedEntity(
                local_id="rt-hp",
                kind="rule_topic",
                canonical_name="Hero Points",
                short_description="Hero point rules",
                aliases=(),
                evidence_segment_ids=("S1-T0001",),
            ),
            ExtractedEntity(
                local_id="rt-flank",
                kind="rule_topic",
                canonical_name="Flanking",
                short_description="Flanking rules",
                aliases=(),
                evidence_segment_ids=("S1-T0002",),
            ),
            ExtractedEntity(
                local_id="it-key",
                kind="item",
                canonical_name="Ruby Key",
                short_description="Ornate key",
                aliases=(),
                evidence_segment_ids=("S1-T0003",),
            ),
            ExtractedEntity(
                local_id="it-wand",
                kind="item",
                canonical_name="Broken Wand",
                short_description="Damaged wand",
                aliases=(),
                evidence_segment_ids=("S1-T0003",),
            ),
        ),
        scenes=(),
        events=(
            ExtractedEvent(
                seq=1,
                scene_seq=None,
                category="table_ruling",
                status="confirmed",
                quest_effect="none",
                summary="Hero points reroll enemy crits.",
                confidence="high",
                overlaps_gap=False,
                entity_refs=("rt-hp",),
                evidence_segment_ids=("S1-T0001",),
                start_us=1_000_000,
                end_us=3_000_000,
            ),
            ExtractedEvent(
                seq=2,
                scene_seq=None,
                category="table_ruling",
                status="confirmed",
                quest_effect="none",
                summary="Flanking gives +2.",
                confidence="high",
                overlaps_gap=False,
                entity_refs=("rt-flank",),
                evidence_segment_ids=("S1-T0002",),
                start_us=4_000_000,
                end_us=6_000_000,
            ),
            ExtractedEvent(
                seq=3,
                scene_seq=None,
                category="reward_loot",
                status="unresolved",
                quest_effect="none",
                summary="Found Ruby Key, purpose unknown.",
                confidence="high",
                overlaps_gap=False,
                entity_refs=("it-key",),
                evidence_segment_ids=("S1-T0003",),
                start_us=7_000_000,
                end_us=9_000_000,
            ),
            ExtractedEvent(
                seq=4,
                scene_seq=None,
                category="reward_loot",
                status="unresolved",
                quest_effect="none",
                summary="Broken Wand needs identification.",
                confidence="high",
                overlaps_gap=False,
                entity_refs=("it-wand",),
                evidence_segment_ids=("S1-T0003",),
                start_us=7_000_000,
                end_us=9_000_000,
            ),
        ),
        review_flags=(),
    )

    s2 = SessionExtraction(
        schema_version=SCHEMA_VERSION,
        extractor_version=EXTRACTOR_VERSION,
        campaign_id="abomination-vaults",
        session_id="sess-2",
        session_num=2,
        source_hash="h2",
        model_id="google/gemini-3.8-flash",
        extracted_at_utc="2026-11-20T00:00:00Z",
        token_usage=TokenUsage(),
        stopping_point="",
        party_location="",
        immediate_objective="",
        entities=(
            ExtractedEntity(
                local_id="rt-hp",
                kind="rule_topic",
                canonical_name="Hero Points",
                short_description="Hero point rules",
                aliases=(),
                evidence_segment_ids=("S2-T0001",),
            ),
            ExtractedEntity(
                local_id="rt-flank",
                kind="rule_topic",
                canonical_name="Flanking",
                short_description="Flanking rules",
                aliases=(),
                evidence_segment_ids=("S2-T0002",),
            ),
            ExtractedEntity(
                local_id="it-key",
                kind="item",
                canonical_name="Ruby Key",
                short_description="Ornate key",
                aliases=(),
                evidence_segment_ids=("S2-T0003",),
            ),
            ExtractedEntity(
                local_id="it-wand",
                kind="item",
                canonical_name="Broken Wand",
                short_description="Damaged wand",
                aliases=(),
                evidence_segment_ids=("S2-T0003",),
            ),
        ),
        scenes=(),
        events=(
            ExtractedEvent(
                seq=1,
                scene_seq=None,
                category="table_ruling",
                status="confirmed",
                quest_effect="none",
                summary="Hero points grant +2 instead.",
                confidence="high",
                overlaps_gap=False,
                entity_refs=("rt-hp",),
                evidence_segment_ids=("S2-T0001",),
                start_us=1_000_000,
                end_us=3_000_000,
            ),
            ExtractedEvent(
                seq=2,
                scene_seq=None,
                category="table_ruling",
                status="rejected",
                quest_effect="none",
                summary="Dropped +2 flanking house rule.",
                confidence="high",
                overlaps_gap=False,
                entity_refs=("rt-flank",),
                evidence_segment_ids=("S2-T0002",),
                start_us=4_000_000,
                end_us=6_000_000,
            ),
            ExtractedEvent(
                seq=3,
                scene_seq=None,
                category="reward_loot",
                status="confirmed",
                quest_effect="none",
                summary="Ruby Key opened the vault.",
                confidence="high",
                overlaps_gap=False,
                entity_refs=("it-key",),
                evidence_segment_ids=("S2-T0003",),
                start_us=7_000_000,
                end_us=9_000_000,
            ),
            ExtractedEvent(
                seq=4,
                scene_seq=None,
                category="quest_update",
                status="confirmed",
                quest_effect="completed",
                summary="Identified Broken Wand.",
                confidence="high",
                overlaps_gap=False,
                entity_refs=("it-wand",),
                evidence_segment_ids=("S2-T0003",),
                start_us=7_000_000,
                end_us=9_000_000,
            ),
        ),
        review_flags=(),
    )

    out_db = tmp_path / "snapshot.sqlite"
    overrides = OverridesConfig(
        sessions={
            "sess-1": SessionOverride(session_id="sess-1", session_num=1),
            "sess-2": SessionOverride(session_id="sess-2", session_num=2),
        },
    )
    build_corpus(cfg, out_db, overrides=overrides, sidecars={"sess-1": s1, "sess-2": s2})
    con, _ = open_corpus(out_db)
    try:
        state = get_campaign_state(con)
        assert len(state.active_house_rules) == 1
        assert state.active_house_rules[0]["summary"] == "Hero points grant +2 instead."
        assert state.active_house_rules[0]["session_num"] == 2
        assert state.outstanding_items == ()
    finally:
        con.close()


def test_builder_avoids_entity_slug_collision_and_merges_punctuation_variants(
    tmp_path: Path,
) -> None:
    captures = tmp_path / "captures"
    _make_session(
        captures,
        "session-01",
        session_id="sess-1",
        started_at="2026-09-01T19:00:00Z",
        lines=[(1_000_000, 3_000_000, "p1", "Boss Skrawng appeared.")],
    )
    cfg = CampaignConfig(
        schema_version=1,
        campaign_id="abomination-vaults",
        campaign_name="Abomination Vaults",
        audience="player",
        capture_root=captures,
        allowed_summary_styles=("player-summary",),
        players=(PlayerMapping(character_name="Valeros", display_name="Player One"),),
    )
    s1 = SessionExtraction(
        schema_version=SCHEMA_VERSION,
        extractor_version=EXTRACTOR_VERSION,
        campaign_id="abomination-vaults",
        session_id="sess-1",
        session_num=1,
        source_hash="h1",
        model_id="google/gemini-3.8-flash",
        extracted_at_utc="2026-11-20T00:00:00Z",
        token_usage=TokenUsage(),
        stopping_point="",
        party_location="",
        immediate_objective="",
        entities=(
            ExtractedEntity(
                local_id="npc-1",
                kind="npc",
                canonical_name="Boss Skrawng",
                short_description="Kobold leader",
                aliases=(),
                evidence_segment_ids=("S1-T0001",),
            ),
            ExtractedEntity(
                local_id="npc-2",
                kind="npc",
                canonical_name="Boss Skrawng!",
                short_description="Same kobold with punctuation",
                aliases=(),
                evidence_segment_ids=("S1-T0001",),
            ),
        ),
        scenes=(),
        events=(
            ExtractedEvent(
                seq=1,
                scene_seq=None,
                category="npc_interaction",
                status="confirmed",
                quest_effect="none",
                summary="Met Boss Skrawng.",
                confidence="high",
                overlaps_gap=False,
                entity_refs=("npc-1", "npc-2"),
                evidence_segment_ids=("S1-T0001",),
                start_us=1_000_000,
                end_us=3_000_000,
            ),
        ),
        review_flags=(),
    )

    out_db = tmp_path / "collision.sqlite"
    build_corpus(cfg, out_db, sidecars={"sess-1": s1})
    con, _ = open_corpus(out_db)
    try:
        rows = con.execute(
            "SELECT entity_id, canonical_name FROM entities WHERE kind = 'npc' ORDER BY entity_id"
        ).fetchall()
        assert [(r["entity_id"], r["canonical_name"]) for r in rows] == [
            ("npc-boss-skrawng", "Boss Skrawng"),
        ]
        aliases = con.execute(
            "SELECT alias FROM entity_aliases WHERE entity_id = 'npc-boss-skrawng'"
        ).fetchall()
        assert [r["alias"] for r in aliases] == ["Boss Skrawng!"]
    finally:
        con.close()
