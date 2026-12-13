# Callout: an isolated agent's leftover stub branch no longer counts as open work

**Plan**: 00665
**Audience**: everyone

An isolated sub-agent leaves a stub branch (`agent-<id>-<suffix>`) at the commit it was dispatched from, and the agent then works on a branch of its own. The stub kept counting in the open pool.

The open pool now leaves out a local branch that meets all of these:

- no reflog entry made a commit of its own on it, and its tip is still the commit it was created at (a branch that was rebased, fast-forwarded or reset since counts);
- it is older than `branches.unstarted_grace_hours`;
- its tip is contained in an integration line (`branches.integration_lines`) or in another counted branch;
- its worktree, if it has one, has no uncommitted changes.

The check has its own small time budget inside the creation verdict's; a branch not judged in time counts. Anything the daemon cannot read (the reflog, the worktree list, a worktree's status) leaves the branch counted. A branch with a commit of its own, a young branch and a branch outside every counted line count as before.
