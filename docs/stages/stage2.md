# Stage 2 — Incremental Event, Ruling & Entity Extractor (Mac)

Date: 2026-11-18 – 2026-11-20  
Branch: `stage/stage2`

## Goal

Implement the offline-verified Mac-side incremental OpenRouter ZDR extraction pipeline ("The Map"):
hardcoded-ZDR OpenRouter provider, incremental per-session JSON sidecar extractor using
`campaign-names.json` strictly as an offline spelling aid, deterministic `segment_id` and
capture-gap validation, non-destructive `overrides.toml` event/entity edits, backfill-safe
chronological `campaign_snapshot` computation, concise post-ingest review checklist, and
Stage 2 SQLite retrieval/CLI commands.

## Files Created / Updated

- `src/session_bot/knowledge/schema.py` — added `VALID_EVENT_CATEGORIES`,
  `VALID_EVENT_STATUSES`, `VALID_CONFIDENCE_LEVELS`, `VALID_REVIEW_STATES`,
  `VALID_QUEST_EFFECTS`, and shared `session_prefix()`.
- `src/session_bot/providers/openrouter.py` — hardcoded-ZDR async `OpenRouterProvider`
  (`PROVIDER_PREFERENCES = {"zdr": True, "data_collection": "deny", "require_parameters": True}`),
  `request_body()` with strict `json_schema` `response_format`, `parse_completion()`, error
  classification (`billing_refused`, `rate_limited`, `retryable`, `ambiguous`), and zero
  body logging.
- `src/session_bot/ingest/overrides.py` — added optional `[extraction]` validation to
  `load_campaign_config()` (`model`, `reasoning_effort`, `temperature`, `max_output_tokens`,
  `max_chunk_chars`, `max_chunks_per_session`), plus `[events."<event_id>"]` (`EventOverride`)
  and `EntityOverride.replaces` in `load_overrides()`.
- `config/examples/campaign.example.toml` — documented commented `[extraction]` example.
- `src/session_bot/ingest/extractor.py` — `EXTRACTOR_VERSION = 1`, read-only
  `campaign-names.json` loader/level-prioritized spelling aid (`load_campaign_names`,
  `detect_opening_level`, `format_campaign_names_aid`), strict `EXTRACTION_JSON_SCHEMA`,
  chunking/merging, deterministic `validate_session_extraction()` (requiring valid transcript
  `segment_id`s on every material event, anti-hallucination anchoring on entities, deterministic
  `overlaps_gap` flagging, and at most 1 bounded repair attempt), incremental sidecar cache
  keyed by `(campaign_id, session_id, source_hash, extractor_version, model_id)`, and
  `build_review_report()` / `format_review_report()`.
- `src/session_bot/ingest/builder.py` — sidecar loading, segment-ID validation and
  `session_num`-pin remapping, cross-session entity resolution & `overrides.toml` merging,
  `scenes` / `events` / `event_entities` / `event_evidence` / `events_fts` population,
  `[events."<event_id>"]` overrides (status/category/summary/exclude/add_entities), and
  backfill-safe chronological `campaign_snapshot` computation.
- `src/session_bot/knowledge/retrieval.py` — `get_campaign_state()`, `search_events()`
  (FTS5 + structured/exhaustive scans), `get_entity_timeline()`, `get_session_overview()`,
  and `get_evidence_segments()`.
- `src/session_bot/ingest/__main__.py` — added `ingest`, `review`, `events`, and `state` CLI
  subcommands; updated `build`, `inspect`, and `search` to include extracted scenes/events/rulings.
- `tests/test_openrouter_provider.py`, `tests/test_extractor.py`,
  `tests/test_stage2_archive_and_snapshot.py` — 20 new network-free tests.
- `scripts/redgreen.py` — added mutations `m36`–`m54` covering all 20 Stage 2 tests.

## Stage 2 Hardening Fixes (2026-11-20)

- `src/session_bot/ingest/extractor.py` — tracked `event_seqs` in `_validate_and_build_chunk()`
  and `validate_session_extraction()` to reject duplicate or `< 1` event `seq` values; added
  `_remap_sidecar_prefix()` in `extract_session()` so pinning `session_num` after extraction
  preserves the sidecar cache hit and persists remapped `-T<NNNN>` segment IDs / `session_num`.
- `src/session_bot/ingest/builder.py` — keyed `active_house_rules` by linked `rule_topic` entity
  ID (falling back to `event_id`) and `outstanding_items` by linked `item` entity ID (falling
  back to `event_id`) so later `confirmed`/`superseded`/`rejected`/`completed`/`failed` events
  replace or evict stale entries in `campaign_snapshot`; indexed `(kind, slugify_id(canonical_name))`
  in `name_kind_lookup` for punctuation variants and disambiguated `base_eid` whenever it already
  exists in `entities_map`.
- `src/session_bot/knowledge/schema.py`, `src/session_bot/knowledge/retrieval.py`,
  `src/session_bot/ingest/builder.py`, `src/session_bot/ingest/extractor.py` — moved
  `format_timestamp_us()` into `knowledge/schema.py` (re-exported in `builder.py`) so
  `session_bot.knowledge` has zero imports from `session_bot.ingest`.

## Verification (Automated / Network-Free)

- `uv run --offline pytest`: 56 passed (36 Stage 1 + 20 Stage 2, network-free).
- `uv run --offline ruff check`: passed (0 issues).
- `uv run --offline mypy`: passed (`mypy --strict`, 0 issues across 19 source/test files).
- `uv run --offline python scripts/redgreen.py` on the 4 new hardening tests (`m51`–`m54`) and
  earlier Stage 2 suite (`m36`–`m50`): verified red under targeted mutations and green on
  unmodified code.

## Verification (Provider-Tested Real-Session Check, 2026-11-19)

- Ben-approved `session-kb ingest` run against 1 real session (Session 73, 1,463 segments,
  3 chunks) using `google/gemini-3.8-flash` (`reasoning_effort = "low"`, ZDR enforced):
  59,327 input + 11,037 output tokens, `$0.0859` total, 0 repair calls.
- Cross-checked all 24 initially extracted events against verbatim `transcript_segments` and
  allowlisted summary sections; verified exact segment-ID citations and numeric accuracy, and
  identified two real-world improvements implemented and unit-tested immediately after:
  1. Multi-character player support (`resolve_character_names()` in `overrides.py` + unique
     display-name guarding in `builder.py`) for players running multiple active PCs in one session.
  2. Suppressing false mid-session `stopping_point` events on non-final chunks and passing
     prior-chunk entities within the same session (`extractor.py`) to reduce entity splitting.
- Applied non-destructive `[[players]]` + `overrides.toml` and rebuilt at `$0` (`23` events,
  `22` entities, `8` scenes, `2` confirmed `table_ruling` entries); verified `session-kb state`,
  `session-kb events`, and `session-kb search` queries (all local configs, sidecars, and test
  corpora remain gitignored).

## Live Checks Not Run

- Live Discord dry-run / runtime Q&A / Raspberry Pi 3B deployment (Stages 3–5).

## Next Concrete Action

Proceed to **Stage 3** (Bot Foundation & Discord Plumbing).
