# Callout: the help says what keeps a worktree

**Plan**: 00672

**Audience**: operators

**`worktree-reap --reap` and `branch-sweep --clean --apply` never read `branches.cleanup_after_merge.regenerable`, and their help no longer says so (issue #1096).** Any ignored file keeps a worktree, except an empty folder, a link into the main checkout, an unchanged seeded copy and files the daemon itself made. No setting widens this; `worktree-reap --reap --whole` removes the rest too. The setting decides only what a typed `git worktree remove --force` may lose. What is removed is unchanged.
