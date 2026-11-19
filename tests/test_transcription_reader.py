"""Tests for the read-only discord_rpg_transcription importer."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from session_bot.ingest.overrides import CampaignConfig, PlayerMapping
from session_bot.ingest.transcription_reader import (
    IngestError,
    TranscriptLine,
    detect_session_number,
    discover_sessions,
)


def _cfg(capture_root: Path, *, exclude_dirs: frozenset[str] = frozenset()) -> CampaignConfig:
    return CampaignConfig(
        schema_version=1,
        campaign_id="test-campaign",
        campaign_name="Test Campaign",
        capture_root=capture_root,
        audience="player",
        allowed_summary_styles=("deep-session-notes", "player-recap"),
        exclude_directories=exclude_dirs,
        players=(
            PlayerMapping(
                character_name="Kaelen",
                discord_user_id="1001",
                display_name="Alex",
            ),
        ),
    )


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _write_jsonl(path: Path, rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


def test_reader_filters_runs_deduplicates_sorts_and_prefers_edited_summary(
    tmp_path: Path,
) -> None:
    sdir = tmp_path / "session-2026-09-24T00-16-14-560Z"
    _write_json(
        sdir / "manifest.json",
        {
            "protocolVersion": 1,
            "sessionId": "session-73",
            "startedAtUtc": "2026-09-24T00:16:14Z",
            "endedAtUtc": "2026-09-24T03:00:00Z",
            "sampleRate": 48000,
            "channels": 1,
            "participants": [
                {
                    "participantId": "discord-1001",
                    "discordUserId": "1001",
                    "displayName": "Alex",
                }
            ],
            "chunks": [],
            "events": [
                {
                    "type": "connection",
                    "sessionTimeUs": 5_000_000,
                    "detail": "voice disconnected briefly",
                },
                {
                    "type": "packet_diagnostic",
                    "sessionTimeUs": 6_000_000,
                    "detail": "DAVE handshake ok",
                },
            ],
        },
    )
    _write_json(
        sdir / "transcription" / "report.json",
        {
            "protocol_version": 1,
            "session_id": "session-73",
            "session_directory": str(sdir),
            "state": "complete",
            "started_at_utc": "2026-09-24T03:01:00Z",
            "finished_at_utc": "2026-09-24T03:02:00Z",
            "wall_time_ms": 60000,
            "total_jobs": 2,
            "completed_jobs": 1,
            "failed_jobs": 1,
            "pending_jobs": 0,
            "canonical_transcript_path": "transcription/events.jsonl",
        },
    )
    _write_json(
        sdir / "transcription" / "jobs.json",
        {
            "protocol_version": 1,
            "session_id": "session-73",
            "input_hash": "abc",
            "jobs": [
                {
                    "protocol_version": 1,
                    "job_id": "job-good",
                    "run_id": "run-good",
                    "session_id": "session-73",
                    "participant_id": "discord-1001",
                    "manifest_path": "manifest.json",
                    "input_hash": "abc",
                    "locale": "en-US",
                    "engine_options": {"input_mode": "silence-padded"},
                    "resume_checkpoint": "participant-complete",
                    "state": "complete",
                    "attempts": 1,
                    "created_at_utc": "2026-09-24T03:01:00Z",
                    "updated_at_utc": "2026-09-24T03:02:00Z",
                    "output_path": "transcription/attempts/job-good.jsonl",
                    "last_error": None,
                },
                {
                    "protocol_version": 1,
                    "job_id": "job-stale",
                    "run_id": "run-stale",
                    "session_id": "session-73",
                    "participant_id": "discord-1001",
                    "manifest_path": "manifest.json",
                    "input_hash": "abc",
                    "locale": "en-US",
                    "engine_options": {"input_mode": "silence-padded"},
                    "resume_checkpoint": None,
                    "state": "failed",
                    "attempts": 1,
                    "created_at_utc": "2026-09-24T03:00:00Z",
                    "updated_at_utc": "2026-09-24T03:00:30Z",
                    "output_path": None,
                    "last_error": "crashed",
                },
            ],
        },
    )
    events_path = sdir / "transcription" / "events.jsonl"
    _write_jsonl(
        events_path,
        [
            # Out of order timestamp (should sort after 2_000_000)
            {
                "protocolVersion": 1,
                "type": "transcript",
                "runId": "run-good",
                "sessionId": "session-73",
                "participantId": "discord-1001",
                "engine": "apple-speech",
                "startUs": 10_000_000,
                "endUs": 12_000_000,
                "text": "The kobolds promised safe passage.",
                "isFinal": True,
            },
            # Earlier timestamp
            {
                "protocolVersion": 1,
                "type": "transcript",
                "runId": "run-good",
                "sessionId": "session-73",
                "participantId": "discord-1001",
                "engine": "apple-speech",
                "startUs": 2_000_000,
                "endUs": 4_000_000,
                "text": "Welcome to session 73 everyone.",
                "isFinal": True,
            },
            # Exact duplicate (should be deduplicated)
            {
                "protocolVersion": 1,
                "type": "transcript",
                "runId": "run-good",
                "sessionId": "session-73",
                "participantId": "discord-1001",
                "engine": "apple-speech",
                "startUs": 2_000_000,
                "endUs": 4_000_000,
                "text": "Welcome to session 73 everyone.",
                "isFinal": True,
            },
            # Non-final partial (excluded)
            {
                "protocolVersion": 1,
                "type": "transcript",
                "runId": "run-good",
                "sessionId": "session-73",
                "participantId": "discord-1001",
                "engine": "apple-speech",
                "startUs": 5_000_000,
                "endUs": 6_000_000,
                "text": "PARTIAL_DROP_ME",
                "isFinal": False,
            },
            # Stale failed run (excluded)
            {
                "protocolVersion": 1,
                "type": "transcript",
                "runId": "run-stale",
                "sessionId": "session-73",
                "participantId": "discord-1001",
                "engine": "apple-speech",
                "startUs": 3_000_000,
                "endUs": 4_000_000,
                "text": "STALE_RUN_DROP_ME",
                "isFinal": True,
            },
            # Reportable trailing trim >= 250ms
            {
                "protocolVersion": 1,
                "type": "diagnostic",
                "runId": "run-good",
                "sessionId": "session-73",
                "participantId": "discord-1001",
                "engine": "apple-speech",
                "startUs": 12_000_000,
                "endUs": 12_400_000,
                "detail": "edge=trailing",
            },
            # Sub-threshold trailing trim < 250ms (ignored)
            {
                "protocolVersion": 1,
                "type": "diagnostic",
                "runId": "run-good",
                "sessionId": "session-73",
                "participantId": "discord-1001",
                "engine": "apple-speech",
                "startUs": 14_000_000,
                "endUs": 14_100_000,
                "detail": "edge=trailing",
            },
        ],
    )

    # Legacy run without styleID -> defaults to deep-session-notes, prefers edited.md
    r1 = sdir / "summaries" / "extended" / "run-111"
    _write_json(
        r1 / "run.json",
        {
            "id": "run-111",
            "state": "completed",
            "createdAt": "2026-09-24T04:00:00Z",
            "completedAt": "2026-09-24T04:01:00Z",
        },
    )
    (r1 / "generated.md").write_text("## Old\nGENERATED_ONLY", encoding="utf-8")
    (r1 / "edited.md").write_text("## Pact\nEdited kobold pact.", encoding="utf-8")

    # Older vs newer player-recap + discord-posts.json
    r2 = sdir / "summaries" / "extended" / "run-222"
    _write_json(
        r2 / "run.json",
        {
            "id": "run-222",
            "state": "completed",
            "styleID": "player-recap",
            "styleName": "Player recap",
            "createdAt": "2026-09-24T04:05:00Z",
            "completedAt": "2026-09-24T04:06:00Z",
        },
    )
    (r2 / "generated.md").write_text("Old recap", encoding="utf-8")

    r3 = sdir / "summaries" / "extended" / "run-333"
    _write_json(
        r3 / "run.json",
        {
            "id": "run-333",
            "state": "completed",
            "styleID": "player-recap",
            "styleName": "Player recap",
            "createdAt": "2026-09-24T04:10:00Z",
            "completedAt": "2026-09-24T04:11:00Z",
        },
    )
    (r3 / "generated.md").write_text("Latest recap", encoding="utf-8")
    _write_json(
        r3 / "discord-posts.json",
        [
            {
                "id": "post-1",
                "channelID": "999888777",
                "messageIDs": ["555444333"],
                "plannedMessages": 1,
                "startedAt": "2026-09-24T04:15:00Z",
                "completedAt": "2026-09-24T04:15:01Z",
            }
        ],
    )

    # Disallowed GM Notes summary -> must be skipped completely
    r4 = sdir / "summaries" / "extended" / "run-444"
    _write_json(
        r4 / "run.json",
        {
            "id": "run-444",
            "state": "completed",
            "styleID": "gm-notes",
            "styleName": "GM Notes",
            "createdAt": "2026-09-24T04:20:00Z",
            "completedAt": "2026-09-24T04:21:00Z",
        },
    )
    (r4 / "generated.md").write_text("GM_SECRET_DO_NOT_READ", encoding="utf-8")

    before_mtime = events_path.stat().st_mtime_ns
    result = discover_sessions(_cfg(tmp_path))
    assert events_path.stat().st_mtime_ns == before_mtime
    assert len(result.sessions) == 1
    sess = result.sessions[0]
    assert sess.session_num == 73
    assert [line.text for line in sess.transcript_lines] == [
        "Welcome to session 73 everyone.",
        "The kobolds promised safe passage.",
    ]
    assert [w.warning_type for w in sess.warnings] == ["capture-connection", "trimmed-audio"]
    assert len(sess.summaries) == 2
    assert sess.summaries[0].style_id == "deep-session-notes"
    assert sess.summaries[0].is_edited is True
    assert "Edited kobold pact." in sess.summaries[0].markdown_text
    assert sess.summaries[1].markdown_text == "Latest recap"
    assert sess.excluded_summary_styles == {"gm-notes": 1}
    assert sess.recap_channel_id == "999888777"
    assert sess.recap_message_id == "555444333"


def test_session_number_detector_matches_digits_words_and_20_min_window() -> None:
    def _line(start_us: int, text: str, seq: int = 1) -> TranscriptLine:
        return TranscriptLine("recorder", seq, start_us, start_us + 1000, "p1", "Alex", text)

    assert (
        detect_session_number([_line(5_000_000, "Welcome to session number seventy-three!")])
        == 73
    )
    assert detect_session_number([_line(5_000_000, "This is session fifteen one shot.")]) == 15
    assert detect_session_number([_line(21 * 60 * 1_000_000, "Wait, session 99?")]) is None
    assert (
        detect_session_number(
            [
                _line(10_000_000, "Session #14 recap", seq=2),
                _line(2_000_000, "Actually session twelve", seq=1),
            ]
        )
        == 12
    )


def test_obs_fallback_and_path_traversal_rejection(tmp_path: Path) -> None:
    sdir = tmp_path / "session-obs"
    _write_json(
        sdir / "manifest.json",
        {
            "protocolVersion": 1,
            "sessionId": "session-obs-1",
            "startedAtUtc": "2026-09-10T00:00:00Z",
            "endedAtUtc": "2026-09-10T02:00:00Z",
            "participants": [],
            "chunks": [],
            "events": [],
        },
    )
    obs_dir = sdir / "attachments" / "obs" / "obs-123"
    _write_json(
        sdir / "attachments" / "obs.json",
        {
            "id": "obs-123",
            "originalName": "recording.mkv",
            "relativeDirectory": "attachments/obs/obs-123",
            "state": "ready",
            "audioHash": "deadbeef",
        },
    )
    _write_json(
        obs_dir / "manifest.json",
        {
            "protocolVersion": 1,
            "sessionId": "obs-123",
            "startedAtUtc": "2026-09-10T00:00:00Z",
            "participants": [
                {
                    "participantId": "obs-mix",
                    "discordUserId": "unknown",
                    "displayName": "OBS mixed audio",
                }
            ],
            "chunks": [],
            "events": [],
        },
    )
    _write_json(
        obs_dir / "transcription" / "report.json",
        {"protocol_version": 1, "session_id": "obs-123", "state": "complete"},
    )
    _write_jsonl(
        obs_dir / "transcription" / "events.jsonl",
        [
            {
                "protocolVersion": 1,
                "type": "transcript",
                "runId": "r1",
                "sessionId": "obs-123",
                "participantId": "obs-mix",
                "engine": "apple-speech",
                "startUs": 1_000_000,
                "endUs": 2_000_000,
                "text": "Session 10 starts in the tavern.",
                "isFinal": True,
            }
        ],
    )

    res = discover_sessions(_cfg(tmp_path))
    assert len(res.sessions) == 1
    sess = res.sessions[0]
    assert sess.has_obs is True
    assert sess.has_transcript is False
    assert sess.session_num == 10
    assert sess.transcript_lines[0].source_kind == "obs"
    assert sess.transcript_lines[0].speaker_label == "Unknown (OBS)"
    assert any(w.warning_type == "recorder-unavailable" for w in sess.warnings)

    # Path traversal in relativeDirectory must fail closed
    _write_json(
        sdir / "attachments" / "obs.json",
        {
            "id": "obs-evil",
            "originalName": "evil.mkv",
            "relativeDirectory": "../../outside",
            "state": "ready",
        },
    )
    with pytest.raises(IngestError, match="escapes"):
        discover_sessions(_cfg(tmp_path))


def test_duplicate_session_id_across_folders_is_rejected_unless_excluded(
    tmp_path: Path,
) -> None:
    for folder in ("folder-a", "folder-b"):
        sdir = tmp_path / folder
        _write_json(
            sdir / "manifest.json",
            {
                "protocolVersion": 1,
                "sessionId": "dup-session",
                "startedAtUtc": "2026-09-24T00:00:00Z",
                "participants": [],
                "chunks": [],
                "events": [],
            },
        )
        _write_json(
            sdir / "transcription" / "report.json",
            {"protocol_version": 1, "session_id": "dup-session", "state": "complete"},
        )
        _write_jsonl(
            sdir / "transcription" / "events.jsonl",
            [
                {
                    "protocolVersion": 1,
                    "type": "transcript",
                    "runId": "r1",
                    "sessionId": "dup-session",
                    "participantId": "p1",
                    "engine": "apple-speech",
                    "startUs": 1_000_000,
                    "endUs": 2_000_000,
                    "text": "Hello session 5.",
                    "isFinal": True,
                }
            ],
        )

    with pytest.raises(IngestError, match="duplicate sessionId"):
        discover_sessions(_cfg(tmp_path))

    ok = discover_sessions(_cfg(tmp_path, exclude_dirs=frozenset({"folder-b"})))
    assert len(ok.sessions) == 1
    assert ok.sessions[0].dir_name == "folder-a"


def test_obs_only_source_hash_and_parent_manifest_warnings(tmp_path: Path) -> None:
    sdir = tmp_path / "session-obs-only"
    _write_json(
        sdir / "manifest.json",
        {
            "protocolVersion": 1,
            "sessionId": "session-obs-only",
            "startedAtUtc": "2026-09-10T00:00:00Z",
            "endedAtUtc": "2026-09-10T02:00:00Z",
            "participants": [],
            "chunks": [],
            "events": [
                {
                    "type": "connection",
                    "sessionTimeUs": 1_500_000,
                    "detail": "Parent gateway disconnect",
                }
            ],
        },
    )
    obs_dir = sdir / "attachments" / "obs" / "obs-1"
    _write_json(
        sdir / "attachments" / "obs.json",
        {
            "id": "obs-1",
            "originalName": "rec.mkv",
            "relativeDirectory": "attachments/obs/obs-1",
            "state": "ready",
            "audioHash": "abc123",
        },
    )
    _write_json(
        obs_dir / "manifest.json",
        {
            "protocolVersion": 1,
            "sessionId": "obs-1",
            "startedAtUtc": "2026-09-10T00:00:00Z",
            "participants": [
                {
                    "participantId": "obs-mix",
                    "discordUserId": "unknown",
                    "displayName": "OBS mixed audio",
                }
            ],
            "chunks": [],
            "events": [],
        },
    )
    _write_json(
        obs_dir / "transcription" / "report.json",
        {"protocol_version": 1, "session_id": "obs-1", "state": "complete"},
    )
    _write_jsonl(
        obs_dir / "transcription" / "events.jsonl",
        [
            {
                "protocolVersion": 1,
                "type": "transcript",
                "runId": "r1",
                "sessionId": "obs-1",
                "participantId": "obs-mix",
                "engine": "apple-speech",
                "startUs": 1_000_000,
                "endUs": 2_000_000,
                "text": "OBS only line.",
                "isFinal": True,
            }
        ],
    )

    first = discover_sessions(_cfg(tmp_path))
    assert len(first.sessions) == 1
    sess = first.sessions[0]
    assert [w.warning_type for w in sess.warnings] == ["capture-connection", "recorder-unavailable"]
    first_hash = sess.source_hash

    _write_json(
        sdir / "manifest.json",
        {
            "protocolVersion": 1,
            "sessionId": "session-obs-only",
            "startedAtUtc": "2026-09-10T00:00:00Z",
            "endedAtUtc": "2026-09-10T02:05:00Z",
            "participants": [],
            "chunks": [],
            "events": [],
        },
    )
    second = discover_sessions(_cfg(tmp_path))
    assert second.sessions[0].source_hash != first_hash


def test_iso8601_fractional_seconds_timestamp_sorting(tmp_path: Path) -> None:
    sdir = tmp_path / "session-iso"
    _write_json(
        sdir / "manifest.json",
        {
            "protocolVersion": 1,
            "sessionId": "session-iso",
            "startedAtUtc": "2026-09-24T00:00:00Z",
            "participants": [
                {"participantId": "p1", "discordUserId": "1", "displayName": "Alex"}
            ],
            "chunks": [],
            "events": [],
        },
    )
    _write_json(
        sdir / "transcription" / "report.json",
        {"protocol_version": 1, "session_id": "session-iso", "state": "complete"},
    )
    _write_jsonl(
        sdir / "transcription" / "events.jsonl",
        [
            {
                "protocolVersion": 1,
                "type": "transcript",
                "runId": "r1",
                "sessionId": "session-iso",
                "participantId": "p1",
                "engine": "apple-speech",
                "startUs": 1_000_000,
                "endUs": 2_000_000,
                "text": "Hello.",
                "isFinal": True,
            }
        ],
    )
    # Lexicographically '.' < 'Z', so 04:01:00.500Z < 04:01:00Z as raw strings,
    # even though 04:01:00.500Z is chronologically newer.
    r_old = sdir / "summaries" / "extended" / "run-a"
    _write_json(
        r_old / "run.json",
        {
            "id": "run-a",
            "styleID": "player-recap",
            "styleName": "Player recap",
            "state": "completed",
            "createdAt": "2026-09-24T04:00:00Z",
            "completedAt": "2026-09-24T04:01:00Z",
        },
    )
    (r_old / "generated.md").write_text("Older whole-second summary", encoding="utf-8")

    r_new = sdir / "summaries" / "extended" / "run-b"
    _write_json(
        r_new / "run.json",
        {
            "id": "run-b",
            "styleID": "player-recap",
            "styleName": "Player recap",
            "state": "completed",
            "createdAt": "2026-09-24T04:00:00Z",
            "completedAt": "2026-09-24T04:01:00.500Z",
        },
    )
    (r_new / "generated.md").write_text("Newer fractional-second summary", encoding="utf-8")

    res = discover_sessions(_cfg(tmp_path))
    assert len(res.sessions) == 1
    assert res.sessions[0].summaries[0].markdown_text == "Newer fractional-second summary"
