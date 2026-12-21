# Callout: the duplicate-branch hint no longer points at a branch that cannot land more work

**Plan**: none (GitHub #1011)
**Audience**: client projects

For agents creating branches with `branches.duplicates.mode: warn`: when a new branch is named like an existing one, the branch-creation report says "A branch for this work may already exist: ... -- continue there". It said that for any same-named branch, whatever its state. A `ci/` branch whose tip was a merge onto an older tip of the default branch, such as a merge that failed CI after the line moved on, was offered as the place to continue. A second merge on it would have the failed merge as its first parent, not the line's current tip, so the only shape that could land was a fresh branch, which the hint steered away from.

Such a branch is now named with the reason and "open a fresh branch for this work", and is never offered as the place to continue. A branch that merged the default branch into its own work is not affected and is still offered. Every other duplicate hint now reads "continue there if it can still take the work, or open a fresh branch where it cannot", because the daemon cannot see every project's landing rules.
