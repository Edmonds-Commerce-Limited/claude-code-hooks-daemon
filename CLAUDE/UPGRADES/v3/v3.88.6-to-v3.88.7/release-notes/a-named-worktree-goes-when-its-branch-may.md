# Callout: `worktree-reap --whole` removes a finished worktree that is not merged

**Plan**: 00665

**Audience**: everyone who works in linked worktrees

`worktree-reap --reap --whole` now also removes a worktree whose commit a declared integration line
holds, a detached worktree whose commit a branch on the remote holds, and a worktree named with
`--only` when `delete-branch` would delete its branch (GitHub #807). In the last case the branch
stays, and the line names `delete-branch` for it: such a worktree is finished, and before this
change it and its branch each waited for the other to go first.

The git-ignored files of a removed worktree go with it, as before, and that now holds for these
worktrees too. The dry run (`worktree-reap --whole`) and the removal say how many there are and in
which folders, the removal before it deletes anything. Copy out what you still need first.

A worktree with uncommitted or untracked files that no vote covers, a locked one and one in use
stay, and the automatic cleanup takes no more worktrees than before. Nothing to do.
