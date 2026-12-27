# Callout: `worktree-reap` names the command for the worktrees it skips

**Plan**: 00672

**Audience**: everyone who keeps linked worktrees outside the agent folders

Without `--whole`, `worktree-reap` judges only worktrees under `untracked/worktrees/` and
`.claude/worktrees/`, and skips every other one. It now says that `worktree-reap --whole` judges
those too and changes nothing, and for one named with `--only` it prints the command that removes
it when it is done (GitHub #807). What is removed and what is kept has not changed. Nothing to do.
