# Callout: A new agent worktree starts at the fetched remote default, not local HEAD

**Plan**: 00661
**Audience**: everyone

The WorktreeCreate handler used to run `git worktree add -b <branch> <path>` with no start point, so the new branch began at the main checkout's local HEAD and carried any unpushed local commit or local pull merge into the next pull request (#655). It now fetches `<branches.remote>/<default>` first (the default comes from `branches.default`, `auto` asking git) and starts the branch there, with `--no-track` so the branch does not take that ref as its upstream. Local commits on the main checkout are no longer on the new branch, even when the remote is behind local.

If the fetch fails or times out (offline, or `cannot lock ref` when several agents are created at once), the branch starts at the last-fetched `refs/remotes/<remote>/<default>` when one exists, which still carries no unpushed work. Local HEAD is the fallback only when there is no such ref, no such remote is configured, or the default branch cannot be resolved. The fetch is bounded at 15 seconds inside a 20 second step, counted in the WorktreeCreate event budget.

**Behaviour change, with an opt-out.** An agent you send to build on the coordinator's unpushed local work no longer sees that work. To keep the old behaviour, set `handlers.worktree_create.worktree_create.options.seed_from: head`; the default is `remote`.

**Where the warning goes.** Whenever the branch did not start at a freshly fetched remote default (a stale tracking ref, or local HEAD), the handler logs a warning to the daemon log, which is the place to look for it. The creation reply also carries it as `systemMessage`, and the forwarder prints it on stderr next to the raw path on stdout, but Claude Code shows a successful hook's stderr only in its `--debug` log. WorktreeCreate has no channel into the agent's own context, so the agent is not told: check `git log <remote>/<default>..HEAD` in a worktree you suspect before opening a pull request.
