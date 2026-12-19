# Callout: a local delete of an unmerged agent branch with a remote copy goes through the vote

**Plan**: 00665
**Audience**: operators

Deleting only the local copy of an unmerged agent branch that has a remote copy would leave that copy with no record. The daemon's delete-branch command, the hygiene runner and worktree reaping now refuse it and name `branch-reject request <name>`. A typed `git branch -d` or `-D` is refused for every branch, merged or not, and names `hooks-daemon delete-branch <name>` (callout 163). An unreadable record or remote listing also refuses. Merged branches and non-agent branches are unaffected.
