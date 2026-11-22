# Stage 1 Code Review & Fix Handoff

Date: 2026-11-18  
Branch: `stage/stage1`  
Reviewed commit: `b2f6472` (`Stage 1: read-only transcription importer and deterministic SQLite archive`)

## Context

Stage 1 passes `uv run --offline pytest` (28 passed), `uv run --offline ruff check`, `uv run --offline mypy` (`strict = true`), and `uv run --offline python scripts/redgreen.py --all` (28/28), and closely adheres to `PLAN.md`, `docs/ARCHITECTURE.md`, `docs/DECISIONS.md`, `docs/PRIVACY.md`, and `AGENTS.md`.

This document lists the concrete bugs, edge cases, and minor plan/doc gaps found during code review so another agent context can fix them cleanly on `stage/stage1` before starting Stage 2.

---

## Fixes Required

### 1. [High] Fix SQLite FTS5 `bm25(...)` column weight misalignment

- **Files**:
  - `src/session_bot/knowledge/retrieval.py` (line 214, `resolve_entities`)
  - `src/session_bot/knowledge/retrieval.py` (line 310, `search_summaries`)
  - Schema reference: `src/session_bot/knowledge/schema.py` (lines 207–213, 225–232)
- **Bug**: SQLite FTS5 maps `bm25(table, w0, w1, ...)` weights positionally across **all** table columns including `UNINDEXED` columns, padding omitted trailing weights with `1.0`:
  - `entities_fts` has 4 columns (`entity_id UNINDEXED`, `canonical_name`, `aliases`, `short_description`), so `bm25(entities_fts, 3.0, 2.5, 1.0)` wastes `3.0` on `entity_id` and assigns `aliases` weight `1.0` instead of `2.5`.
  - `summaries_fts` has 5 columns (`section_id UNINDEXED`, `session_id UNINDEXED`, `style_id UNINDEXED`, `heading`, `body`), so `bm25(summaries_fts, 2.0, 1.0)` wastes both weights on `UNINDEXED` columns and ranks `heading` and `body` equally (`1.0` each).
- **Fix**:
  - Change `bm25(entities_fts, 3.0, 2.5, 1.0)` → `bm25(entities_fts, 0.0, 3.0, 2.5, 1.0)`.
  - Change `bm25(summaries_fts, 2.0, 1.0)` → `bm25(summaries_fts, 0.0, 0.0, 0.0, 2.0, 1.0)`.
- **Regression test**: Add a test where one summary matches the query in `heading` and another matches in `body` (with identical token frequency) and assert the heading match ranks strictly higher (more negative `rank` / returned first). Do the same for `entities_fts` (`canonical_name` > `aliases` > `short_description`).

### 2. [High] Merge `campaign.toml` `[session_overrides.<id>]` and `overrides.toml` `[sessions.<id>]` field-by-field

- **Files**:
  - `src/session_bot/ingest/transcription_reader.py` (lines 657–659, `discover_sessions`)
  - `src/session_bot/ingest/builder.py` (lines 170–203, `_resolved_sessions`)
- **Bug**: `override = (extra_session_overrides or {}).get(session_id) or config.session_overrides.get(session_id)` short-circuits whenever `session_id` appears in `overrides.toml`. If `campaign.toml` pins `session_num = 73`, `title = "..."`, or `exclude = true`, and `overrides.toml` only sets `stopping_point = "..."` for that same session, the fields from `campaign.toml` are silently dropped.
- **Fix**: Write a helper (e.g., `_merge_session_override(base, extra)`) that merges `config.session_overrides.get(session_id)` and `(extra_session_overrides or {}).get(session_id)` field-by-field:
  - `session_num = extra.session_num if extra.session_num is not None else base.session_num`
  - `title = extra.title if extra.title is not None else base.title`
  - `exclude = base.exclude or extra.exclude`
  - `stopping_point = extra.stopping_point if extra.stopping_point is not None else base.stopping_point`
  - Ensure `builder.py` uses the same merged result (or does not need to re-apply fields already merged during discovery).
- **Regression test**: Configure `session_num = 73` and `title = "Kobold Pact"` in `campaign.toml`, set only `stopping_point = "At the gate"` in `overrides.toml` for the same `session_id`, build, and assert all three (`session_num == 73`, `title == "Kobold Pact"`, `stopping_point == "At the gate"`) are preserved in `sessions`. Also test that `exclude = true` in `campaign.toml` is not undone by a non-excluding entry in `overrides.toml`.

### 3. [Medium] Add `DISTINCT` to `resolve_entities` exact-match query before `LIMIT`

- **File**: `src/session_bot/knowledge/retrieval.py` (lines 189–199)
- **Bug**: `SELECT e.entity_id FROM entities e LEFT JOIN entity_aliases a ... LIMIT ?` emits one row per alias when `canonical_name` matches. An entity with `>= limit` aliases consumes all `LIMIT` slots before Python-side deduplication, pushing other matching entities out of the result set.
- **Fix**: Change `SELECT e.entity_id` to `SELECT DISTINCT e.entity_id`.
- **Regression test**: Create two entities matching the same alias/name where the first has more aliases than `limit` (e.g., 4 aliases, `limit=2`), and assert both entities are returned.

### 4. [Medium] Make FTS5 query tokenizer `_WORD_RE` Unicode-aware

- **File**: `src/session_bot/knowledge/retrieval.py` (line 13)
- **Bug**: `_WORD_RE = re.compile(r"[A-Za-z0-9']+")` strips non-ASCII letters (e.g., `"Éowyn"` → `"owyn"`, `"café"` → `"caf"`), defeating `porter unicode61 remove_diacritics 2` configured in `schema.py`, and permits bare `"'"` tokens.
- **Fix**: Replace with a Unicode-aware word pattern such as `re.compile(r"[^\W_]+(?:'[^\W_]+)*")` (verify apostrophe handling in contractions/possessives like `"Sam's"` and diacritics like `"Éowyn"` / `"Eowyn"`).
- **Regression test**: Insert a summary or transcript containing `"Éowyn"` (or `"café"`), search with both `"Éowyn"` and `"Eowyn"`, and verify both match; also verify bare `"'"` / punctuation-only queries return `[]` safely.

### 5. [Medium] Enable `PRAGMA foreign_keys = ON` during SQLite build

- **File**: `src/session_bot/ingest/builder.py` (lines 257–275)
- **Bug**: SQLite leaves foreign key enforcement OFF by default unless `PRAGMA foreign_keys = ON` is executed on the connection, so `FOREIGN KEY` constraints in `SCHEMA_DDL` are currently unchecked during `_populate`.
- **Fix**: Execute `con.execute("PRAGMA foreign_keys = ON")` immediately after opening `tmp_path` (before `SCHEMA_DDL` / `_populate`) and verify `PRAGMA foreign_key_check` returns no rows before `VACUUM`.

### 6. [Medium] Handle corrupt numeric `corpus_meta` safely and cross-check manifest fields in `open_corpus`

- **File**: `src/session_bot/knowledge/corpus.py` (lines 73–175)
- **Bug**:
  1. `int(meta["schema_version"])`, `int(meta.get("session_count", "0"))`, `int(earliest_raw)`, `int(latest_raw)` can raise `ValueError`, which is not caught by `except sqlite3.Error` or `except CorpusError`, leaking the open `sqlite3.Connection` and raising `ValueError` instead of `CorpusError`.
  2. `manifest.json` fields `schema_version`, `policy_version`, and `allowed_styles` are not verified against `SCHEMA_VERSION`, `POLICY_VERSION`, and `corpus_meta`.
- **Fix**:
  1. Catch `ValueError` (alongside `sqlite3.Error`) inside the `try` block, close `con`, and raise `CorpusError`.
  2. Verify `manifest.get("schema_version") == SCHEMA_VERSION`, `manifest.get("policy_version") == POLICY_VERSION`, and `manifest.get("allowed_styles") == meta_styles_raw` (raising `CorpusError` on mismatch).
- **Regression test**: Tamper `session_count` in `corpus_meta` (re-hashing manifest) to `"not-an-int"` and verify `open_corpus` raises `CorpusError`; also verify manifest `schema_version` mismatch raises `CorpusError`.

### 7. [Low] Include parent `manifest.json` in `source_hash` (and parent capture warnings) for OBS-only sessions

- **File**: `src/session_bot/ingest/transcription_reader.py` (lines 727–749)
- **Bug**: When `primary is None` and `obs_data is not None`, the parent session's `manifest.json` is never added to `hashed_files`, so changes to parent `startedAtUtc`, `endedAtUtc`, or `participants` will not change `source_hash` (relevant for Stage 2's `source_hash`-keyed extraction cache). Also, `discord_rpg_transcription`'s `SummaryTranscriptBuilder.swift` (line 183) carries over parent `manifest.events` warnings when `primary == nil`.
- **Fix**: Always include `manifest_path` in `hashed_files` when `primary is None` (since `primary` already includes it when present), and include coverage warnings from parent `manifest.json` when `primary is None`.
- **Regression test**: Build/discover an OBS-only session, mutate parent `manifest.json` (`endedAtUtc` or `participants`), and verify `source_hash` changes.

### 8. [Low] Minor edge cases

- **ISO-8601 timestamp sorting** (`src/session_bot/ingest/transcription_reader.py` lines 486, 575, 609):
  - Comparing ISO-8601 strings lexicographically breaks when one timestamp has fractional seconds (`2026-09-24T04:01:00.123Z`) and another does not (`2026-09-24T04:01:00Z`, since `'.' < 'Z'`). Parse via `datetime.fromisoformat(...)` (normalizing naive timestamps to UTC, falling back to `datetime.min.replace(tzinfo=UTC)`).
- **Negative or zero `limit` in retrieval** (`src/session_bot/knowledge/retrieval.py` lines 178, 295, 345):
  - SQLite treats `LIMIT -1` as unbounded. Clamp `limit = max(1, limit)` in `resolve_entities`, `search_summaries`, and `search_transcript` (and validate `--limit >= 1` in `ingest/__main__.py`).
- **OBS vs. recorder time origin in `get_transcript_context` warnings** (`src/session_bot/knowledge/retrieval.py` lines 454–466):
  - When `source_kind` is specified, filter timed warnings (`start_us IS NOT NULL`) by `source_kind = ?` so OBS warnings (different clock origin) do not spuriously overlap a recorder timestamp window (keep `start_us IS NULL` session-level warnings).
- **Negative timestamps in CLI `_parse_timestamp_us`** (`src/session_bot/ingest/__main__.py` lines 28–39):
  - Reject negative components in `[HH:]MM:SS` (e.g., `"-1:00"`, `"00:-5"`) with `ValueError`.

---

## Minor Plan / Documentation Follow-ups

1. **Deterministic build test**: Add a unit test calling `build_corpus(..., built_at_utc="2026-11-18T00:00:00Z")` twice to two separate output paths and asserting `stats1.sha256 == stats2.sha256` (guarding the Stage 1 "deterministic SQLite archive" gate).
2. **Stale Stage 0 status headers**: Update the top status line in `PLAN.md` (line 3) and `docs/ARCHITECTURE.md` (line 3) so they no longer say "Stage 0 planning only / unimplemented".
3. **Note for Stage 2**: `docs/ARCHITECTURE.md` (line 73) specifies that `overrides.toml` supports manual edits to event statuses/summaries and table rulings in addition to entities/sessions. Keep that in scope when implementing Stage 2.

---

## Verification Checklist for the Fixing Context

After implementing the fixes and new regression tests:
1. Add targeted mutations for every new/changed test in `scripts/redgreen.py` and run `uv run --offline python scripts/redgreen.py <new/changed test IDs>` (or `--all`).
2. Run `uv run --offline pytest`, `uv run --offline ruff check`, and `uv run --offline mypy`.
3. Update `STATE.md`, `TODO.md`, and `docs/stages/stage1.md` (recording the fix commit and updated test count), then commit locally on `stage/stage1`.
