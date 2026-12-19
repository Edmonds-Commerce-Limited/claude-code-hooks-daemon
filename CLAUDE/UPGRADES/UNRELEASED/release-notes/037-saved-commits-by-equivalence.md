# Callout: a commit already saved on the default branch no longer keeps a worktree from removal

**Plan**: none (GitHub #832)
**Audience**: client projects

A commit held only by a worktree's own HEAD reflog, or by a detached HEAD no ref holds, was reported as work a removal would lose even when it held nothing unique. The worktree-remove guard, worktree-reap and the stop guard's left-behind advisory now share one question: is the commit saved on the default branch or a declared integration line. A commit is saved when its patch is already there (a cherry-pick or rebase of the same change), or when it is a merge of exactly two parents that are each saved and whose tree is the clean automatic merge git itself computes. A merge with a conflict resolution, an extra change of its own, or three or more parents is never saved, and anything git cannot answer still counts as not saved, so the worktree is kept as before. A detached worktree whose only unreferenced commits are saved this way can now be removed without first running `git branch` on them.
