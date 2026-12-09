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
  and prunes its record. Restore one with `hooks-daemon scratch-sweep --root <its parent> restore <archive-id>`.
- A clone of ANOTHER repository nested in scratch is now proved against its own remote-tracking refs, under the
  nested-git isolation (no fetch), instead of staying PROTECTED for ever. `remote.<name>.gh-resolved` (from
  `gh repo clone`) and the partial-clone keys (`remote.<name>.promisor`, `remote.<name>.partialclonefilter`,
  `extensions.partialclone`) no longer make a nested repository STUCK; nested git runs with
  `GIT_NO_LAZY_FETCH=1` and `protocol.allow=never`, so a promisor clone cannot fetch.
- The sweep's "git pointer(s) unknown" reason, a registered worktree's hold and the gitlink hold now name the agent
  command instead of a step by hand.
