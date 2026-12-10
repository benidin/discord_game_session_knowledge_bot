# Status report

Managed by project-template: `copier update` changes this file. The rule is in `AGENTS.md` (Status); this is the format.

When Ben asks for the status ("status", "where are we", "what's next"), report only; change nothing. Read the start-of-session files first, then answer in this order:

1. **Where things stand:** the current phase and milestone, from `STATE.md`.
2. **Last session:** what changed and what ran, from git: the `What:` and `Validation:` lines of the commits between the last two `STATE.md` commits, the last one included (`git log --oneline -2 -- STATE.md` gives the two; `git log --format=%B <older>..<newer>` the messages). What was not verified, from `STATE.md`.
3. **Blockers:** anything waiting on Ben, including open questions (in `TODO.md` or `docs/plans/open-questions.md`) and items under `## Blocked`. For the checks owed in `docs/checks.md`, give the count and what they wait on, not the list.
4. **Next items:** 3 to 5 open `TODO.md` items by ID, each with its work type and planning state and a one-line reason, taken from the earliest phase or milestone whose "Done when" hasn't passed. Suggest a later item only when that phase is blocked on Ben, and say so. Write "grill first" on an item marked `plan: needed` and "not assessed" on one with no marks (`planning.md`, Work type and planning state).
5. **Git:** branch, uncommitted changes, and branches not merged into `main`. Leave out push state; Ben handles the remote.
6. **Drift:** anything in `STATE.md` or `TODO.md` that git or the files contradict, any file over its size limit, and how many `TODO.md` items have no marks (run `just sizes` for both).

If Drift lists anything wrong in `STATE.md`, offer to fix it, and on Ben's yes rewrite it as End of session in `AGENTS.md` says. End by asking which item to work on.

"Do T14" means work on that item only, then follow End of session. If T14 is not in `TODO.md`, it is in a file under `docs/plans/`; if it belongs to a phase or milestone that hasn't started, say so before working on it. If it is marked `plan: needed` or has no marks, follow Working an item in `planning.md` before building.
