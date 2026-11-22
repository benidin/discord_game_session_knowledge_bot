# TODO (Open Work Only)

Completed stages and evidence belong in [STATE.md](../../STATE.md) and [docs/stages/](../stages/).

## Stage 4 follow-ups from the model eval (optional, not blocking Stage 5)

- [ ] Add a local `GENERIC_RULES` pattern for "how does <spell/rule> work in OSRIC / AD&D" so Q14-style questions don't cost 2 paid calls ([eval results](../stages/stage4-eval-results.md#pipeline-findings-independent-of-model-choice)).
- [ ] Deduplicate recorder/OBS duplicate events at corpus build (e.g. S78-E053/E055), which caused double-counted totals.
- [ ] Improve retrieval coverage for exhaustive and late-session questions (all house rules, full-session recaps, NPC histories): every model missed the same later-session evidence.
- [ ] Trim answer padding: only include capture-gap warnings when they affect the answer.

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
