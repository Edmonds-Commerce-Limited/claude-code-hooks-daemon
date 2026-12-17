# Callout: A landing branch pushed before it exists locally is open work, not merged

**Plan**: none (GitHub #797)
**Audience**: operators

A branch with no commits of its own that sits exactly at the default or a pushed integration line tip is open work for `branches.unstarted_grace_hours`, whether its first ref is the local one or the pushed one (a remote-only ref is aged by its remote-tracking ref's file time, else by its tip date). Creating the local copy of such a branch (`git switch -c ci/x --track origin/ci/x`) is no longer refused by the merged-pool rule because of that same branch: the merged pool never counts the branch being created (reported as issue #797).
