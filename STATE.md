# State — Read First

Updated: 2026-11-18, America/New_York.

## Current Stage

**Stage 1 (Read-Only Importer & Deterministic SQLite Archive) is complete** on branch `stage/stage1`.

No paid API calls, live Discord posts, or Pi deployment have been performed. Both sibling
repositories (`discord_rpg_rules_bot` and `discord_rpg_transcription`) remain untouched.

## Confirmed Decisions (2026-11-18)

Recorded in [docs/DECISIONS.md](docs/DECISIONS.md) (D1–D16). No new decisions added in Stage 1.

## Changes in Stage 1

See [docs/stages/stage1.md](docs/stages/stage1.md) for the full inventory:
- Initialized Python 3.13 + `uv` package (`pyproject.toml`, `uv.lock`, `scripts/redgreen.py`).
- Implemented strict `campaign.toml` and `overrides.toml` validators + `config/examples/campaign.example.toml`.
- Implemented strictly read-only `discord_rpg_transcription` importer (`manifest.json`, `report.json`,
  `jobs.json`, `events.jsonl`, `attachments/obs.json`, allowlisted `summaries/extended/run-*/`
  preferring `edited.md`, `discord-posts.json`, and `SessionNumberDetector`), failing closed on
  duplicate `sessionId`s across unexcluded folders and OBS path traversal.
- Implemented deterministic SQLite + dual-FTS5 (`entities_fts` trigram; `events_fts`,
  `summaries_fts`, `passages_fts` porter unicode61) + `.manifest.json` SHA-256 builder with
  out-of-order chronological backfill sorting and strict player-audience isolation (`campaign-names.json`
  never ingested; non-allowlisted summary styles excluded and verified absent).
- Implemented read-only corpus opener (`?mode=ro&immutable=1`, SHA-256/schema/policy/audience/style
  checks, 4 MiB cache cap, 2 s `time_budget`) and `session-kb` CLI (`build`, `inspect`, `search`, `context`).
- Addressed all Stage 1 code review findings ([stage1-review.md](docs/stages/stage1-review.md)): FTS5 `bm25`
  column weights, field-by-field session override merging, `DISTINCT` in `resolve_entities`, Unicode
  `_WORD_RE`, `PRAGMA foreign_keys = ON` + `foreign_key_check`, `open_corpus` `ValueError` & manifest
  cross-checks, OBS-only `source_hash` + parent warnings, ISO-8601/limit/timestamp edge cases, and
  updated Stage 0 headers in `PLAN.md` and `docs/ARCHITECTURE.md`.

## Checks Run

- `uv run --offline pytest` — 36 passed (network-free).
- `uv run --offline ruff check` — 0 errors.
- `uv run --offline mypy` — 0 errors (`strict = true`, 13 files).
- `uv run --offline python scripts/redgreen.py --all` — 35/35 existing+new mutations proven red then green, plus `m32` proven red then green after fixing the test fixture (36/36 tests covered).
- Read-only real-session check (`session-kb build/inspect/search/context` against 2 completed
  sessions in `discord_rpg_transcription/captures` into `/tmp`, then cleaned up; zero LLM calls).

## Live Checks Not Run

- Paid OpenRouter ZDR calls (begin in Stage 2/4).
- Live Discord connection / dry-run (Stage 3).
- Raspberry Pi 3B deployment and memory/latency benchmarks (Stage 5).

## Blockers / Open Decisions

- None blocking Stage 2. (Implementation-time per-campaign `campaign.toml` files remain local/gitignored.)

## Next Concrete Action

Begin **Stage 2** (`src/session_bot/ingest/extractor.py` incremental OpenRouter ZDR event/scene/table-ruling/entity extraction, segment-ID validation, rolling `campaign_snapshot`, review summary, and offline unit tests).
