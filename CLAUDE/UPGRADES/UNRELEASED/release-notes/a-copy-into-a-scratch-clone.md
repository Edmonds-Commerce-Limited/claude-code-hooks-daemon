# Callout: A copy from a worktree into a scratch copy of the repository is allowed

**Plan**: 00672

**Audience**: everyone

`cd untracked/scratch/ttl-24h/<entry>/repo && cp <worktree>/src/a.py src/` was refused by `worktree_file_copy`, while the same copy with its target written in full was allowed. When a command begins with `cd` into a folder under the project's `untracked/`, or the session stands in one, a relative target is now read from there, as long as only everyday commands follow that leave the shell where it is. With any other command beside the copy it is judged as before.

A relative target that leads from a scratch folder or a worktree into the main checkout's code, such as `../../../src/`, is now refused. To bring work into the main checkout, commit it in the worktree and merge. Nothing to do.
