# Callout: A locked worktree keeps its scratch

**Plan**: none (GitHub #1145)
**Audience**: operators

From v3.81.0 the entries in `untracked/scratch` of every linked worktree move into the main checkout's 24-hour folder and are deleted 24 hours later. That included a worktree you had locked with `git worktree lock`, although the same release leaves a locked worktree itself alone (#1145).

- **A locked worktree's scratch now stays where it is.** While there is something in it to move, a prompt line names the worktree and says why.
- **It moves once you unlock.** The next cleanup after `git worktree unlock` moves the entries as usual, and they are deleted 24 hours after that.
- **What v3.81.0 has already moved is not put back.** Look in the main checkout's `untracked/scratch/ttl-24h/` for entries of a locked worktree: each one is deleted 24 hours after the time at the front of its name. Copy out what you still need.
- **If your migration date has not passed, upgrade before it.** The date is in the line that SessionStart prints.

The guide to v3.81.0 said that a locked worktree is kept. It now says what that did not cover.
