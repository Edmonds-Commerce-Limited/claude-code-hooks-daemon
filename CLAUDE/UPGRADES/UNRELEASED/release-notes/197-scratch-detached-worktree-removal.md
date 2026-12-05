# Callout: the scratch sweep now removes a detached worktree left in scratch

**Plan**: 00474
**Audience**: operators

A sub-agent that ran `git worktree add --detach` under its session's scratch
directory left a worktree nothing could remove: the scratch sweep held every
registered worktree as PROTECTED, `branch-sweep` only removes one holding a
merged branch, and `git worktree remove` was refused because of the daemon's
own runtime files in it. The sweep now treats a detached worktree whose HEAD a
ref holds and that has no tracked change as an ordinary due entry: it archives
the whole worktree, loose files included, and then prunes its stale record. A
worktree on a commit no ref holds, with uncommitted tracked changes, or with a
branch checked out stays PROTECTED, and the report says what holds it and what
to do. The daemon's `cache-sidecar`, `stop-events.jsonl` and `thread-registry`
files are also listed as regenerable in a self-install checkout. Nothing to
configure.
