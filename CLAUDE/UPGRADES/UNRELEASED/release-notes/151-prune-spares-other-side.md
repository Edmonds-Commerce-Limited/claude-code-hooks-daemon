# Callout: the daemon's worktree prune no longer drops a worktree that may be live on the other side of a shared checkout

**Plan**: 00646
**Audience**: everyone who shares one checkout between a container and its host

- **What was wrong.** The WorktreeRemove handler and the WorktreeCreate undo ran a bare `git worktree prune`. Git records a worktree path in the form of the side that made it, so from the other side every worktree made over there looks missing and prunable. One prune from the wrong side deleted the admin entries of live work.

- **What changed.** Both now prune through one routine that first classifies every record with the side model of release note 144. Each record that is `foreign-side` or `unverifiable` and not already locked is locked for the length of the prune, then unlocked. The lock reason starts `hooks-daemon: may be live on the other side of a shared checkout` and names the main checkout of the side that placed it. Git skips a locked record, so only records this side can prove it made and lost are pruned. A lock that is not a spare lock is never touched.

- **Fails safe.** Nothing is pruned when:

  - the records cannot be classified;
  - a lock fails;
  - another side's prune holds a spare lock placed in the last ten minutes;
  - a second listing just before the prune shows a spared record without a lock;
  - too little time is left.

  Locks already taken are released.

- **Same time budget.** The whole sparing prune fits the single git-call slot the bare prune had. A spare lock is git's own `locked` file in the worktree's admin directory, written exclusively and removed only while it still holds this side's reason, so locking costs no git call. The prune makes five git calls (two listings and the prune) however many records it spares, sharing what is left of that slot. Neither event's time budget changes.

- **Origin markers.** WorktreeCreate now writes `hooks-daemon-origin` into the new worktree's admin directory, naming this side's main checkout. That marker is what lets a later prune from the same side drop the record once its directory is gone. A worktree made without the daemon has no marker, so once missing it is spared by the daemon's prune; `git worktree prune` run by a human on the owning side still removes it.

- **Leftover locks.** A spare lock never blocks the owning side: WorktreeRemove releases either side's spare lock before removing that worktree, a later prune lifts one from a record proven gone, and this side's own leftover lock on a spared record is released after its next prune.
