# Callout: a `git diff` the daemon runs no longer leaves an index lock behind

**Plan**: 00672
**Audience**: operators

**A stale `.git/index.lock` no longer appears after a slow `git diff` of the daemon** (issue #1100). A `git diff` of the working tree refreshes the index and takes its lock for that, even when the daemon asks git to take no optional lock. When such a diff ran out of time it was killed at once, and the lock stayed until someone removed it by hand.

A check that only asks whether anything changed now runs without that refresh, so it takes no lock. Any other diff that runs out of time is first asked to end, on which git removes its lock, and is killed only if it does not.

A lock left by an earlier version is not removed: check that no git command is running, then delete `.git/index.lock`.
