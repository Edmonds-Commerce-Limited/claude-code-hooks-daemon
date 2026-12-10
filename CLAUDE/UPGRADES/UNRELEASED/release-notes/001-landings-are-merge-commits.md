# Landings on main are merge commits

The daemon's own process docs (agent teams, the QA integration gate, worktrees and the issue lifecycle) now land work on `main` with `git merge --no-ff` after checking that `main` is still an ancestor of the tested head. They no longer say "fast-forward main to the tested sha", and `llm_qa.py main-moved` prints the `--no-ff` command. The agent-isolation and worktree-copy advice says to merge work back with `git merge --no-ff`, never by cherry-pick, rebase or squash.

If a project copied "main moves only by fast-forward" into its own rules, replace it: every landing on the default branch is a merge commit. The guards that enforce this follow in #629.
