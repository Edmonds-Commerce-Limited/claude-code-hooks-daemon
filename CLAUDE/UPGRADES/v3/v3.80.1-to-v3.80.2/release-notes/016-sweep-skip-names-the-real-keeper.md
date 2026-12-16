# Fix: a merged worktree kept by fresh scratch is skipped naming the scratch

**Audience**: operators

`branch-sweep --clean` keeps a merged worktree whose `untracked/scratch/` is still inside the scratch TTL, because the disposal never deletes in-TTL scratch. The skip line led with the regenerable caches (`.mypy_cache/`, `.ruff_cache/`, `src/__pycache__/` and so on) that the disposal would have deleted, and hid the real keeper. The line now names the keeper first (`untracked/scratch/ is inside its 24h TTL`) and lists the paths a removal would lose with non-regenerable paths before caches, so a long cache list cannot push them out of the preview. What is kept is unchanged; only the wording moved.
