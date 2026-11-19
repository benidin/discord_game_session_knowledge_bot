# State — Read First

Updated: 2026-11-18, America/New_York.

## Current Stage

**Stage 2 offline implementation is complete** on branch `stage/stage2` (awaiting Ben's
authorization for the small paid OpenRouter ZDR extraction check on 1–3 real sessions).

No paid API calls, live Discord posts, or Pi deployment have been performed. Both sibling
repositories (`discord_rpg_rules_bot` and `discord_rpg_transcription`) remain untouched.

## Confirmed Decisions (2026-11-18)

Recorded in [docs/DECISIONS.md](docs/DECISIONS.md) (D1–D16). No new decisions added in Stage 2.

## Changes in Stage 2

See [docs/stages/stage2.md](docs/stages/stage2.md) for the full inventory:
- Added hardcoded-ZDR `OpenRouterProvider` (`src/session_bot/providers/openrouter.py`, enforcing
  `zdr: true`, `data_collection: "deny"`, `require_parameters: true`, strict JSON schema support,
  and zero body logging).
- Extended `campaign.toml` (`[extraction]`) and `overrides.toml` (`[events."<event_id>"]`,
  `EntityOverride.replaces`) in `src/session_bot/ingest/overrides.py`.
- Implemented incremental extractor (`src/session_bot/ingest/extractor.py`) producing validated
  per-session JSON sidecars (`entities`, `scenes`, `events`, `review_flags`) keyed by
  `source_hash`, `extractor_version`, and `model_id`, using `campaign-names.json` offline as a
  level-prioritized spelling aid only, with deterministic `segment_id` + entity-anchoring
  validation, capture-gap overlap flagging, 1-attempt bounded repair, and `build_review_report()`.
- Updated `src/session_bot/ingest/builder.py` to merge extracted entities/scenes/events with
  `overrides.toml`, remap segment IDs if `session_num` is pinned after extraction, populate
  `events_fts`, and compute backfill-safe chronological `campaign_snapshot` state.
- Added `get_campaign_state`, `search_events`, `get_entity_timeline`, `get_session_overview`, and
  `get_evidence_segments` in `src/session_bot/knowledge/retrieval.py`, plus CLI `ingest`, `review`,
  `events`, and `state` in `src/session_bot/ingest/__main__.py`.
- Added 16 network-free unit/integration tests and matching `scripts/redgreen.py` mutations.

## Checks Run

- `uv run --offline pytest` — 52 passed (network-free).
- `uv run --offline ruff check` — 0 errors.
- `uv run --offline mypy` — 0 errors (`strict = true`, 19 files).
- `uv run --offline python scripts/redgreen.py tests/test_openrouter_provider.py tests/test_extractor.py tests/test_stage2_archive_and_snapshot.py` — 16/16 Stage 2 tests verified red then green (`m36`–`m50`).

## Live Checks Not Run

- Paid OpenRouter ZDR extraction check on 1–3 real sessions + Session 73 benchmark (awaiting
  Ben's approval in `TODO.md`).
- Live Discord connection / dry-run (Stage 3).
- Raspberry Pi 3B deployment and memory/latency benchmarks (Stage 5).

## Blockers / Open Decisions

- Awaiting Ben's explicit approval to run the small paid Stage 2 extraction check on 1–3 real
  sessions (with `OPENROUTER_API_KEY` or key file path and chosen `campaign.toml` path).

## Next Concrete Action

Either run the Ben-approved small paid OpenRouter ZDR extraction check on 1–3 real sessions (and
verify the Session 73 benchmark questions via `session-kb` archive commands), or begin **Stage 3**
bot plumbing (`config.py`, `credentials.py`, `discord_transport.py`, `gate.py`, `admission.py`,
`state.py`, `retention.py`, `bounded.py`, `usage.py`, `pipeline.py`, `admin.py`, `testmode.py`).
