# Callout: A clean merge of merged work keeps no detached worktree

**Plan**: 00672

**Audience**: everyone

**`worktree-reap` now removes a finished detached worktree whose only commit above merged work is a clean merge (issue #887).** Both parents of the merge must be merged, and its files must be exactly what git makes of those parents by itself. Such a merge holds nothing a person wrote. Before, the worktree was kept as if it held work.

Both forms do this, also when empty commits lie above the merge. The form with `--whole` says in its line that the tip is a clean merge, names both parents, and keeps the merge reachable for 14 days.

**Still kept:** a worktree at a merge with a resolved conflict or an edit of its own, and one at a merge of a commit that is not merged. A worktree with a branch checked out is still judged by the rules for deleting that branch, which ask for more.
