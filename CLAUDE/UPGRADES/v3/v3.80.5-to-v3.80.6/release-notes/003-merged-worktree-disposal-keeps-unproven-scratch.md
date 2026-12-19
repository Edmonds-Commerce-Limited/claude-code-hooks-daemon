# Callout: disposing of a merged worktree no longer deletes scratch the sweep keeps

**Plan**: none (GitHub #861)
**Audience**: operators

A merged worktree's `untracked/scratch` is now deleted with the worktree only when the scratch sweep judges every entry DISPOSABLE. A hand-written file no no-value proof covers (UNCERTAIN) or an entry a tracked file names (REFERENCED) keeps the scratch and the worktree, and the report names the entry, its verdict and the first reason.
