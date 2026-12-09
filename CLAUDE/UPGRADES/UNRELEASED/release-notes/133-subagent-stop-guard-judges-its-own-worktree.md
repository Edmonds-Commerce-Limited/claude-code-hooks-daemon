# Callout: the sub-agent stop guard no longer holds a sub-agent to the main checkout

**Plan**: 00474
**Audience**: everyone

A sub-agent that worked in the main checkout could be refused its stop by `R-BRANCH-SUBAGENT-STOP-GUARD` over the main checkout's own branch and over uncommitted changes that were there before it started. The guard now reads the sub-agent's own worktree from the stop payload's `cwd`. In the main worktree, its unpushed commits and uncommitted changes still hold its stop: the daemon records no snapshot at a sub-agent's start, so a change it made cannot be told from one it found. A dirty finding there carries a neutral note that some of the change may predate the sub-agent, and its remedy stages files by name instead of `git add -A`. No remedy offers to remove the main worktree. When the sub-agent's worktree cannot be determined (a `cwd` outside the repository, or none), every finding is reported as advisory with a note saying so. A sub-agent's own linked worktree is still judged in full. The coordinator's own stop is unchanged. Addresses issue 540.
