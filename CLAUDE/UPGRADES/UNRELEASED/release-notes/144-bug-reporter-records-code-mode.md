# Callout: bug and issue reports record Code Mode

**Plan**: 00650
**Audience**: everyone

`bin/hooks-daemon bug-report` (in its Environment section) and `bin/hooks-daemon issue-report` (in the table at the top of the body) now carry a "Code Mode" line with two facts: whether the environment requested Code Mode (`CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1`), and when this project's daemon last saw a `REPL` tool call, with the first 8 characters of that session's id, or that it has seen none. The env var is only a request, so the second fact is what shows Code Mode was actually in use. To supply it, the daemon keeps one small file, `repl-last-seen.json` in its untracked directory, overwritten in place on a background thread and not rewritten while the same session is seen again within a minute. The report line carries no path or env value. The "requested" reading is shared with the Code Mode line of `cli check`, so the two cannot disagree. Nothing to configure.
