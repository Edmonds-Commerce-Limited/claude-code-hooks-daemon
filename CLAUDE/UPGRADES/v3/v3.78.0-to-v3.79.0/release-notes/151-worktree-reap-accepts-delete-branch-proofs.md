# Callout: worktree-reap reaps a branch landed by cherry-pick or held on the remote

**Plan**: 00474
**Audience**: everyone

`worktree-reap --reap` now accepts every proof `delete-branch` accepts: a worktree whose branch is patch-equivalent to the default (every commit upstream by patch-id, as after a cherry-pick landing), or whose tip another remote branch holds (`remote-held`, for example `origin/ci/token-failover`), has its `untracked/scratch/` archived and is removed with its branch, exactly like a branch merged by ancestry; a branch with any patch not upstream and no remote holder is still kept. The reaper judges against the remote-tracking default (`origin/<default>`), falling back to the local branch only when no such ref exists, so a stale local `main` no longer reports a merged worktree as unmerged. `delete-branch` now names `worktree-reap --reap --only <name>` as the step for a branch held by a linked worktree, instead of a bare `git worktree remove` that the force-removal guard blocks when scratch is present. Addresses #596.
