# Callout: a branch just created at the default tip is open work, and the sweep no longer deletes it

**Plan**: 00646
**Audience**: everyone

- **A new branch no longer reads as merged.** A branch created at the default tip (for example by `git worktree add -b <name> <path> origin/main`) is an ancestor of the default, so the inventory counted it in the merged pool and `branch-sweep --clean` deleted it, and its worktree, before its first commit. A local branch whose reflog holds only a creation, fast-forward, reset or rename, and whose creation is younger than the grace window, is now open work. It is outside the merged pool and the clean sweep, and `branch-sweep` reports it as just created.
- **Older than the window, it is merged again.** An abandoned branch that never started is still swept, because deleting it loses nothing. A branch that did work and was then merged is unchanged.
- **An unreadable or missing reflog keeps the branch.** The sweep cannot tell how old or how worked it is, so it does not delete it.
- **New option** `branches.unstarted_grace_hours` (default `24`, minimum `1`) sets the window.
