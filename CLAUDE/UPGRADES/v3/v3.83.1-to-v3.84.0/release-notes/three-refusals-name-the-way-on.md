# Callout: three refusals name the way on

**Plan**: 00672
**Audience**: everyone

**Three refusals now say which condition was missed and what to run instead (issues #1069, #1071, #1079).** What is refused has not changed.

- `git checkout --ours|--theirs -- <paths>` over a conflicted file that was edited by hand: the text says when taking a side is allowed, and how to read a side without writing the file (`git show :2:<path>`, `git show :3:<path>`).
- `git worktree remove` of a worktree whose commit nothing else holds: the text names `worktree-reap`, which counts a recorded no-value vote. It also says that links into the main checkout do not hold a worktree.
- A command that names a protected file: the text says that `secret-meta <path>` has to be a command of its own, without a pipe, a second command or a wrapper such as `timeout`.
