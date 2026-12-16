# Callout: worktree-reap --only names a registered worktree that lies outside its roots

**Audience**: operators

`worktree-reap --only <name>` used to answer "No agent worktree named <name>" for a worktree git had registered but that lives outside the two roots the command covers (`untracked/worktrees/` and `.claude/worktrees/`), for example one made with `git worktree add --detach untracked/wt3 HEAD`. That was false: the worktree exists.

Now the command says the worktree exists at its path, that it is outside the roots `worktree-reap` covers, and so is not reaped. It prints the worktree's HEAD and tells you to check it first with `git branch -r --contains <sha>`, warning that a detached HEAD on no remote branch loses its commits when the worktree is removed. Only then does it suggest `git worktree remove <path>`, never with `--force`. A relative path such as `untracked/wt3` is resolved against the repo root, so it matches too. A name that matches no registered worktree still gets "No agent worktree named", and the exit code is unchanged. The reap roots themselves are not widened.
