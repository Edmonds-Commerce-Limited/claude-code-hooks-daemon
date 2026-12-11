# Callout: A new agent worktree starts at the fetched remote default, not local HEAD

**Plan**: 00661
**Audience**: everyone

The WorktreeCreate handler used to run `git worktree add -b <branch> <path>` with no start point, so the new branch began at the main checkout's local HEAD and carried any unpushed local commit or local pull merge into the next pull request (#655). It now fetches `<branches.remote>/<default>` first (the default comes from `branches.default`, `auto` asking git) and starts the branch there, with `--no-track` so the branch does not take that ref as its upstream. Local commits on the main checkout are no longer on the new branch, even when the remote is behind local.

The fallback to local HEAD happens only when the remote default cannot be had: no such remote is configured, the default branch cannot be resolved, or the fetch fails or times out (a 15 second bound inside a 20 second step, counted in the WorktreeCreate event budget). Each fallback is logged and carried in the creation result's guidance, naming the fallback and the reason, so check `git log <remote>/<default>..HEAD` in that worktree before opening a pull request. Nothing needs configuring.
