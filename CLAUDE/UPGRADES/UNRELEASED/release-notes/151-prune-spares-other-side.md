# Callout: the daemon's worktree prune no longer drops a worktree that may be live on the other side of a shared checkout

**Plan**: 00646
**Audience**: everyone who shares one checkout between a container and its host

- **What was wrong.** The WorktreeRemove handler and the WorktreeCreate undo ran a bare `git worktree prune`. Git records a worktree path in the form of the side that made it, so from the other side every worktree made over there looks missing and prunable. One prune from the wrong side deleted the admin entries of live work.
- **What changed.** Both now prune through one routine that classifies every record first, with the side model of release note 144. Each record that is `foreign-side` or `unverifiable` and not already locked is locked with the reason `hooks-daemon: may be live on the other side of a shared checkout` for the length of the prune, then unlocked. Git skips a locked record, so only records this side can prove it made and lost are pruned. A lock somebody else placed is never touched.
- **Fails safe.** If the records cannot be classified, or any lock fails, nothing is pruned; locks already taken are released.
- **Origin markers.** WorktreeCreate now writes `hooks-daemon-origin` into the new worktree's admin directory, naming this side's main checkout. That marker is what lets a later prune from the same side drop the record once its directory is gone. A worktree made without the daemon has no marker, so once missing it is spared by the daemon's prune; `git worktree prune` run by a human on the owning side still removes it.
- **Interrupted runs.** A spare lock left by an interrupted prune never blocks the owning side: WorktreeRemove releases it before removing that worktree, and a later prune releases it from a record proven gone.
