# Callout: worktree-reap --only names a registered worktree that lies outside its roots

**Audience**: operators

`worktree-reap --only <name>` used to answer "No agent worktree named <name>" for a worktree git had registered but that lives outside the two roots the command covers (`untracked/worktrees/` and `.claude/worktrees/`), for example one made with `git worktree add --detach untracked/wt3 HEAD`. That was false: the worktree exists.

Now the command says the worktree exists at its path, that it is outside the roots `worktree-reap` covers, and so is not reaped. It suggests removing it by hand with `git worktree remove <path>` once its work is on a remote, without `--force`. A name that matches no registered worktree still gets "No agent worktree named", and the exit code is unchanged. The reap roots themselves are not widened.
