## 02:21 · decision · — — Task 2.3a: relay exits 14 on --event connect failure instead of exec'ing the forwarder

Task 2.3a (review F1): in `--event` mode a connect failure no longer execs the `--fallback` forwarder. The relay exits 14 ("connect failed, stdin unread") and the settings command's case widens to `13|14|126|127`, so the command runs the forwarder exactly once.

Alternatives weighed:

- Keep the exec and make the case unable to re-run after it. The case sees only an exit status, and a forwarder's 126 or 127 is indistinguishable from the relay's own. It would need a side channel (a marker file or env handoff) written by the exec'd process, which is more moving parts in a command string that every recogniser matches byte for byte.
- Drop the 126/127 branch for connect failures. Not possible: the same status means "the binary never ran" for a missing or non-executable relay, which still needs the forwarder.
- Reserved exit code (chosen). The only statuses that reach the re-run branch are the relay's own pre-stdin exits (13, 14) and the shell's "never ran" (126, 127). The cost is one extra bash exec on a connect failure, which already pays a forwarder run.

Exit code 14 collision check: the relay used 0 and 10 to 13, the forwarder guard and init.sh never exit with it as a relay status, and the only other 14 in the tree is an unrelated tool's exit code in the human-approval tests. A socket-path call (the forwarder guard's own call) is unchanged: it still execs the forwarder, because no case follows it. Timeout and mid-exchange failures are unchanged (stdin consumed, `judge_via_fallback` and fail-closed deny for PreToolUse).

Old-form compatibility: not kept. Release N ships `EMIT_RELAY_DIRECT_COMMANDS` off, so no settings file written by a release carries the `13|126|127` relay form; the recognisers derive from the one template and accept the new text only.

Test: `tests/integration/test_relay_direct_fallback_runs_once.py` runs the real command through bash against the built relay; a forwarder that reads stdin and exits 127 (or 126) ran twice before the change and runs once now.
