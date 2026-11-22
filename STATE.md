# State

Rewrite this file at the end of every session. It is the handoff to the next agent, who has none of your chat history. Keep it under 5,000 characters; lasting facts go in `docs/` (see End of session in `AGENTS.md`).

- **Date:** 2026-11-21
- **Agent:** Claude Code / claude-opus-5-5
- **Branch:** claude/adopt-template (not merged; Ben decides)

## Where things stand

Phase 4 (Session Q&A Engine) is done: offline implementation verified, paid model comparison eval run, production answer model chosen (D17: `meta/muse-ember`, 2,500-token output cap). Phases 0–3 are done; the Phase 3 live `--test-answers` dry-run was verified on 2026-11-21, with same-channel coexistence deferred by Ben to Phase 5 (T7). Next is Phase 5 (one-way Mac → Pi push, systemd, Pi 3B benchmarks, pilot). Sibling repositories `discord_rpg_rules_bot` and `discord_rpg_transcription` are untouched.

Evidence so far, by kind (details in the Verification Record of [docs/architecture.md](docs/architecture.md)): automated tests 230 passed, network-free; live Discord dry-run verified; provider-tested eval (722 paid calls, $2.55); Pi 3B deployment and benchmarks not run.

Finished stage notes are in [docs/archive/](docs/archive/); the Stage 4 eval plan and results stay in [docs/stages/](docs/stages/) because the eval runner and D18 name those paths. The pre-migration `STATE.md` is [docs/archive/STATE-before-template-2026-11-21.md](docs/archive/STATE-before-template-2026-11-21.md).

## Last session

- Changed: moving the project onto project-template v0.6.0 (MIGRATING.md), in progress on this branch. Planning words changed from stages to phases in `TODO.md`, `STATE.md` and `AGENTS.md`; branch names and old commit messages unchanged.
- Commands run and results: see the migration commits' `Validation:` lines.
- Not run / not verified: filled in when the migration finishes.

## Blockers and open questions

- T13: Ben's real deployment profile (outside the repo) still needs `answer_model = "meta/muse-ember"` and the D17 token limits before live use.
- Rule conflicts from the migration, for Ben: the branch rule in Project rules (`codex/` or `stage/` prefixes) vs the template's `<agent>/<topic>`; completed evidence kept in `STATE.md` vs the template's rewrite-only `STATE.md`.

## Next step

Finish the migration, then Phase 5 starting with T5.
