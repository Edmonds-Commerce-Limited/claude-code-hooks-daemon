# Callout: a merged branch is never held open as unstarted work

**Plan**: 00665
**Audience**: everyone

A local branch with no commit of its own, younger than `branches.unstarted_grace_hours`, was held open as just-created work. That held a finished agent's branch open too: its worktree outlived it, the branch sat at a commit the default branch had since moved past, and it helped fill the open pool. The unstarted rule now applies only to a branch sitting at the current tip of the default branch (or an integration line), the one place a branch is new. A branch at an older commit the default already holds is merged, and counts in the merged pool. The creation guard and the branch inventory read the same rule.
