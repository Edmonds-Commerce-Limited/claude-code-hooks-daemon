# Callout: worktree-reap accounts for every worktree

**Plan**: 00672
**Audience**: projects with linked worktrees

**`worktree-reap` names each worktree it does not judge** (issue #1099). A worktree outside `untracked/worktrees/` and `.claude/worktrees/` was left out without a word. It has a `SKIPPED` line with its path now, and the last line counts: "judged 20 of 22 listed; 2 skipped". The first line, printed before the slow reads, says how many worktrees git lists. A run that was cut short has no last line that begins with "judged", so its list cannot be taken for a complete one. `--reap --whole` had the count already.

**With `--base-branch <line>` the default branch stays a proof** (issue #1106). The option replaced the default, so a worktree whose work the default held was kept. A named line is one more place where work counts as landed. What neither holds is kept, as before.
