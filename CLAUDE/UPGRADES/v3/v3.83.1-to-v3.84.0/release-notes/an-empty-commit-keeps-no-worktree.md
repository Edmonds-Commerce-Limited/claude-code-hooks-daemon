# Callout: An empty commit on top of merged work keeps no worktree

**Plan**: 00672

**Audience**: everyone

**`worktree-reap --reap --whole` now removes a finished worktree that has only empty commits above its merged work (issue #1174).** Such a commit holds no change; `branch-park` can write one as its marker. Before, the whole form kept the worktree and advised a vote, although the plain form removed it.

A detached worktree at such a commit is now removed by both forms. The whole form names the empty commits in its line and keeps them reachable for 14 days, as it does for every commit only the worktree's own record holds.

**Still kept:** a worktree with a commit that changes something, whether it lies above the empty one or beneath it. So is one whose own `refs/worktree/` or `refs/bisect/` names the empty commit, because such a ref was made on purpose.
