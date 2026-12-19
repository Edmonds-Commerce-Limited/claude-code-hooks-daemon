# Callout: `branch-sweep` reports a stale remote-tracking ref as already gone

**Plan**: 00665
**Audience**: everyone

A branch deleted on the remote leaves its remote-tracking ref (`refs/remotes/<remote>/<name>`) in the clone until a fetch prunes it. The branch inventory counted such a ref as a remote-only merged branch awaiting deletion. When `hooks-daemon branch-sweep` lists the remote, a remote-only branch the listing does not hold is now left out of the pools and the delete offers, and the report names it: `Already gone from <remote> (stale remote-tracking ref, not a branch to delete): <remote>/<name>`, with `git fetch --prune <remote>` as the way to remove the ref.

A failed listing proves nothing and drops nothing. The hook paths, which stay offline, count tracking refs as before.
