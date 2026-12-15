# Callout: screen build output no longer keeps a merged worktree

**Plan**: 00665
**Audience**: this repository's own checkouts (self-install)

In the daemon's own checkout, `untracked/screen-build/` (rebuilt by `screen/build.sh` from the committed `screen/` source) and the contract-staleness cache, `untracked/contract_staleness_cache.json`, no longer block removing a merged, clean worktree. A client project is unchanged: the daemon keeps these under `.claude/hooks-daemon/untracked/`, which the defaults already cover, and a same-named path in the project's own `untracked/` still blocks.
