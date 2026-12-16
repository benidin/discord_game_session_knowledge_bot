# Discord Game Session Knowledge Bot

A Raspberry Pi–friendly Python Discord bot that answers player questions about past RPG sessions (events, NPCs, promises, loot, timelines, quotes, and house rules / table rulings) using transcripts and player-facing summaries produced by `discord_rpg_transcription` and the architecture/safety patterns established in `discord_rpg_rules_bot`.

<!-- template:start - managed by project-template. Change the template, not this block; `copier update` brings changes in. Project rules go below template:end. -->

These are the rules for every coding agent working here (Claude, Gemini/Antigravity, Muse, others). Read the whole file before doing anything. CLAUDE.md only imports it.

This is Ben's personal, single-user project, not a product. Don't keep project facts in your provider's private memory: other agents can't see it. Anything that should last goes in the repo files below.

Procedures that only some work needs are in runbooks. When a rule here names one, read it before doing that work.

## Where things live

| File | Holds | Update |
| --- | --- | --- |
| `STATE.md` | Where things stand now; the handoff to the next agent | Rewritten when a piece of work is finished, in that work's last commit (End of session) |
| `TODO.md` | Open work only, grouped by phase, with stable IDs (T1, T2...) | In the same commit as the work that changes it |
| `docs/decisions.md` | Decisions Ben accepted (D1, D2...) | When Ben decides. An entry is the decision and one line of why, about 400 characters; the detail stays in the review or plan it links. Supersede old entries, never delete |
| `docs/lessons.md` | Mistakes agents made and the rule that prevents a repeat | When something went wrong that a rule would have stopped |
| `docs/architecture.md` | Components, data flow, which code owns which files. What exists, not what was built when: progress is in git and `CHANGELOG.md` | When the structure changes |
| `docs/checks.md` | Manual and live checks Ben deferred or waived, by item ID | When Ben defers or waives a check, and when one is done |
| `docs/plans/` | One plan per feature | Move to `docs/archive/` when done |
| `docs/reviews/` | Reviews of the project's work (Reviews) | In the same turn as the review and as each fix lands. Never archived |
| `docs/runbooks/` | Release, deploy, manual and live test steps; one-time setup. `status.md`, `planning.md`, `size-limits.md`, `git-workflow.md`, `review-writeup.md`, `cross-review.md` and `grilling.md` come from the template; don't edit them | |
| `scratch/` | Logs, probe files, throwaway copies. Git-ignored | Delete your own when the work is done; `just scratch-clean` |
| `CHANGELOG.md` | User-facing changes per version | Each version bump |
| git log | Detailed history | Every commit |

## Size limits

These files are read every session, or often, so each has a limit in characters: `STATE.md` 5,000; this file's Project rules section 8,000; `TODO.md` 12,000, and 500 per item; `docs/lessons.md` 5,000; `docs/decisions.md` 20,000. `just sizes` reports them and never fails. When a file is over, follow `docs/runbooks/size-limits.md`: text moves out to the file it names. Never delete a rule, an open item, a decision or an ID to get under.

Project rules hold only what this block doesn't already say: a rule that differs from it (say which one it replaces) or adds to it. Don't restate a rule from above, even in other words. A lesson from a mistake goes in `docs/lessons.md`. Code conventions, layout and test-suite notes go in `docs/architecture.md` or a runbook, with one line in Project rules naming the file and when to read it.

## Start of session

1. Read this file, `STATE.md`, `TODO.md` and `docs/lessons.md`. Read `docs/decisions.md` before changing anything it covers (and search `docs/archive/decisions*.md` when it doesn't cover it), and a runbook, plan or `docs/architecture.md` when a rule or item here points to it for the work at hand.
2. Run `git status`, `git branch --show-current`, `git log --oneline -10` and `git log --oneline -1 -- STATE.md`. If commits that changed other files came after the last `STATE.md` commit, `STATE.md` is behind: say so, and read `git log` from that commit on before relying on it. A template update commit (`chore: update project-template to <tag>`) doesn't count.
3. If there are uncommitted changes you didn't make, don't touch, stash or commit them. Ask Ben. The exception is a template update left pending: if `.copier-answers.yml` is among them, `copier update` to the tag in its `_commit:` line was applied but its `just check` failed (log in `scratch/template-update-<tag>.log`). Tell Ben. When he asks you to finish it, run `just check`, fix what fails, and commit everything in one commit with the subject `chore: update project-template to <tag>`.

## Status

When Ben asks for the status ("status", "where are we", "what's next"), report only and change nothing, in the order and format in `docs/runbooks/status.md`. "Do T14" means work on that item only, then follow End of session. If the item is marked `plan: needed` or has no marks after its ID, read Work type and planning state in `docs/runbooks/planning.md` before building.

## Phases and milestones

`TODO.md` is grouped by phase and milestone. What the words mean, how IDs are given, and how a phase is opened and closed are in `docs/runbooks/planning.md`: read it before adding, moving or closing `TODO.md` items or headings. IDs never change and are never reused. Each item carries its work type and planning state after the ID, `(feature · plan: needed)`. Don't start a phase until the previous one's "Done when" passes; if Ben asks to skip ahead, say so first. A manual or live check Ben defers or waives moves to `docs/checks.md`, and work he agrees is blocked outside the repo moves under `## Blocked` in `TODO.md`; neither holds its phase after that. Only Ben defers, waives or blocks: ask, don't decide it yourself, and don't invent other sections for waiting work.

## Scope

- If a request can be read two ways and the readings mean different work, ask. Don't pick the bigger reading.
- Do what was asked. Propose extras; don't build them. A yes covers what was asked, not related work.
- If Ben says something that contradicts your suggestion, his statement wins. Confirm before acting.
- Don't refactor, restructure or add tooling outside the task.
- If the project needs a language or platform with no add-on in project-template, stop before writing code and propose one. It must fill every slot: toolchain pin, formatter, linter with warnings as errors, type check, unit tests, regression/integration test location, dependency audit, and `just` recipes. Shell scripts are the exception: `just shell` lints them (Checks) and they need no add-on.
- A project with one platform keeps its code at the root; a project with several has a folder per platform. Going from one to several moves the existing code and configs into a folder, and `copier update` won't do that safely. Stop and plan the move with Ben first.

## Checks

- `just check` runs the format check, lint (warnings fail), type check and tests for every platform here. It must pass before every commit. It prints one line per step and the test runner's summary; a step that fails prints its full output, which is also in `scratch/check-<step>.log`. When the only changed or untracked files are Markdown outside `tests/` and `Tests/`, `just check` and the pre-commit hook run only the Markdown checks (plus gitleaks on commit) and skip code checks; a clean tree or `just check-all` runs the full suite. `just check-verbose` prints everything. `just fmt` formats.
- Markdown links: `just check` also runs `just links` (`scripts/check_links.py`, run by uv) over every relative link in the Markdown files git tracks. The target must be tracked by git and spelled with the exact case. Absolute paths, `file:` links and paths that leave the repo fail, a GitHub-relative `../../commit/<hash>` included: write the full URL. Web links and `#anchors` are not checked. `docs/archive/` and `docs/reviews/` are not scanned.
- Shell scripts: `just check` and the pre-commit hook also run `just shell`: shellcheck, warnings fail, over tracked `*.sh` and `*.bash` files and files with a `sh`, `bash` or `dash` shebang, except `.githooks/` (the template lints those). With none, it passes and shellcheck isn't needed. A deliberate exception gets `# shellcheck disable=SCxxxx` on the line, with the reason. Shell inside justfile recipes isn't checked.
- `justfile` comes from the template; don't edit it. Platform and project recipes go in `project.just`, which the project owns.
- The pre-commit hook checks the whole working tree, not only staged files. If it fails on a file you didn't change, don't fix, stash or revert that file: stop and tell Ben.
- Never use `--no-verify`. Never disable or weaken a lint rule, test or hook to get green. If a rule is wrong, ask Ben.
- A suppression comment (`# noqa` and the like) is for one line where the rule is wrong for that line, with the reason on the line. Say in the commit that you added one.
- A migrated project may carry lint debt Ben approved: a rule ignored on the lint command in `project.just`, a baseline file of recorded findings passed on that command, or a checker in a recipe outside `just check`, each naming a `TODO.md` item (list in `docs/decisions.md`). Never add to that debt. Remove an entry when its item is done.
- Report what you ran and what happened, not what should work.
- Logs, command output you save, probe files and throwaway copies go in `scratch/` (git-ignored). Never write them anywhere else in the repo, and never outside it (the parent folder, the home folder). `scratch/` is disposable: delete your own files when the work is done, and run `just scratch-clean` (removes files older than 7 days) when it has grown. Neither needs Ben's say, and nothing worth keeping belongs there.
- Keep these kinds of evidence separate in `STATE.md`, `TODO.md` and commits: automated tests; built and run locally; UI checked by hand; live service; on device or on another OS. Claim only what actually ran. A cross-compile is not "tested on Windows".

## Tests

- New behavior gets a test. Every bug fix gets a regression test that fails without the fix.
- Prove each new or changed test can fail: see it fail against code without the behavior (write the test first, or break the code in a scratch copy, never in the real files), then see it pass. A failure from a typo or import error doesn't count.
- No tests that restate the implementation or can't fail.
- Unit tests don't touch the network or real accounts. Live or integration tests are separate recipes and run only when Ben asks.

## Reviews

Every review of this project's work (`/code-review`, `/security-review`, a review Ben asks for, a design or plan review, a review of Muse's work) is written up in `docs/reviews/YYYY-MM-DD-<kind>-<scope>.md` in the same turn as the review, and updated in the same turn as each fix. `docs/runbooks/review-writeup.md` has the format, what counts as a review, and how the file is kept current: read it before writing or updating one.

Before proposing a fix in a review, check it against `docs/decisions.md`; if it must go against a decision, name the decision (D-number) and say so in the finding.

A review by an agent other than the one that built the work (Gemini, Muse, another model) follows `docs/runbooks/cross-review.md`: read it before asking for one, doing one, or filing one that came back in chat. A reviewer that only sees GitHub sees only what Ben has pushed.

## Ponytail

Claude Code and Gemini/Antigravity run the ponytail plugin (the smallest change that works). This section doesn't apply to Muse, which can't run it. Where ponytail and this file differ, this file wins:

- If ponytail isn't loaded in a Claude Code session here, tell Ben. It is installed per project: `claude plugin install ponytail@ponytail --scope project`.
- Tests: the Tests section applies, not ponytail's lighter rule. An assert-based self-check doesn't replace a test.
- `/ponytail-review` and `/ponytail-audit` are reviews: write them up as Reviews says.
- A known limit left in the code gets a comment `shortcut: <the limit>, <when to upgrade>`. A `shortcut:` comment is not open work: when Ben decides to act on one, it becomes a `TODO.md` item naming the file and line. Don't save `/ponytail-debt`'s report to a file.

## Grilling

When Ben types `/grill-me` or asks to be grilled on a plan or design, read `docs/runbooks/grilling.md` first: what to read before the first question, how decisions already made are treated, and where the results go. The skill comes from the `mattpocock-skills` plugin, installed per project in Claude Code, and for Gemini/Antigravity from copies in `.agents/skills/`. The plugin's other skills aren't adopted here: the runbook lists the files they must not create, and where one of them differs from this file, this file wins.

## Git

- `main` always passes `just check`.
- A small single-commit change may go straight on `main`. Multi-commit, risky or experimental work goes on a branch named `<agent>/<topic>`: `claude/`, `gemini/`. Before starting a branch or a worktree, read `docs/runbooks/git-workflow.md`: worktrees, `STATE.md` and new IDs on a branch, merging, reverting.
- Commit without asking whenever a coherent piece of work is done and `just check` passes. Keep commits small; split unrelated changes. Report the hash.
- Update `TODO.md` and docs in the same commit as the change they describe. `STATE.md` is rewritten once per piece of work, in its last commit (End of session), not in the commits along the way.
- Commit identity: Ben's GitHub noreply address (`51834232+benidin@users.noreply.github.com`). Before the first commit, check `git config user.email`; if it shows the starcitygames address, stop and tell Ben. Remote: GitHub `benidin` only, never GitLab or anything SCG.
- `git revert`, `git cherry-pick` and `git rebase` create commits without running the hooks, so run `just check` after any of them.
- When a hook refuses a commit, the files stay staged. Commit them again with the problem fixed, or check `git status` before the next commit so they don't ride into it.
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

Nothing tells you a session is over, so `STATE.md` is rewritten when a piece of work is finished: the item or request is done, `just check` passes, and your next reply is the final one for it. Rewrite it too whenever Ben says "handoff", wherever the work stands. Leave it alone in the commits along the way (on a branch it waits for the merge).

- Rewrite all of `STATE.md`; don't patch only the lines your change touched. It holds: date, agent, branch, where things stand, checks not run or not verified, blockers and open questions, next concrete step. It doesn't say what changed or which commands ran: the commits' `What:` and `Validation:` lines hold that, and the status report reads them. Check every line you keep against `TODO.md` and git, and delete what is no longer true.
- `STATE.md` is a handoff, not a reference: under 5,000 characters. Open work goes in `TODO.md` with an ID. Anything still true a month from now goes in `docs/` (which file: `docs/runbooks/size-limits.md`), with at most one line here pointing to it. Something for Ben to do is an item in `TODO.md` or a check in `docs/checks.md`, not a standing line here. Don't repeat a fact another file holds, and don't list commit hashes.
- Rewrite `STATE.md` before the last commit of the piece of work, so it goes in that commit. It gets a commit of its own only when the work is already committed: after a merge, or on "handoff". `git status` is clean, or `STATE.md` explains what's left and why.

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
