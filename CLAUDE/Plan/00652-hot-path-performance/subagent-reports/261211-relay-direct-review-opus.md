# Review: `relay-direct` (Plan 00652 Task 2.3)

Independent review by a code-reviewer sub-agent, of the branch at `9a6113e90`. Its findings were fixed afterwards
in `adf63c00b` (red), `33227f5de` and `d27d94e79`: see the follow-up section at the end.

**Verdict: APPROVE, with one Important finding to fix before release N+1 flips the flag.** Nothing blocks release N.
Recognition is complete, nothing emits the new form while the flag is off, and fail-closed behaviour is unchanged.

## Tests

- **Python:** the three new test files plus the existing tests for settings merge, hook registration, permission
  surface, forwarder generator and migrator: 391 passed.
- **Relay:** `relay/test_relay.py` is a standalone harness, not pytest. HEAD's `hooks_relay.rs` built with rustc:
  23/23 passed.

## TDD

- **75c870637, run:** the red commit's `hooks_relay.rs` and `test_relay.py`, built and run. 14 of 23 passed: all 13
  tests that predate the branch, and one new test (`test_event_mode_usage_errors_exit_13`, which an old binary also
  passes because it exits 13 on any unknown flag). The other nine new `--event` tests failed. So the commit is red.
- **caca214ec and cd71c950b, by reasoning:** their tests import `relay_direct_command_bash_key` and
  `daemon/arrival_path.py`, neither of which exists at those commits, so collection fails.

## Recognition

Every site that matches the old command form also accepts the new one:

- **Settings merge:** `settings_merge.py:230`.
- **Validator:** `hook_registration.py:375`.
- **Permission surface:** `permission_surface.py:162`.
- **Legacy-command check:** `detect_legacy_hook_commands` (`hook_registration.py:270`) passes the new form, but only
  because the fallback path contains `/.claude/hooks/`. A test should pin it.
- **Migrator:** `legacy_command_bash_key` returns None for the new form, so the migrator leaves it alone (tested).

`canonical_hook_entry` emits the new form only when the flag is on and a `RelayDirectSpec` is passed. No caller
passes one (`settings_merge.py:322,374`; `hook_registration.py:668`), so nothing emits it today, and flipping the
flag in N+1 does nothing until those callers pass a spec.

## Findings

### Important (confidence 75): wrong recovery advice in `--event` mode on a self-install

- **Where:** `relay/hooks_relay.rs:476-479`. `restart_command` takes the daemon root from
  `HOOKS_DAEMON_RELAY_DAEMON_ROOT`, or else `<project>/.claude/hooks-daemon`. A direct call never sets that
  variable; the forwarder guard uses the untracked dir's parent (`forwarder_generator.py:468`).
- **Scenario:** on a self-install (`--untracked untracked`) a PreToolUse call times out mid-exchange.
  `<project>/.claude/hooks-daemon` holds no launcher, so the deny says a human must restart, where the forwarder path
  names a working `restart` command. The call is still denied, but the agent loses its own way to recover.

### Suggestion (confidence 70): the fallback can run twice

- **Where:** `hook_registration.py:448-453`. After a connect failure the relay `exec`s the bash forwarder, so the
  forwarder's exit code becomes the relay's. If that forwarder exits 126 or 127, `sh` runs it a second time with
  stdin already read. The result is a second failure, not a wrong allow.

### Suggestion: legacy-socket calls with no peer are not counted

- **Where:** `server.py:2872`. A legacy-socket call where `peer is None` is not counted at all, not even as unknown.

### Arrival counter

- **Direct counted as forwarder:** only if `HOOKS_DAEMON_RELAY_DAEMON_ROOT` is already in Claude Code's own
  environment. Nothing in the repo exports it there.
- **Forwarder counted as direct:** not possible; the guard sets the variable at `exec` (`forwarder_generator.py:474`).
- **Fallbacks** (exit 13, 126, 127 and connect failure) reach the legacy socket and are counted as forwarder.

### Socket discovery

Discovery differs from the Python side in four ways: hostname order (by the ruling), how the events dir is chosen,
Unicode against ASCII lowercasing, and a `CLAUDE_PROJECT_DIR` behind a symlink. Each leads to a missing socket and a
fall back to the bash forwarder, so each costs the saving but never gives a wrong answer.

### Docs

- Release note 011's numbers match the measurements.
- The note said the migrator "recognises" the new form; it only leaves it untouched.
- PLAN.md said "status share"; only `health` prints it (`cli.py:2126`).

## Follow-up (fixes on the branch)

- **Important finding:** fixed test-first. `adf63c00b` adds red harness tests for the deny's launcher on a client
  install and a self-install; `33227f5de` takes the daemon root from the untracked dir's parent, matching the
  forwarder guard, with `HOOKS_DAEMON_RELAY_DAEMON_ROOT` still winning when set. Relay harness 25/25.
- **Legacy-check pin, docs, N+1 note and the two suggestions:** `d27d94e79`. The suggestions are recorded as accepted
  in PLAN.md Task 2.3. pytest 36 passed; ruff, black and mypy clean.
