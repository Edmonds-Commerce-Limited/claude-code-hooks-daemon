# Callout: the owning seat's merge cleanup skips the worktree grace

**Plan**: 00665
**Audience**: everyone

The one-hour worktree grace is kept for the periodic sweep of other sessions' work. The seat that made a merge cleans it up without the grace, with no human step.

With `branches.cleanup_after_merge.mode: act`, the post-merge hook records each merged branch (name, target, merged tip, session id, time) in one small file per session under the daemon's untracked state. The hook makes no network call. The session's next background hygiene run reads that record and removes each branch whose merge is proven against the remote, whose worktree is clean, and which the liveness check does not call live: the branch, its remote copy and its worktree go at once.

Only the recording session's own entries count. An entry is dropped once it is removed, once it is kept for a reason other than the grace (dirty worktree, live agent, open pull request, a branch that has moved since the merge), or after 24 hours. A merge not yet pushed stays recorded until it can be proven. Every other branch keeps the grace.
