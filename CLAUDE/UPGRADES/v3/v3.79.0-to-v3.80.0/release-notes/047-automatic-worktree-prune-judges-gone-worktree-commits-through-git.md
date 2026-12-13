# Callout: the automatic worktree prune judges a gone worktree's commits through git on any ref backend

**Plan**: 00665
**Audience**: operators

The hygiene run's prune of worktree registrations whose folder is gone now asks git for each registration's HEAD, HEAD reflog and per-worktree refs (`refs/worktree/`, `refs/bisect/`, `refs/rewritten/`) instead of reading the files, so the check holds on the reftable ref backend as well as the files backend. A registration holding a commit that no other ref reaches, or one git cannot answer for, is left in place and named in the log with the `git branch <name> <sha>` command that lets the next run prune it.
