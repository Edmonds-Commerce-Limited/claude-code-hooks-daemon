# Callout: a slow `git status` no longer blocks removing a clean worktree, and a timeout is never counted as a lost path

**Plan**: 00474
**Audience**: operators

- **What was wrong.** In a large repository the `git status --porcelain` that checks a worktree before removal could outlast the 5 second git limit. The `destructive_git` guard, the branch sweep, the worktree reaper and the `WorktreeRemove` handler all read that timeout as a path the removal would lose, so a clean worktree was refused with "holds 1 path(s) the removal would lose: \<git status failed: ... timed out>" (GitHub #405).
- **What changed.** A timed-out status is retried once with a 60 second limit (`Timeout.GIT_WORKTREE_STATUS_RETRY`). A clean worktree is then removable. If the retry also times out, the removal is still refused, because an unread tree may hide work. The message now says the status check timed out after 60 s and names the way through: run `git -C <worktree> status --porcelain` yourself, then retry. It no longer counts the timeout as a lost path. A dirty or untracked path is still a lost path.
- **Nothing to do.** No option.
