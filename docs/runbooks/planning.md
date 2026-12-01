# Phases, milestones and items

Managed by project-template: `copier update` changes this file. The rule is in `AGENTS.md` (Phases and milestones); this is the detail. Every project uses these words the same way.

- **Phase:** a large, sequential chunk of work with a "Done when" line. Don't start a phase until the previous one's "Done when" passes; if Ben asks to skip ahead, say so first.
- **Milestone:** an optional ordered slice of a phase (1A, 1B), with its own "Done when".
- **Item:** one unit of work in `TODO.md` with an ID (T1, T2...). IDs count up across the whole file and never change or get reused; an item that moves to another phase keeps its ID.
- **Stage** is not a planning word. It is kept for steps in a running pipeline or CI.

## IDs

- IDs stay unique across `TODO.md`, `docs/checks.md` and the files moved out of `TODO.md` into `docs/plans/` (see `size-limits.md`): before taking a new ID, check all three.
- A new item for a section that has moved out goes in that section's file.
- A new item added on a branch gets its final ID when the branch is rebased onto `main` (see `git-workflow.md`).

## Closing a phase or milestone

When a phase's or milestone's last item is done, deferred, waived or blocked (below) and the rest of its "Done when" passes, note it with the date in `STATE.md` and remove the empty heading from `TODO.md`. If the next phase or milestone was moved out to `docs/plans/`, move its items back into `TODO.md` and delete that file.

## Deferred and waived checks

When the code is done but a manual or live check is still owed, the item in `TODO.md` is replaced by that check and keeps its ID. Ben then chooses, and only he does:

- **Do it now.** The check stays in `TODO.md` until it is done.
- **Defer it** ("later", "can't right now"). The check moves out of `TODO.md` to the Owed table in `docs/checks.md` with its ID: what to check, how (the steps, or a link to a runbook), what it waits on (Ben, a device, a service) and the date.
- **Waive it** ("skip it", "not doing that one"). It moves to the Waived table with the date and the evidence that does exist.

Ben's say is per check, or a standing line in Project rules ("manual checks are deferred unless Ben says otherwise"). Without either, ask. Don't defer or waive on your own, and don't press Ben to do a check he has deferred.

- A deferred or waived check no longer holds its phase or milestone.
- Deferring or waiving is not evidence. The work keeps only the evidence that ran (Checks in `AGENTS.md`); never describe it as checked.
- When Ben does an owed check and it passes, delete its row. If it fails, delete the row and put the fix in `TODO.md` under the same ID.
- Ben can waive an owed check later, or ask for a waived one after all: move the row.
- When Ben asks what checks he owes, list the Owed rows with how to do each.

## Blocked work

An item that is not a check and can't go on until something outside the repo changes (hardware that isn't set up, a service, something only Ben can do): with Ben's say it moves under a `## Blocked` heading in `TODO.md`, after the phases and before Later, keeping its ID, with what it waits on and the date. A blocked item no longer holds its phase or milestone. When the block clears it goes back where it came from, or to the current phase if that one is closed.

`docs/checks.md` and `## Blocked` are the only places for waiting checks and waiting work. Don't add sections such as "Open from Phase 1" or "Waiting on <thing>".
