## 22:18 · finding · — — Live evidence: daemon verdict timeout refuses a Code Mode script call

Live evidence for Task 4.2 (forwarder timeout in Code Mode), from the coordinator's session on 2026-12-08 at about 22:10Z.

The machine was under heavy load (several opus agents running suites), and the daemon's relay timed out reading a verdict (`relay_exchange_failed`: socket read timed out). The inner `git push` call in a Code Mode REPL script was REFUSED: the script's refusedCalls listed "Permission denied for Bash: Hooks daemon reached - no verdict produced (relay_exchange_failed) - denied for safety".

So with the daemon reachable but not answering in time, the forwarder fails closed for a script's call, and the denial names the restart command, which stayed allowed. After `.claude/hooks-daemon/bin/hooks-daemon restart` the same push succeeded.

This covers the "forwarder reached, verdict times out" cell under this repo's live settings. Still open: the forwarder crashing (non-zero exit or invalid JSON), and Claude Code's own hook timeout firing. Both still need the nested-CLI harness in RESEARCH-fault-injection.md.
