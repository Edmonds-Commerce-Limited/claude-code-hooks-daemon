# Callout: the branch stop guards never offer to remove the main checkout

**Plan**: 00474
**Audience**: operators

The branch stop guards (Stop and SubagentStop) could name `git worktree remove` on the main checkout when `git worktree list` could not be read, for example when the git budget ran out. A merged branch is now reported as an advisory in that case, never as a block, with a note that the main worktree could not be read and without any worktree removal command. A merged branch the main checkout sits on, and a branch with a live `branch-keep`, were already exempt and stay so.
