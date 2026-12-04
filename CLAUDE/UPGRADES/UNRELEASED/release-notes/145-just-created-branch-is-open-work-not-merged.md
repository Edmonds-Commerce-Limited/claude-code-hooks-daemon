# Callout: a branch just created at the default tip is open work, and the sweep no longer deletes it

**Plan**: 00646
**Audience**: everyone

- **A new branch no longer reads as merged.** A branch created at the default tip or an integration line tip (for example by `git worktree add -b <name> <path> origin/main`) is an ancestor of it, so the inventory counted it in the merged pool and `branch-sweep --clean` deleted it, and its worktree, before its first commit. A local branch with no commit of its own, younger than the grace window, is now open work: outside the merged pool, the clean sweep and the `--remote` delete, and reported as just created.
- **What counts as work.** Only a reflog entry that made a commit: `commit`, `cherry-pick`, `revert`, or a merge or pull saying `Merge made by`. A rebase or `pull --rebase` (git records those commits on HEAD, not the branch), a reset, a fast-forward and an unlabelled `update-ref` do not, so refreshing an empty branch onto a newer main does not end the protection.
- **Older than the window, it is merged again.** An abandoned branch that never started is still swept, because deleting it loses nothing. A branch that did work and was then merged is unchanged.
- **The age** is the reflog's oldest entry. With no reflog (git expires old entries; bare repositories and `core.logAllRefUpdates=false` write none), or one git cannot read, it is the linked worktree's creation, else the loose ref file's time, else the tip commit's date, so a broken reflog never holds a branch for good. All reflogs are read with one git call per pass; a spent budget leaves the branch unclassified for that pass.
- **Known limit.** A branch with no reflog, no worktree and a packed ref (reflogs off, then `git pack-refs` or `gc`) is aged by its tip commit, so on a quiet default branch it reads as merged at once and the sweep can delete it before its first commit. The worktree case, which was the reported defect, is covered.
- **New option** `branches.unstarted_grace_hours` (default `24`, minimum `1`) sets the window.
