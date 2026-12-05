# Callout: `branch-sweep` evacuates two kinds of merged worktree it used to keep

**Plan**: 00474
**Audience**: operators

- **What changed.** A relative path in another checkout's process (for example `untracked/scratch/x.txt` from a process working in a different worktree) no longer marks this checkout's scratch entry as in use, and words such as `cd` or `..` in that process's environment no longer unsettle the judgement. A scratch entry holding a sparse file is no longer refused: the archive is made with `tar --sparse`, and a restore gives back the same bytes, still sparse.
- **Action.** None. Merged worktrees that the sweep kept for these two reasons are now cleaned by `bin/hooks-daemon branch-sweep --clean --remote --apply`.
