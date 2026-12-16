# Callout: branch-park refuses a branch that is already merged

**Plan**: none
**Audience**: operators

`bin/hooks-daemon branch-park <name>` now refuses a branch whose tip is already an ancestor of the live remote default, or of the live remote copy of a declared integration line (`branches.integration_lines`). Nothing is written or pushed: the park marker commit used to move the tip off the merged line, so a finished branch stopped reading as merged and was harder to delete.

The refusal names the branch, the line that holds it, and the routes that apply: `bin/hooks-daemon delete-branch <name>`, or `bin/hooks-daemon worktree-reap`, which removes the branch and its worktree.

`branch-park <name> --clear` on such a branch drops the local park record and writes no marker commit, and says so.

An unmerged branch, a branch merged only into an undeclared line, and a branch whose merge state cannot be read (the remote is unreachable) park exactly as before: a pause loses nothing, so doubt never blocks it.
