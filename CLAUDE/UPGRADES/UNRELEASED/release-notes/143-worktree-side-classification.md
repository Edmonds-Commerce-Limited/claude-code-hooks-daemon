# Callout: worktree records are classified by which side of a shared checkout made them

**Plan**: 00646
**Audience**: everyone

- **New `core/worktree_side.py` sorts each `git worktree list --porcelain` record into `live`, `foreign-side` or `truly-gone`.** A checkout shared by a container and its host records each worktree path in the form of the side that made it, so from the other side those worktrees look missing and `prunable`. The classifier recognises them without configuration: a missing record path is remapped under this side's main checkout, and counts as `foreign-side` only when the local directory's `.git` file names a `worktrees/<name>` admin directory that also exists in this repository's common git dir (compared by name, never by full path).
- **Nothing calls it yet.** This release only adds the model; later tasks in the plan use it to stop a prune from this side deleting live work made on the other.
