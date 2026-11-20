# State — Read First

Updated: 2026-11-20, America/New_York.

## Current Stage

**Stage 2 (Incremental Event, Ruling & Entity Extractor — "The Map", Mac) is complete** on
branch `stage/stage2`, including the Ben-authorized real-session OpenRouter ZDR extraction
check on Session 73 and follow-up multi-PC / chunk-boundary fixes.

No live Discord posts or Pi deployment have been performed. Both sibling repositories
(`discord_rpg_rules_bot` and `discord_rpg_transcription`) remain untouched.

## Confirmed Decisions (2026-11-18)

Recorded in [docs/DECISIONS.md](docs/DECISIONS.md) (D1–D16). No new decisions added in Stage 2.

## Changes in Stage 2

See [docs/stages/stage2.md](docs/stages/stage2.md) for the full inventory:
- Added hardcoded-ZDR `OpenRouterProvider` (`src/session_bot/providers/openrouter.py`, enforcing
  `zdr: true`, `data_collection: "deny"`, `require_parameters: true`, strict JSON schema support,
  and zero body logging).
- Extended `campaign.toml` (`[extraction]`) and `overrides.toml` (`[events."<event_id>"]`,
  `EntityOverride.replaces`), plus `resolve_character_names()` supporting players who run multiple
  active characters in the same session (`src/session_bot/ingest/overrides.py`).
- Implemented incremental extractor (`src/session_bot/ingest/extractor.py`) producing validated
  per-session JSON sidecars (`entities`, `scenes`, `events`, `review_flags`) keyed by
  `source_hash`, `extractor_version`, and `model_id`, using `campaign-names.json` offline as a
  level-prioritized spelling aid only, with deterministic `segment_id` + entity-anchoring
  validation, capture-gap overlap flagging, intra-session prior-entity continuity across chunks,
  non-final chunk `stopping_point` filtering, 1-attempt bounded repair, and `build_review_report()`.
- Updated `src/session_bot/ingest/builder.py` to merge extracted entities/scenes/events with
  `overrides.toml`, remap segment IDs if `session_num` is pinned after extraction, populate
  `events_fts`, and compute backfill-safe chronological `campaign_snapshot` state.
- Added `get_campaign_state`, `search_events`, `get_entity_timeline`, `get_session_overview`, and
  `get_evidence_segments` in `src/session_bot/knowledge/retrieval.py`, plus CLI `ingest`, `review`,
  `events`, and `state` in `src/session_bot/ingest/__main__.py`.
- Added 20 network-free unit/integration tests and matching `scripts/redgreen.py` mutations
  (including Stage 2 hardening fixes for duplicate `event.seq` rejection, `session_num`-pinned
  sidecar cache-hit remapping, `campaign_snapshot` eviction of superseded rulings/resolved items,
  entity slug collision guarding, and decoupling `format_timestamp_us` into `knowledge/schema.py`).

## Checks Run

- `uv run --offline pytest` — 56 passed (network-free).
- `uv run --offline ruff check` — 0 errors.
- `uv run --offline mypy` — 0 errors (`strict = true`, 19 files).
- `uv run --offline python scripts/redgreen.py` — Stage 2 tests (`m36`–`m54`) plus updated `m11` &
  `m44` verified red then green.
- **Provider-tested real-session check (Ben-approved, 2026-11-19):** ran `session-kb ingest`
  using `google/gemini-3.8-flash` (`reasoning: low`, ZDR enforced) on 1 real session (Session 73,
  3 chunks, 59,327 input + 11,037 output tokens, $0.0859 total, 0 repairs), cross-checked all
  extracted events against verbatim `transcript_segments` and allowlisted summary sections,
  applied multi-PC + `overrides.toml` updates, and rebuilt locally at $0 (`23` events, `22`
  entities, `8` scenes, `2` confirmed `table_ruling` entries) with `session-kb state` / `events` /
  `search` returning exact segment-cited answers. (All local config/sidecars/corpora stay
  gitignored.)

## Live Checks Not Run

- Live Discord connection / dry-run (Stage 3).
- Stage 4 model comparison eval (15–20 real Q&A questions).
- Raspberry Pi 3B deployment and memory/latency benchmarks (Stage 5).

## Blockers / Open Decisions

- None blocking Stage 3.

## Next Concrete Action

Begin **Stage 3** (`src/session_bot/config.py`, `credentials.py`, `discord_transport.py` with
static no-history test, `gate.py`, `admission.py`, `state.py`, `retention.py`, `bounded.py`,
`usage.py`, `pipeline.py`, `admin.py`, `testmode.py`, and `config/examples/profile.example.toml`,
adapted from `discord_rpg_rules_bot`).
