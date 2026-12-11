# Callout: detached worktrees and nested foreign clones under scratch now clear with no human step

**Plan**: 00474
**Audience**: operators

Addresses #608. Agents leave git worktrees with a detached HEAD under `untracked/scratch/` and in
`untracked/wt*` directories. `branch-sweep` skips them (no branch), `worktree-reap` knows only agent
worktrees, and the scratch sweep's message said to repair or delete them by hand. There is now an agent route:

- `hooks-daemon scratch-sweep worktrees` lists every detached worktree in those places, one progress line each.
  With `--apply` it removes each one proven safe with `git worktree remove` (never forced): its HEAD, every
  HEAD-reflog commit and every per-worktree ref are held by a shared ref, and it has no tracked change, no
  untracked file, no ignored entry outside `branches.cleanup_after_merge.regenerable`, and no nested repository. A `.scratch-keep` or a live process keeps it.
- Every worktree it cannot prove is named with the command that sends it to review:
  `hooks-daemon scratch-sweep request --worktree <id>... --reason "<why>"`. Dispatch the printed prompt to the
  `hooks-daemon-scratch-sweep-reviewer` agent, then `hooks-daemon scratch-sweep apply --reviewed <request-id>`
  packs each approved worktree whole, nested repositories included, into the scratch archive store, removes it
  and prunes its record. Before the prune, the worktree's HEAD, every HEAD-reflog commit, its staged index (as a
  commit) and its per-worktree refs are pinned under `refs/scratch-archive/<archive-id>/`, and its git record is
  packed with the tree. Restore one with `hooks-daemon scratch-sweep --root <its parent> restore <archive-id>`, then
  `hooks-daemon scratch-sweep worktrees --reattach <path>`: HEAD, index, reflog and untracked files all come back.
  When the archive expires, its pins are deleted in the same expiry step.
- `hooks-daemon housekeeping --run scratch-sweep-apply` runs the proven-only worktree pass first; it lists each
  unproven worktree with the request command and never archives one unreviewed. A failure of that pass is
  logged and reported as a failed sub-step, and the scratch sweep still runs.
- A clone of ANOTHER repository nested in scratch is now proved against its own remote-tracking refs, under the
  nested-git isolation (no fetch), instead of staying PROTECTED for ever. It stays unproven (reviewed route) when
  its remote URL is a local path under the project, it borrows objects (`alternates`), it is shallow, or a partial
  clone is missing promisor objects. Like every scratch entry, a proven one is only ever archived restorably. `remote.<name>.gh-resolved` (from
  `gh repo clone`) and the partial-clone keys (`remote.<name>.promisor`, `remote.<name>.partialclonefilter`,
  `extensions.partialclone`) no longer make a nested repository STUCK; nested git runs with
  `GIT_NO_LAZY_FETCH=1` and `protocol.allow=never`, so a promisor clone cannot fetch.
- The sweep's "git pointer(s) unknown" reason, a registered worktree's hold and the gitlink hold now name the agent
  command instead of a step by hand.
