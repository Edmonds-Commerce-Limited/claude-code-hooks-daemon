# Callout: A landing branch pushed before it exists locally is open work, not merged

**Plan**: none (GitHub #797)
**Audience**: operators

A branch with no commits of its own that sits exactly at the default or a pushed integration line tip is open work for `branches.unstarted_grace_hours`, whether its first ref is the local one or the pushed one (a remote-only ref is aged by the first entry of its remote-tracking reflog that is not the clone itself, else that ref's file time, else its tip date). Creating the local copy of such a branch (`git switch -c ci/x --track origin/ci/x`) is no longer refused because of that same branch: neither the open pool nor the merged pool counts the branch being created, and no active-wip ledger entry is charged for it (GitHub #797).
