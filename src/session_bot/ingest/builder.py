"""Deterministic SQLite + dual-FTS5 + SHA-256 manifest builder."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import sqlite3
from collections import Counter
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
    TranscriptLine,
    discover_sessions,
)
from session_bot.knowledge.schema import (
    AUDIENCE_PLAYER,
    DISALLOWED_PLAYER_STYLES,
    POLICY_VERSION,
    SCHEMA_DDL,
    SCHEMA_VERSION,
)

WINDOW_US = 75_000_000
STRIDE_US = 60_000_000
MAX_PASSAGE_CHARS = 3_500

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")


class BuildError(RuntimeError):
    """Raised when building the SQLite knowledge archive fails."""


@dataclass(frozen=True)
class BuildStats:
    out_path: Path
    manifest_path: Path
    sha256: str
    bytes_size: int
    campaign_id: str
    audience: str
    session_count: int
    earliest_session_num: int | None
    latest_session_num: int | None
    segment_count: int
    passage_count: int
    summary_section_count: int
    entity_count: int
    warning_count: int
    excluded_summary_styles: dict[str, int]
    skipped_session_count: int
    built_at_utc: str


def format_timestamp_us(us: int) -> str:
    """Format non-negative microseconds into HH:MM:SS."""
    total_seconds = max(0, us) // 1_000_000
    hours, rem = divmod(total_seconds, 3600)
    minutes, seconds = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def split_markdown_sections(markdown: str) -> list[tuple[str, str]]:
    """Split Markdown by ATX headings while respecting fenced code blocks."""
    sections: list[tuple[str, str]] = []
    current_heading = "Overview"
    current_lines: list[str] = []
    in_fence = False

    for line in markdown.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            current_lines.append(line)
            continue
        if not in_fence:
            m = _HEADING_RE.match(stripped)
            if m:
                body = "\n".join(current_lines).strip()
                if body:
                    sections.append((current_heading, body))
                current_heading = m.group(2).strip()
                current_lines = []
                continue
        current_lines.append(line)

    tail = "\n".join(current_lines).strip()
    if tail:
        sections.append((current_heading, tail))
    return sections


def build_passages(
    lines: list[tuple[int, int, int, str, str]],  # (seq, start_us, end_us, speaker_label, text)
    *,
    window_us: int = WINDOW_US,
    stride_us: int = STRIDE_US,
    max_chars: int = MAX_PASSAGE_CHARS,
) -> list[tuple[int, int, int, int, str]]:
    """Group ordered transcript segments into overlapping time/char-bounded passages.

    Returns list of (start_us, end_us, first_seq, last_seq, rendered_text).
    """
    if not lines:
        return []

    formatted = [
        (seq, start_us, end_us, f"[{format_timestamp_us(start_us)}] {speaker}: {text}")
        for seq, start_us, end_us, speaker, text in lines
    ]

    passages: list[tuple[int, int, int, int, str]] = []
    idx = 0
    total = len(formatted)
    while idx < total:
        win_start = formatted[idx][1]
        win_end_limit = win_start + window_us
        end_idx = idx
        char_count = 0
        chunk_lines: list[str] = []

        while end_idx < total:
            seq, s_us, e_us, rendered = formatted[end_idx]
            if end_idx > idx and s_us > win_end_limit:
                break
            added_len = len(rendered) + (1 if chunk_lines else 0)
            if chunk_lines and char_count + added_len > max_chars:
                break
            chunk_lines.append(rendered)
            char_count += added_len
            end_idx += 1

        first_seq = formatted[idx][0]
        last_seq = formatted[end_idx - 1][0]
        actual_end_us = max(item[2] for item in formatted[idx:end_idx])
        passages.append((win_start, actual_end_us, first_seq, last_seq, "\n".join(chunk_lines)))

        if end_idx >= total:
            break

        next_target_us = win_start + stride_us
        next_idx = idx + 1
        while next_idx < end_idx and formatted[next_idx][1] < next_target_us:
            next_idx += 1
        if next_idx <= idx:
            next_idx = idx + 1
        idx = next_idx

    return passages


def _session_prefix(session_num: int | None, session_id: str, duplicate_nums: set[int]) -> str:
    if session_num is not None and session_num not in duplicate_nums:
        return f"S{session_num}"
    short = hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:8]
    return f"SID-{short}"


def _resolved_sessions(
    discovered: tuple[DiscoveredSession, ...],
    overrides: OverridesConfig | None,
) -> list[DiscoveredSession]:
    out: list[DiscoveredSession] = []
    sess_overrides = overrides.sessions if overrides is not None else {}
    for sess in discovered:
        ov = sess_overrides.get(sess.session_id)
        if ov is not None and ov.exclude:
            continue
        if ov is not None:
            snum = ov.session_num if ov.session_num is not None else sess.session_num
            title = ov.title if ov.title is not None else sess.title
            if snum != sess.session_num or title != sess.title:
                sess = DiscoveredSession(
                    session_id=sess.session_id,
                    dir_name=sess.dir_name,
                    started_at_utc=sess.started_at_utc,
                    ended_at_utc=sess.ended_at_utc,
                    session_num=snum,
                    title=title,
                    participants=sess.participants,
                    transcript_lines=sess.transcript_lines,
                    has_transcript=sess.has_transcript,
                    has_obs=sess.has_obs,
                    warnings=sess.warnings,
                    summaries=sess.summaries,
                    excluded_summary_styles=sess.excluded_summary_styles,
                    recap_channel_id=sess.recap_channel_id,
                    recap_message_id=sess.recap_message_id,
                    source_hash=sess.source_hash,
                )
        out.append(sess)

    # Chronological backfill-safe sort: session_num when present, then started_at_utc.
    out.sort(
        key=lambda s: (
            s.session_num is None,
            s.session_num if s.session_num is not None else 0,
            s.started_at_utc,
            s.session_id,
        )
    )
    return out


def build_corpus(
    config: CampaignConfig,
    out_path: Path,
    *,
    overrides: OverridesConfig | None = None,
    overwrite: bool = False,
    built_at_utc: str | None = None,
) -> BuildStats:
    """Discover sessions read-only and write an immutable SQLite archive + .manifest.json."""
    if config.audience != AUDIENCE_PLAYER:
        raise BuildError(f"refusing non-player audience {config.audience!r}")
    for style in config.allowed_summary_styles:
        if style.lower() in DISALLOWED_PLAYER_STYLES:
            raise BuildError(f"disallowed style {style!r} in allowed_summary_styles")
    if out_path.exists() and not overwrite:
        raise BuildError(f"{out_path} already exists; pass overwrite=True or use a new path")

    extra_ov = overrides.sessions if overrides is not None else None
    discovery = discover_sessions(config, extra_session_overrides=extra_ov)
    sessions = _resolved_sessions(discovery.sessions, overrides)

    # Double-check player-audience isolation before writing a single SQLite byte.
    allowed_set = set(config.allowed_summary_styles)
    excluded_totals: Counter[str] = Counter()
    for sess in sessions:
        excluded_totals.update(sess.excluded_summary_styles)
        for art in sess.summaries:
            if art.style_id.lower() in DISALLOWED_PLAYER_STYLES or art.style_id not in allowed_set:
                raise BuildError(
                    f"audience violation: disallowed summary style {art.style_id!r} "
                    f"in {sess.session_id}"
                )

    num_counts = Counter(s.session_num for s in sessions if s.session_num is not None)
    duplicate_nums = {num for num, count in num_counts.items() if count > 1}

    now_utc = built_at_utc or dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    tmp_path = out_path.with_name(out_path.name + ".building")
    tmp_path.unlink(missing_ok=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    con = sqlite3.connect(tmp_path)
    try:
        con.execute("PRAGMA foreign_keys = ON")
        con.executescript(SCHEMA_DDL)
        counts = _populate(
            con,
            config=config,
            overrides=overrides,
            sessions=sessions,
            duplicate_nums=duplicate_nums,
            built_at_utc=now_utc,
        )
        con.commit()
        fk_violations = con.execute("PRAGMA foreign_key_check").fetchall()
        if fk_violations:
            raise BuildError(f"SQLite foreign key check failed: {fk_violations[0]}")
        con.execute("PRAGMA optimize")
        con.execute("VACUUM")
        check = con.execute("PRAGMA integrity_check").fetchone()
        if check != ("ok",):
            raise BuildError(f"SQLite integrity check failed: {check}")
        con.execute("PRAGMA journal_mode = DELETE")
    except Exception:
        con.close()
        tmp_path.unlink(missing_ok=True)
        raise
    else:
        con.close()

    sha256 = hashlib.sha256(tmp_path.read_bytes()).hexdigest()
    tmp_path.replace(out_path)
    bytes_size = out_path.stat().st_size

    nums = [s.session_num for s in sessions if s.session_num is not None]
    earliest_num = min(nums) if nums else None
    latest_num = max(nums) if nums else None

    manifest: dict[str, Any] = {
        "file": out_path.name,
        "sha256": sha256,
        "bytes": bytes_size,
        "schema_version": SCHEMA_VERSION,
        "policy_version": POLICY_VERSION,
        "campaign_id": config.campaign_id,
        "campaign_name": config.campaign_name,
        "audience": config.audience,
        "allowed_styles": list(config.allowed_summary_styles),
        "session_count": len(sessions),
        "earliest_session_num": earliest_num,
        "latest_session_num": latest_num,
        "built_at_utc": now_utc,
        "excluded_summary_styles": dict(sorted(excluded_totals.items())),
    }
    manifest_path = out_path.with_name(out_path.name + ".manifest.json")
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    return BuildStats(
        out_path=out_path,
        manifest_path=manifest_path,
        sha256=sha256,
        bytes_size=bytes_size,
        campaign_id=config.campaign_id,
        audience=config.audience,
        session_count=len(sessions),
        earliest_session_num=earliest_num,
        latest_session_num=latest_num,
        segment_count=counts["segments"],
        passage_count=counts["passages"],
        summary_section_count=counts["summary_sections"],
        entity_count=counts["entities"],
        warning_count=counts["warnings"],
        excluded_summary_styles=dict(sorted(excluded_totals.items())),
        skipped_session_count=len(discovery.skipped),
        built_at_utc=now_utc,
    )


def _populate(
    con: sqlite3.Connection,
    *,
    config: CampaignConfig,
    overrides: OverridesConfig | None,
    sessions: list[DiscoveredSession],
    duplicate_nums: set[int],
    built_at_utc: str,
) -> dict[str, int]:
    nums = [s.session_num for s in sessions if s.session_num is not None]
    earliest_num = min(nums) if nums else None
    latest_num = max(nums) if nums else None

    meta_rows = [
        ("schema_version", str(SCHEMA_VERSION)),
        ("policy_version", str(POLICY_VERSION)),
        ("campaign_id", config.campaign_id),
        ("campaign_name", config.campaign_name),
        ("audience", config.audience),
        ("allowed_styles_json", json.dumps(list(config.allowed_summary_styles))),
        ("session_count", str(len(sessions))),
        ("earliest_session_num", "" if earliest_num is None else str(earliest_num)),
        ("latest_session_num", "" if latest_num is None else str(latest_num)),
        ("built_at_utc", built_at_utc),
    ]
    con.executemany("INSERT INTO corpus_meta (key, value) VALUES (?, ?)", meta_rows)

    con.execute(
        """
        INSERT INTO campaign_snapshot (
            id, as_of_session_num, party_location, immediate_objective,
            active_threads_json, faction_standings_json,
            active_house_rules_json, outstanding_items_json
        ) VALUES (1, ?, '', '', '[]', '[]', '[]', '[]')
        """,
        (latest_num,),
    )

    segment_count = 0
    passage_count = 0
    summary_section_count = 0
    warning_count = 0

    pc_session_nums: dict[str, list[int]] = {}
    sess_overrides = overrides.sessions if overrides is not None else {}

    for cseq, sess in enumerate(sessions, start=1):
        prefix = _session_prefix(sess.session_num, sess.session_id, duplicate_nums)
        ov = sess_overrides.get(sess.session_id)
        stopping_point = ov.stopping_point if ov is not None else None
        capture_gap_count = sum(
            1
            for w in sess.warnings
            if w.warning_type.startswith("capture-")
            or w.warning_type in ("skipped", "trimmed-audio")
        )
        con.execute(
            """
            INSERT INTO sessions (
                session_id, session_num, chronological_seq, title,
                started_at_utc, ended_at_utc, has_transcript, has_obs,
                capture_gap_count, stopping_point, recap_channel_id,
                recap_message_id, source_hash
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sess.session_id,
                sess.session_num,
                cseq,
                sess.title,
                sess.started_at_utc,
                sess.ended_at_utc,
                1 if sess.has_transcript else 0,
                1 if sess.has_obs else 0,
                capture_gap_count,
                stopping_point,
                sess.recap_channel_id,
                sess.recap_message_id,
                sess.source_hash,
            ),
        )

        char_by_pid: dict[str, str] = {}
        for part in sess.participants:
            char_name = resolve_character_name(
                config.players,
                discord_user_id=part.discord_user_id,
                display_name=part.display_name,
                session_num=sess.session_num,
            )
            if char_name is not None:
                char_by_pid[part.participant_id] = char_name
                if sess.session_num is not None:
                    pc_session_nums.setdefault(char_name, []).append(sess.session_num)
            con.execute(
                """
                INSERT INTO participants (
                    session_id, participant_id, discord_user_id, display_name, character_name
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    sess.session_id,
                    part.participant_id,
                    part.discord_user_id,
                    part.display_name,
                    char_name,
                ),
            )

        # Group transcript lines by source_kind ("recorder" then "obs")
        by_kind: dict[str, list[TranscriptLine]] = {}
        for line in sess.transcript_lines:
            by_kind.setdefault(line.source_kind, []).append(line)

        global_seg_seq = 0
        global_passage_seq = 0
        for kind in ("recorder", "obs"):
            kind_lines = by_kind.get(kind, [])
            if not kind_lines:
                continue
            passage_inputs: list[tuple[int, int, int, str, str]] = []
            for line in kind_lines:
                global_seg_seq += 1
                seg_id = f"{prefix}-T{global_seg_seq:04d}"
                char = char_by_pid.get(line.participant_id)
                speaker_label = (
                    f"{line.speaker_label} ({char})"
                    if char is not None and line.source_kind == "recorder"
                    else line.speaker_label
                )
                con.execute(
                    """
                    INSERT INTO transcript_segments (
                        segment_id, session_id, source_kind, seq, start_us, end_us,
                        participant_id, speaker_label, text
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        seg_id,
                        sess.session_id,
                        line.source_kind,
                        global_seg_seq,
                        line.start_us,
                        line.end_us,
                        line.participant_id,
                        speaker_label,
                        line.text,
                    ),
                )
                segment_count += 1
                passage_inputs.append(
                    (global_seg_seq, line.start_us, line.end_us, speaker_label, line.text)
                )

            for start_us, end_us, first_seq, last_seq, ptext in build_passages(passage_inputs):
                global_passage_seq += 1
                pid = f"{prefix}-P{global_passage_seq:04d}"
                con.execute(
                    """
                    INSERT INTO transcript_passages (
                        passage_id, session_id, source_kind, start_us, end_us,
                        first_seq, last_seq, text
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (pid, sess.session_id, kind, start_us, end_us, first_seq, last_seq, ptext),
                )
                con.execute(
                    """
                    INSERT INTO passages_fts (passage_id, session_id, source_kind, text)
                    VALUES (?, ?, ?, ?)
                    """,
                    (pid, sess.session_id, kind, ptext),
                )
                passage_count += 1

        # Warnings
        for wseq, warn in enumerate(sess.warnings, start=1):
            wid = f"{prefix}-W{wseq:03d}"
            con.execute(
                """
                INSERT INTO source_warnings (
                    warning_id, session_id, source_kind, warning_type, detail, start_us, end_us
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    wid,
                    sess.session_id,
                    warn.source_kind,
                    warn.warning_type,
                    warn.detail,
                    warn.start_us,
                    warn.end_us,
                ),
            )
            warning_count += 1

        # Allowlisted summaries
        sum_seq = 0
        for art in sess.summaries:
            for heading, body in split_markdown_sections(art.markdown_text):
                sum_seq += 1
                sec_id = f"{prefix}-SUM-{sum_seq:02d}"
                con.execute(
                    """
                    INSERT INTO summary_sections (
                        section_id, session_id, style_id, style_name,
                        heading, body, is_edited, seq
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        sec_id,
                        sess.session_id,
                        art.style_id,
                        art.style_name,
                        heading,
                        body,
                        1 if art.is_edited else 0,
                        sum_seq,
                    ),
                )
                con.execute(
                    """
                    INSERT INTO summaries_fts (section_id, session_id, style_id, heading, body)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (sec_id, sess.session_id, art.style_id, heading, body),
                )
                summary_section_count += 1

    # Seed entities & aliases from campaign.toml [[players]] and overrides.toml [[entities]]
    entities_map: dict[str, tuple[str, str, str, int | None, int | None]] = {}
    aliases_set: dict[str, set[tuple[str, str]]] = {}

    for pm in config.players:
        eid = f"pc-{slugify_id(pm.character_name)}"
        seen_nums = pc_session_nums.get(pm.character_name, [])
        first_num = min(seen_nums) if seen_nums else pm.from_session
        last_num = max(seen_nums) if seen_nums else pm.to_session
        desc = f"Player character ({pm.display_name})" if pm.display_name else "Player character"
        entities_map[eid] = ("pc", pm.character_name, desc, first_num, last_num)
        bucket = aliases_set.setdefault(eid, set())
        if pm.display_name:
            bucket.add((pm.display_name, "player_name"))
        for alias in pm.aliases:
            bucket.add((alias, "spelling"))

    if overrides is not None:
        for ent in overrides.entities:
            existing = entities_map.get(ent.entity_id)
            first_num = (
                ent.first_session_num
                if ent.first_session_num is not None
                else (existing[3] if existing else None)
            )
            last_num = (
                ent.last_session_num
                if ent.last_session_num is not None
                else (existing[4] if existing else None)
            )
            desc = ent.short_description or (existing[2] if existing else "")
            entities_map[ent.entity_id] = (
                ent.kind,
                ent.canonical_name,
                desc,
                first_num,
                last_num,
            )
            bucket = aliases_set.setdefault(ent.entity_id, set())
            for al in ent.aliases:
                bucket.add((al.alias, al.alias_kind))

    for eid in sorted(entities_map):
        kind, canonical_name, desc, first_num, last_num = entities_map[eid]
        con.execute(
            """
            INSERT INTO entities (
                entity_id, kind, canonical_name, short_description,
                first_session_num, last_session_num
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (eid, kind, canonical_name, desc, first_num, last_num),
        )
        alias_pairs = sorted(aliases_set.get(eid, set()))
        for alias, alias_kind in alias_pairs:
            con.execute(
                "INSERT INTO entity_aliases (entity_id, alias, alias_kind) VALUES (?, ?, ?)",
                (eid, alias, alias_kind),
            )
        joined_aliases = " | ".join(alias for alias, _ in alias_pairs)
        con.execute(
            """
            INSERT INTO entities_fts (entity_id, canonical_name, aliases, short_description)
            VALUES (?, ?, ?, ?)
            """,
            (eid, canonical_name, joined_aliases, desc),
        )

    return {
        "segments": segment_count,
        "passages": passage_count,
        "summary_sections": summary_section_count,
        "entities": len(entities_map),
        "warnings": warning_count,
    }
