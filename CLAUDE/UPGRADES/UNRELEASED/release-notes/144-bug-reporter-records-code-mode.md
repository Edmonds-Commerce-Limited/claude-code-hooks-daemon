# Callout: bug and issue reports record Code Mode

**Plan**: 00650
**Audience**: everyone

`bin/hooks-daemon bug-report` (in its Environment section) and `bin/hooks-daemon issue-report` (in the table at the top of the body) now carry a "Code Mode" line with two facts: whether the environment requested Code Mode (`CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1`), and whether the REPL tool was observed in the reporting session. Neither command locates the session transcript, so the second fact reads "observed: unknown" rather than a guess. The line carries no path or value, only those facts, because issue bodies are published. The "requested" reading is shared with the Code Mode line of `cli check`, so the two cannot disagree. Nothing to configure.
