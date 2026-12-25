# Callout: a sub-agent is not told to delete its own worktree

**Plan**: 00672
**Audience**: everyone

**A sub-agent whose branch was merged while it ran in that branch's worktree may stop (issue #1021).** `branch_subagent_stop_guard` held it three times and named `git worktree remove` on the directory it ran in. It now says that the session which started the agent clears both. That session is still held to it at its own stop, and changes the agent did not commit still hold the agent.
