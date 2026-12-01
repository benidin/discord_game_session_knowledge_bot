# Branches, worktrees, merging and reverting

Managed by project-template: `copier update` changes this file. The rules every commit needs are in `AGENTS.md` (Git); read this before starting a branch or a worktree.

- Agents working at the same time each get their own worktree. Use your tool's own worktree command and location when it has one (Claude Code: `.claude/worktrees/`, which is git-ignored); otherwise `git worktree add ../discord-game-session-knowledge-bot-<topic> -b <agent>/<topic>`. A generated branch name is fine when it starts with `<agent>/`. Never two agents in one working tree.
- On a branch, leave `STATE.md` alone; rewrite it on `main` right after the merge, in a commit of its own. Two branches that both rewrite it always conflict.
- A new `TODO.md` item added on a branch gets its ID when the branch is rebased onto `main` for the merge: if `main` has taken that number since, give yours the next free one. An ID is fixed once it is on `main`.
- Merge your own branch when the work Ben asked for is done: `git rebase main`, `just check`, then in the main checkout `git merge --ff-only <branch>`, then `git worktree remove <path>` and `git branch -d <branch>`, in the same piece of work and without asking. A worktree or merged branch left over from an earlier session is removed the same way; if either command refuses (uncommitted changes, an unmerged branch), leave it and tell Ben. If the main checkout has uncommitted changes, or the rebase conflicts in a way you can't resolve with certainty, stop and tell Ben.
- Revert with `git revert --no-commit <hash>` and then a normal `git commit` with the full message (type `revert`). A plain `git revert`, `git cherry-pick` or `git rebase` creates commits without running the hooks, so run `just check` after any of them.
- Merge commits keep git's own message; the commit-msg hook lets them through.
