# Fix: worktree-reap removes work merged into a declared integration line

**Audience**: operators

`hooks-daemon worktree-reap` now treats a worktree whose work is merged into a pushed, declared integration line (`branches.integration_lines`, owner ruling Q33) as finished, exactly as `delete-branch` does.

Before, every worktree merged only into such a line, for example an open `release/*` batch branch, was kept with "N commit(s) not on the base branch, and the tip is not proven merged". There were two causes:

- A worktree on a detached HEAD was never asked the merge proof at all, because the proof was only consulted for a worktree with a branch. A worktree is commonly left detached after its branch has been merged and deleted.
- When a worktree with a branch was reaped, its branch delete was not given the remote, so it could not name the declared line as the holder and kept the branch.

A detached worktree is now proven by its commit: it must be an ancestor of a declared line whose live remote tip equals this clone's copy. A reaped worktree's branch is deleted only on the declared-line proof the reap judged, at the tip it judged. Still kept, as before:

- a line that is not declared, or not pushed
- a line the remote has moved since this clone fetched it
- a dirty worktree, or one where a live process has its working directory
- a detached worktree whose HEAD reflog holds a commit no ref holds

When the remote cannot be read, the reap now logs it, instead of silently treating the work as unproven.
