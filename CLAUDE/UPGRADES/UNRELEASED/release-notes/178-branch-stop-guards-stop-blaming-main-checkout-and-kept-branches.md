# Callout: the branch stop guards no longer blame a session for the main checkout or for a kept branch

**Plan**: 00474
**Audience**: operators

- **What was wrong.** A read-only sub-agent could be held at stop over state it never made. It wrote one git-ignored scratch file, the touch recorder counted that write as a touch of the main checkout's branch, and the guard then judged that branch. When the branch was level with the default branch it read as merged, and the remedy was `git worktree remove` on the main checkout plus a delete of the branch it has checked out. After three blocks the branch was recorded as "abandoned at stop", and a `branch-keep` on it made no difference.
- **What changed.** Three narrow rules. (1) A Write, Edit or NotebookEdit of a git-ignored file is no longer a touch of the checked-out branch, so scratch notes make no agent an author of a branch. (2) A merged branch checked out in the main worktree is not a "merged but not deleted" finding: that checkout cannot be removed and its branch cannot be deleted, so no remedy exists to name. A merged branch in a linked worktree keeps its remedy. (3) A merged branch with a live `branch-keep` note is not a finding, so it is never blocked on and never recorded as abandoned; a lapsed keep (past `branches.merged.max_age_days`) no longer shields it.
- **Unchanged.** A sub-agent that creates or commits on a branch and leaves it dirty or unpushed is still held. Dirty and unpushed findings on a kept or main-checkout branch are still reported.
