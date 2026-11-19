# State — Read First

Updated: 2026-11-18, America/New_York.

## Current Stage

**Stage 0 (planning) is complete** and committed locally in `discord_game_session_knowledge_bot`.

No runtime code, ingestion scripts, corpora, credentials, paid API calls, live Discord tests, or Pi deployment have been performed. Both sibling repositories (`discord_rpg_rules_bot` and `discord_rpg_transcription`) were inspected read-only and left completely untouched.

## Confirmed Decisions (2026-11-18)

Recorded in [docs/DECISIONS.md](docs/DECISIONS.md) (D1–D16):

- Separate Discord bot service(s) independent of `discord_rpg_rules_bot`; one codebase supporting multiple campaigns (e.g., 2 games) via separate per-campaign profiles, credentials, corpora, and state DBs.
- Player-facing scope only for v1, explicitly including **house rules and table rulings** made during play; strict exclusion of GM-only summary styles and unvisited Foundry adventure names.
- Strict **one-way Mac → Pi** push boundary (Pi never has SSH/network access into the MacBook); CLI push now, cleanly compatible with a future button in `RPG Manager.app`.
- Transcriber-only inputs (`discord_rpg_transcription`) for now; schema and incremental builder designed for out-of-order backfilling once older audio sessions are transcribed later.
- Full carry-over of `discord_rpg_rules_bot` defaults (mention-required initial + follow-up, Message Content Intent OFF, role gate + D15 reply, rolling 2-month retention, operator-only `forget`, hardcoded OpenRouter ZDR, OpenRouter-managed dollar caps, `@bot usage`/`help`/`report`, audit mode initially, Python 3.13 + uv + SQLite FTS5).
- Models (answer, classifier, offline extractor) must remain profile-configurable; starting baseline is `google/gemini-3.8-flash` + `google/gemini-3.1-flash-lite`, with a Stage 4 eval planned for newer Google ZDR models.

## Files Created

- `.gitignore`, `AGENTS.md`, `README.md`, `PLAN.md`, `STATE.md`, `TODO.md`
- `docs/DECISIONS.md`, `docs/ARCHITECTURE.md`, `docs/PRIVACY.md`, `docs/RUNBOOK.md`

## Checks Run

- Documentation-only stage: verified all local Markdown links resolve, code fences are balanced, and `git diff --check` is clean. No runtime tests apply yet.

## Open / Implementation-Time Items

- Confirm whether Ben wants to start **Stage 1** (read-only `discord_rpg_transcription` importer + deterministic SQLite FTS5 archive + local search CLI) next.
- Implementation-time inputs (not blocking Stage 1): Discord bot IDs/tokens, channel/role IDs, OpenRouter keys/caps, exact Stage 4 model selection, per-campaign `campaign.toml` player-to-character mappings, final channel privacy notice wording.

## Next Concrete Action

Await Ben's authorization to start **Stage 1** (`pyproject.toml`/`uv.lock`, `scripts/redgreen.py`, `campaign.toml` loader, read-only `discord_rpg_transcription` importer, SQLite FTS5 schema/builder, player-audience enforcement, backfill-safe ordering, local CLI search, and offline unit tests).
