# Callout: a merged branch and worktree are removed after the merge with no human step

**Plan**: 00665
**Audience**: operators

`branches.cleanup_after_merge.mode` now defaults to `act` (it was `advise`). After a merge, a branch and worktree that are provably merged, clean and not live are removed with no human step; the loss check and the liveness check still decide, and a branch that fails either is kept. To keep the old behaviour, which only prints the delete command, set `branches.cleanup_after_merge.mode: advise` in `.claude/hooks-daemon.yaml`. A config that sets `mode` explicitly is unchanged.
