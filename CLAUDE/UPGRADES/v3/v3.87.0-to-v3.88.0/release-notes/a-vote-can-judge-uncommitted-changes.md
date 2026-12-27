# Callout: The no-value vote can judge a worktree's uncommitted changes

**Plan**: 00672

**Audience**: operators

A finished worktree with changes nobody wants had no way out except a commit made only to be voted away. `branch-reject request --worktree <folder name> --reasons "<why>"` now puts its changed, staged and untracked files to the vote as they are at that moment. With a no-value verdict, `worktree-reap --reap --whole` removes the worktree with them. Any later change to those files makes the verdict void and keeps the worktree, also one made while the removal runs. A worktree with a changed protected file cannot be put to the vote, and every other check of a removal stays (#1199). Nothing to do.
