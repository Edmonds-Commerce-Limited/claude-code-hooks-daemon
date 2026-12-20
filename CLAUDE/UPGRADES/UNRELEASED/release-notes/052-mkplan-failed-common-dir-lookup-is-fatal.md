# Callout: mkplan no longer hides a failed git common-dir lookup

**Plan**: none (GitHub #981)
**Audience**: operators

`mkplan.bash` finds the main checkout's `.claude/hooks-daemon.yaml` through `git rev-parse --git-common-dir`, so a linked worktree on an older branch cannot decide the plan storage. The lookup ran with its stderr discarded, and on any failure the script silently used the worktree's own config. A git failure could put a plan in the store the worktree's older config names, with no message.

- **A failed lookup inside a git checkout is now fatal.** git's own message stays on stderr and mkplan stops with `git could not resolve the common git dir of <dir>`. No plan is written and the counter does not move.
- **A directory that is not a git checkout is still refused by the existing "not inside a git repository" check**, before this lookup runs. The lookup's own second probe (`git rev-parse --git-dir`) is defensive only.
- **Redeploy the script.** `CLAUDE/Plan/mkplan.bash` is a copy of the bundled template; the deployed-artefact drift advisory reports a stale copy.
