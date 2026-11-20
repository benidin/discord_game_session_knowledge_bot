"""SQLite schema, versions, and player-audience boundary constants."""

from __future__ import annotations

import hashlib

SCHEMA_VERSION = 1
POLICY_VERSION = 1
AUDIENCE_PLAYER = "player"

# Summary styles that must never enter a player-facing corpus, even if misconfigured.
DISALLOWED_PLAYER_STYLES: frozenset[str] = frozenset(
    {
        "gm",
        "gm-notes",
        "gm_notes",
        "gm-prep",
        "gm_prep",
        "gm-secrets",
        "gm_secrets",
        "dm-notes",
        "dm_notes",
    }
)

VALID_ENTITY_KINDS: frozenset[str] = frozenset(
    {
        "pc",
        "npc",
        "faction",
        "location",
        "item",
        "quest",
        "rule_topic",
    }
)

VALID_ALIAS_KINDS: frozenset[str] = frozenset(
    {
        "spelling",
        "asr_variant",
        "player_name",
        "title",
    }
)

VALID_EVENT_CATEGORIES: frozenset[str] = frozenset(
    {
        "decision",
        "discovery",
        "combat",
        "npc_interaction",
        "promise_deal",
        "reward_loot",
        "quest_update",
        "table_ruling",
        "location",
        "stopping_point",
        "fact",
    }
)

VALID_EVENT_STATUSES: frozenset[str] = frozenset(
    {
        "confirmed",
        "proposed",
        "rejected",
        "rumor_npc_claim",
        "unresolved",
        "superseded",
        "uncertain",
    }
)

VALID_CONFIDENCE_LEVELS: frozenset[str] = frozenset({"high", "medium", "low"})

VALID_REVIEW_STATES: frozenset[str] = frozenset(
    {"unreviewed", "needs_review", "approved", "overridden"}
)

VALID_QUEST_EFFECTS: frozenset[str] = frozenset(
    {"none", "opened", "updated", "completed", "failed"}
)


def session_prefix(
    session_num: int | None,
    session_id: str,
    duplicate_nums: set[int] | frozenset[int] = frozenset(),
) -> str:
    """Return the deterministic ID prefix for a session (e.g. S73 or SID-<hash8>)."""
    if session_num is not None and session_num not in duplicate_nums:
        return f"S{session_num}"
    short = hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:8]
    return f"SID-{short}"


def format_timestamp_us(us: int) -> str:
    """Format non-negative microseconds into HH:MM:SS."""
    total_seconds = max(0, us) // 1_000_000
    hours, rem = divmod(total_seconds, 3600)
    minutes, seconds = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


SCHEMA_DDL = """
CREATE TABLE corpus_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE sessions (
    session_id TEXT PRIMARY KEY,
    session_num INTEGER,
    chronological_seq INTEGER NOT NULL,
    title TEXT,
    started_at_utc TEXT NOT NULL,
    ended_at_utc TEXT,
    has_transcript INTEGER NOT NULL,
    has_obs INTEGER NOT NULL,
    capture_gap_count INTEGER NOT NULL,
    stopping_point TEXT,
    recap_channel_id TEXT,
    recap_message_id TEXT,
    source_hash TEXT NOT NULL
);

CREATE TABLE participants (
    session_id TEXT NOT NULL,
    participant_id TEXT NOT NULL,
    discord_user_id TEXT NOT NULL,
    display_name TEXT NOT NULL,
    character_name TEXT,
    PRIMARY KEY (session_id, participant_id),
    FOREIGN KEY (session_id) REFERENCES sessions (session_id)
);

CREATE TABLE entities (
    entity_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    canonical_name TEXT NOT NULL,
    short_description TEXT NOT NULL,
    first_session_num INTEGER,
    last_session_num INTEGER
);

CREATE TABLE entity_aliases (
    entity_id TEXT NOT NULL,
    alias TEXT NOT NULL,
    alias_kind TEXT NOT NULL,
    PRIMARY KEY (entity_id, alias, alias_kind),
    FOREIGN KEY (entity_id) REFERENCES entities (entity_id)
);

CREATE TABLE scenes (
    scene_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    start_us INTEGER NOT NULL,
    end_us INTEGER NOT NULL,
    location TEXT NOT NULL,
    title TEXT NOT NULL,
    synopsis TEXT NOT NULL,
    FOREIGN KEY (session_id) REFERENCES sessions (session_id)
);

CREATE TABLE events (
    event_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    scene_id TEXT,
    start_us INTEGER,
    end_us INTEGER,
    category TEXT NOT NULL,
    status TEXT NOT NULL,
    summary TEXT NOT NULL,
    overlaps_gap INTEGER NOT NULL,
    confidence TEXT NOT NULL,
    review_state TEXT NOT NULL,
    FOREIGN KEY (session_id) REFERENCES sessions (session_id)
);

CREATE TABLE event_entities (
    event_id TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    PRIMARY KEY (event_id, entity_id),
    FOREIGN KEY (event_id) REFERENCES events (event_id),
    FOREIGN KEY (entity_id) REFERENCES entities (entity_id)
);

CREATE TABLE event_evidence (
    event_id TEXT NOT NULL,
    segment_id TEXT NOT NULL,
    PRIMARY KEY (event_id, segment_id),
    FOREIGN KEY (event_id) REFERENCES events (event_id),
    FOREIGN KEY (segment_id) REFERENCES transcript_segments (segment_id)
);

CREATE TABLE campaign_snapshot (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    as_of_session_num INTEGER,
    party_location TEXT NOT NULL,
    immediate_objective TEXT NOT NULL,
    active_threads_json TEXT NOT NULL,
    faction_standings_json TEXT NOT NULL,
    active_house_rules_json TEXT NOT NULL,
    outstanding_items_json TEXT NOT NULL
);

CREATE TABLE summary_sections (
    section_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    style_id TEXT NOT NULL,
    style_name TEXT NOT NULL,
    heading TEXT NOT NULL,
    body TEXT NOT NULL,
    is_edited INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    FOREIGN KEY (session_id) REFERENCES sessions (session_id)
);

CREATE TABLE transcript_segments (
    segment_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    source_kind TEXT NOT NULL,
    seq INTEGER NOT NULL,
    start_us INTEGER NOT NULL,
    end_us INTEGER NOT NULL,
    participant_id TEXT NOT NULL,
    speaker_label TEXT NOT NULL,
    text TEXT NOT NULL,
    FOREIGN KEY (session_id) REFERENCES sessions (session_id)
);

CREATE TABLE transcript_passages (
    passage_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    source_kind TEXT NOT NULL,
    start_us INTEGER NOT NULL,
    end_us INTEGER NOT NULL,
    first_seq INTEGER NOT NULL,
    last_seq INTEGER NOT NULL,
    text TEXT NOT NULL,
    FOREIGN KEY (session_id) REFERENCES sessions (session_id)
);

CREATE TABLE source_warnings (
    warning_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    source_kind TEXT NOT NULL,
    warning_type TEXT NOT NULL,
    detail TEXT NOT NULL,
    start_us INTEGER,
    end_us INTEGER,
    FOREIGN KEY (session_id) REFERENCES sessions (session_id)
);

CREATE INDEX idx_sessions_num_start ON sessions (session_num, started_at_utc);
CREATE INDEX idx_sessions_seq ON sessions (chronological_seq);
CREATE INDEX idx_segments_session_seq ON transcript_segments (session_id, seq);
CREATE INDEX idx_segments_session_kind_time
    ON transcript_segments (session_id, source_kind, start_us);
CREATE INDEX idx_passages_session_time ON transcript_passages (session_id, source_kind, start_us);
CREATE INDEX idx_summaries_session_style ON summary_sections (session_id, style_id, seq);
CREATE INDEX idx_events_session_cat_status ON events (session_id, category, status);
CREATE INDEX idx_entity_aliases_entity ON entity_aliases (entity_id);
CREATE INDEX idx_warnings_session ON source_warnings (session_id);

CREATE VIRTUAL TABLE entities_fts USING fts5(
    entity_id UNINDEXED,
    canonical_name,
    aliases,
    short_description,
    tokenize='trigram'
);

CREATE VIRTUAL TABLE events_fts USING fts5(
    event_id UNINDEXED,
    session_id UNINDEXED,
    category,
    summary,
    scene_title,
    scene_synopsis,
    tokenize='porter unicode61 remove_diacritics 2'
);

CREATE VIRTUAL TABLE summaries_fts USING fts5(
    section_id UNINDEXED,
    session_id UNINDEXED,
    style_id UNINDEXED,
    heading,
    body,
    tokenize='porter unicode61 remove_diacritics 2'
);

CREATE VIRTUAL TABLE passages_fts USING fts5(
    passage_id UNINDEXED,
    session_id UNINDEXED,
    source_kind UNINDEXED,
    text,
    tokenize='porter unicode61 remove_diacritics 2'
);
"""
