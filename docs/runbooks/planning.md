# Phases, milestones and items

Managed by project-template: `copier update` changes this file. The rule is in `AGENTS.md` (Phases and milestones); this is the detail. Every project uses these words the same way.

- **Phase:** a large, sequential chunk of work with a "Done when" line. Don't start a phase until the previous one's "Done when" passes; if Ben asks to skip ahead, say so first.
- **Milestone:** an optional ordered slice of a phase (1A, 1B), with its own "Done when".
- **Item:** one unit of work in `TODO.md` with an ID (T1, T2...). IDs count up across the whole file and never change or get reused; an item that moves to another phase keeps its ID.
- **Stage** is not a planning word. It is kept for steps in a running pipeline or CI.

## IDs

- IDs stay unique across `TODO.md` and the files moved out of it into `docs/plans/` (see `size-limits.md`): before taking a new ID, check both.
- A new item for a section that has moved out goes in that section's file.
- A new item added on a branch gets its final ID when the branch is rebased onto `main` (see `git-workflow.md`).

## Closing a phase or milestone

When a phase's or milestone's last item is done and its "Done when" passes, note it with the date in `STATE.md` and remove the empty heading from `TODO.md`. If the next phase or milestone was moved out to `docs/plans/`, move its items back into `TODO.md` and delete that file.
