# Callout: worktree-reap says when its base branch is behind origin

**Plan**: 00474
**Audience**: operators

`worktree-reap` measures each worktree against the local default branch and fetches nothing, so a local base that had fallen behind its remote-tracking ref refused finished worktrees as unmerged with no hint why. The run now opens with a `NOTE` naming the base commit and how many commits it is behind its upstream (as of the last fetch); fast-forward the base and run again (reported as issue #536).
