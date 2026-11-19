# Stage 2 — Incremental Event, Ruling & Entity Extractor (Mac, Offline Implementation)

Date: 2026-11-18  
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
  `tests/test_stage2_archive_and_snapshot.py` — 16 new network-free tests.
- `scripts/redgreen.py` — added mutations `m36`–`m50` covering all 16 Stage 2 tests.

## Verification (Automated / Network-Free)

- `uv run --offline pytest`: 52 passed (36 Stage 1 + 16 Stage 2, network-free).
- `uv run --offline ruff check`: passed (0 issues).
- `uv run --offline mypy`: passed (`mypy --strict`, 0 issues across 19 source/test files).
- `uv run --offline python scripts/redgreen.py tests/test_openrouter_provider.py tests/test_extractor.py tests/test_stage2_archive_and_snapshot.py`:
  16/16 new Stage 2 tests verified red under targeted mutations (`m36`–`m50`) and green on
  unmodified code.

## Live Checks Not Run

- Paid OpenRouter ZDR extraction on 1–3 real sessions and the Session 73 benchmark check
  (requires explicit Ben authorization for paid API calls).
- Live Discord dry-run / runtime Q&A / Raspberry Pi 3B deployment (Stages 3–5).

## Next Concrete Action

Obtain Ben's authorization to run the small paid OpenRouter ZDR extraction check on 1–3 real
sessions and evaluate against the Session 73 benchmark questions, or proceed to Stage 3 if
deferring the live extraction check.
