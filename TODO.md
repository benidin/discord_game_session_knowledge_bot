# TODO

Open work only, grouped by phase (see Phases and milestones in `AGENTS.md`). Delete an item when it is done and verified; the history is in git and `STATE.md`. Every item has an ID (T1, T2...) that never changes or gets reused; new items take the next number. If code is done but a manual or live check is still owed, replace the item with that check and keep its ID. An item is 500 characters or fewer and the file 12,000 or fewer; detail goes in `docs/plans/`, and when the file is over, later phases, later milestones, Later and Open questions move there in that order (see Size limits in `AGENTS.md`).

Phases 0–4 are done (see `STATE.md`). The original roadmap is [docs/archive/PLAN.md](docs/archive/PLAN.md); the TODO.md from before the move to project-template is [docs/archive/TODO-before-template-2026-11-21.md](docs/archive/TODO-before-template-2026-11-21.md).

## Phase 5 — One-Way Mac → Pi Push, Coexistence & Pilot

**Done when:** the Pi has zero network/SSH credentials to the Mac; combined Pi `MemAvailable >= 200 MiB` under load; warm retrieval p95 `< 2 s`; reboot/reconnect/corpus-swap/rollback verified; pilot approved before adding a second campaign profile.

- [ ] T5: Implement Mac-side one-way push (`session-kb push`) and Pi-side `session-kb-admin activate` / `rollback` with zero Pi → Mac credentials.
- [ ] T6: Add hardened `deploy/systemd/discord-session-kb@.service` template and verify installation on Pi 3B.
- [ ] T7: Measure combined Pi 3B RAM (`MemAvailable >= 200 MiB`), warm p95 retrieval `< 2 s`, reboot/reconnect recovery, and atomic corpus swap while running alongside `discord_rpg_rules_bot` (also verify same-channel coexistence with `discord_rpg_rules_bot`, deferred from the Phase 3 dry-run).
- [ ] T8: Finalize and pin channel privacy notice; run single-campaign pilot.
- [ ] T13: Set `answer_model = "meta/muse-ember"` and the D17 token limits in Ben's real deployment profile (outside the repo) before live use.

## Phase 6 — Deferred (On Ben's Request)

**Done when:** Ben says so. Items start only when Ben asks, based on real pilot usage and measured gaps.

- [ ] T9: Add second campaign profile/service from the same release.
- [ ] T10: Add optional "Push to Knowledge Bot" button in `discord_rpg_transcription` (`RPG Manager.app`).
- [ ] T11: Backfill older sessions once raw audio recordings are transcribed.
- [ ] T12: Evaluate hybrid semantic retrieval only if measured real-world misses show alias-aware FTS5 + structured events is insufficient.

## Later (not scheduled)

Phase 4 follow-ups from the model eval (optional, not blocking Phase 5):

- [ ] T1: Add a local `GENERIC_RULES` pattern for "how does <spell/rule> work in OSRIC / AD&D" so Q14-style questions don't cost 2 paid calls ([eval results](docs/stages/stage4-eval-results.md#pipeline-findings-independent-of-model-choice)).
- [ ] T2: Deduplicate recorder/OBS duplicate events at corpus build (e.g. S78-E053/E055), which caused double-counted totals.
- [ ] T3: Improve retrieval coverage for exhaustive and late-session questions (all house rules, full-session recaps, NPC histories): every model missed the same later-session evidence.
- [ ] T4: Trim answer padding: only include capture-gap warnings when they affect the answer.

Lint debt from the move to project-template (D19):

- [ ] T14: Rename the six exception classes N818 flags (`QueueExpired`, `PaidWorkDisabled`, `WorkLimitExceeded`, `QueryBudgetExceeded`, `PartialSend`, `UsageUnavailable`) to end in `Error`, then remove `--ignore N818` from `project.just` and close D19's entry. Decide first: `WorkLimitExceeded`'s name is written into audit records (`answering.py`, `pipeline.py`) and both eval runners import it.

## Open questions

Answer in `docs/decisions.md` when resolved, then delete the question here.
