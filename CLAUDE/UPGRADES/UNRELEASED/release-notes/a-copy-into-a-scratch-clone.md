# Callout: A copy from a worktree into a scratch copy of the repository is allowed

**Plan**: 00672

**Audience**: everyone

`cd untracked/scratch/<entry>/repo && cp <worktree>/src/a.py src/` was refused by `worktree_file_copy`, while the same copy with its target written in full was allowed. When a command begins with `cd` into a folder under the project's `untracked/`, or the session stands in one, a relative target is now read from there. A target that leads out of it into the main checkout's code, such as `../../src/`, is refused. Nothing to do.
