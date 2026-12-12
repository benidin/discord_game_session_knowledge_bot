# Writing up a review

Managed by project-template: `copier update` changes this file. The rule is in `AGENTS.md` (Reviews); this is the format, what counts as a review, and how the file is kept current.

Every review of this project's work is written up in `docs/reviews/YYYY-MM-DD-<kind>-<scope>.md` in the same turn as the review. The date is the day of the review. `<kind>` says what sort of review it was (`code-review`, `security-review`, `plan-review`, `design-review`, and `plan-check` for the plugin's `code-review` checking a build against its plan, `docs/runbooks/grilling.md`), not who did it: the header names the reviewer. `<scope>` says what was reviewed (a version, milestone, branch or area). Example: `docs/reviews/2026-11-22-code-review-0.7.md`. A review delivered in chat by an agent without a checkout is filed in the turn Ben brings it back (`docs/runbooks/cross-review.md`).

## What counts as a review

- A review of this project's work: its code, a version or branch, a plan, a design, its documents, or Muse's branch. `/code-review` and `/security-review` count, and so does a review Ben asks for in his own words, and a review by another agent (`docs/runbooks/cross-review.md`).
- Not a review:
  - writing about the project's subject (a campaign's encounter reviews, a guide's ratings), which is content;
  - an assessment of something else (another project, a library, a service), which stays where it is, or goes in `docs/plans/` when it informs a plan;
  - a review section inside another document (stage notes, `docs/decisions.md`, an archived file), which stays where it is.
- A new review always gets its own file here, even when it is short.

## Header

- The date.
- `Reviewer:` the agent and model that did the review. `Built by:` the agent and model whose work it is.
- The command or method, with its arguments (`/code-review high`, "Ben asked for a review of the sync plan").
- Exactly what was reviewed: commits or a range by hash (not "HEAD"), a branch, or the files and documents.
- What the review did and did not do: read only, or also built, tested or ran the app.

## Findings

A table, one row per finding:

| # | Severity | Area | Finding | Status |
| --- | --- | --- | --- | --- |
| 1 | high | sync | Token refresh races the upload | open |

- Severity as the review gave it; leave it blank when it gave none.
- Status is `open` until something happens, then one of:
  - `fixed (<hash>)`
  - `no change` with the reason: wrong, already handled, or Ben's call (quote him)
  - `skipped; still open`
- Detail that doesn't fit the row goes in a numbered section below the table.

## Fixes

A closing paragraph: how the fixes were checked (`just check`, test counts, build, app run) and what was not checked.

## Keeping it current

- Update the file in the same turn as each fix, and name it in that fix's commit: `Source: docs/reviews/<file>`.
- A choice Ben makes about a finding goes in its Status, quoting him. It also gets a `docs/decisions.md` entry only when it sets a rule that reaches beyond the finding: how the project works from now on.
- An open finding that won't be fixed now becomes a `TODO.md` item that links the review.
- Reviews stay in `docs/reviews/` and are never moved to `docs/archive/`. Older reviews keep their file names and wording.
- After the review, only a finding's status and fix notes change. A requirement that comes out of a review (behavior the code must have) goes in `docs/architecture.md` or `docs/decisions.md`, linking the review, so the review doesn't become a spec that keeps being edited. An older review that already works as a spec keeps its wording (it still lives in `docs/reviews/`); note it in `docs/decisions.md`.
