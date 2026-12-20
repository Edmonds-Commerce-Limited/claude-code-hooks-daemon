# Callout: A branch the main session creates is no longer treated as an agent branch

**Plan**: none (GitHub #1005)
**Audience**: everyone who deletes branches with `delete-branch` or uses the branch removal vote

The branch touch recorder writes a creator record for every branch it sees created, including those the main session makes with `git switch -c`. Any creator record used to make a branch an agent branch. An agent branch is sent to the no-value vote instead of being deleted on its own remote copy, so every branch the main session made was refused from birth, even one whose local tip equalled its own remote copy (reported as issue #1005, and behind #1004). Only a creator record that names a sub-agent, or the harness's `agent-` branch name, now makes an agent branch. A sub-agent that touches a branch the main session made also no longer becomes its creator. That rebinding now happens only for a WorktreeCreate isolation worktree, which the main context makes on the agent's behalf.
