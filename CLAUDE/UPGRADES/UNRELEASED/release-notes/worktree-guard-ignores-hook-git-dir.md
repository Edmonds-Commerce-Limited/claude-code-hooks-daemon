# Callout: a push from a linked worktree runs the merge-commit landing check again (GitHub #1040)

**Plan**: none (regression fix)
**Audience**: operators

v3.80.14 introduced a regression with the #1020 fix, which made the `bin/hooks-daemon` wrapper refuse to run in a linked git worktree. While a git hook runs, git exports `GIT_DIR`, and `GIT_DIR` overrides the `-C <dir>` the guard asks about. So during a `git push` from a linked worktree, the pre-push hook's call to the main checkout's wrapper was refused, and the guard called the main checkout "a worktree of" itself. The hook then printed a warning and skipped the merge-commit landing check, so every push from a worktree went out unchecked.

The guard now drops git's own `GIT_DIR`, `GIT_WORK_TREE`, `GIT_COMMON_DIR` and `GIT_INDEX_FILE` for its one git call, so it judges the directory it is given, not the hook's environment. A linked worktree is still refused. Nothing needs doing after upgrading.
