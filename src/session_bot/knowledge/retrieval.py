"""Deterministic FTS5 + structured SQLite queries over a session knowledge corpus."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass

from session_bot.ingest.builder import format_timestamp_us
from session_bot.knowledge.corpus import time_budget

DEFAULT_QUERY_BUDGET_SECONDS = 2.0
_WORD_RE = re.compile(r"[^\W_]+(?:'[^\W_]+)*")


@dataclass(frozen=True)
class EntityHit:
    entity_id: str
    kind: str
    canonical_name: str
    short_description: str
    aliases: tuple[str, ...]
    first_session_num: int | None
    last_session_num: int | None


@dataclass(frozen=True)
class SummaryHit:
    section_id: str
    session_id: str
    session_num: int | None
    started_at_utc: str
    style_id: str
    style_name: str
    heading: str
    body: str
    is_edited: bool
    rank: float


@dataclass(frozen=True)
class PassageHit:
    passage_id: str
    session_id: str
    session_num: int | None
    started_at_utc: str
    source_kind: str
    start_us: int
    end_us: int
    start_ts: str
    end_ts: str
    text: str
    rank: float


@dataclass(frozen=True)
class TranscriptSegment:
    segment_id: str
    session_id: str
    session_num: int | None
    source_kind: str
    seq: int
    start_us: int
    end_us: int
    start_ts: str
    end_ts: str
    participant_id: str
    speaker_label: str
    text: str


@dataclass(frozen=True)
class WarningItem:
    warning_id: str
    source_kind: str
    warning_type: str
    detail: str
    start_us: int | None
    end_us: int | None


@dataclass(frozen=True)
class TranscriptContextResult:
    session_id: str
    session_num: int | None
    started_at_utc: str
    window_start_us: int
    window_end_us: int
    segments: tuple[TranscriptSegment, ...]
    warnings: tuple[WarningItem, ...]


@dataclass(frozen=True)
class SessionSummaryRow:
    session_id: str
    session_num: int | None
    chronological_seq: int
    title: str | None
    started_at_utc: str
    ended_at_utc: str | None
    has_transcript: bool
    has_obs: bool
    capture_gap_count: int
    segment_count: int
    summary_section_count: int
    recap_channel_id: str | None
    recap_message_id: str | None


def fts_query_terms(raw: str, *, operator: str = "AND") -> str | None:
    """Turn arbitrary user text into a safe FTS5 query string with quoted terms."""
    tokens = [tok.replace('"', "") for tok in _WORD_RE.findall(raw)]
    tokens = [tok for tok in tokens if tok]
    if not tokens:
        return None
    quoted = [f'"{tok}"' for tok in tokens]
    return f" {operator} ".join(quoted)


def _trigram_query(raw: str) -> str | None:
    """Build a safe trigram FTS5 query from tokens of length >= 3."""
    tokens = [tok.replace('"', "") for tok in _WORD_RE.findall(raw)]
    long_tokens = [tok for tok in tokens if len(tok) >= 3]
    if not long_tokens:
        return None
    return " OR ".join(f'"{tok}"' for tok in long_tokens)


def list_sessions(con: sqlite3.Connection) -> list[SessionSummaryRow]:
    """List all sessions in chronological order with segment and summary counts."""
    with time_budget(con, DEFAULT_QUERY_BUDGET_SECONDS):
        rows = con.execute(
            """
            SELECT
                s.session_id,
                s.session_num,
                s.chronological_seq,
                s.title,
                s.started_at_utc,
                s.ended_at_utc,
                s.has_transcript,
                s.has_obs,
                s.capture_gap_count,
                s.recap_channel_id,
                s.recap_message_id,
                (SELECT COUNT(*) FROM transcript_segments ts WHERE ts.session_id = s.session_id)
                    AS segment_count,
                (SELECT COUNT(*) FROM summary_sections ss WHERE ss.session_id = s.session_id)
                    AS summary_section_count
            FROM sessions s
            ORDER BY s.chronological_seq ASC
            """
        ).fetchall()
    return [
        SessionSummaryRow(
            session_id=str(r["session_id"]),
            session_num=r["session_num"],
            chronological_seq=int(r["chronological_seq"]),
            title=r["title"],
            started_at_utc=str(r["started_at_utc"]),
            ended_at_utc=r["ended_at_utc"],
            has_transcript=bool(r["has_transcript"]),
            has_obs=bool(r["has_obs"]),
            capture_gap_count=int(r["capture_gap_count"]),
            segment_count=int(r["segment_count"]),
            summary_section_count=int(r["summary_section_count"]),
            recap_channel_id=r["recap_channel_id"],
            recap_message_id=r["recap_message_id"],
        )
        for r in rows
    ]


def resolve_entities(
    con: sqlite3.Connection,
    query: str,
    *,
    limit: int = 10,
) -> list[EntityHit]:
    """Resolve canonical entities via trigram FTS5 plus exact/substring alias fallback."""
    limit = max(1, limit)
    cleaned = query.strip()
    if not cleaned:
        return []
    matched_ids: list[str] = []
    seen: set[str] = set()

    with time_budget(con, DEFAULT_QUERY_BUDGET_SECONDS):
        # 1. Exact case-insensitive match on canonical_name or entity_aliases
        exact_rows = con.execute(
            """
            SELECT DISTINCT e.entity_id
            FROM entities e
            LEFT JOIN entity_aliases a ON a.entity_id = e.entity_id
            WHERE LOWER(e.canonical_name) = LOWER(?) OR LOWER(a.alias) = LOWER(?)
            ORDER BY e.entity_id
            LIMIT ?
            """,
            (cleaned, cleaned, limit),
        ).fetchall()
        for row in exact_rows:
            eid = str(row[0])
            if eid not in seen:
                seen.add(eid)
                matched_ids.append(eid)

        # 2. Trigram FTS5 match (handles 3+ char ASR variants & substrings)
        tri = _trigram_query(cleaned)
        if tri is not None and len(matched_ids) < limit:
            fts_rows = con.execute(
                """
                SELECT entity_id
                FROM entities_fts
                WHERE entities_fts MATCH ?
                ORDER BY bm25(entities_fts, 0.0, 3.0, 2.5, 1.0)
                LIMIT ?
                """,
                (tri, limit),
            ).fetchall()
            for row in fts_rows:
                eid = str(row[0])
                if eid not in seen:
                    seen.add(eid)
                    matched_ids.append(eid)

        if not matched_ids:
            return []

        placeholders = ",".join("?" for _ in matched_ids)
        ent_rows = con.execute(
            f"""
            SELECT entity_id, kind, canonical_name, short_description,
                   first_session_num, last_session_num
            FROM entities
            WHERE entity_id IN ({placeholders})
            """,
            matched_ids,
        ).fetchall()
        by_id = {str(r["entity_id"]): r for r in ent_rows}

        alias_rows = con.execute(
            f"""
            SELECT entity_id, alias
            FROM entity_aliases
            WHERE entity_id IN ({placeholders})
            ORDER BY alias ASC
            """,
            matched_ids,
        ).fetchall()
        aliases_by_id: dict[str, list[str]] = {}
        for ar in alias_rows:
            aliases_by_id.setdefault(str(ar["entity_id"]), []).append(str(ar["alias"]))

    hits: list[EntityHit] = []
    for eid in matched_ids[:limit]:
        r = by_id.get(eid)
        if r is None:
            continue
        hits.append(
            EntityHit(
                entity_id=eid,
                kind=str(r["kind"]),
                canonical_name=str(r["canonical_name"]),
                short_description=str(r["short_description"]),
                aliases=tuple(aliases_by_id.get(eid, [])),
                first_session_num=r["first_session_num"],
                last_session_num=r["last_session_num"],
            )
        )
    return hits


def _fts_match_with_fallback(
    con: sqlite3.Connection,
    sql_template: str,
    raw_query: str,
    params_tail: tuple[object, ...],
) -> list[sqlite3.Row]:
    and_q = fts_query_terms(raw_query, operator="AND")
    if and_q is None:
        return []
    rows = con.execute(sql_template, (and_q, *params_tail)).fetchall()
    if rows:
        return rows
    or_q = fts_query_terms(raw_query, operator="OR")
    if or_q is not None and or_q != and_q:
        return con.execute(sql_template, (or_q, *params_tail)).fetchall()
    return []


def search_summaries(
    con: sqlite3.Connection,
    query: str,
    *,
    session_num: int | None = None,
    limit: int = 8,
) -> list[SummaryHit]:
    """Search allowlisted summary sections via porter FTS5."""
    limit = max(1, limit)
    session_filter = "AND s.session_num = ?" if session_num is not None else ""
    sql = f"""
        SELECT
            ss.section_id,
            ss.session_id,
            s.session_num,
            s.started_at_utc,
            ss.style_id,
            ss.style_name,
            ss.heading,
            ss.body,
            ss.is_edited,
            bm25(summaries_fts, 0.0, 0.0, 0.0, 2.0, 1.0) AS rank
        FROM summaries_fts
        JOIN summary_sections ss ON ss.section_id = summaries_fts.section_id
        JOIN sessions s ON s.session_id = ss.session_id
        WHERE summaries_fts MATCH ?
          {session_filter}
        ORDER BY rank ASC, s.chronological_seq DESC, ss.seq ASC
        LIMIT ?
    """
    tail: tuple[object, ...] = (session_num, limit) if session_num is not None else (limit,)
    with time_budget(con, DEFAULT_QUERY_BUDGET_SECONDS):
        rows = _fts_match_with_fallback(con, sql, query, tail)
    return [
        SummaryHit(
            section_id=str(r["section_id"]),
            session_id=str(r["session_id"]),
            session_num=r["session_num"],
            started_at_utc=str(r["started_at_utc"]),
            style_id=str(r["style_id"]),
            style_name=str(r["style_name"]),
            heading=str(r["heading"]),
            body=str(r["body"]),
            is_edited=bool(r["is_edited"]),
            rank=float(r["rank"]),
        )
        for r in rows
    ]


def search_transcript(
    con: sqlite3.Connection,
    query: str,
    *,
    session_num: int | None = None,
    source_kind: str | None = None,
    limit: int = 10,
) -> list[PassageHit]:
    """Search windowed transcript passages via porter FTS5."""
    limit = max(1, limit)
    filters: list[str] = []
    tail_items: list[object] = []
    if session_num is not None:
        filters.append("AND s.session_num = ?")
        tail_items.append(session_num)
    if source_kind is not None:
        filters.append("AND tp.source_kind = ?")
        tail_items.append(source_kind)
    tail_items.append(limit)
    filter_sql = "\n          ".join(filters)

    sql = f"""
        SELECT
            tp.passage_id,
            tp.session_id,
            s.session_num,
            s.started_at_utc,
            tp.source_kind,
            tp.start_us,
            tp.end_us,
            tp.text,
            bm25(passages_fts) AS rank
        FROM passages_fts
        JOIN transcript_passages tp ON tp.passage_id = passages_fts.passage_id
        JOIN sessions s ON s.session_id = tp.session_id
        WHERE passages_fts MATCH ?
          {filter_sql}
        ORDER BY rank ASC, s.chronological_seq DESC, tp.start_us ASC
        LIMIT ?
    """
    with time_budget(con, DEFAULT_QUERY_BUDGET_SECONDS):
        rows = _fts_match_with_fallback(con, sql, query, tuple(tail_items))
    return [
        PassageHit(
            passage_id=str(r["passage_id"]),
            session_id=str(r["session_id"]),
            session_num=r["session_num"],
            started_at_utc=str(r["started_at_utc"]),
            source_kind=str(r["source_kind"]),
            start_us=int(r["start_us"]),
            end_us=int(r["end_us"]),
            start_ts=format_timestamp_us(int(r["start_us"])),
            end_ts=format_timestamp_us(int(r["end_us"])),
            text=str(r["text"]),
            rank=float(r["rank"]),
        )
        for r in rows
    ]


def get_transcript_context(
    con: sqlite3.Connection,
    *,
    session_num: int | None = None,
    session_id: str | None = None,
    center_us: int,
    window_seconds: int = 90,
    source_kind: str | None = None,
) -> TranscriptContextResult | None:
    """Return exact transcript segments and overlapping warnings around `center_us`."""
    if session_num is None and session_id is None:
        raise ValueError("must provide session_num or session_id")

    half_us = max(1, window_seconds) * 1_000_000 // 2
    win_start = max(0, center_us - half_us)
    win_end = center_us + half_us

    with time_budget(con, DEFAULT_QUERY_BUDGET_SECONDS):
        if session_id is not None:
            sess = con.execute(
                "SELECT session_id, session_num, started_at_utc FROM sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        else:
            sess = con.execute(
                """
                SELECT session_id, session_num, started_at_utc
                FROM sessions
                WHERE session_num = ?
                ORDER BY chronological_seq DESC
                LIMIT 1
                """,
                (session_num,),
            ).fetchone()
        if sess is None:
            return None

        resolved_id = str(sess["session_id"])
        kind_clause = "AND source_kind = ?" if source_kind is not None else ""
        seg_params: tuple[object, ...] = (
            (resolved_id, win_end, win_start, source_kind)
            if source_kind is not None
            else (resolved_id, win_end, win_start)
        )
        seg_rows = con.execute(
            f"""
            SELECT segment_id, session_id, source_kind, seq, start_us, end_us,
                   participant_id, speaker_label, text
            FROM transcript_segments
            WHERE session_id = ? AND start_us <= ? AND end_us >= ?
              {kind_clause}
            ORDER BY start_us ASC, seq ASC
            """,
            seg_params,
        ).fetchall()

        warn_kind_clause = "AND source_kind = ?" if source_kind is not None else ""
        warn_params: tuple[object, ...] = (
            (resolved_id, win_end, win_start, source_kind)
            if source_kind is not None
            else (resolved_id, win_end, win_start)
        )
        warn_rows = con.execute(
            f"""
            SELECT warning_id, source_kind, warning_type, detail, start_us, end_us
            FROM source_warnings
            WHERE session_id = ?
              AND (
                  start_us IS NULL
                  OR (start_us <= ? AND COALESCE(end_us, start_us) >= ? {warn_kind_clause})
              )
            ORDER BY warning_id ASC
            """,
            warn_params,
        ).fetchall()

    segments = tuple(
        TranscriptSegment(
            segment_id=str(r["segment_id"]),
            session_id=str(r["session_id"]),
            session_num=sess["session_num"],
            source_kind=str(r["source_kind"]),
            seq=int(r["seq"]),
            start_us=int(r["start_us"]),
            end_us=int(r["end_us"]),
            start_ts=format_timestamp_us(int(r["start_us"])),
            end_ts=format_timestamp_us(int(r["end_us"])),
            participant_id=str(r["participant_id"]),
            speaker_label=str(r["speaker_label"]),
            text=str(r["text"]),
        )
        for r in seg_rows
    )
    warnings = tuple(
        WarningItem(
            warning_id=str(r["warning_id"]),
            source_kind=str(r["source_kind"]),
            warning_type=str(r["warning_type"]),
            detail=str(r["detail"]),
            start_us=r["start_us"],
            end_us=r["end_us"],
        )
        for r in warn_rows
    )
    return TranscriptContextResult(
        session_id=resolved_id,
        session_num=sess["session_num"],
        started_at_utc=str(sess["started_at_utc"]),
        window_start_us=win_start,
        window_end_us=win_end,
        segments=segments,
        warnings=warnings,
    )
