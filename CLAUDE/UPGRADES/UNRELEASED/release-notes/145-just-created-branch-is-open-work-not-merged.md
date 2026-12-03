# Callout: a branch just created at the default tip is open work, and the sweep no longer deletes it

**Plan**: 00646
**Audience**: everyone

- **A new branch no longer reads as merged.** A branch created at the default tip or an integration line tip (for example by `git worktree add -b <name> <path> origin/main`) is an ancestor of it, so the inventory counted it in the merged pool and `branch-sweep --clean` deleted it, and its worktree, before its first commit. A local branch with no commit of its own, younger than the grace window, is now open work: outside the merged pool, the clean sweep and the `--remote` delete, and reported as just created. Only a commit, cherry-pick, revert or non-fast-forward merge counts as work, so a rebase onto a newer main does not end the protection.
- **Older than the window, it is merged again.** An abandoned branch that never started is still swept, because deleting it loses nothing. A branch that did work and was then merged is unchanged.
- **The age** is the reflog's oldest entry. With no reflog (git expires old entries; bare repositories and `core.logAllRefUpdates=false` write none) it is the linked worktree's creation, else the tip commit's date. An unreadable reflog keeps the branch open for that pass only. The reflog is read from the repository's files directly, and through git for reftable repositories.
- **New option** `branches.unstarted_grace_hours` (default `24`, minimum `1`) sets the window.
