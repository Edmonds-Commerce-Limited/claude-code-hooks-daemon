# Review: relay-direct N+1 caller wiring (Plan 00652 Task 2.3)

Independent review by a code-reviewer sub-agent, in two rounds, of the commits that make every settings writer pass
a `RelayDirectSpec`, so that flipping `EMIT_RELAY_DIRECT_COMMANDS` later is a one-line change. The flag stays False.

## Round 1: `5111f0724` (red) and `b67022db9` (green). Verdict: REQUEST CHANGES

The wiring was correct. Settings merge, reconcile and repair pass the specs; flag-off output is byte-identical;
both install layouts are handled; nothing host-specific is emitted; no two writers flip-flop between the forms. But
`relay_direct_specs` ignored the transport config, which would make the flip unsafe:

1. **High:** `install/relay_direct_specs.py` did not check `relay_enabled`. After the flip, a project that turned
   the relay off would get relay commands.
2. **High:** a configured `transport.relay_binary` was ignored. With nothing at the default path, the exit-127
   fallback runs the forwarder with `--no-relay`, which skips the configured binary. The project would drop to the
   legacy transport on every hook; a stale binary at the default path would run instead.
3. **Medium:** `settings_repair.py` built the specs before its early return, so every SessionStart did a full
   `Config.load` even with the flag off.
4. **Medium:** after the flip, every upgrade would print "differs from the daemon's; merging" and make a backup
   (`settings_deploy.sh` about line 178), because the shipped template stays in the bash form.
5. **Low:** one red test used the wrong YAML shape and never failed first; it was fixed in the green commit.

Also corrected: on the legacy `install.sh` path no settings merge follows `install.py`. That is harmless, because the
next upgrade converts the file. `permission_surface.daemon_permission_surface` and `hook_command_migration` build the
bash form for recognition only, and neither rewrites the relay form.

TDD: the red commit failed only on an import error. With HEAD's spec module on the old source, 14 flag-on tests
failed on behaviour and 12 flag-off tests passed, so the wiring tests fail for the right reason.

## Round 2: `740d3270a` (red) and `e24c2fa4b` (green). Verdict: APPROVE

- **1 and 2:** fixed. `relay_direct_specs` returns `{}` when the relay is disabled or `relay_binary` is set, so those
  projects keep the bash form, which honours the config.
- **3:** fixed. With the flag off it returns `{}` before loading any config; a test patches `Config.load` to raise.
- **4:** not fixed, and recorded in PLAN.md Task 2.3 as a must-fix before the flip. Accepted: with the flag off,
  `settings.json` never changes form, so the warning cannot appear in release N.
- **5:** the `install.py` note is corrected in PLAN.md.
- **Unrequested change:** `run_settings_merge` runs its fresh-install rewrite only on non-empty specs. With the flag
  off this changes nothing; with it on it skips a rewrite that would have written the bash form again.

Red commit `740d3270a`: 5 tests failed on behaviour, none on an import error, and 34 passed. Targeted tests at HEAD:
69 passed (wiring, specs, settings merge); the author's wider targeted run was 194 passed.

A `HOOKS_DAEMON_RELAY_BINARY` env override reaches only the relay-direct command, by design.

## Round 3: `fd2ce9854` (red) and `db97eb1ba` (green). Verdict: APPROVE

These fix finding 4 by the coordinator's direction, so the flip is now one line. `settings_deploy.sh` keeps `cmp -s`
as its fast path. When that says "differs", it asks `install/settings_equivalence.py`, which rewrites each relay-form
command for its own event to the bash form and compares the whole documents.

- **No real difference is judged a match.** These all still differ: a relay command for the wrong event, a relay
  command with extra arguments, a foreign command containing the forwarder path, a different matcher, and reordered
  hooks. The recogniser (`hook_registration.py:462-476`) accepts only a whole command in the exact relay shape.
- **Two harmless matches.** A relay command with a different `--untracked` or timeout matches; those values belong
  to the daemon, and the merge rebuilds them. Reordered JSON keys also match; the merge does not write an unchanged
  file.
- **It fails closed.** Every argument is quoted (`settings_deploy.sh:91-102`), and the interpreter is the caller's
  `venv_python`. With no interpreter, an error, a traceback or an ImportError, the answer is "differs", which leads
  to the backup and merge, as before.
- **Both layouts** are covered by the integration tests.
- **TDD:** the shell integration test failed 4 times on behaviour at the red commit (the relay and mixed forms were
  reported as differing, in both layouts).
- **Tests at HEAD:** 99 passed (equivalence, deploy library, wiring, specs).

Nothing is left open before the flip except the one-line change to `EMIT_RELAY_DIRECT_COMMANDS`.
