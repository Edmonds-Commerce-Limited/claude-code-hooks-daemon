# Callout: four more files the daemon makes itself do not keep a finished checkout

**Plan**: 00672
**Audience**: people who work on the hooks daemon itself

In a checkout of the daemon's own repository, `worktree-reap`, `scratch remove-clone` and the removal guards no longer count these as something that would be lost: `untracked/branch-open-prs.json`, `untracked/scratch-migration.json`, `untracked/scratch-sessions.json` and `untracked/spend-offsets/`. The daemon makes each of them again by itself.

Records it cannot make again still keep the checkout: the spend ledger with `cache-sidecar/`, saved agent reports, the log of what the scratch cleanup deleted, and anything in `untracked/scratch/`.
