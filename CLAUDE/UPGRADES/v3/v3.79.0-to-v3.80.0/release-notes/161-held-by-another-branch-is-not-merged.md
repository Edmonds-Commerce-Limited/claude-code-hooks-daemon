# Callout: one delete decision, proven by ancestry, for every cleanup route

**Plan**: 00665
**Audience**: operators

Every route that deletes a branch (automatic cleanup, the handed-over sweep, the idle worktree reaper,
`worktree-reap`, the bulk clean, the post-merge cleanup, the typed `delete-branch`, and the remote delete) asks one
shared decision. A branch tip that another work branch merely contains is not a proof.

- **Deletable** when its tip is contained in the default branch, or in a live, up-to-date remote holder. Only
  ancestry counts as merged: a squash merge or a patch-equivalent copy is never treated as merged, and the branch
  is kept. The holder is read from the remote at the moment of the delete, so a stale local copy of it proves
  nothing.
- **Checked-out rules**: a branch checked out in a worktree is never taken by the holder proof. A merged branch whose
  worktree the gate keeps is detached at the same commit and then deleted, only when its tip is contained in the
  remote default itself, the worktree is not live and `git status --porcelain` shows nothing.
- **Batch rule**: a remote ref that belongs to another branch in the same run never vouches, and mutual holders prove
  neither branch.
- **Never candidates**: the default branch, integration lines, the target a proof is measured against, protected
  and exempt names, a branch an agent is working in, and any branch in the active-wip ledger. `release/*` is
  protected until it is merged into the default.
- **Remote holders** are limited to the default branch, the declared integration lines and `release/*`. A branch
  held only by another work branch is kept.
- **A holder is a trade**: work proven only by a holder stays on that holder. If the holder is later force-pushed or
  deleted outside these rules, that work is lost with it. When in doubt, merge the branch into the default instead.
- **Worktree removal** is proven by ancestry only (never by patch-equivalence). It deletes scratch past its
  time-to-live and the top-level regenerable directories (`.venv`, `venv`, `node_modules`, `__pycache__`,
  `.pytest_cache`, `.mypy_cache`, `.ruff_cache`, `build`, `dist`) of a worktree proven merged into the default, when
  no live process is inside it and the directory holds no nested git repository, no mount point and no special file.
  Inside a listed directory, symlinks are unlinked and never followed, so what they point at is untouched. A listed
  directory that is itself a symlink is unlinked and its target is never touched. It never passes a force flag, and keeps the worktree
  (reporting it) whenever anything else is there: other ignored or untracked paths, modified tracked files, or scratch
  that changed after it was listed. If git refuses a plain removal the worktree is kept. The undo of a half-made worktree on a failed add keeps its token-guarded forced
  step, because a killed add leaves seeded files a plain removal refuses.
- Status reads that decide a removal ask for untracked files explicitly, so a repository setting that hides them
  cannot make a tree holding unsaved work read as clean.
- If cleanup keeps a branch it once removed, merge it into the default branch, or delete it by hand after checking
  that nothing is lost.
