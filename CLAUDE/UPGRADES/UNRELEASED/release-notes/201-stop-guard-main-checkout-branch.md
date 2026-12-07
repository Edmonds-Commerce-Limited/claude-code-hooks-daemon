# Callout: the branch stop guards never offer to remove the main checkout

**Plan**: 00474
**Audience**: operators

The branch stop guards (Stop and SubagentStop) could name `git worktree remove` on the main checkout when the git budget ran out before the main worktree was read. A merged branch held in a worktree is now left unjudged, and the judgement reported incomplete, whenever the main worktree is unknown, so no removal of the primary checkout is ever proposed. A merged branch the main checkout sits on, and a branch with a live `branch-keep`, were already exempt and stay so.
