# Callout: automatic worktree removal checks the worktree's own refs, and daemon git calls never start git's maintenance

**Plan**: 00665
**Audience**: operators

Two automatic paths could lose a commit that nothing else kept reachable.

The removal of idle agent worktrees, the removal the WorktreeRemove hook performs when Claude Code tears down an agent worktree, and the other automatic worktree removals, used to check only a worktree's HEAD reflog. A removal also deletes the worktree's own refs (`refs/worktree/`, `refs/bisect/`, `refs/rewritten/`) and their reflogs. Before removing a worktree the daemon now runs the same unique-commit check the registration prune uses, on both the files and the reftable ref backends. It keeps the worktree, with a reason in the report, when any commit is held only by that record or when the record cannot be fully read.

Every git command the daemon runs now carries `-c gc.auto=0 -c maintenance.auto=false`, and every fetch also carries `--no-auto-maintenance` (git 2.29 and later; an older git is retried without the flag). Git's own automatic maintenance therefore no longer starts from a daemon call and can no longer prune worktree registrations without the daemon's checks. Commands you run yourself are unchanged.
