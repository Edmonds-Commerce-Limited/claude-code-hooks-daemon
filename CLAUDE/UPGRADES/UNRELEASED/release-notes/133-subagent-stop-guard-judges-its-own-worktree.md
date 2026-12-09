# Callout: the sub-agent stop guard no longer holds a sub-agent to the main checkout

**Plan**: 00474
**Audience**: everyone

A sub-agent that worked in the main checkout could be refused its stop by `R-BRANCH-SUBAGENT-STOP-GUARD` over the main checkout's own branch and over uncommitted changes that were there before it started. The guard now reads the sub-agent's own worktree from the stop payload's `cwd`. Findings on a branch checked out in the main worktree are reported as advisory context with a note, and they no longer hold a sub-agent's stop. No remedy offers to remove the main worktree. When the sub-agent's worktree cannot be determined, the note says so instead of blaming the main checkout's state. A sub-agent's own linked worktree is still judged in full. The coordinator's own stop is unchanged. Addresses issue 540.
