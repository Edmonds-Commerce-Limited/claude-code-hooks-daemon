# Callout: the worktree-reap refusal for a dirty worktree names the safe routes first

**Audience**: operators

When `worktree-reap` keeps a worktree because it holds uncommitted paths, the KEEP text now tells the reader to commit those paths on the worktree's branch and land that branch, or to keep the worktree. Removing it with `git worktree remove --force` is named as a human's decision, never an agent's.

Before, the text said whoever was reading, agent or human, could deal with each listed path and force-remove the worktree, which steered an agent towards discarding edits in place. The reaper's proof rules are unchanged.
