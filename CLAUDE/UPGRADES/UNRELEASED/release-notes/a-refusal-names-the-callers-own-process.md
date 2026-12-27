# Callout: `delete-branch` says when the process in its way is the caller's own

**Plan**: 00672

**Audience**: everyone who deletes branches with `delete-branch`

`delete-branch` refuses a branch whose worktree a process names in its command line. When that
process is one the command was started from, the refusal now says so, and what to do when it is the
shell of the call or a session started for that path. The check has not changed. Nothing to do.
