# Callout: Landings on main are merge commits

**Plan**: 00655
**Audience**: everyone

The daemon's process docs now land work on `main` with `git merge --no-ff` after an ancestry check, never by fast-forward, and `llm_qa.py main-moved` prints that command. The isolation and worktree-copy advice says to merge work back with `git merge --no-ff`, never by cherry-pick, rebase or squash. If your project copied "main moves only by fast-forward" into its own rules, replace it: every landing on the default branch is a merge commit.
