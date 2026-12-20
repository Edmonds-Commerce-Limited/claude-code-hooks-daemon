# Callout: a branch refusal names a release line it could see only from before the last fetch

**Plan**: none (GitHub #1014)
**Audience**: operators

For anyone running `branch-sweep` or `delete-branch` while release lines move: a release line or other holder proves a delete only when your local copy of it equals its live remote tip. When a line was pushed after your last fetch, its local copy is stale, so it proves nothing. The refusal used to say the branch was "neither merged into the default nor held by a declared integration line", which sent you looking for a merge that had in fact happened. It now names the line, says it has moved since the last fetch, and tells you to run `git fetch origin` and retry. When the holder no longer exists on the remote, the refusal says so instead. Nothing is deleted on a stale copy either way: only the wording changed.
