# Callout: a local delete of an unmerged agent branch with a remote copy goes through the vote

**Plan**: 00665
**Audience**: operators

Deleting only the local copy of an unmerged agent branch that has a remote copy would leave that copy with no record. The daemon's delete-branch command, the hygiene runner, worktree reaping and plain `git branch -d` or `-D` now refuse it and name `branch-reject request <name>`. An unreadable record or remote listing also refuses. Merged branches and non-agent branches are unaffected.
