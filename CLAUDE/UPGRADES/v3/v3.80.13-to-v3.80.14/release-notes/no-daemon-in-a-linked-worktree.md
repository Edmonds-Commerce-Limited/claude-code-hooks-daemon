# Callout: A linked worktree never runs a daemon of its own (GitHub #1020)

**Plan**: 00670
**Audience**: everyone

A linked git worktree, or a clone of the daemon placed inside one, never builds a venv, starts a daemon or talks to one an older version left there. Its hooks print "Not active in this linked git worktree" with the main checkout's path, and the worktree's `bin/hooks-daemon` refuses every verb with exit 5. Sub-agents working in a worktree keep the main checkout's guards. A Claude session whose project is the worktree itself now runs without the daemon's guards, where it used to start its own daemon, so start sessions from the main checkout. The worktree core document still describes per-worktree daemons in places; a note at its head says so, and the rewrite is tracked as #1030.
