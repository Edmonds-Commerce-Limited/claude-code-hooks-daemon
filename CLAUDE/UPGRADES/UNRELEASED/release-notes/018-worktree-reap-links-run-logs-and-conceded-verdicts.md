# Callout: worktree-reap removes links and run logs, and honours a recorded no-value verdict

**Plan**: none (GitHub #696)
**Audience**: operators

GitHub issue: #696, from three field cases where a merged worktree took several passes to reap.

A merged worktree's leftovers now go in one step in three more cases:

- **A symlink.** A gitignored symlink, for example one into the main checkout's vendor directory, goes as the link alone. Its target is never followed, opened or changed. Before, such a link was refused as "neither disposable output nor scratch", except when a Composer manifest happened to make it look like Composer output, so two identical trees could get different verdicts. Now every tree gets the same verdict. A regular file at the same path still keeps the worktree.
- **A run log.** A gitignored `*.log` file directly under `untracked/` is disposable. A log deeper down, or any other file there, still keeps the worktree.
- **A recorded no-value verdict.** `worktree-reap` now accepts the branch-removal ledger (`branches.reject.ledger_path`) as proof that a worktree's commits hold no value. It counts only when the worktree's HEAD equals the tip the vote judged or is an ancestor of it, so a HEAD with any commit beyond that tip never counts. A worktree on a branch counts only a removal of that same branch, so a verdict on another branch never counts. A detached worktree counts any removal, by its tip alone. The main checkout's ledger is read as it stands, since the removal route writes it there. The reaped worktree's own copy is read only as committed at its HEAD, so an uncommitted edit there never counts. The same rule applies to commits held only by the worktree's reflog, to the last check before the removal, and to the merged-worktree leftover disposal. A worktree removed this way keeps its branch, which `delete-branch` judges on its own.
