# Callout: branch-park no longer publishes a branch that was never published

**Plan**: 00665
**Audience**: everyone

`hooks-daemon branch-park <branch>` and `branch-park <branch> --clear` used to push the branch to `branches.remote` after writing the park commit, even when the branch had never been published, and even when `git config branch.<branch>.pushRemote` named a remote that does not exist in order to prevent publication.

Parking now follows git's own push target: `branch.<branch>.pushRemote`, then `remote.pushDefault`, then `branches.remote`. Nothing is pushed when that remote is not configured, or when the branch has no remote-tracking counterpart on it (it was never published there). The command prints a `Note:` line saying why, the park or unpark stands in this clone only, and the exit status is 0.

A branch that is already published is still updated on its resolved push remote, as before. A branch that exists only on the remote is handled the same way: when it cannot be pushed, a local branch carries the park.

The branch-pool refusal and warning texts that suggest `branch-park` now say that parking publishes nothing for a branch that was never pushed.
