# Callout: a removal no longer dirties a tracked branch-removal ledger

**Plan**: none (GitHub #846)
**Audience**: client projects

In a project that commits `.claude/branch-removals.jsonl`, every `delete-branch` or branch-reject removal used to append to the tracked file. The next `git switch`, merge or upgrade to a branch holding another version of it was then refused, and the only ways out were committing a file the daemon wrote, or discarding its record.

While the ledger is tracked, the daemon now appends its own records to `untracked/branch-removals.pending.jsonl` in the same checkout instead. That file is gitignored and uses the same record format. Every reader (the digest, the branch-reject routes, the conceded-removal proof) merges both files, and a record present in both is read once. SessionStart says once, per change in the count, how many records are waiting there. You can append them to the tracked ledger in a commit of your own whenever convenient. An untracked ledger (the default) is unchanged. Moving the ledger off work branches entirely is Plan 00649's job, and that move folds these side-files in.
