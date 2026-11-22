# Discord Game Session Knowledge Bot

A Raspberry Pi–friendly Python Discord bot that answers player questions about past RPG sessions (events, NPCs, promises, loot, timelines, quotes, and house rules / table rulings) using transcripts and player-facing summaries produced by `discord_rpg_transcription` and the architecture/safety patterns established in `discord_rpg_rules_bot`.

## Status

**Phase 4 (Session Q&A Engine) complete;** Phase 5 (one-way Mac → Pi push, Pi deployment and pilot) is next. Not yet deployed to the Pi. Current state: [STATE.md](STATE.md).

## Key Documents

- [docs/archive/PLAN.md](docs/archive/PLAN.md) — Original roadmap (Stages 0–6), repository layout, and completion gates (archived; partly out of date). Open phases are in [TODO.md](TODO.md).
- [docs/decisions.md](docs/decisions.md) — Accepted decisions (D1–D16) separated from open implementation-time choices.
- [docs/architecture.md](docs/architecture.md) — Multi-layer SQLite FTS5 knowledge map, `discord_rpg_transcription` read-only contract, Mac → Pi one-way push boundary, and bounded runtime pipeline.
- [docs/PRIVACY.md](docs/PRIVACY.md) — Minimal Discord intents, friend-transcript privacy, hardcoded OpenRouter ZDR, rolling retention, and draft channel notice.
- [docs/runbooks/pi-operations.md](docs/runbooks/pi-operations.md) — Raspberry Pi 3B coexistence with `discord_rpg_rules_bot`, systemd layout, one-way deploy/rollback, and operator controls.
- [STATE.md](STATE.md) — Current handoff state.
- [TODO.md](TODO.md) — Open work only.
