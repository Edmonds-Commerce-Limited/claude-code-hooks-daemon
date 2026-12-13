# Callout: cleanup never removes a branch or worktree an agent is working in

**Plan**: 00665
**Audience**: everyone

The branch hygiene run, `branch-sweep --clean` and the cleanup that follows a merge could remove a branch, or a merged and clean worktree, while an agent was still working in it. Removing the directory left the agent without its working directory, and a branch with no commit of its own yet looked merged.

Each of these now asks first whether an agent is working in the branch or worktree, and keeps it, with the reason `an agent is working in it`, when any of these holds:

- a `running` work-queue record names the branch or the worktree;
- git locks the worktree;
- a process has its working directory inside the worktree;
- the branch has no commit of its own and is younger than `branches.unstarted_grace_hours`.

When the work queue, the process table or the worktree list cannot be read, the branch or worktree is kept. A finished agent's merged worktree under `.claude/worktrees/` is not kept for being there. For a branch the hygiene run keeps, its remote copy is kept too. A merged branch nobody is working in is removed as before.
