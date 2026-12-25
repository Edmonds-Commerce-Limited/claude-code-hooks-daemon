# Callout: a worktree kept over an old commit says how to clear it

**Plan**: 00665
**Audience**: everyone who reuses a worktree for a second branch

**A keep line over a commit that only the worktree's own record holds now names two ways on** (issue #1131). A worktree reused for a second branch still has the first branch's commits in its HEAD reflog, and a plain removal would lose them. The line named the commit and stopped there.

It now gives the `git tag` command that holds the commit, and `worktree-reap --reap --whole --only <name>`. The second removes the worktree once its own work has landed, and keeps the commits its HEAD reflog names for 14 days. A commit that only a per-worktree ref holds needs the tag first, and the line says so.

`worktree-reap`, the cleanup after a merge and the log of the worktree removal event all say the same. A plain `git worktree remove` already named both.
