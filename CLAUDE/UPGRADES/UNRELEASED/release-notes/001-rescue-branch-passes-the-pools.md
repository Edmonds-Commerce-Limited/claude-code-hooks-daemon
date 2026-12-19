# Callout: a branch that only rescues existing work passes every creation pool

**Plan**: none (GitHub #821)
**Audience**: operators

Creating a branch whose only purpose is to put unsaved work under a ref is no longer refused by the open, dormant, parked or merged pool, or by single-branch mode. The daemon proves the rescue from git alone (no ref holds the commit, a worktree's detached HEAD or reflog is all that keeps it, and its patch is not already on the default branch or a declared line), or, for tracked and staged changes, from a detached linked worktree branching at its own HEAD. A refusal now names the rescue command when such a commit exists, and the check that failed when a claim does not hold. A rescue stands for `branches.rescue.max_age_hours` (24) or until its first new commit, then counts as open work; staged-only rescues are capped by `branches.rescue.staged_cap` (3, `R-BRANCH-RESCUE-CAP`); every rescue is recorded with its proof in the removal ledger and `branch-preflight` shows the count. The stop guard and `worktree-reap` also stop flagging a commit whose patch is already on the default branch (reported as issue #821 and #832).
