# Callout: a branch held by another branch is no longer treated as merged

**Plan**: 00665
**Audience**: operators

- Automatic branch cleanup and every remote branch delete accept one proof of "merged": the branch tip is an
  ancestor of the remote default (or of a declared integration line, judged only against the default). A branch
  whose tip another work branch merely contains, such as a branch a fix was built on, is no longer removed, locally
  or on the remote, and its worktree is left alone.
- This covers the handed-over sweep, the idle worktree reaper, `worktree-reap`, the bulk clean with the remote half
  and the post-merge cleanup. The remote delete proof no longer has a tier for "contained in another surviving
  remote branch", so a `git push --delete` of such a branch is refused as not merged.
- A typed local `delete-branch` can still use the remote-held tier, with three limits: a branch checked out in a
  worktree is never taken by it, a remote ref that belongs to another branch in the same run never vouches, and
  mutual holders prove neither branch.
- Default and integration-line branches, and the target a proof is measured against, are never candidates.
- A merged branch's worktree is still removed by the automatic merged-into-default flow when the worktree is not
  live, but only when the branch tip is an ancestor of the remote default, read again immediately before the
  removal. A branch merged only into an integration line keeps its worktree (the branch ref may still be deleted
  where the default-judged proof allows). A worktree on the default or an integration line is never disposed.
- Disposal of a merged worktree's leftovers is narrower: only scratch past its time-to-live goes with it. Any other
  ignored or untracked path, and any modified tracked file, keeps the worktree and is reported. Reports and out
  files are no longer deleted, and neither is any environment or cache directory (`.venv/`, `venv/`,
  `node_modules/`, caches, build output): such a directory can hold a nested git repository with commits that exist
  nowhere else, so it keeps the worktree. The daemon's own runtime directories (`untracked/cache-sidecar/`,
  `untracked/bin/`, `untracked/relay-repair/`) also keep it. Every automatic removal route uses this one rule.
- A failed `worktree add` no longer deletes a directory that was already at the target path before the add; only
  debris the add itself made is cleared.
- If cleanup now keeps a branch it used to remove, merge it into the default branch, or delete it by hand after
  checking nothing is lost.
