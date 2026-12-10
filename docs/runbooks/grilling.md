# Grilling

Managed by project-template: `copier update` changes this file. The rule is in `AGENTS.md` (Grilling). A grilling is an interview that settles a plan or design before any work on it starts. Ben starts one by typing `/grill-me` or by asking to be grilled.

## The skill

`/grill-me` comes from the `mattpocock-skills` plugin, installed per project in Claude Code: `claude plugin install mattpocock-skills@claude-plugins-official --scope project`. It runs the plugin's `grilling` skill, which sets the method. This file adds what the skill can't know: this project's files.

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

- The plan goes in `docs/plans/<subject>.md`: what was agreed, and the answers that shaped it.
- Each choice a later agent must not undo becomes an entry in `docs/decisions.md`, in that file's format, linking the plan. Not every answer is a decision: the detail stays in the plan.
- The work becomes `TODO.md` items, following `docs/runbooks/planning.md`.
- Commit these together. Building starts only when Ben asks for it.

## The plugin's other skills

The plugin brings about thirty skills, and this project has adopted only grilling. Some of the others start on their own, and they assume files this project doesn't have:

- Don't create `GLOSSARY.md`, `docs/adr/`, `docs/agents/` or `.scratch/`. A decision goes in `docs/decisions.md`, a plan or spec in `docs/plans/`, open work in `TODO.md`, throwaway files in `scratch/`.
- Don't run `/setup-matt-pocock-skills`: it writes a block into `CLAUDE.md`, which here only imports `AGENTS.md`.
- Where one of these skills and `AGENTS.md` differ, `AGENTS.md` wins. Its `code-review` is a review: write it up as Reviews says.
- If Ben types one of the other skills, he asked for it: run it under the rules above, and tell him which of its steps they changed.
