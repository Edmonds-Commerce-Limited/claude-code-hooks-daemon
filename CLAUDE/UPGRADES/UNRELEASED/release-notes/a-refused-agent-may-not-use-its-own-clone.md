# Callout: a refused sub-agent may not do the edit in its own clone

**Plan**: 00672
**Audience**: everyone who dispatches sub-agents into linked worktrees

**`subagent_worktree_write_guard` also refuses a write into a clone that the sub-agent's repository got after that sub-agent was refused** (issue #1111). A clone has its own git directory, so a refused agent could clone the same repository, make the refused edit there and report the commit.

A clone counts when it shares a remote with the agent's repository, or was cloned from its folder. A clone that was on disk before the refusal stays free, and so do other repositories and agents that were never refused. The refusal is held in memory, so a daemon restart forgets it.

The refusal now also tells the dispatcher what to do: use the Agent tool's own worktree isolation, or have the agent report a patch.
