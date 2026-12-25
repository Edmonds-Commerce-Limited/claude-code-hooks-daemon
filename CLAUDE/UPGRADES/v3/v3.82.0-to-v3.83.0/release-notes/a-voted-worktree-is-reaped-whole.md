# Callout: a worktree whose branch was voted away is reaped whole

**Plan**: 00672
**Audience**: everyone

**`worktree-reap --reap --whole` now counts a recorded no-value removal as proof, as the plain form does** (issue #1161). A clean, idle worktree left detached at the voted tip was kept for good with "its tip is not an ancestor of the default". The command now removes it like a merged one, and its line names the recorded removal. Its commits stay pinned under `refs/reaped/` for 14 days. The automatic cleanup keeps such a worktree until somebody runs the command.

**While the branch still stands, the keep line names the next step:** `hooks-daemon delete-branch <branch>` first, if a vote found that the branch holds no value. The reap itself never deletes a branch that is not merged.
