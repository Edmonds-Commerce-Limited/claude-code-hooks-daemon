# Callout: screen build output no longer keeps a merged worktree

**Plan**: 00665
**Audience**: everyone

`untracked/screen-build/` is now in the default `branches.cleanup_after_merge.regenerable` list, because `screen/build.sh` rebuilds the screen binary there on demand. In the daemon's own checkout the contract-staleness cache, `untracked/contract_staleness_cache.json`, is regenerable as well. A merged, clean worktree holding only these is removed without hand-deleting them.

A project that sets its own `regenerable` list keeps it and can add `untracked/screen-build/`.
