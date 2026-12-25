# Callout: `branch-reject fold` adds the waiting removal records to the tracked ledger

**Plan**: 00672
**Audience**: operators

**A project that tracks its branch removal ledger can now record its removals with one command** (issue #1054). While git tracks `.claude/branch-removals.jsonl`, the daemon writes new records to an untracked file, so that a removal never changes a tracked one. Until now the only way from there into the ledger was to copy the lines by hand.

`bin/hooks-daemon branch-reject fold` appends the waiting records to the ledger and prints what to commit. With `--into <worktree>` it writes to the copy in a linked worktree, for a project whose main checkout takes no commits of its own. The untracked file stays as it is: a record in both files is read once, and a second run adds nothing.

The session start line that counts the waiting records names the command.
