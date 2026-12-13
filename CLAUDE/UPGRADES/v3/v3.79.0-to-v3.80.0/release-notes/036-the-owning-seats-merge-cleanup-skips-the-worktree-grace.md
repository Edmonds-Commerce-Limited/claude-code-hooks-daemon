# Callout: the owning seat's merge cleanup skips the worktree grace

**Plan**: 00665
**Audience**: everyone

The one-hour worktree grace is kept for the periodic sweep of other sessions' work. The owning seat's own cleanup after a merge (`owner_cleanup_after_merge`) skips it for a branch that is proven merged into a live remote holder, has a clean worktree, and is not live by the liveness check. Such a branch, its remote copy and its worktree go at once.

Every other check still applies and any unreadable check keeps the branch: an unmerged branch, a dirty worktree, a live agent, an open pull request, or an unreadable pull request list. Only the branches named by the caller are judged.
