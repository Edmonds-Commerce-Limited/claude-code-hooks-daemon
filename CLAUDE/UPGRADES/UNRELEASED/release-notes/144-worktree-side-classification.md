# Callout: worktree records are classified by which side of a shared checkout made them

**Plan**: 00646
**Audience**: everyone

- **New `core/worktree_side.py` sorts each `git worktree list --porcelain` record into `live`, `foreign-side`, `truly-gone` or `unverifiable`.** A checkout shared by a container and its host records each worktree path in the form of the side that made it, so from the other side those worktrees look missing and `prunable`. A missing record is bound by its admin entry (the `worktrees/<name>/gitdir` file that names the record's `.git`) and remapped under this side's main checkout. It counts as `foreign-side` only when the local directory's `.git` file names that same admin name.
- **`truly-gone` means provably gone.** It is returned only for a missing path in this side's own form (under the main checkout). A missing path outside this side's roots that cannot be remapped, or any missing record in a bare repository, is `unverifiable`: judge it from the other side, never act on it from here.
- **Nothing calls it yet.** This release only adds the model; later tasks in the plan use it to stop a prune from this side deleting live work made on the other.
