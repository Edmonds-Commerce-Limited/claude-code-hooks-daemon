# relay-direct independent review (peer seat .2), 345da8704

Reviewer: claude-code-hooks-daemon.2 (worker seat), sent 2026-12-12T01:55:56Z. Filed verbatim in substance by the
.4 seat; tasks recorded as Plan 00652 Tasks 2.3a and 2.3b.

## Scope

Production diff read: `hook_registration`, `relay_direct_specs`, `settings_equivalence`, `settings_merge`,
`settings_repair`, `permission_surface`, `arrival_path`, `server`, `cli`, `settings_deploy.sh`, `hooks_relay.rs`.
Tests read by name only; the suite was not run by the reviewer.

## Verdict

Nothing blocks release N: the flag is off. One finding must be fixed before the N+1 flip.

## Findings

**F1 (fix before the flip; Task 2.3a).** The settings command can run the forwarder twice. In `--event` mode, a
connect failure makes the relay exec `/bin/bash` on the `--fallback` forwarder, so the forwarder's exit code
becomes the relay's. The settings command then runs `case $rc in 13|126|127` and runs the forwarder again with
`--no-relay`. If the first forwarder run ends with 126 or 127 (for example a command-not-found as the last status in
`init.sh`'s chain), it has already consumed stdin, and the second run judges an empty request. The doc comment's
claim that "this relay itself never exits 126 or 127" stops being true once the relay has exec'd. Suggested fix: in
`--event` mode, do not exec the fallback on connect failure; exit a reserved code such as 14 (connect failed, stdin
unread) and let the settings command's case run the forwarder on `13|14|126|127`, so only the relay's own pre-stdin
exits reach that branch. Test: a fallback script that exits 127 after reading stdin runs exactly once.

**F2 (minor; Task 2.3b).** `validate_hook_commands` accepts the relay form for any key the regex matches, including
Stop, WorktreeCreate and StatusLine, which the relay cannot serve. `settings_merge` would rebuild such an entry to
bash, but the validator reports it healthy. Restrict `relay_direct_command_bash_key`, or the validator's check, to
relay-eligible keys.

**F3 (minor, from reading only; Task 2.3b).** Arrival counting: the legacy path counts FORWARDER only when `peer`
is not None, so if SO_PEERCRED fails there the call is counted nowhere and the share leans direct; an UNKNOWN record
in that branch keeps the totals honest. Separately, a `HOOKS_DAEMON_RELAY_DAEMON_ROOT` that leaks into Claude Code's
own environment would count every direct call as forwarder: worth a docstring sentence, or a check that the value
equals this daemon's root.

**F4 (nit; Task 2.3b).** `utils/settings_repair` imports `install.relay_direct_specs` at module level, so `utils`
depends on `install`; with the flag on, every SessionStart repair pass loads the config. A lazy import inside the
function keeps the layering and the off-path cost where they were.

## Checked and fine

- The equivalence check ignores the spec values, but `_sd_gated_merge` runs right after and rebuilds them.
- Specs drop to empty when `relay_enabled` is false or `relay_binary` is set, so the writers fall back to bash.
- A fresh install applies the specs.
- The permission-surface strip recognises both forms.
- `discover_socket` validates its inputs before touching stdin.
- `restart_command` falls back to the event daemon root.

## Coordinator ruling (2026-12-12T01:56:03Z)

Sound to ship as release N with the flag off. F1 blocks the N+1 flip: record it as a Plan 00652 task with a test
that fails first, and decide on the reserved-exit-code proposal there. The three minors are the .4 seat's call
(taken: all three, as Task 2.3b, before the flip).
