# Grilling

Managed by project-template: `copier update` changes this file. The rule is in `AGENTS.md` (Grilling). A grilling is an interview that settles a plan or design before any work on it starts. The `TODO.md` items marked `plan: needed` are the ones waiting for one (`planning.md`, Work type and planning state). Ben starts one by typing `/grill-me` or by asking to be grilled.

## The skill

`/grill-me` comes from the `mattpocock-skills` plugin, installed per project in Claude Code: `claude plugin install mattpocock-skills@claude-plugins-official --scope project`. Gemini/Antigravity can't use the plugin: it gets copies of only `grill-me`, `grilling` and `code-review` in `.agents/skills/`, with `skills-lock.json`, both committed: `npx skills add mattpocock/skills --skill grill-me --skill grilling --skill code-review -a antigravity -a gemini-cli -y`. `npx skills update` brings in upstream changes. `/grill-me` runs the plugin's `grilling` skill, which sets the method. This file adds what the skill can't know: this project's files.

If Ben asks for a grilling and the skill isn't loaded, tell him, then follow this summary of the method. Ask in rounds. A round holds every question that can be asked now without guessing at an answer not yet given, numbered, each with a recommended answer. Look facts up yourself. Act on nothing until Ben confirms that the understanding is shared.

## Before the first round

Read `docs/decisions.md`, `docs/architecture.md`, `TODO.md`, `docs/lessons.md` and any plan in `docs/plans/` on the subject. Search `docs/archive/` for the subject too: older decisions and finished plans are there. Read the code or documents the subject touches.

## During

- A question that `docs/decisions.md` already answers is not asked. Where it shapes the plan, state it as settled and give its D-number.
- If the plan can't work without changing a decision, ask that as its own question: name the decision (D-number) and say that a yes supersedes it.
- A fact that is in the repo or that a tool can find is looked up, not asked. Ben is asked for what only he has: what he wants, what he owns, what happened outside the repo.
- A recommended answer is the one you would defend for this project on its merits. Ponytail's smallest-change rule applies to building afterwards, not to the recommendations.
- Nothing is written to the repo during the grilling. If Ben stops partway, ask whether to save the answers so far as a plan.

## After Ben confirms

- The plan goes in `docs/plans/<subject>.md`: what was agreed, and the answers that shaped it. It records the commit it was written at (`git rev-parse --short HEAD`), so a later review can compare the build against it.
- Each choice a later agent must not undo becomes an entry in `docs/decisions.md`, in that file's format, linking the plan. Not every answer is a decision: the detail stays in the plan.
- The work becomes `TODO.md` items, following `docs/runbooks/planning.md`: each links the plan as its planning state, and an item that was grilled keeps its ID.
- Commit these together. Building starts only when Ben asks for it.

## Reviewing what was built

Two reviews answer different questions. Both are reviews: write each up as Reviews in `AGENTS.md` says.

- `/ponytail-review` on each change, a commit or a branch before it merges: does it work, is it safe, is the risky part tested.
- The plugin's `code-review` once a plan is built: does the build match the plan. In Claude Code the command is `/mattpocock-skills:code-review`; plain `/code-review` is Claude Code's own bug-hunting review, a different thing. Give it the plan's path as the spec and the commit recorded in the plan as the fixed point. It reports what the plan asked for that is missing, what was built that the plan didn't ask for, and what looks wrongly implemented. It does not hunt for bugs.
- Run `code-review` per plan, not per phase. It checks against one document and its reports are short, so a plan for a whole phase or project is too big for it: use the plan of the one feature or item that was built. Work with no plan (`plan: none`) has nothing for it to check; `/ponytail-review` covers that. The agent that finishes the last open item linking a plan says the plan is ready for this review.
- `code-review` asks for an issue tracker and `/setup-matt-pocock-skills`. Neither is needed when it is given the plan's path. Its code-smell findings are suggestions: `AGENTS.md` wins over them.
- Give it this project's standards, since it looks for `CODING_STANDARDS.md` or `CONTRIBUTING.md`, which don't exist here: `AGENTS.md`, `docs/decisions.md`, `docs/lessons.md`, `docs/architecture.md` and the lint and format configs.
- It runs the Standards and Spec reviews in two sub-agents, each with a fresh context, so neither colors the other. Run it from Claude Code. Whether Gemini/Antigravity can do this hasn't been checked: asked to run it, Gemini says whether it can start both sub-agents, and doesn't run it if it can't.
- Write it up with the kind `plan-check` (`docs/runbooks/review-writeup.md`), not `code-review`, which is Claude Code's review. Its two reports stay apart: the Area column is `Standards` or `Spec`, Standards rows first, each in the order the skill gave, and the skill's closing line per axis goes under the table.

## The plugin's other skills

The plugin brings about thirty skills, and this project has adopted only grilling and, for the use above, `code-review`. Don't add any other skill to `.agents/skills/`. Some of the others start on their own, and they assume files this project doesn't have:

- Don't create `GLOSSARY.md`, `docs/adr/`, `docs/agents/` or `.scratch/`. A decision goes in `docs/decisions.md`, a plan or spec in `docs/plans/`, open work in `TODO.md`, throwaway files in `scratch/`.
- Don't run `/setup-matt-pocock-skills`: it writes a block into `CLAUDE.md`, which here only imports `AGENTS.md`.
- Where one of these skills and `AGENTS.md` differ, `AGENTS.md` wins.
- If Ben types one of the other skills, he asked for it: run it under the rules above, and tell him which of its steps they changed.
