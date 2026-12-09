## 08:51 · finding · — — Task 1.5(c): a ! prompt command bypasses tool hooks in Code Mode

Task 1.5(c) measured. On 2026-12-09 at about 08:49Z the owner typed `! sed -n 1p README.md` into this Code Mode session. It ran and printed README's first line. As a Bash tool call, the same command is denied by sed_blocker (R-SED-FILE-MODIFICATION blocks `sed -n` deliberately). The daemon log (`hooks-daemon logs -n 4000`) holds every hook payload of that window, including this session's REPL scripts, and has no event for the `!` command.

Conclusion: a `!` prompt command bypasses tool hooks in Code Mode. So Task 2.1's recovery route, a human typing `! bin/hooks-daemon repair` when the forwarder itself cannot start, is valid under `onFailure: "block"`.

Also checked: the REPL payload shapes from Task 1.3 are committed in contracts/claude-code-hooks/PreToolUse.json, PostToolUse.json and PostToolBatch.json, so the Success Criterion "REPL hook payload contracts are committed" is met.

Still open: Task 1.5(a), PermissionRequest per inner call, which needs a session whose permission mode asks; and Task 1.5(b) with Task 4.2, forwarder crash and Claude Code hook timeout, which need credentials for the nested `claude -p`.
