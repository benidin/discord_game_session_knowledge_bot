# Writing up a review

Managed by project-template: `copier update` changes this file. The rule is in `AGENTS.md` (Reviews); this is the format.

Every review of this project's work is written up in `docs/reviews/YYYY-MM-DD-<kind>-<scope>.md` in the same turn as the review. The date is the day of the review. `<kind>` says what sort of review it was (`code-review`, `security-review`, `plan-review`, `design-review`, `muse-review`); `<scope>` says what was reviewed (a version, milestone, branch or area). Example: `docs/reviews/2026-11-22-code-review-0.7.md`.

## Header

- The date.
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
- A choice Ben makes about a finding goes in `docs/decisions.md` too.
- An open finding that won't be fixed now becomes a `TODO.md` item that links the review.
- Reviews stay in `docs/reviews/` and are never moved to `docs/archive/`. Older reviews keep their file names and wording.
