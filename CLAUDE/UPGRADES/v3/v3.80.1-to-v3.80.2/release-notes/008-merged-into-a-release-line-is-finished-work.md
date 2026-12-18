# Callout: a branch merged into a pushed integration line leaves the open pool

**Audience**: operators

For every project that declares `branches.integration_lines` (for example `release/*`): a work branch merged into the remote's copy of a declared integration line now counts as merged, not open, in the branch pools the cap guard (R-BRANCH-WIP-CAP) and `branch-preflight` read. It moves to the merged pool, from which the usual delete route clears it.

Before, the pools counted a branch as merged only when the default branch held it. In a batch release, where each finished fix is merged into a release branch first, every merged fix stayed open work until the release itself merged. The open pool never fell, and the cap refused new work. Only the remote's copy of a line counts: a merge made only in a local line can still be lost, so that branch stays open until the line is pushed. A branch just cut from a pushed line, with no commit of its own yet, stays open work for `branches.unstarted_grace_hours`, as one just cut from the default does.

The same rule now reaches the delete and reap routes. A branch checked out in a worktree used to be deletable only when the default branch held it, so `delete-branch` and `worktree-reap` kept every fix merged into a release line, with its worktree, until the release merged. A checked-out branch held by the remote's live copy of a declared integration line may now go, through the usual checks: the worktree must be clean and no live agent may be using it. A checked-out branch held only by an ordinary branch, or by a line the project has not declared, is still refused.
