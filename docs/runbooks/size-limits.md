# Size limits

Managed by project-template: `copier update` changes this file. The limits are in `AGENTS.md` (Size limits); this says what moves out when a file is over, and where.

`just sizes` prints each file against its limit and lists the `TODO.md` items that are over; it reports and never fails. When a file is over, move text out as below. Never delete a rule, an open item, a decision or an ID to get under.

| File | Limit | What moves out, and where |
| --- | --- | --- |
| `STATE.md` | 5,000 characters | Lasting facts (below) |
| `AGENTS.md`, Project rules section | 8,000 characters | First delete rules the template block already covers, even in other words (that loses no rule). Then: lessons from mistakes go to `docs/lessons.md`; procedures and formats (how to write up a review, how to release) go to `docs/runbooks/`; layout, build and design detail goes to `docs/architecture.md`. The rule stays as one line naming the file |
| `TODO.md`, each item | 500 characters | Background, findings and steps go to `docs/plans/<topic>.md`, one plan per topic, not one file for every item's notes; the item keeps what is to be done and links the plan |
| `TODO.md`, whole file | 12,000 characters | Move sections out in this order and stop as soon as the file fits: phases after the current one, to `docs/plans/phase-N.md`; milestones after the current one, to `docs/plans/milestone-NX.md`; "Later", to `docs/plans/later.md`; "Open questions", to `docs/plans/open-questions.md`. Items move with their full text and IDs. `TODO.md` keeps each moved section's heading, its "Done when" if it has one, the item count and a link. A phase's or milestone's items come back when it starts |
| `docs/decisions.md` | 20,000 characters | Superseded entries first, then the oldest, are appended to `docs/archive/decisions.md`, whole and unchanged, with their IDs: one file, so a decision is one search away. `docs/decisions.md` keeps one line near the top naming it. Dated archive files from before (`docs/archive/decisions-YYYY-MM-DD.md`) stay as they are and stay named on that line. An archived decision still holds unless superseded; a new entry may supersede it by ID or title |
| `docs/lessons.md` | 5,000 characters | Nothing moves on its own. Say so and ask Ben which lessons to fold into Project rules or a runbook |

If `TODO.md` is still over with only the current milestone left in it, the milestone is too big: say so in the status report and ask Ben how to split it. For any other file still over, say so and ask Ben.

## Lasting facts out of `STATE.md`

`STATE.md` is a handoff, not a reference. Anything that will still be true a month from now goes elsewhere, with at most one line in `STATE.md` pointing to it if the next agent needs it:

- How the project is built, components, engine and library choices and what is verified about them: `docs/architecture.md`.
- Why something was chosen: `docs/decisions.md`.
- One-time setup and checklists for Ben: `docs/runbooks/`.
- Open work, including checks still owed: `TODO.md`. A check Ben deferred or waived: `docs/checks.md`.
- What changed and which commands ran, in this piece of work or earlier ones: the commit messages (`git log`).
- Something Ben has to do: an item in `TODO.md`, or `docs/checks.md` for a check he deferred.
- Settings, test values and the version a test machine runs: `docs/architecture.md` or a runbook.
- The template version: `.copier-answers.yml`.
