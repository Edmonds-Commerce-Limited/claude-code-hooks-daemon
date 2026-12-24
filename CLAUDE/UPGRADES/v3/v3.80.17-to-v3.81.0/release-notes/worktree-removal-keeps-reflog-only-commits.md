# Callout: removing a worktree no longer drops commits only its reflog holds

**Plan**: 00665
**Audience**: everyone

**Before this release, `git worktree remove` and `rm -r` of a worktree could silently lose commits.** The guard looked only at the commit the worktree was on. A commit made on a detached HEAD and then left behind is named only by the worktree's own reflog, which goes with the worktree, so the removal was allowed and the commit was lost (GitHub #1118).

- **Both are now refused under R-GIT-WORKTREE-REMOVE-FORCE**, and the refusal names a commit that would be lost. The same goes for the record of a worktree whose directory is already gone.
- **You will meet this after an amend or a rebase too.** The commits from before it are also held only by the reflog. The removal is still allowed when their change has landed on the default branch, when a branch or tag holds them, or when a recorded no-value vote covers them.
- **Two ways on.** To keep the commit, run `git tag --no-sign <name> <commit>` (`--no-sign` because a plain `git tag` fails where tags are signed); push the tag only if others need the commit. When the worktree's own work has landed, run `bin/hooks-daemon worktree-reap --reap --whole --only <name>`: once the worktree has been quiet for 60 minutes it removes it, wherever it was made, and keeps such commits for 14 days under `refs/reaped/`.
