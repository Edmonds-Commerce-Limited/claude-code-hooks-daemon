# Callout: a hook pinned to a long-path checkout's socket finds the daemon's PID file (GitHub #1022)

**Plan**: none (GitHub #1022)
**Audience**: everyone

When a project's path is long enough that the daemon's socket path passes the 104-byte limit for a Unix socket, the daemon binds a short fallback socket and PID file in its runtime directory, under one stem. A hook given only `CLAUDE_HOOKS_SOCKET_PATH`, pinned to that live fallback socket, still looked for the PID file at the long in-checkout default. It found none, judged the running daemon dead, and answered "Hooks daemon not running - protection not active". The release gate's Stop and SubagentStop wrapper tests hit this in a long-path clone for v3.80.14 and for the first v3.80.15 gate run.

Now the PID file is looked for beside the pinned socket, as it already was with no override, but only when the discovery file names that same socket. Four cases keep the default:

- an explicit `CLAUDE_HOOKS_PID_PATH` is kept;
- a PID path short enough to stay in the checkout is kept, as the daemon keeps it there too;
- with no discovery file, the default is kept;
- when the discovery file names a different live socket, the default is kept. That socket belongs to another daemon, and its PID file would judge the pinned daemon by the wrong process.
