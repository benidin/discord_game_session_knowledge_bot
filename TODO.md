# TODO (Open Work Only)

Completed stages and evidence belong in [STATE.md](STATE.md) and [docs/stages/](docs/stages/).

## Stage 4 — Session Q&A Engine & Model Eval

- [ ] Run a small Ben-approved paid eval (~15–20 real Narkhazar campaign questions on Sessions 73–79) comparing `google/gemini-3.8-flash` (baseline) against `anthropic/claude-haiku-5.5`, `meta/muse-ember`, `deepseek/deepseek-v4.1-flash` (Google provider only), and `google/gemini-4-hydrogen`, and record chosen models in `docs/DECISIONS.md` ([offline Stage 4 evidence](docs/stages/stage4.md)).

## Stage 5 — One-Way Mac → Pi Push, Coexistence & Pilot

- [ ] Implement Mac-side one-way push (`session-kb push`) and Pi-side `session-kb-admin activate` / `rollback` with zero Pi → Mac credentials.
- [ ] Add hardened `deploy/systemd/discord-session-kb@.service` template and verify installation on Pi 3B.
- [ ] Measure combined Pi 3B RAM (`MemAvailable >= 200 MiB`), warm p95 retrieval `< 2 s`, reboot/reconnect recovery, and atomic corpus swap while running alongside `discord_rpg_rules_bot` (also verify same-channel coexistence with `discord_rpg_rules_bot`, deferred from Stage 3 dry-run).
- [ ] Finalize and pin channel privacy notice; run single-campaign pilot.

## Stage 6 — Deferred (On Ben's Request)

- [ ] Add second campaign profile/service from the same release.
- [ ] Add optional "Push to Knowledge Bot" button in `discord_rpg_transcription` (`RPG Manager.app`).
- [ ] Backfill older sessions once raw audio recordings are transcribed.
- [ ] Evaluate hybrid semantic retrieval only if measured real-world misses show alias-aware FTS5 + structured events is insufficient.
