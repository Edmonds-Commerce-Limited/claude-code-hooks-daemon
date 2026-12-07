# Callout: a start never kills a healthy daemon, and a foreign path override is ignored

**Plan**: 00647
**Audience**: operators

- **What was wrong.** A stale `.claude/hooks-daemon.env` that exported `CLAUDE_HOOKS_SOCKET_PATH` / `CLAUDE_HOOKS_PID_PATH` under another user's `/run/user/<uid>` made every status-line `start` look for the daemon at paths where none ran. Single-daemon enforcement then stopped the healthy daemon that served the real paths (in a container), about every 25 seconds, so a session never kept a daemon (#382).
- **What changed.** `start` now reads the discovery file the daemon publishes: if a live, verified daemon of this project answers on a different socket, `start` reuses it, warns on stderr naming both paths and the likely stale override, and exits 0 without enforcing. Enforcement itself also spares a daemon whose published socket is live. An override path under another uid's `/run/user/<N>`, or in an existing directory the current user does not own, is ignored with a warning naming the variable; the computed default path is used. `init.sh` and the Python CLI apply the same rule. An override under the current user's runtime directory or any directory the user owns is honoured as before.
- **Cost.** None for correct setups. A bash builtin test per hook call. Remove a stale override from `.claude/hooks-daemon.env` to silence the warning.
