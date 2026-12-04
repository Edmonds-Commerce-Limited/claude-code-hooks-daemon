# Callout: the worktree guidance no longer tells an agent to run a bare `git worktree prune` or `rm -rf` a worktree

**Plan**: 00646
**Audience**: operators

- **What was wrong.** The deployed core worktree guidance (`CLAUDE/core/Worktree.core.md`, Troubleshooting) still offered `git worktree prune` for an interrupted operation and `rm -rf <worktree>` followed by a prune for a leftover folder. In a checkout shared by a container and its host, that prune drops the registrations of the other side's live worktrees (release note 152), and `rm -rf` loses whatever the worktree still held.
- **Also wrong.** Its "If a teammate is unresponsive" steps force-removed the teammate's worktree and force-deleted its branch (`git worktree remove --force`, `git branch -D`). Both lose unmerged or uncommitted work, and `destructive_git` denies them. They now run `worktree-reap --reap --only <name>`, which removes the worktree only when nothing would be lost and otherwise names what keeps it.
- **What changed.** The two troubleshooting entries now point at the daemon's routes. `hooks-daemon worktree-prune` prunes while sparing the other side's records. `hooks-daemon worktree-reap` gives one verdict per worktree, and `--reap` removes the lossless ones after archiving their scratch, restorably (release note 158). The guidance also says that a worktree made from the other side is removed only from that side.
- **Nothing to do.** The core guidance is refreshed on upgrade.
