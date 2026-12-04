# Callout: an agent can no longer run a bare `git worktree prune` over a worktree that may be live on the other side of a shared checkout

**Plan**: 00646
**Audience**: everyone who shares one checkout between a container and its host

- **What was wrong.** The daemon's own prune spares the other side's worktree records (release note 151), but an agent running `git worktree prune` itself did not. Git marks every worktree made on the other side as prunable, so one prune deleted the registrations of live work. `git worktree remove` of such a record deleted the directory.

- **What changed.** A new rule, `R-GIT-WORKTREE-PRUNE-OTHER-SIDE`, in the `destructive_git` handler denies:

  - `git worktree prune` when the repository has a `foreign-side` or `unverifiable` record that is not locked (`--dry-run` and `-n` change nothing and stay allowed);
  - `git worktree remove [--force] <path>` when `<path>` is such a record, by its recorded path, its local form, or the trailing name git resolves.

  The repository is the one the command runs in, so `git -C <dir>` and `cd <dir> &&` are honoured. The denial names each record and its side.

- **The safe route.** `bin/hooks-daemon worktree-prune` prunes while sparing those records, and prints what it spared and pruned. It exits non-zero, printing why, when nothing was pruned. A foreign-side worktree is removed from the side whose path it is.

- **Fails safe.** A command whose repository cannot be placed (`git -C "$DIR"`), or whose records cannot be classified within ten seconds, is denied as "could not be verified" rather than allowed. `bin/hooks-daemon explain-rule R-GIT-WORKTREE-PRUNE-OTHER-SIDE` gives the full text.
