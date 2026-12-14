# Callout: a commit on a detached HEAD is refused, and the squash ban has no override

**Plan**: 00665
**Audience**: operators

- **Detached HEAD.** The new `detached_head_commit_guard` handler (on by default, rule `R-GIT-COMMIT-DETACHED-HEAD`) refuses `git commit`, in any form including `git -C <dir> commit` and `-a`, when the worktree it runs in has a detached HEAD. A commit made there belongs to no branch and is lost when the checkout moves. A rebase, cherry-pick, revert, bisect or merge in progress in that worktree is not refused. A detached checkout stays fine for reading: status, log, diff and test runs. To author, create a branch (it counts in the branch pool); when the pool is full, clean up merged or no-value branches first.
- **Branch pool text.** The pool advisory now marks `git worktree add --detach` (and `-d`, or an add with no branch), `git switch --detach` and `git checkout --detach` as read-only only (tests, reviews).
- **Merged worktree cleanup.** A worktree whose branch is merged into the default is now removed even when it holds top-level `.venv`, `venv`, `node_modules`, `__pycache__`, `.pytest_cache`, `.mypy_cache`, `.ruff_cache`, `build` or `dist` directories, provided no process is inside it and those directories hold no symlink, nested repository or mount point. Any other ignored directory, or one of those names nested deeper, still keeps the worktree.
- **Squash ban.** `ancestry_preserving_merge` refuses squash and rebase merges with no override: the `MUST_SQUASH_BECAUSE` variable has no effect and appears in no refusal or guidance. A script or instruction that still sets it can drop it.
