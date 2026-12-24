# Callout: Half-deleted worktrees are finished

**Plan**: none (GitHub #1149, #1144)
**Audience**: operators

`worktree-reap --reap --whole` and the automatic cleanup gave git 30 seconds to delete a worktree. A large one, for example with its own virtual environment on a busy machine, was cut off in the middle. What was left had no `.git` file, no later run could finish it, and `worktree-reap --reap --whole` stopped with an error at the first such leftover, so the worktrees after it were not cleaned up either (#1149).

- **The limit is now 300 seconds, and up to 1200 on a busy machine.** That is what the plain `worktree-reap --reap` already used.
- **A leftover is finished by the next run**, by hand or automatic. Its files are deleted and git's record of it is removed. The line in the report says that an earlier removal had been cut off.
- **The checks are the same as for a whole worktree.** A leftover stays, with the reason, while it holds an edited, staged or untracked file, a commit that has not landed, a lock, another repository or a running process, or when it may belong to the other side of a shared checkout.
- **Some leftovers from v3.81.0 and v3.81.1 stay.** A virtual environment or tool cache often has its own `.gitignore`. If that file was deleted before the cut, the rest looks untracked and the line says `untracked file`. Look at what is in the folder; when you need none of it, delete the files the line names but keep the worktree's own folder, and run `hooks-daemon worktree-reap --reap --whole` again. It finishes the removal and first keeps any commit that only git's record of the worktree holds; deleting the folder yourself and running `git worktree remove` does not promise that. A removal cut off from now on remembers which files were ignored.
- **One leftover, or one worktree that cannot be read, no longer stops the run.** It gets its own `KEEP` line and the next worktree is judged.

To finish what is there now, run `hooks-daemon worktree-reap --reap --whole` after the upgrade, or wait for the automatic cleanup. As with every whole removal, git-ignored files in the leftover are deleted with it, so copy out any you still need first.
