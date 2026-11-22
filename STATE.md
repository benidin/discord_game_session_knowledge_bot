# State

Rewrite this file at the end of every session. It is the handoff to the next agent, who has none of your chat history. Keep it under 5,000 characters; lasting facts go in `docs/` (see End of session in `AGENTS.md`).

- **Date:** 2026-11-21
- **Agent:** Claude Code / claude-opus-5-5
- **Branch:** main

## Where things stand

Phase 4 (Session Q&A Engine) is done: offline implementation verified, paid model comparison eval run, production answer model chosen (D17: `meta/muse-ember`, 2,500-token output cap). Phases 0–3 are done; the Phase 3 live `--test-answers` dry-run was verified on 2026-11-21, with same-channel coexistence deferred by Ben to Phase 5 (T7). Next is Phase 5 (one-way Mac → Pi push, systemd, Pi 3B benchmarks, pilot). Sibling repositories `discord_rpg_rules_bot` and `discord_rpg_transcription` are untouched.

Evidence so far, by kind (details in the Verification Record of [docs/architecture.md](docs/architecture.md)): automated tests 230 passed, network-free; live Discord dry-run verified; provider-tested eval (722 paid calls, $2.55); Pi 3B deployment and benchmarks not run.

Finished stage notes are in [docs/archive/](docs/archive/); the Stage 4 eval plan and results stay in [docs/stages/](docs/stages/) because the eval runner and D18 name those paths. The pre-migration `STATE.md` is [docs/archive/STATE-before-template-2026-11-21.md](docs/archive/STATE-before-template-2026-11-21.md).

## Last session

- 2026-11-22: at Ben's request, remote `origin` added (GitHub `benidin/discord_game_session_knowledge_bot`; nothing pushed or fetched) and `copier update` at v0.6.3 set `has_remote: true` (Muse off), which drops the "no remote" sentence from the Backup rule in `AGENTS.md`. The repo holds campaign content (D18); the Project rule against pushing it to a public remote still applies.
- Changed: moved the project onto project-template v0.6.0 (MIGRATING.md, one commit per step). Template files and `just` recipes added; old rules kept under Project rules in `AGENTS.md`; docs moved to the template layout (`docs/decisions.md`, `docs/architecture.md`, `docs/runbooks/pi-operations.md`, finished stage notes and `PLAN.md` in `docs/archive/`); planning words changed from stages to phases; `TODO.md` items got IDs T1–T14. Code changes: `ruff format`, PT018 assert splits in tests, two unused locals renamed in `ingest/builder.py`, three `# noqa: RUF001` on intentional characters in regexes, long `scripts/redgreen.py` anchors split (values unchanged). Lint exceptions Ben approved are in D19 (N818 debt, T14). Ben settled the rule conflicts in D20 (template branch names and `STATE.md`). `main` was fast-forwarded to the migration branch, so it now has Phase 4 (`stage/stage4`) and the migration; the old `stage/*` branches are kept.
- Commands run and results: `just check` passes (format check, ruff, mypy on 52 files, pytest 230 passed); `scripts/redgreen.py --all` 236 reds, 0 problems; `just secrets` no leaks; `just sizes` all ok; hooks on via `just setup`.
- Not run / not verified: `just audit-deps` (needs network); no live Discord, provider or Pi checks (none needed: no behavior change).

## Blockers and open questions

- T13: Ben's real deployment profile (outside the repo) still needs `answer_model = "meta/muse-ember"` and the D17 token limits before live use.

## Next step

Phase 5, starting with T5 (one-way push CLI and Pi-side activate/rollback). T13 is owed before any live use.
