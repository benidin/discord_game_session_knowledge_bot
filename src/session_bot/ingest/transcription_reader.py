"""Strictly read-only reader for discord_rpg_transcription session folders."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from session_bot.ingest.overrides import CampaignConfig, SessionOverride
from session_bot.knowledge.schema import DISALLOWED_PLAYER_STYLES

DETECTION_WINDOW_US = 20 * 60 * 1_000_000
REPORTABLE_TRAILING_TRIM_US = 250_000

_DIGIT_SESSION_RE = re.compile(r"\bsession(?:\s+number)?\s*#?\s*(\d{1,3})\b", re.IGNORECASE)
_WORD_VALUES: dict[str, int] = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
}
_WORD_SESSION_RE = re.compile(
    r"\bsession(?:\s+number)?\s+"
    r"(one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|"
    r"twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)"
    r"(?:[- ](one|two|three|four|five|six|seven|eight|nine))?\b",
    re.IGNORECASE,
)


class IngestError(RuntimeError):
    """Raised when a session folder is malformed, ambiguous, or unsafe to read."""


@dataclass(frozen=True)
class ParticipantInfo:
    participant_id: str
    discord_user_id: str
    display_name: str


@dataclass(frozen=True)
class TranscriptLine:
    source_kind: str  # "recorder" or "obs"
    seq: int
    start_us: int
    end_us: int
    participant_id: str
    speaker_label: str
    text: str


@dataclass(frozen=True)
class SourceWarning:
    source_kind: str
    warning_type: str
    detail: str
    start_us: int | None = None
    end_us: int | None = None


@dataclass(frozen=True)
class SummaryArtifact:
    style_id: str
    style_name: str
    run_id: str
    run_dir_name: str
    is_edited: bool
    markdown_text: str
    created_at: str
    completed_at: str
    recap_channel_id: str | None = None
    recap_message_id: str | None = None
    recap_completed_at: str | None = None


@dataclass(frozen=True)
class DiscoveredSession:
    session_id: str
    dir_name: str
    started_at_utc: str
    ended_at_utc: str | None
    session_num: int | None
    title: str | None
    participants: tuple[ParticipantInfo, ...]
    transcript_lines: tuple[TranscriptLine, ...]
    has_transcript: bool
    has_obs: bool
    warnings: tuple[SourceWarning, ...]
    summaries: tuple[SummaryArtifact, ...]
    excluded_summary_styles: dict[str, int]
    recap_channel_id: str | None
    recap_message_id: str | None
    source_hash: str


@dataclass(frozen=True)
class SkippedSession:
    dir_name: str
    session_id: str | None
    reason: str


@dataclass(frozen=True)
class CaptureDiscoveryResult:
    sessions: tuple[DiscoveredSession, ...]
    skipped: tuple[SkippedSession, ...]


def detect_session_number(lines: list[TranscriptLine] | tuple[TranscriptLine, ...]) -> int | None:
    """Detect an explicitly spoken session number in the first 20 minutes of transcript."""
    opening = sorted(
        (line for line in lines if 0 <= line.start_us < DETECTION_WINDOW_US),
        key=lambda item: (item.start_us, item.seq),
    )
    for line in opening:
        matches: list[tuple[int, int]] = []
        for match in _DIGIT_SESSION_RE.finditer(line.text):
            value = int(match.group(1))
            if value > 0:
                matches.append((match.start(), value))
        for match in _WORD_SESSION_RE.finditer(line.text):
            first = _WORD_VALUES.get(match.group(1).lower())
            if first is None:
                continue
            value = first
            if first >= 20 and match.group(2) is not None:
                second = _WORD_VALUES.get(match.group(2).lower())
                if second is not None:
                    value += second
            matches.append((match.start(), value))
        if matches:
            matches.sort(key=lambda pair: pair[0])
            return matches[0][1]
    return None


def _read_json(path: Path, label: str) -> Any:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise IngestError(f"cannot read {label} ({path}): {exc}") from None
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise IngestError(f"malformed JSON in {label} ({path}): {exc}") from None


def _is_coverage_warning(event: dict[str, Any]) -> bool:
    etype = event.get("type")
    detail = str(event.get("detail") or "")
    return etype == "warning" or (etype == "connection" and "disconnect" in detail.lower())


def _parse_participants(manifest: dict[str, Any]) -> list[ParticipantInfo]:
    raw_list = manifest.get("participants")
    if not isinstance(raw_list, list):
        raise IngestError("manifest.participants must be a list")
    out: list[ParticipantInfo] = []
    for item in raw_list:
        if not isinstance(item, dict):
            raise IngestError("manifest.participants entry must be an object")
        pid = item.get("participantId")
        if not isinstance(pid, str) or not pid:
            raise IngestError("manifest participant missing participantId")
        uid = item.get("discordUserId")
        dname = item.get("displayName")
        out.append(
            ParticipantInfo(
                participant_id=pid,
                discord_user_id=uid if isinstance(uid, str) else "",
                display_name=dname if isinstance(dname, str) and dname else pid,
            )
        )
    return out


def _parse_events_jsonl(
    events_path: Path,
    *,
    source_kind: str,
    active_runs: set[str] | None,
    display_names: dict[str, str],
    override_speaker_label: str | None = None,
) -> tuple[list[TranscriptLine], list[SourceWarning]]:
    try:
        raw_text = events_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise IngestError(f"cannot read transcript events ({events_path}): {exc}") from None

    raw_segments: list[tuple[int, int, int, str, str]] = []  # (orig_idx, start, end, pid, text)
    warnings: list[SourceWarning] = []
    seen: set[tuple[str, int, int, str]] = set()

    for line_no, raw_line in enumerate(raw_text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped:
            continue
        try:
            ev = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise IngestError(f"malformed JSONL in {events_path} line {line_no}: {exc}") from None
        if not isinstance(ev, dict):
            raise IngestError(f"expected JSON object in {events_path} line {line_no}")

        etype = ev.get("type")
        if etype == "transcript":
            if ev.get("isFinal") is False:
                continue
            start_us = ev.get("startUs")
            end_us = ev.get("endUs")
            text = ev.get("text")
            pid = ev.get("participantId")
            run_id = ev.get("runId")
            if (
                type(start_us) is not int
                or type(end_us) is not int
                or not isinstance(text, str)
                or not isinstance(pid, str)
                or not isinstance(run_id, str)
            ):
                continue
            if active_runs is not None and run_id not in active_runs:
                continue
            clean_text = text.strip()
            if not clean_text:
                continue
            identity = (pid, start_us, end_us, clean_text)
            if identity in seen:
                continue
            seen.add(identity)
            raw_segments.append((line_no, start_us, end_us, pid, clean_text))
        elif etype in ("skipped", "warning"):
            detail = ev.get("detail")
            start_us = ev.get("startUs")
            end_us = ev.get("endUs")
            warnings.append(
                SourceWarning(
                    source_kind=source_kind,
                    warning_type=str(etype),
                    detail=detail if isinstance(detail, str) and detail else "No detail recorded.",
                    start_us=start_us if type(start_us) is int else None,
                    end_us=end_us if type(end_us) is int else None,
                )
            )
        elif etype == "diagnostic":
            detail = ev.get("detail")
            start_us = ev.get("startUs")
            end_us = ev.get("endUs")
            if (
                isinstance(detail, str)
                and "edge=trailing" in detail
                and type(start_us) is int
                and type(end_us) is int
                and end_us - start_us >= REPORTABLE_TRAILING_TRIM_US
            ):
                ms = (end_us - start_us) // 1_000
                warnings.append(
                    SourceWarning(
                        source_kind=source_kind,
                        warning_type="trimmed-audio",
                        detail=(
                            f"{ms} ms of audio was cut at the end of a speaking burst because "
                            f"it overlapped the speaker's next burst ({detail})."
                        ),
                        start_us=start_us,
                        end_us=end_us,
                    )
                )

    raw_segments.sort(key=lambda item: (item[1], item[0]))
    lines: list[TranscriptLine] = []
    for seq, (_, start_us, end_us, pid, clean_text) in enumerate(raw_segments, start=1):
        speaker = override_speaker_label or display_names.get(pid) or pid
        lines.append(
            TranscriptLine(
                source_kind=source_kind,
                seq=seq,
                start_us=start_us,
                end_us=end_us,
                participant_id=pid,
                speaker_label=speaker,
                text=clean_text,
            )
        )
    return lines, warnings


def _parse_iso_utc(raw: str | None) -> dt.datetime:
    if not raw:
        return dt.datetime.min.replace(tzinfo=dt.UTC)
    try:
        parsed = dt.datetime.fromisoformat(raw)
    except ValueError:
        return dt.datetime.min.replace(tzinfo=dt.UTC)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=dt.UTC)
    return parsed.astimezone(dt.UTC)


def _extract_manifest_warnings(
    manifest: dict[str, Any],
    *,
    source_kind: str,
) -> list[SourceWarning]:
    warnings: list[SourceWarning] = []
    raw_events = manifest.get("events")
    if isinstance(raw_events, list):
        for ev in raw_events:
            if isinstance(ev, dict) and _is_coverage_warning(ev):
                stime = ev.get("sessionTimeUs")
                warnings.append(
                    SourceWarning(
                        source_kind=source_kind,
                        warning_type=f"capture-{ev.get('type')}",
                        detail=str(ev.get("detail") or ""),
                        start_us=stime if type(stime) is int else None,
                        end_us=stime if type(stime) is int else None,
                    )
                )
    return warnings


def _merge_session_override(
    base: SessionOverride | None,
    extra: SessionOverride | None,
) -> SessionOverride | None:
    if base is None:
        return extra
    if extra is None:
        return base
    return SessionOverride(
        session_id=base.session_id,
        session_num=extra.session_num if extra.session_num is not None else base.session_num,
        title=extra.title if extra.title is not None else base.title,
        exclude=base.exclude or extra.exclude,
        stopping_point=(
            extra.stopping_point if extra.stopping_point is not None else base.stopping_point
        ),
    )


def _read_source_transcript(
    source_dir: Path,
    *,
    source_kind: str,
    allow_partial: bool,
    override_speaker_label: str | None = None,
) -> (
    tuple[
        dict[str, Any],
        list[ParticipantInfo],
        list[TranscriptLine],
        list[SourceWarning],
        bool,
        list[Path],
    ]
    | None
):
    """Read manifest + transcription files from a session or OBS directory."""
    manifest_path = source_dir / "manifest.json"
    report_path = source_dir / "transcription" / "report.json"
    events_path = source_dir / "transcription" / "events.jsonl"
    jobs_path = source_dir / "transcription" / "jobs.json"

    if not manifest_path.is_file() or not report_path.is_file() or not events_path.is_file():
        return None

    manifest = _read_json(manifest_path, "manifest.json")
    if not isinstance(manifest, dict):
        raise IngestError(f"manifest.json in {source_dir} must be a JSON object")
    session_id = manifest.get("sessionId")
    if not isinstance(session_id, str) or not session_id:
        raise IngestError(f"manifest.json in {source_dir} missing sessionId")

    report = _read_json(report_path, "transcription/report.json")
    if not isinstance(report, dict):
        raise IngestError(f"report.json in {source_dir} must be a JSON object")
    report_state = report.get("state")
    partial = report_state != "complete"
    if partial and not (allow_partial and report_state in ("incomplete", "interrupted")):
        return None
    if partial and not jobs_path.is_file():
        return None

    participants = _parse_participants(manifest)
    display_names = {p.participant_id: p.display_name for p in participants}

    active_runs: set[str] | None = None
    completed_participants: set[str] = set()
    job_participants: set[str] = set()
    hashed_files: list[Path] = [manifest_path, report_path, events_path]

    if jobs_path.is_file():
        hashed_files.append(jobs_path)
        jobs_obj = _read_json(jobs_path, "transcription/jobs.json")
        if not isinstance(jobs_obj, dict):
            raise IngestError(f"jobs.json in {source_dir} must be a JSON object")
        if jobs_obj.get("session_id") != session_id:
            raise IngestError(
                f"jobs.json session_id {jobs_obj.get('session_id')!r} != manifest {session_id!r}"
            )
        jobs_list = jobs_obj.get("jobs")
        if not isinstance(jobs_list, list):
            raise IngestError(f"jobs.json jobs in {source_dir} must be a list")
        completed_runs: set[str] = set()
        for job in jobs_list:
            if not isinstance(job, dict):
                continue
            pid = job.get("participant_id")
            if isinstance(pid, str):
                job_participants.add(pid)
            if job.get("state") == "complete" and job.get("session_id") == session_id:
                run_id = job.get("run_id")
                if isinstance(run_id, str):
                    completed_runs.add(run_id)
                if isinstance(pid, str):
                    completed_participants.add(pid)
        active_runs = completed_runs

    warnings = _extract_manifest_warnings(manifest, source_kind=source_kind)

    lines, line_warnings = _parse_events_jsonl(
        events_path,
        source_kind=source_kind,
        active_runs=active_runs,
        display_names=display_names,
        override_speaker_label=override_speaker_label,
    )
    warnings.extend(line_warnings)

    if not lines:
        return None

    if partial:
        missing = [
            p.display_name
            for p in participants
            if p.participant_id in job_participants
            and p.participant_id not in completed_participants
        ]
        warnings.insert(
            0,
            SourceWarning(
                source_kind=source_kind,
                warning_type="recorder-partial",
                detail=(
                    f"Recorder transcript is partial ({report_state}): "
                    f"{len(job_participants) - len(missing)} of {len(job_participants)} "
                    f"speakers transcribed. Missing: {', '.join(missing) or 'unknown'}."
                ),
            ),
        )

    return manifest, participants, lines, warnings, partial, hashed_files


def _resolve_obs_dir(session_dir: Path, relative_dir: str) -> Path:
    obs_root = (session_dir / "attachments" / "obs").resolve()
    target = (session_dir / relative_dir).resolve()
    if not target.is_relative_to(obs_root) or target == obs_root:
        raise IngestError(
            f"OBS relativeDirectory {relative_dir!r} escapes attachments/obs in {session_dir.name}"
        )
    return target


def _read_discord_post(run_dir: Path) -> tuple[str | None, str | None, str | None, Path | None]:
    posts_path = run_dir / "discord-posts.json"
    if not posts_path.is_file():
        return None, None, None, None
    records = _read_json(posts_path, "discord-posts.json")
    if not isinstance(records, list):
        raise IngestError(f"discord-posts.json in {run_dir} must be a JSON array")
    completed: list[tuple[str, str, str]] = []
    for rec in records:
        if not isinstance(rec, dict):
            continue
        channel_id = rec.get("channelID")
        message_ids = rec.get("messageIDs")
        planned = rec.get("plannedMessages")
        completed_at = rec.get("completedAt")
        started_at = rec.get("startedAt")
        if not isinstance(channel_id, str) or not channel_id:
            continue
        if not isinstance(message_ids, list) or not message_ids:
            continue
        first_msg = message_ids[0]
        if not isinstance(first_msg, str) or not first_msg:
            continue
        is_complete = completed_at is not None or (
            type(planned) is int and len(message_ids) >= planned
        )
        if not is_complete:
            continue
        ts = str(completed_at or started_at or "")
        completed.append((ts, channel_id, first_msg))
    if not completed:
        return None, None, None, posts_path
    completed.sort(key=lambda item: _parse_iso_utc(item[0]), reverse=True)
    ts, channel_id, msg_id = completed[0]
    return channel_id, msg_id, ts, posts_path


def _read_summaries(
    session_dir: Path,
    allowed_styles: tuple[str, ...],
) -> tuple[list[SummaryArtifact], dict[str, int], list[Path]]:
    """Read only completed summaries whose styleID is explicitly allowlisted."""
    extended_dir = session_dir / "summaries" / "extended"
    if not extended_dir.is_dir():
        return [], {}, []

    allowed_set = set(allowed_styles)
    best_by_style: dict[str, tuple[tuple[dt.datetime, str], SummaryArtifact, list[Path]]] = {}
    excluded_counts: dict[str, int] = {}

    for run_dir in sorted(extended_dir.iterdir(), key=lambda p: p.name):
        if not run_dir.is_dir() or not run_dir.name.startswith("run-"):
            continue
        run_json_path = run_dir / "run.json"
        if not run_json_path.is_file():
            continue
        run = _read_json(run_json_path, "run.json")
        if not isinstance(run, dict):
            raise IngestError(f"run.json in {run_dir} must be a JSON object")
        if run.get("state") != "completed":
            continue

        raw_style_id = run.get("styleID")
        style_id = (
            raw_style_id.strip()
            if isinstance(raw_style_id, str) and raw_style_id.strip()
            else "deep-session-notes"
        )
        # Strict audience gate: never read or retain markdown for non-allowlisted styles.
        if style_id.lower() in DISALLOWED_PLAYER_STYLES or style_id not in allowed_set:
            excluded_counts[style_id] = excluded_counts.get(style_id, 0) + 1
            continue

        edited_path = run_dir / "edited.md"
        generated_path = run_dir / "generated.md"
        chosen_path: Path | None = None
        is_edited = False
        markdown_text = ""

        if edited_path.is_file():
            text = edited_path.read_text(encoding="utf-8")
            if text.strip():
                chosen_path = edited_path
                is_edited = True
                markdown_text = text.strip()
        if chosen_path is None and generated_path.is_file():
            text = generated_path.read_text(encoding="utf-8")
            if text.strip():
                chosen_path = generated_path
                is_edited = False
                markdown_text = text.strip()
        if chosen_path is None:
            continue

        raw_style_name = run.get("styleName")
        style_name = (
            raw_style_name.strip()
            if isinstance(raw_style_name, str) and raw_style_name.strip()
            else style_id
        )
        run_id = str(run.get("id") or run_dir.name)
        created_at = str(run.get("createdAt") or "")
        completed_at = str(run.get("completedAt") or "")
        channel_id, msg_id, post_ts, posts_path = _read_discord_post(run_dir)

        artifact = SummaryArtifact(
            style_id=style_id,
            style_name=style_name,
            run_id=run_id,
            run_dir_name=run_dir.name,
            is_edited=is_edited,
            markdown_text=markdown_text,
            created_at=created_at,
            completed_at=completed_at,
            recap_channel_id=channel_id,
            recap_message_id=msg_id,
            recap_completed_at=post_ts,
        )
        files = [run_json_path, chosen_path]
        if posts_path is not None:
            files.append(posts_path)
        sort_key = (_parse_iso_utc(completed_at or created_at), run_dir.name)
        existing = best_by_style.get(style_id)
        if existing is None or sort_key > existing[0]:
            best_by_style[style_id] = (sort_key, artifact, files)

    selected: list[SummaryArtifact] = []
    hashed_files: list[Path] = []
    for style_id in allowed_styles:
        entry = best_by_style.get(style_id)
        if entry is not None:
            selected.append(entry[1])
            hashed_files.extend(entry[2])
    return selected, excluded_counts, hashed_files


def _compute_source_hash(paths: list[Path], *, extra_markers: list[str] | None = None) -> str:
    digest = hashlib.sha256()
    for path in paths:
        digest.update(path.name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    for marker in extra_markers or []:
        digest.update(marker.encode("utf-8"))
        digest.update(b"\0")
    return digest.hexdigest()


def _select_recap_link(summaries: list[SummaryArtifact]) -> tuple[str | None, str | None]:
    with_posts = [s for s in summaries if s.recap_channel_id and s.recap_message_id]
    if not with_posts:
        return None, None
    recaps = [s for s in with_posts if "recap" in s.style_id.lower()]
    pool = recaps or with_posts
    pool.sort(key=lambda s: (_parse_iso_utc(s.recap_completed_at), s.style_id), reverse=True)
    return pool[0].recap_channel_id, pool[0].recap_message_id


def discover_sessions(
    config: CampaignConfig,
    *,
    extra_session_overrides: dict[str, SessionOverride] | None = None,
) -> CaptureDiscoveryResult:
    """Discover and read all ready, player-eligible sessions under config.capture_root."""
    capture_root = config.capture_root
    if not capture_root.is_dir():
        raise IngestError(f"capture_root does not exist or is not a directory: {capture_root}")

    sessions: list[DiscoveredSession] = []
    skipped: list[SkippedSession] = []
    seen_session_ids: dict[str, str] = {}

    for entry in sorted(capture_root.iterdir(), key=lambda p: p.name):
        if entry.name.startswith(".") or not entry.is_dir():
            continue
        manifest_path = entry / "manifest.json"
        if not manifest_path.is_file():
            continue
        if entry.name in config.exclude_directories:
            skipped.append(
                SkippedSession(
                    dir_name=entry.name,
                    session_id=None,
                    reason="excluded by exclude_directories",
                )
            )
            continue

        manifest = _read_json(manifest_path, f"{entry.name}/manifest.json")
        if not isinstance(manifest, dict):
            raise IngestError(f"{entry.name}/manifest.json must be a JSON object")
        session_id = manifest.get("sessionId")
        if not isinstance(session_id, str) or not session_id:
            raise IngestError(f"{entry.name}/manifest.json missing sessionId")

        if session_id in seen_session_ids:
            other = seen_session_ids[session_id]
            raise IngestError(
                f"duplicate sessionId {session_id!r} in directories {other!r} and {entry.name!r}; "
                "exclude the unwanted folder via exclude_directories in campaign.toml"
            )

        override = _merge_session_override(
            config.session_overrides.get(session_id),
            (extra_session_overrides or {}).get(session_id),
        )
        if override is not None and override.exclude:
            skipped.append(
                SkippedSession(
                    dir_name=entry.name,
                    session_id=session_id,
                    reason="excluded by session_overrides",
                )
            )
            continue

        obs_json_path = entry / "attachments" / "obs.json"
        obs_ready_dir: Path | None = None
        obs_audio_hash: str | None = None
        extra_hash_files: list[Path] = []
        if obs_json_path.is_file():
            obs_obj = _read_json(obs_json_path, f"{entry.name}/attachments/obs.json")
            if not isinstance(obs_obj, dict):
                raise IngestError(f"{entry.name}/attachments/obs.json must be a JSON object")
            rel_dir = obs_obj.get("relativeDirectory")
            if not isinstance(rel_dir, str) or not rel_dir:
                raise IngestError(f"{entry.name}/attachments/obs.json missing relativeDirectory")
            resolved_obs = _resolve_obs_dir(entry, rel_dir)
            if obs_obj.get("state") == "ready":
                obs_ready_dir = resolved_obs
                raw_ah = obs_obj.get("audioHash")
                obs_audio_hash = raw_ah if isinstance(raw_ah, str) else None
                extra_hash_files.append(obs_json_path)

        primary = _read_source_transcript(
            entry,
            source_kind="recorder",
            allow_partial=(obs_ready_dir is not None),
        )
        obs_data = (
            _read_source_transcript(
                obs_ready_dir,
                source_kind="obs",
                allow_partial=False,
                override_speaker_label="Unknown (OBS)",
            )
            if obs_ready_dir is not None
            else None
        )

        if primary is None and obs_data is None:
            skipped.append(
                SkippedSession(
                    dir_name=entry.name,
                    session_id=session_id,
                    reason="no completed recorder or ready OBS transcript",
                )
            )
            continue

        seen_session_ids[session_id] = entry.name

        participants = _parse_participants(manifest)
        started_at_utc = str(manifest.get("startedAtUtc") or "")
        if not started_at_utc:
            raise IngestError(f"{entry.name}/manifest.json missing startedAtUtc")
        ended_raw = manifest.get("endedAtUtc")
        ended_at_utc = str(ended_raw) if isinstance(ended_raw, str) and ended_raw else None

        all_lines: list[TranscriptLine] = []
        all_warnings: list[SourceWarning] = []
        hashed_files: list[Path] = []

        if primary is not None:
            _, _, p_lines, p_warnings, _, p_files = primary
            all_lines.extend(p_lines)
            all_warnings.extend(p_warnings)
            hashed_files.extend(p_files)
        if obs_data is not None:
            _, _, o_lines, o_warnings, _, o_files = obs_data
            if primary is None:
                hashed_files.append(entry / "manifest.json")
                all_warnings.extend(_extract_manifest_warnings(manifest, source_kind="recorder"))
                all_warnings.append(
                    SourceWarning(
                        source_kind="obs",
                        warning_type="recorder-unavailable",
                        detail=(
                            "Recorder transcript unavailable; using OBS mixed audio only "
                            "(speaker attribution unknown)."
                        ),
                    )
                )
            all_lines.extend(o_lines)
            all_warnings.extend(o_warnings)
            hashed_files.extend(extra_hash_files)
            hashed_files.extend(o_files)

        summaries, excluded_styles, sum_files = _read_summaries(
            entry, config.allowed_summary_styles
        )
        hashed_files.extend(sum_files)
        recap_channel_id, recap_message_id = _select_recap_link(summaries)

        detected_num = detect_session_number(
            [line for line in all_lines if line.source_kind == "recorder"] or all_lines
        )
        session_num = (
            override.session_num
            if override is not None and override.session_num is not None
            else detected_num
        )
        title = override.title if override is not None and override.title is not None else None

        source_hash = _compute_source_hash(
            hashed_files,
            extra_markers=[obs_audio_hash] if obs_audio_hash else None,
        )

        sessions.append(
            DiscoveredSession(
                session_id=session_id,
                dir_name=entry.name,
                started_at_utc=started_at_utc,
                ended_at_utc=ended_at_utc,
                session_num=session_num,
                title=title,
                participants=tuple(participants),
                transcript_lines=tuple(all_lines),
                has_transcript=(primary is not None),
                has_obs=(obs_data is not None),
                warnings=tuple(all_warnings),
                summaries=tuple(summaries),
                excluded_summary_styles=excluded_styles,
                recap_channel_id=recap_channel_id,
                recap_message_id=recap_message_id,
                source_hash=source_hash,
            )
        )

    return CaptureDiscoveryResult(sessions=tuple(sessions), skipped=tuple(skipped))
