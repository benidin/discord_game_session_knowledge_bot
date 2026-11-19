# Stage 1 — Read-Only Importer & Deterministic SQLite Archive (Mac, Offline)

Date: 2026-11-18  
Branch: `stage/stage1`

## Goal

Initialize the Python 3.13 / `uv` package and implement the offline Mac-side ingestion pipeline:
strict `campaign.toml` & `overrides.toml` configuration, strictly read-only `discord_rpg_transcription`
discovery/parsing, player-audience enforcement, deterministic SQLite + dual-FTS5 + SHA-256
manifest building with out-of-order backfill support, read-only corpus opening, and local CLI search.

## Files Created

- `pyproject.toml`, `uv.lock` — Python 3.13 project configuration (`uv_build`, `discord.py>=2.5`,
  `aiohttp>=3.10`, `pytest`, `ruff`, `mypy --strict`) and `session-kb` console entrypoint.
- `config/examples/campaign.example.toml` — visibly fake example campaign configuration.
- `src/session_bot/__init__.py`, `src/session_bot/ingest/__init__.py`, `src/session_bot/knowledge/__init__.py`
- `src/session_bot/knowledge/schema.py` — `SCHEMA_VERSION = 1`, `POLICY_VERSION = 1`,
  `DISALLOWED_PLAYER_STYLES`, relational tables (`corpus_meta`, `sessions`, `participants`,
  `entities`, `entity_aliases`, `scenes`, `events`, `event_entities`, `event_evidence`,
  `campaign_snapshot`, `summary_sections`, `transcript_segments`, `transcript_passages`,
  `source_warnings`), B-tree indexes, and dual FTS5 indexes (`entities_fts` trigram;
  `events_fts`, `summaries_fts`, `passages_fts` porter unicode61).
- `src/session_bot/ingest/overrides.py` — strict consuming TOML validators (`load_campaign_config`,
  `load_overrides`) and session-ranged character resolution (`resolve_character_name`).
- `src/session_bot/ingest/transcription_reader.py` — read-only importer for `manifest.json`,
  `transcription/report.json`, `transcription/jobs.json`, `transcription/events.jsonl`,
  `attachments/obs.json` + OBS transcripts (with path-traversal guard), allowlisted
  `summaries/extended/run-*/` (preferring `edited.md` over `generated.md`), `discord-posts.json`,
  and `detect_session_number` (`SessionNumberDetector` port).
- `src/session_bot/ingest/builder.py` — deterministic chronological builder (`build_corpus`),
  Markdown section splitter, ~75 s / 60 s-stride overlapping passage windowing, atomic `.building`
  swap + `VACUUM` + `PRAGMA integrity_check` + `.manifest.json` SHA-256 sidecar.
- `src/session_bot/knowledge/corpus.py` — read-only opener (`?mode=ro&immutable=1`), manifest
  SHA-256 / campaign / schema / policy / audience / disallowed-style checks, 4 MiB cache cap,
  and 2.0 s `time_budget` progress handler.
- `src/session_bot/knowledge/retrieval.py` — `list_sessions`, `resolve_entities` (exact + trigram),
  `search_summaries`, `search_transcript`, and `get_transcript_context`.
- `src/session_bot/ingest/__main__.py` — `session-kb` CLI (`build`, `inspect`, `search`, `context`).
- `scripts/redgreen.py` — mutation-based red/green verification covering all 28 Stage 1 tests.
- `tests/test_campaign_config.py`, `tests/test_transcription_reader.py`, `tests/test_corpus_build_and_search.py`

## Verification

- `uv run --offline pytest`: 36 passed (network-free).
- `uv run --offline ruff check`: passed (0 issues).
- `uv run --offline mypy`: passed (`mypy --strict`, 0 issues across 13 source/test files).
- `uv run --offline python scripts/redgreen.py`: all 36 tests verified red under targeted
  mutations and green on unmodified code (`--all` for 35/36, plus targeted `m32` run after
  fixture update).
- Read-only real-session check against 2 completed sessions in `discord_rpg_transcription/captures`
  (written to a temporary `/tmp` output and removed afterward, zero LLM calls, source folders
  untouched): built 1,717 segments, 109 passages, and 22 summary sections (`1,175,552` bytes),
  excluded 1 non-allowlisted custom style ID, resolved a `discord-posts.json` recap link, and
  returned exact timestamped `session-kb search` and `session-kb context` hits.

## Notes & Next Step

- Observed in real `captures/`: two directories shared the same `sessionId` (a named copy alongside
  the original timestamped folder), and spoken session numbers are not always present in the first
  20 minutes (`2026-09-24-nark-session73` required `session_overrides` to pin `session_num = 73`).
  Both behaviors are handled cleanly via `exclude_directories` and `[session_overrides]` in
  `campaign.toml`.
- Next step: **Stage 2** (`extractor.py` incremental OpenRouter ZDR event/ruling/entity extraction,
  segment-ID validation, rolling `campaign_snapshot`, and review report).
