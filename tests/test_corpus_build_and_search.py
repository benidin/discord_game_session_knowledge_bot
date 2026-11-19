"""Tests for SQLite FTS5 corpus building, audience isolation, backfill, and search."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

from session_bot.ingest.__main__ import main as cli_main
from session_bot.ingest.builder import BuildError, build_corpus
from session_bot.ingest.overrides import (
    AliasOverride,
    CampaignConfig,
    EntityOverride,
    OverridesConfig,
    PlayerMapping,
)
from session_bot.knowledge.corpus import CorpusError, QueryBudgetExceeded, open_corpus, time_budget
from session_bot.knowledge.retrieval import (
    get_transcript_context,
    list_sessions,
    resolve_entities,
    search_summaries,
    search_transcript,
)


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
    summaries: list[tuple[str, str, str, bool]] | None = None,  # (style_id, style_name, md, edited)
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
                {
                    "participantId": "discord-1001",
                    "discordUserId": "1001",
                    "displayName": "Alex",
                },
                {
                    "participantId": "discord-1002",
                    "discordUserId": "1002",
                    "displayName": "Sam",
                },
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
                "startUs": start_us,
                "endUs": end_us,
                "text": text,
                "isFinal": True,
            }
            for start_us, end_us, pid, text in lines
        ],
    )
    for idx, (style_id, style_name, md, edited) in enumerate(summaries or [], start=1):
        rdir = sdir / "summaries" / "extended" / f"run-{idx:03d}"
        _write_json(
            rdir / "run.json",
            {
                "id": f"run-{idx:03d}",
                "state": "completed",
                "styleID": style_id,
                "styleName": style_name,
                "createdAt": started_at,
                "completedAt": started_at,
            },
        )
        (rdir / ("edited.md" if edited else "generated.md")).write_text(md, encoding="utf-8")
    return sdir


def _cfg(capture_root: Path) -> CampaignConfig:
    return CampaignConfig(
        schema_version=1,
        campaign_id="abomination-vaults",
        campaign_name="Abomination Vaults",
        capture_root=capture_root,
        audience="player",
        allowed_summary_styles=("deep-session-notes", "player-recap"),
        players=(
            PlayerMapping(
                character_name="Kaelen Stormblade",
                discord_user_id="1001",
                display_name="Alex",
                aliases=("Kael",),
            ),
            PlayerMapping(
                character_name="Lyra Vance",
                discord_user_id="1002",
                display_name="Sam",
                from_session=1,
                to_session=72,
            ),
            PlayerMapping(
                character_name="Bramwell Oak",
                discord_user_id="1002",
                display_name="Sam",
                from_session=73,
            ),
        ),
    )


def test_audience_isolation_excludes_gm_notes_and_campaign_names_leaves_zero_trace(
    tmp_path: Path,
) -> None:
    capture_root = tmp_path / "captures"
    capture_root.mkdir()
    _write_json(
        capture_root / "campaign-names.json",
        {
            "version": 1,
            "source": {"kind": "foundry-adventure", "adventure": "Test"},
            "groups": [
                {
                    "id": "ch10",
                    "label": "Level 10",
                    "chapter": 10,
                    "names": ["XyzzyUnvisitedBoss", "SpoilerVaultChamber"],
                }
            ],
        },
    )
    _make_session(
        capture_root,
        "session-73",
        session_id="sess-73",
        started_at="2026-09-24T00:16:14Z",
        lines=[
            (1_000_000, 3_000_000, "discord-1001", "Welcome to session 73."),
            (5_000_000, 8_000_000, "discord-1002", "The kobolds offered safe passage."),
        ],
        summaries=[
            (
                "deep-session-notes",
                "Deep session notes",
                "## Kobolds\nKobolds promised truce.",
                True,
            ),
            ("gm-notes", "GM Notes", "## Secret\nGM_SECRET_SPOILER_999 lives here.", False),
        ],
    )

    out_db = tmp_path / "out" / "campaign.sqlite"
    stats = build_corpus(_cfg(capture_root), out_db)
    assert stats.excluded_summary_styles == {"gm-notes": 1}

    raw_bytes = out_db.read_bytes()
    assert b"GM_SECRET_SPOILER_999" not in raw_bytes
    assert b"gm-notes" not in raw_bytes
    assert b"XyzzyUnvisitedBoss" not in raw_bytes
    assert b"SpoilerVaultChamber" not in raw_bytes

    manifest_text = stats.manifest_path.read_text(encoding="utf-8")
    assert "GM_SECRET_SPOILER_999" not in manifest_text
    assert "XyzzyUnvisitedBoss" not in manifest_text


def test_out_of_order_backfill_recomputes_chronology_and_preserves_stable_ids(
    tmp_path: Path,
) -> None:
    capture_root = tmp_path / "captures"
    _make_session(
        capture_root,
        "session-2026-09-17",
        session_id="sess-72",
        started_at="2026-09-17T00:00:00Z",
        lines=[(1_000_000, 2_000_000, "discord-1001", "Session 72 begins.")],
    )
    _make_session(
        capture_root,
        "session-2026-09-24",
        session_id="sess-73",
        started_at="2026-09-24T00:00:00Z",
        lines=[(1_000_000, 2_000_000, "discord-1001", "Session 73 begins.")],
    )

    v1 = tmp_path / "v1.sqlite"
    build_corpus(_cfg(capture_root), v1)
    con1, info1 = open_corpus(v1)
    try:
        assert info1.earliest_session_num == 72
        assert info1.latest_session_num == 73
        rows1 = list_sessions(con1)
        assert [(r.session_num, r.chronological_seq) for r in rows1] == [(72, 1), (73, 2)]
        s73_seg1 = con1.execute(
            "SELECT segment_id FROM transcript_segments WHERE session_id = 'sess-73'"
        ).fetchone()[0]
    finally:
        con1.close()

    # Backfill older Session 10 out of order (even with a dir name sorting last)
    _make_session(
        capture_root,
        "z-backfill-session-10",
        session_id="sess-10",
        started_at="2025-05-01T00:00:00Z",
        lines=[(1_000_000, 2_000_000, "discord-1001", "Session 10 begins.")],
    )
    v2 = tmp_path / "v2.sqlite"
    build_corpus(_cfg(capture_root), v2)
    con2, info2 = open_corpus(v2)
    try:
        assert info2.earliest_session_num == 10
        assert info2.latest_session_num == 73
        rows2 = list_sessions(con2)
        assert [(r.session_num, r.chronological_seq) for r in rows2] == [
            (10, 1),
            (72, 2),
            (73, 3),
        ]
        s73_seg2 = con2.execute(
            "SELECT segment_id FROM transcript_segments WHERE session_id = 'sess-73'"
        ).fetchone()[0]
        assert s73_seg2 == s73_seg1 == "S73-T0001"
        kaelen = resolve_entities(con2, "Kaelen")[0]
        assert kaelen.first_session_num == 10
        assert kaelen.last_session_num == 73
    finally:
        con2.close()


def test_build_refuses_to_overwrite_existing_output_unless_explicit(tmp_path: Path) -> None:
    capture_root = tmp_path / "captures"
    _make_session(
        capture_root,
        "session-1",
        session_id="sess-1",
        started_at="2026-01-01T00:00:00Z",
        lines=[(1_000_000, 2_000_000, "discord-1001", "Session 1 start.")],
    )
    out_db = tmp_path / "corpus.sqlite"
    build_corpus(_cfg(capture_root), out_db)
    with pytest.raises(BuildError, match="already exists"):
        build_corpus(_cfg(capture_root), out_db)


@pytest.mark.parametrize(
    "mode",
    ["tamper_db", "gm_manifest", "wrong_campaign", "wrong_sha", "gm_row"],
)
def test_open_corpus_fails_closed_on_tamper_or_policy_violation(
    tmp_path: Path, mode: str
) -> None:
    capture_root = tmp_path / "captures"
    _make_session(
        capture_root,
        "session-1",
        session_id="sess-1",
        started_at="2026-01-01T00:00:00Z",
        lines=[(1_000_000, 2_000_000, "discord-1001", "Session 1 start.")],
        summaries=[("deep-session-notes", "Notes", "## Start\nHello", False)],
    )
    out_db = tmp_path / "corpus.sqlite"
    stats = build_corpus(_cfg(capture_root), out_db)

    if mode == "tamper_db":
        out_db.write_bytes(out_db.read_bytes() + b"\x00")
        with pytest.raises(CorpusError, match="SHA-256"):
            open_corpus(out_db)
    elif mode == "gm_manifest":
        m = json.loads(stats.manifest_path.read_text(encoding="utf-8"))
        m["audience"] = "gm"
        stats.manifest_path.write_text(json.dumps(m), encoding="utf-8")
        with pytest.raises(CorpusError, match="audience"):
            open_corpus(out_db)
    elif mode == "wrong_campaign":
        with pytest.raises(CorpusError, match="campaign"):
            open_corpus(out_db, expected_campaign_id="other-campaign")
    elif mode == "wrong_sha":
        with pytest.raises(CorpusError, match="expected SHA-256"):
            open_corpus(out_db, expected_sha256="0" * 64)
    elif mode == "gm_row":
        con = sqlite3.connect(out_db)
        con.execute(
            "INSERT INTO summary_sections VALUES "
            "('S1-SUM-99', 'sess-1', 'gm-notes', 'GM Notes', 'Secret', 'Spoiler', 0, 99)"
        )
        con.commit()
        con.close()
        m = json.loads(stats.manifest_path.read_text(encoding="utf-8"))
        m["sha256"] = hashlib.sha256(out_db.read_bytes()).hexdigest()
        stats.manifest_path.write_text(json.dumps(m), encoding="utf-8")
        with pytest.raises(CorpusError, match="disallowed summary style"):
            open_corpus(out_db)


def test_corpus_is_opened_read_only_and_slow_query_is_stopped(tmp_path: Path) -> None:
    capture_root = tmp_path / "captures"
    _make_session(
        capture_root,
        "session-1",
        session_id="sess-1",
        started_at="2026-01-01T00:00:00Z",
        lines=[(1_000_000, 2_000_000, "discord-1001", "Session 1 start.")],
    )
    out_db = tmp_path / "corpus.sqlite"
    build_corpus(_cfg(capture_root), out_db)

    con, _ = open_corpus(out_db)
    try:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            con.execute("CREATE TABLE x (a INT)")

        with pytest.raises(QueryBudgetExceeded), time_budget(con, 0.01):
            con.execute(
                """
                WITH RECURSIVE cnt(x) AS (
                    SELECT 1 UNION ALL SELECT x + 1 FROM cnt WHERE x < 10000000
                )
                SELECT MAX(x) FROM cnt
                """
            ).fetchall()
    finally:
        con.close()


def test_trigram_entity_resolution_summary_search_and_transcript_context_window(
    tmp_path: Path,
) -> None:
    capture_root = tmp_path / "captures"
    _make_session(
        capture_root,
        "session-73",
        session_id="sess-73",
        started_at="2026-09-24T00:16:14Z",
        lines=[
            (2_000_000, 4_000_000, "discord-1001", "Welcome to session 73."),
            (80_000_000, 84_000_000, "discord-1002", "Did Ball Strong say where the map is?"),
            (86_000_000, 89_000_000, "discord-1001", "Wait, Boss Skrawng hid the key in the well."),
        ],
        summaries=[
            (
                "deep-session-notes",
                "Deep session notes",
                "## Truce with Kobolds\nThe kobolds promised safe passage if we clear the orcs.",
                True,
            )
        ],
        warnings=[
            {
                "type": "connection",
                "sessionTimeUs": 85_000_000,
                "detail": "短暂 disconnect on Sam's audio",
            }
        ],
    )
    overrides = OverridesConfig(
        entities=(
            EntityOverride(
                entity_id="npc-boss-skrawng",
                kind="npc",
                canonical_name="Boss Skrawng",
                short_description="Goblin chief in the ruins",
                aliases=(AliasOverride("Ball Strong", "asr_variant"),),
                first_session_num=73,
                last_session_num=73,
            ),
        )
    )
    out_db = tmp_path / "corpus.sqlite"
    build_corpus(_cfg(capture_root), out_db, overrides=overrides)

    con, _ = open_corpus(out_db)
    try:
        # Player name -> PC canonical name
        pc_hits = resolve_entities(con, "Alex")
        assert [h.canonical_name for h in pc_hits] == ["Kaelen Stormblade"]

        # Trigram ASR variant + partial substring -> NPC canonical name
        npc_hits = resolve_entities(con, "Ball Strong")
        assert [h.canonical_name for h in npc_hits] == ["Boss Skrawng"]
        partial_hits = resolve_entities(con, "Skraw")
        assert [h.canonical_name for h in partial_hits] == ["Boss Skrawng"]

        # Porter stemming + punctuation tolerance in summaries
        sum_hits = search_summaries(con, "promising kobolds?! OR", session_num=73)
        assert len(sum_hits) == 1
        assert sum_hits[0].heading == "Truce with Kobolds"
        assert sum_hits[0].is_edited is True

        # Transcript passage search + exact context window with overlapping capture warning
        passages = search_transcript(con, "key well", session_num=73)
        assert len(passages) >= 1
        assert passages[0].start_ts == "00:01:20"

        ctx = get_transcript_context(con, session_num=73, center_us=85_000_000, window_seconds=20)
        assert ctx is not None
        assert len(ctx.segments) == 2
        assert ctx.segments[0].speaker_label == "Sam (Bramwell Oak)"
        assert [w.warning_type for w in ctx.warnings] == ["capture-connection"]
    finally:
        con.close()


def test_cli_build_inspect_search_context_end_to_end(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    capture_root = tmp_path / "captures"
    _make_session(
        capture_root,
        "session-5",
        session_id="sess-5",
        started_at="2026-05-01T00:00:00Z",
        lines=[
            (1_000_000, 3_000_000, "discord-1001", "Session 5 starts in the lantern shop."),
            (65_000_000, 68_000_000, "discord-1002", "We bought a glowing compass."),
        ],
        summaries=[("player-recap", "Player recap", "## Shop\nBought a glowing compass.", False)],
    )
    cfg_path = tmp_path / "campaign.toml"
    cfg_path.write_text(
        f"""
        schema_version = 1
        campaign_id = "demo"
        campaign_name = "Demo Game"
        capture_root = "{capture_root}"
        audience = "player"
        allowed_summary_styles = ["player-recap"]

        [[players]]
        discord_user_id = "1001"
        display_name = "Alex"
        character_name = "Kaelen"
        """,
        encoding="utf-8",
    )
    out_db = tmp_path / "demo.sqlite"

    assert cli_main(["build", "--campaign", str(cfg_path), "--out", str(out_db)]) == 0
    capsys.readouterr()

    assert cli_main(["inspect", "--corpus", str(out_db)]) == 0
    inspect_out = capsys.readouterr().out
    assert "Demo Game" in inspect_out
    assert "Session 5" in inspect_out

    assert cli_main(["search", "--corpus", str(out_db), "glowing compass"]) == 0
    search_out = capsys.readouterr().out
    assert "S5-SUM-01" in search_out
    assert "S5-P" in search_out

    assert (
        cli_main(
            [
                "context",
                "--corpus",
                str(out_db),
                "--session",
                "5",
                "--at",
                "00:01:05",
                "--window-s",
                "20",
            ]
        )
        == 0
    )
    ctx_out = capsys.readouterr().out
    assert "We bought a glowing compass." in ctx_out
