# Discord Game Session Knowledge Bot

A Raspberry Pi–friendly Python Discord bot that answers player questions about past RPG sessions (events, NPCs, promises, loot, timelines, quotes, and house rules / table rulings) using transcripts and player-facing summaries produced by `discord_rpg_transcription` and the architecture/safety patterns established in `discord_rpg_rules_bot`.

<!-- template:start - managed by project-template. Change the template, not this block; `copier update` brings changes in. Project rules go below template:end. -->

These are the rules for every coding agent working here (Claude, Gemini/Antigravity, Muse, others). Read the whole file before doing anything. CLAUDE.md only imports it.

This is Ben's personal, single-user project, not a product. Don't keep project facts in your provider's private memory: other agents can't see it. Anything that should last goes in the repo files below.

## Where things live

| File | Holds | Update |
| --- | --- | --- |
| `STATE.md` | Where things stand now; the handoff to the next agent. Short: see End of session | When a piece of work is finished, in a commit of its own. Rewrite it, don't patch it: see End of session |
| `TODO.md` | Open work only, grouped by phase, with stable IDs (T1, T2...) | In the same commit as the work that changes it |
| `docs/decisions.md` | Decisions Ben accepted (D1, D2...) | When Ben decides. Supersede old entries, never delete |
| `docs/lessons.md` | Mistakes agents made and the rule that prevents a repeat | When something went wrong that a rule would have stopped |
| `docs/architecture.md` | Components, data flow, which code owns which files | When the structure changes |
| `docs/plans/` | One plan per feature | Move to `docs/archive/` when done |
| `docs/reviews/` | Reviews of the project's work, `YYYY-MM-DD-<kind>-<scope>.md` (see Reviews) | In the same turn as the review and as each fix lands. Never moved to `docs/archive/` |
| `docs/runbooks/` | Release, deploy, manual and live test steps; one-time setup checklists | |
| `scratch/` | Logs, probe files, throwaway copies. Git-ignored | Delete when done |
| `CHANGELOG.md` | User-facing changes per version | Each version bump |
| git log | Detailed history | Every commit |

## Size limits

This file, `STATE.md` and `TODO.md` are read at the start of every session, so each has a limit. When a file is over, move text out as below; never delete a rule, an open item or an ID to get under.

| File | Limit | What moves out, and where |
| --- | --- | --- |
| `STATE.md` | 5,000 characters | Lasting facts. See End of session |
| `AGENTS.md`, Project rules section | 8,000 characters | Procedures and formats (how to write up a review, how to release) go to `docs/runbooks/`; layout, build and design detail goes to `docs/architecture.md`. The rule stays here as one line naming the file |
| `TODO.md`, each item | 500 characters | Background, findings and steps go to `docs/plans/<topic>.md`; the item keeps what is to be done and links the plan |
| `TODO.md`, whole file | 12,000 characters | Move sections out in this order and stop as soon as the file fits: phases after the current one, to `docs/plans/phase-N.md`; milestones after the current one, to `docs/plans/milestone-NX.md`; "Later", to `docs/plans/later.md`; "Open questions", to `docs/plans/open-questions.md`. Items move with their full text and IDs. `TODO.md` keeps each moved section's heading, its "Done when" if it has one, the item count and a link. A phase's or milestone's items come back when it starts |

`just sizes` prints each file against its limit and lists the `TODO.md` items that are over; it reports and never fails. IDs stay unique across `TODO.md` and the files moved out of it: before taking a new ID, check both. A new item for a section that has moved out goes in that section's file. If `TODO.md` is still over with only the current milestone left in it, the milestone is too big: say so in the status report and ask Ben how to split it. For any other file still over, say so and ask Ben.

## Start of session

1. Read this file, `STATE.md`, `TODO.md` and `docs/lessons.md`. Read `docs/decisions.md` before changing anything it covers, and a runbook, plan or `docs/architecture.md` when a rule or item here points to it for the work at hand.
2. Run `git status`, `git branch --show-current`, `git log --oneline -10` and `git log --oneline -1 -- STATE.md`. If commits that changed other files came after the last `STATE.md` commit, `STATE.md` is behind: say so, and read `git log` from that commit on before relying on it.
3. If there are uncommitted changes you didn't make, don't touch, stash or commit them. Ask Ben.

## Status

When Ben asks for the status ("status", "where are we", "what's next"), report only; change nothing. Read the start-of-session files first, then answer in this order:

1. **Where things stand:** the current phase and milestone, from `STATE.md`.
2. **Last session:** what changed, and what was not verified.
3. **Blockers:** anything waiting on Ben, including open questions (in `TODO.md` or `docs/plans/open-questions.md`).
4. **Next items:** 3 to 5 open `TODO.md` items by ID, each with a one-line reason, taken from the earliest phase or milestone whose "Done when" hasn't passed. Suggest a later item only when that phase is blocked on Ben, and say so.
5. **Git:** branch, uncommitted changes, and branches not merged into `main`. Leave out push state; Ben handles the remote.
6. **Drift:** anything in `STATE.md` or `TODO.md` that git or the files contradict, and any file over its size limit (run `just sizes`).

If Drift lists anything wrong in `STATE.md`, offer to fix it, and on Ben's yes rewrite it as End of session says. End by asking which item to work on. "Do T14" means work on that item only, then follow End of session. If T14 is not in `TODO.md`, it is in a file under `docs/plans/`; if it belongs to a phase or milestone that hasn't started, say so before working on it.

## Phases and milestones

Every project uses these words the same way:

- **Phase:** a large, sequential chunk of work with a "Done when" line. Don't start a phase until the previous one's "Done when" passes; if Ben asks to skip ahead, say so first.
- **Milestone:** an optional ordered slice of a phase (1A, 1B), with its own "Done when".
- **Item:** one unit of work in `TODO.md` with an ID (T1, T2...). IDs count up across the whole file and never change or get reused; an item that moves to another phase keeps its ID.
- **Stage** is not a planning word. It is kept for steps in a running pipeline or CI.
- When a phase's or milestone's last item is done and its "Done when" passes, note it with the date in `STATE.md` and remove the empty heading from `TODO.md`. If the next phase or milestone was moved out to `docs/plans/`, move its items back into `TODO.md` and delete that file.

## Scope

- If a request can be read two ways and the readings mean different work, ask. Don't pick the bigger reading.
- Do what was asked. Propose extras; don't build them. A yes covers what was asked, not related work.
- If Ben says something that contradicts your suggestion, his statement wins. Confirm before acting.
- Don't refactor, restructure or add tooling outside the task.
- If the project needs a language or platform with no add-on in project-template, stop before writing code and propose one. It must fill every slot: toolchain pin, formatter, linter with warnings as errors, type check, unit tests, regression/integration test location, dependency audit, and `just` recipes.
- A project with one platform keeps its code at the root; a project with several has a folder per platform. Going from one to several moves the existing code and configs into a folder, and `copier update` won't do that safely. Stop and plan the move with Ben first.

## Checks

- `just check` runs the format check, lint (warnings fail), type check and tests for every platform here. It must pass before every commit. It prints one line per step and the test runner's summary; a step that fails prints its full output, which is also in `scratch/check-<step>.log`. `just check-verbose` prints everything. `just fmt` formats.
- `justfile` comes from the template; don't edit it. Platform and project recipes go in `project.just`, which the project owns.
- The pre-commit hook checks the whole working tree, not only staged files. If it fails on a file you didn't change, don't fix, stash or revert that file: stop and tell Ben.
- Never use `--no-verify`. Never disable or weaken a lint rule, test or hook to get green. If a rule is wrong, ask Ben.
- A suppression comment (`# noqa` and the like) is for one line where the rule is wrong for that line, with the reason on the line. Say in the commit that you added one.
- A migrated project may carry lint debt Ben approved: a rule ignored on the lint command in `project.just`, a baseline file of recorded findings passed on that command, or a checker in a recipe outside `just check`, each naming a `TODO.md` item (list in `docs/decisions.md`). Never add to that debt. Remove an entry when its item is done.
- Report what you ran and what happened, not what should work.
- Logs, command output you save, probe files and throwaway copies go in `scratch/` (git-ignored). Never write them anywhere else in the repo, and never outside it (the parent folder, the home folder).
- Keep these kinds of evidence separate in `STATE.md`, `TODO.md` and commits: automated tests; built and run locally; UI checked by hand; live service; on device or on another OS. Claim only what actually ran. A cross-compile is not "tested on Windows".

## Tests

- New behavior gets a test. Every bug fix gets a regression test that fails without the fix.
- Prove each new or changed test can fail: see it fail against code without the behavior (write the test first, or break the code in a scratch copy, never in the real files), then see it pass. A failure from a typo or import error doesn't count.
- No tests that restate the implementation or can't fail.
- Unit tests don't touch the network or real accounts. Live or integration tests are separate recipes and run only when Ben asks.

## Reviews

- Every review of this project's work is written up in `docs/reviews/YYYY-MM-DD-<kind>-<scope>.md`, in the same turn as the review: `/code-review`, `/security-review`, a review Ben asks for, a design or plan review, a review of Muse's work. `<kind>` is the sort of review (`code-review`, `plan-review`); `<scope>` is what was reviewed (a version, milestone, branch or area). Writing about the project's subject (a campaign's encounter reviews) is content, not a review, and so is an assessment of something else (another project, a library). `docs/runbooks/review-writeup.md` says what counts.
- Use the format in `docs/runbooks/review-writeup.md`: a header saying what was reviewed and how, a findings table with a status per finding, and how the fixes were checked.
- Update the file in the same turn as each fix and name it in that fix's commit (`Source: docs/reviews/<file>`). A choice Ben makes about a finding goes in `docs/decisions.md` too.
- Reviews stay in `docs/reviews/`; they never move to `docs/archive/`. Older reviews keep their file names and wording. After the review, only a finding's status and fix notes change; a requirement that comes out of a review goes in `docs/architecture.md` or `docs/decisions.md`, linking the review.

## Git

- `main` always passes `just check`.
- A small single-commit change may go straight on `main`. Multi-commit, risky or experimental work goes on a branch named `<agent>/<topic>`: `claude/`, `gemini/`.
- Agents working at the same time each get their own worktree: `git worktree add ../discord-game-session-knowledge-bot-<topic> -b <agent>/<topic>`. Never two agents in one working tree.
- On a branch, leave `STATE.md` alone; rewrite it on `main` right after the merge. Two branches that both rewrite it always conflict.
- A new `TODO.md` item added on a branch gets its ID when the branch is rebased onto `main` for the merge: if `main` has taken that number since, give yours the next free one. An ID is fixed once it is on `main`.
- Commit without asking whenever a coherent piece of work is done and `just check` passes. Keep commits small; split unrelated changes. Report the hash.
- Update `TODO.md` and docs in the same commit as the change they describe. `STATE.md` is not part of those commits: it is rewritten once, when the piece of work is finished (End of session).
- Merge your own branch when the work Ben asked for is done: `git rebase main`, `just check`, then in the main checkout `git merge --ff-only <branch>`, then delete the branch and its worktree. If the main checkout has uncommitted changes, or the rebase conflicts in a way you can't resolve with certainty, stop and tell Ben.
- Commit identity: Ben's GitHub noreply address (`51834232+benidin@users.noreply.github.com`). Before the first commit, check `git config user.email`; if it shows the starcitygames address, stop and tell Ben. Remote: GitHub `benidin` only, never GitLab or anything SCG.
- Revert with `git revert --no-commit <hash>` and then a normal `git commit` with the full message (type `revert`). A plain `git revert`, `git cherry-pick` or `git rebase` creates commits without running the hooks, so run `just check` after any of them. Merge commits keep git's own message; the hook lets them through.
- Never push, add or change remotes, force-push, rewrite `main`'s history, or run `git reset --hard` / `git clean` over work you didn't make.
- Ben handles the remote. Don't track or record push state (what's pushed, ahead or behind) in `STATE.md` or anywhere else.
- Commit message (the commit-msg hook checks the subject, `Validation:` and `Agent:`):

  ```
  fix: retry upload when the token expires

  What: what changed, naming files and functions.
  Why: the failure or need, concretely.
  Validation: commands run and results; what was not run.
  Source: Ben's request | docs/reviews/2026-11-21-x.md | agent-found
  Agent: <tool> / <model>
  ```

  Types: feat, fix, docs, test, refactor, perf, build, chore, revert. Subject 72 characters or fewer. Ben's own commits use `Agent: Ben`.
- Versions use SemVer. Bump only when shipped code changed: patch for fixes, minor for features, major only when Ben says. Each bump gets a `CHANGELOG.md` entry. Tag `vX.Y.Z` when Ben calls something a release.
- Backup: `just backup` writes a git bundle to `$PROJECT_BACKUP_DIR`.

## Secrets and outside systems

- Never read, print or commit real secrets: `.env` files, keys, tokens, credentials. `.env.example` lists the names with fake values.
- The pre-commit hook runs gitleaks. If it flags something, take the secret out; don't bypass the hook.
- Never run CLIs that act on hosted infrastructure with Ben's credentials (gcloud, gsutil, kubectl, aws, az, terraform, helm, docker push and the like). Give Ben the command.
- No paid API calls, real messages, account changes or deployments unless Ben asked for that specific action.

## End of session

Nothing tells you a session is over, so `STATE.md` is rewritten when a piece of work is finished: the item or request is done, `just check` passes, and your next reply is the final one for it. Rewrite it too whenever Ben says "handoff", wherever the work stands. Leave it alone in the commits along the way (on a branch it waits for the merge; see Git).

- Rewrite all of `STATE.md`; don't patch only the lines your change touched. It holds: date, agent, branch, what changed, commands run and results, checks not run, blockers and open questions, next concrete step. Check every line you keep against `TODO.md` and git, and delete what is no longer true.
- Open work goes in `TODO.md` with an ID, not in a list here. Don't repeat a fact another file holds: the template version is in `.copier-answers.yml`.
- Don't list commit hashes: a commit can't name itself, and `git log` has them.
- Commit all finished work, then `STATE.md` in a commit of its own. `git status` is clean, or `STATE.md` explains what's left and why.

`STATE.md` is a handoff, not a reference. Every agent reads it at every start, so keep it under 5,000 characters. Anything that will still be true a month from now goes elsewhere, with one line in `STATE.md` pointing to it if the next agent needs it:

- How the project is built, components, engine and library choices and what is verified about them: `docs/architecture.md`.
- Why something was chosen: `docs/decisions.md`.
- One-time setup and checklists for Ben: `docs/runbooks/`.
- Open work, including checks still owed: `TODO.md`.
- What happened in earlier sessions: `git log`.

<!-- template:end -->

## Project rules

Project-specific rules go here. Template updates leave your edits here alone.

- Platforms: python.
- Commands: `just` lists them all. `just check` before every commit.

### Read and establish scope

1. Read `STATE.md`, `docs/decisions.md`, and `TODO.md` before changing anything. `docs/archive/PLAN.md` is the original roadmap, kept as history only.
2. Read the relevant design document (`docs/architecture.md`, `docs/PRIVACY.md`, `docs/runbooks/pi-operations.md`) and phase notes under `docs/plans/` (finished ones in `docs/archive/`) for the phase being worked on.
3. State the phase and bounded deliverable. Work only within the current user's authorization. This initial Phase 0 repository is a planning deliverable; it does not itself authorize implementation, paid API calls, or live deployment. A later instruction supplies that authorization.
4. Resolve material open choices with Ben. Do not silently turn a recommendation, placeholder, or guessed default into an accepted requirement.

### Project boundaries

- This repository is independent of `/Users/ben/Personal_Projects/discord_rpg_rules_bot` and `/Users/ben/Personal_Projects/discord_rpg_transcription`.
  - Inspect `discord_rpg_rules_bot` as reference only; do not modify it, import from it by path, or read its credentials or runtime databases.
  - Read `discord_rpg_transcription` session directories strictly **read-only** when ingesting; never modify audio, manifests, transcripts, or summaries in that repository unless Ben explicitly authorizes a separate change there (e.g., a future push button in `RPG Manager.app`).
- One maintained codebase supporting multiple campaigns/games via separate profiles, credentials, corpora, state databases, and service instances.
- Keep the approved mention/privacy contract, explicit guild/channel/role authorization, player-facing audience isolation (no GM notes or unvisited adventure spoilers), OpenRouter ZDR enforcement, OpenRouter-managed dollar caps, bounded work limits, and one-way Mac → Pi push boundary mandatory. No model output may choose a profile, key, model, corpus, or access policy.
- Never give the Pi network/SSH access into the MacBook. Data flows strictly Mac → Pi.
- No raw gateway payload logging, ordinary message archives, channel-history collection (enforced by static source test), attachment download, URL fetching, shell tools, or general chatbot mode.
- Never commit credentials, real deployment profiles, real `campaign.toml`, transcripts, extracted campaign sidecars, built corpora, runtime databases, or private evaluation inputs. Example values must be visibly fake.
- No paid API calls, live Discord posts, or Pi deployment merely to finish an offline phase.
- Do not claim deployed privacy, cost containment, spoiler isolation, or Pi adequacy from code review or mocks alone. Separate planned, implemented, automated-tested, live-Discord-tested, provider-tested, and actual-Pi-tested evidence.

### Tests

- Add tests that guard real boundaries, failure modes, accepted decisions, or regressions — never tests that restate constants or cannot fail.
- Verify every new or changed test goes red, then green using `scripts/redgreen.py <test IDs>` (mutation in a scratch copy, never in real files). Record verification in phase notes.

### Git and handoffs

- Local Git only unless Ben explicitly requests a remote or push. Never push corpora, transcripts, or campaign data to a public remote.
- Do not reset existing user work.
- `TODO.md` holds open work only; finished evidence goes in the phase's notes under `docs/plans/` (`docs/archive/` once finished).
