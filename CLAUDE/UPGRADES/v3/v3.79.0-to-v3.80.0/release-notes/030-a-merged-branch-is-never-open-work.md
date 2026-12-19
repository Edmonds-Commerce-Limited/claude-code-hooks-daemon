# Callout: counting a branch and protecting it are separate rules

**Plan**: 00665
**Audience**: everyone

Counting: the branch inventory and the creation guard hold a local branch open as just-created work only while it sits at the current tip of the default branch (or an integration line), has no commit of its own, and is younger than `branches.unstarted_grace_hours`. A branch at an older commit the default already holds counts as merged, in the merged pool, so a finished agent's leftover branch no longer fills the open pool.

Protection: deletion does not follow the counting rule. `branch-sweep --clean` still asks the age-based question of every candidate: a branch with no commit of its own that is younger than `branches.unstarted_grace_hours` is skipped as live, wherever it sits. A fresh agent branch that falls behind main (because main advanced before its first commit) may count as merged, and is still not deleted until the grace period ends.
