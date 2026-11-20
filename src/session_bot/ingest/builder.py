"""Deterministic SQLite + dual-FTS5 + SHA-256 manifest builder."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import sqlite3
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from session_bot.ingest.extractor import (
    SessionExtraction,
    load_sidecars_from_dir,
    warning_overlaps_range,
)
from session_bot.ingest.overrides import (
    CampaignConfig,
    EntityOverride,
    OverridesConfig,
    resolve_character_names,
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
    session_prefix,
)
from session_bot.knowledge.schema import format_timestamp_us as format_timestamp_us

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
    scene_count: int = 0
    event_count: int = 0
    table_ruling_count: int = 0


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
    return session_prefix(session_num, session_id, duplicate_nums)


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
    extracted_dir: Path | None = None,
    sidecars: Mapping[str, SessionExtraction] | None = None,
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

    loaded_sidecars: dict[str, SessionExtraction] = {}
    if sidecars is not None:
        loaded_sidecars = dict(sidecars)
    elif extracted_dir is not None:
        loaded_sidecars = load_sidecars_from_dir(extracted_dir)
    for sid, ext in loaded_sidecars.items():
        if ext.campaign_id != config.campaign_id:
            raise BuildError(
                f"sidecar for {sid} belongs to campaign {ext.campaign_id!r}, "
                f"expected {config.campaign_id!r}"
            )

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
            sidecars=loaded_sidecars,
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
        scene_count=counts["scenes"],
        event_count=counts["events"],
        table_ruling_count=counts["table_rulings"],
    )


def _merge_session_num_range(
    cur_first: int | None,
    cur_last: int | None,
    session_num: int | None,
) -> tuple[int | None, int | None]:
    if session_num is None:
        return cur_first, cur_last
    nxt_first = session_num if cur_first is None else min(cur_first, session_num)
    nxt_last = session_num if cur_last is None else max(cur_last, session_num)
    return nxt_first, nxt_last


def _resolve_sidecar_segment_id(
    raw_sid: str,
    *,
    session_id: str,
    valid_seg_ids: set[str],
    seg_by_suffix: dict[str, tuple[str, int, int, str]],
) -> tuple[str, int, int, str]:
    """Resolve a sidecar segment ID against the built session segments, supporting pins."""
    if raw_sid in valid_seg_ids:
        suffix = raw_sid.rsplit("-", 1)[-1]
        if suffix in seg_by_suffix:
            return seg_by_suffix[suffix]
    if "-" in raw_sid:
        suffix = raw_sid.rsplit("-", 1)[-1]
        if suffix.startswith("T") and suffix[1:].isdigit() and suffix in seg_by_suffix:
            return seg_by_suffix[suffix]
    raise BuildError(f"sidecar for {session_id} cites unknown segment_id {raw_sid!r}")


def _populate(
    con: sqlite3.Connection,
    *,
    config: CampaignConfig,
    overrides: OverridesConfig | None,
    sidecars: Mapping[str, SessionExtraction],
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
    session_prefixes: dict[str, str] = {}
    session_seg_lookup: dict[str, tuple[set[str], dict[str, tuple[str, int, int, str]]]] = {}

    for cseq, sess in enumerate(sessions, start=1):
        prefix = _session_prefix(sess.session_num, sess.session_id, duplicate_nums)
        session_prefixes[sess.session_id] = prefix
        ov = sess_overrides.get(sess.session_id)
        ext = sidecars.get(sess.session_id)
        stopping_point = (
            ov.stopping_point
            if ov is not None and ov.stopping_point is not None
            else (ext.stopping_point if ext is not None and ext.stopping_point else None)
        )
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
            char_names = resolve_character_names(
                config.players,
                discord_user_id=part.discord_user_id,
                display_name=part.display_name,
                session_num=sess.session_num,
            )
            char_name = " / ".join(char_names) if char_names else None
            if char_name is not None:
                char_by_pid[part.participant_id] = char_name
                if sess.session_num is not None:
                    for individual_char in char_names:
                        pc_session_nums.setdefault(individual_char, []).append(sess.session_num)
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

        valid_seg_ids: set[str] = set()
        seg_by_suffix: dict[str, tuple[str, int, int, str]] = {}
        global_seg_seq = 0
        global_passage_seq = 0
        for kind in ("recorder", "obs"):
            kind_lines = by_kind.get(kind, [])
            if not kind_lines:
                continue
            passage_inputs: list[tuple[int, int, int, str, str]] = []
            for line in kind_lines:
                global_seg_seq += 1
                suffix = f"T{global_seg_seq:04d}"
                seg_id = f"{prefix}-{suffix}"
                valid_seg_ids.add(seg_id)
                seg_by_suffix[suffix] = (seg_id, line.start_us, line.end_us, line.source_kind)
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

        session_seg_lookup[sess.session_id] = (valid_seg_ids, seg_by_suffix)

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

    # Seed & merge entities: campaign.toml [[players]], overrides.toml [[entities]], and sidecars.
    entities_map: dict[str, tuple[str, str, str, int | None, int | None]] = {}
    aliases_set: dict[str, set[tuple[str, str]]] = {}
    pc_lookup: dict[str, str] = {}
    name_kind_lookup: dict[tuple[str, str], str] = {}
    replaces_lookup: dict[str, str] = {}
    override_by_id: dict[str, EntityOverride] = {}

    display_name_eids: dict[str, set[str]] = {}
    for pm in config.players:
        eid = f"pc-{slugify_id(pm.character_name)}"
        seen_nums = pc_session_nums.get(pm.character_name, [])
        first_num = min(seen_nums) if seen_nums else pm.from_session
        last_num = max(seen_nums) if seen_nums else pm.to_session
        desc = f"Player character ({pm.display_name})" if pm.display_name else "Player character"
        entities_map[eid] = ("pc", pm.character_name, desc, first_num, last_num)
        bucket = aliases_set.setdefault(eid, set())
        pc_lookup[pm.character_name.casefold()] = eid
        name_kind_lookup[("pc", pm.character_name.casefold())] = eid
        name_kind_lookup[("pc", slugify_id(pm.character_name))] = eid
        if pm.display_name:
            bucket.add((pm.display_name, "player_name"))
            display_name_eids.setdefault(pm.display_name.casefold(), set()).add(eid)
        for alias in pm.aliases:
            bucket.add((alias, "spelling"))
            pc_lookup.setdefault(alias.casefold(), eid)
    for dname_cf, eids in display_name_eids.items():
        if len(eids) == 1:
            pc_lookup.setdefault(dname_cf, next(iter(eids)))

    if overrides is not None:
        for ov_ent in overrides.entities:
            override_by_id[ov_ent.entity_id] = ov_ent
            existing = entities_map.get(ov_ent.entity_id)
            first_num = (
                ov_ent.first_session_num
                if ov_ent.first_session_num is not None
                else (existing[3] if existing else None)
            )
            last_num = (
                ov_ent.last_session_num
                if ov_ent.last_session_num is not None
                else (existing[4] if existing else None)
            )
            desc = ov_ent.short_description or (existing[2] if existing else "")
            entities_map[ov_ent.entity_id] = (
                ov_ent.kind,
                ov_ent.canonical_name,
                desc,
                first_num,
                last_num,
            )
            name_kind_lookup[(ov_ent.kind, ov_ent.canonical_name.casefold())] = ov_ent.entity_id
            name_kind_lookup[(ov_ent.kind, slugify_id(ov_ent.canonical_name))] = ov_ent.entity_id
            replaces_lookup[ov_ent.canonical_name.casefold()] = ov_ent.entity_id
            replaces_lookup[ov_ent.entity_id.casefold()] = ov_ent.entity_id
            for rep in ov_ent.replaces:
                replaces_lookup[rep.casefold()] = ov_ent.entity_id
            bucket = aliases_set.setdefault(ov_ent.entity_id, set())
            for al in ov_ent.aliases:
                bucket.add((al.alias, al.alias_kind))
                replaces_lookup.setdefault(al.alias.casefold(), ov_ent.entity_id)

    session_entity_map: dict[tuple[str, str], str] = {}
    for cseq, sess in enumerate(sessions, start=1):
        ext = sidecars.get(sess.session_id)
        if ext is None:
            continue
        for ent in ext.entities:
            candidate_keys = [
                ent.canonical_name.casefold(),
                f"{ent.kind}-{slugify_id(ent.canonical_name)}".casefold(),
                *(al.alias.casefold() for al in ent.aliases),
            ]
            target_eid: str | None = None
            for ck in candidate_keys:
                if ck in replaces_lookup:
                    target_eid = replaces_lookup[ck]
                    break
            if target_eid is None and ent.kind == "pc":
                for ck in candidate_keys:
                    if ck in pc_lookup:
                        target_eid = pc_lookup[ck]
                        break
            if target_eid is None:
                target_eid = name_kind_lookup.get((ent.kind, ent.canonical_name.casefold()))
            if target_eid is None:
                target_eid = name_kind_lookup.get((ent.kind, slugify_id(ent.canonical_name)))
            if target_eid is None:
                base_eid = f"{ent.kind}-{slugify_id(ent.canonical_name)}"
                target_eid = base_eid
                if target_eid in entities_map:
                    target_eid = f"{base_eid}-{cseq}"
                    suffix_n = 1
                    while target_eid in entities_map:
                        suffix_n += 1
                        target_eid = f"{base_eid}-{cseq}-{suffix_n}"

            existing = entities_map.get(target_eid)
            ov_ent_match = override_by_id.get(target_eid)
            if existing is None:
                first_num, last_num = _merge_session_num_range(None, None, sess.session_num)
                entities_map[target_eid] = (
                    ent.kind,
                    ent.canonical_name,
                    ent.short_description,
                    first_num,
                    last_num,
                )
            else:
                e_kind, e_name, e_desc, e_first, e_last = existing
                m_first, m_last = _merge_session_num_range(e_first, e_last, sess.session_num)
                if ov_ent_match is not None:
                    if ov_ent_match.first_session_num is not None:
                        m_first = ov_ent_match.first_session_num
                    if ov_ent_match.last_session_num is not None:
                        m_last = ov_ent_match.last_session_num
                new_desc = (
                    e_desc
                    if (ov_ent_match is not None and ov_ent_match.short_description)
                    or len(e_desc) >= len(ent.short_description)
                    else ent.short_description
                )
                entities_map[target_eid] = (e_kind, e_name, new_desc, m_first, m_last)

            name_kind_lookup.setdefault((ent.kind, ent.canonical_name.casefold()), target_eid)
            name_kind_lookup.setdefault((ent.kind, slugify_id(ent.canonical_name)), target_eid)
            bucket = aliases_set.setdefault(target_eid, set())
            if ent.canonical_name.casefold() != entities_map[target_eid][1].casefold():
                bucket.add((ent.canonical_name, "asr_variant" if ent.uncertain else "spelling"))
            for al_ext in ent.aliases:
                if al_ext.alias.casefold() != entities_map[target_eid][1].casefold():
                    bucket.add((al_ext.alias, al_ext.alias_kind))
            session_entity_map[(sess.session_id, ent.local_id)] = target_eid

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

    # Populate extracted scenes, events, event_entities, event_evidence, events_fts,
    # and compute rolling chronological campaign_snapshot.
    scene_count = 0
    event_count = 0
    table_ruling_count = 0
    event_overrides = overrides.events if overrides is not None else {}

    snap_location = ""
    snap_objective = ""
    active_threads: dict[str, dict[str, Any]] = {}
    faction_standings: dict[str, dict[str, Any]] = {}
    active_house_rules: dict[str, dict[str, Any]] = {}
    outstanding_items: dict[str, dict[str, Any]] = {}

    for sess in sessions:
        prefix = session_prefixes[sess.session_id]
        ov_sess = sess_overrides.get(sess.session_id)
        ext = sidecars.get(sess.session_id)

        if ov_sess is not None and ov_sess.stopping_point:
            snap_objective = ov_sess.stopping_point
        elif ext is not None:
            if ext.immediate_objective:
                snap_objective = ext.immediate_objective
            elif ext.stopping_point:
                snap_objective = ext.stopping_point
            if ext.party_location:
                snap_location = ext.party_location

        if ext is None:
            continue

        valid_seg_ids, seg_by_suffix = session_seg_lookup[sess.session_id]
        scene_lookup: dict[int, tuple[str, str, str]] = {}
        for sc in sorted(ext.scenes, key=lambda item: item.seq):
            scene_id = f"{prefix}-SC{sc.seq:02d}"
            _, s_start_us, _, _ = _resolve_sidecar_segment_id(
                sc.start_segment_id,
                session_id=sess.session_id,
                valid_seg_ids=valid_seg_ids,
                seg_by_suffix=seg_by_suffix,
            )
            _, _, s_end_us, _ = _resolve_sidecar_segment_id(
                sc.end_segment_id,
                session_id=sess.session_id,
                valid_seg_ids=valid_seg_ids,
                seg_by_suffix=seg_by_suffix,
            )
            con.execute(
                """
                INSERT INTO scenes (
                    scene_id, session_id, seq, start_us, end_us, location, title, synopsis
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    scene_id,
                    sess.session_id,
                    sc.seq,
                    s_start_us,
                    s_end_us,
                    sc.location,
                    sc.title,
                    sc.synopsis,
                ),
            )
            scene_lookup[sc.seq] = (scene_id, sc.title, sc.synopsis)
            scene_count += 1
            if sc.location and not ext.party_location:
                snap_location = sc.location

        ordered_events = sorted(ext.events, key=lambda item: (item.start_us, item.seq))
        for ev in ordered_events:
            event_id = f"{prefix}-E{ev.seq:03d}"
            ev_ov = event_overrides.get(event_id)
            if ev_ov is not None and ev_ov.exclude:
                continue

            resolved_segs = [
                _resolve_sidecar_segment_id(
                    raw_sid,
                    session_id=sess.session_id,
                    valid_seg_ids=valid_seg_ids,
                    seg_by_suffix=seg_by_suffix,
                )
                for raw_sid in ev.evidence_segment_ids
            ]
            if not resolved_segs:
                raise BuildError(f"event {event_id} has no evidence segments")
            ev_seg_ids = tuple(dict.fromkeys(item[0] for item in resolved_segs))
            ev_start_us = min(item[1] for item in resolved_segs)
            ev_end_us = max(item[2] for item in resolved_segs)
            ev_source_kinds = {item[3] for item in resolved_segs}
            overlaps_gap = ev.overlaps_gap or warning_overlaps_range(
                sess.warnings,
                start_us=ev_start_us,
                end_us=ev_end_us,
                cited_source_kinds=ev_source_kinds,
            )

            category = ev_ov.category if ev_ov and ev_ov.category else ev.category
            status = ev_ov.status if ev_ov and ev_ov.status else ev.status
            summary = ev_ov.summary if ev_ov and ev_ov.summary else ev.summary
            edited_by_ov = ev_ov is not None and any(
                (ev_ov.status, ev_ov.category, ev_ov.summary, ev_ov.add_entities)
            )
            if ev_ov is not None and ev_ov.review_state is not None:
                review_state = ev_ov.review_state
            elif edited_by_ov:
                review_state = "overridden"
            elif status == "uncertain" or ev.confidence == "low" or overlaps_gap:
                review_state = "needs_review"
            else:
                review_state = "unreviewed"

            ev_scene_id: str | None = None
            scene_title = ""
            scene_synopsis = ""
            if ev.scene_seq is not None and ev.scene_seq in scene_lookup:
                ev_scene_id, scene_title, scene_synopsis = scene_lookup[ev.scene_seq]

            con.execute(
                """
                INSERT INTO events (
                    event_id, session_id, scene_id, start_us, end_us, category,
                    status, summary, overlaps_gap, confidence, review_state
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event_id,
                    sess.session_id,
                    ev_scene_id,
                    ev_start_us,
                    ev_end_us,
                    category,
                    status,
                    summary,
                    1 if overlaps_gap else 0,
                    ev.confidence,
                    review_state,
                ),
            )
            event_count += 1
            if category == "table_ruling":
                table_ruling_count += 1

            linked_eids: list[str] = []
            for local_ref in ev.entity_refs:
                mapped = session_entity_map.get((sess.session_id, local_ref))
                if mapped is None:
                    raise BuildError(
                        f"event {event_id} references unmapped local entity {local_ref!r}"
                    )
                if mapped not in linked_eids:
                    linked_eids.append(mapped)
            if ev_ov is not None:
                for extra_ent in ev_ov.add_entities:
                    resolved_extra = replaces_lookup.get(extra_ent.casefold(), extra_ent)
                    if resolved_extra not in entities_map:
                        raise BuildError(
                            f"override for {event_id} references unknown entity {extra_ent!r}"
                        )
                    if resolved_extra not in linked_eids:
                        linked_eids.append(resolved_extra)

            for eid in linked_eids:
                con.execute(
                    "INSERT INTO event_entities (event_id, entity_id) VALUES (?, ?)",
                    (event_id, eid),
                )
            for sid in ev_seg_ids:
                con.execute(
                    "INSERT INTO event_evidence (event_id, segment_id) VALUES (?, ?)",
                    (event_id, sid),
                )
            con.execute(
                """
                INSERT INTO events_fts (
                    event_id, session_id, category, summary, scene_title, scene_synopsis
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (event_id, sess.session_id, category, summary, scene_title, scene_synopsis),
            )

            # Update rolling chronological campaign_snapshot state from this event.
            linked_names = [entities_map[eid][1] for eid in linked_eids if eid in entities_map]
            if category == "location" and status == "confirmed":
                loc_entities = [
                    entities_map[eid][1]
                    for eid in linked_eids
                    if eid in entities_map and entities_map[eid][0] == "location"
                ]
                snap_location = loc_entities[0] if loc_entities else summary
            if (
                category == "stopping_point"
                and status == "confirmed"
                and not (ov_sess is not None and ov_sess.stopping_point)
            ):
                snap_objective = summary

            quest_eids = [
                eid
                for eid in linked_eids
                if eid in entities_map and entities_map[eid][0] == "quest"
            ]
            thread_key = quest_eids[0] if quest_eids else event_id
            if status in ("superseded", "rejected") or ev.quest_effect in (
                "completed",
                "failed",
            ):
                if quest_eids:
                    active_threads.pop(quest_eids[0], None)
                active_threads.pop(event_id, None)
            elif status == "unresolved" or (
                category in ("quest_update", "promise_deal")
                and ev.quest_effect in ("opened", "updated")
            ):
                active_threads[thread_key] = {
                    "event_id": event_id,
                    "session_num": sess.session_num,
                    "category": category,
                    "status": status,
                    "summary": summary,
                    "entities": linked_names,
                    "overlaps_gap": overlaps_gap,
                }

            for eid in linked_eids:
                if eid in entities_map and entities_map[eid][0] == "faction":
                    faction_standings[eid] = {
                        "entity_id": eid,
                        "faction": entities_map[eid][1],
                        "session_num": sess.session_num,
                        "event_id": event_id,
                        "status": status,
                        "summary": summary,
                    }

            rule_eids = [
                eid
                for eid in linked_eids
                if eid in entities_map and entities_map[eid][0] == "rule_topic"
            ]
            if category == "table_ruling":
                rule_key = rule_eids[0] if rule_eids else event_id
                if status == "confirmed":
                    active_house_rules[rule_key] = {
                        "event_id": event_id,
                        "session_num": sess.session_num,
                        "summary": summary,
                        "entities": linked_names,
                        "overlaps_gap": overlaps_gap,
                        "evidence_segment_ids": list(ev_seg_ids),
                    }
                elif status in ("superseded", "rejected"):
                    for rk in rule_eids:
                        active_house_rules.pop(rk, None)
                    active_house_rules.pop(event_id, None)

            item_eids = [
                eid
                for eid in linked_eids
                if eid in entities_map and entities_map[eid][0] == "item"
            ]
            item_key = item_eids[0] if item_eids else event_id
            if status in ("confirmed", "superseded", "rejected") or ev.quest_effect in (
                "completed",
                "failed",
            ):
                for ik in item_eids:
                    outstanding_items.pop(ik, None)
                outstanding_items.pop(event_id, None)
            elif status == "unresolved" and (category == "reward_loot" or item_eids):
                outstanding_items[item_key] = {
                    "event_id": event_id,
                    "session_num": sess.session_num,
                    "summary": summary,
                    "entities": linked_names,
                    "overlaps_gap": overlaps_gap,
                }

    con.execute(
        """
        UPDATE campaign_snapshot
        SET as_of_session_num = ?,
            party_location = ?,
            immediate_objective = ?,
            active_threads_json = ?,
            faction_standings_json = ?,
            active_house_rules_json = ?,
            outstanding_items_json = ?
        WHERE id = 1
        """,
        (
            latest_num,
            snap_location,
            snap_objective,
            json.dumps(list(active_threads.values())),
            json.dumps(list(faction_standings.values())),
            json.dumps(list(active_house_rules.values())),
            json.dumps(list(outstanding_items.values())),
        ),
    )

    return {
        "segments": segment_count,
        "passages": passage_count,
        "summary_sections": summary_section_count,
        "entities": len(entities_map),
        "warnings": warning_count,
        "scenes": scene_count,
        "events": event_count,
        "table_rulings": table_ruling_count,
    }
