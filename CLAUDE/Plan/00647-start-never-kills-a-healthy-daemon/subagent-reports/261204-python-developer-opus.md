# Plan 00647 (#382) implementation report

## What changed

- `src/claude_code_hooks_daemon/daemon/paths.py`: `foreign_override_reason()` and `usable_env_override()`. An override under `/run/user/<N>` with N != uid, or in an existing directory not owned by the current uid (or one that cannot be stat-ed), is ignored with a once-per-value stderr warning naming the variable. `get_socket_path` and `get_pid_path` use it.
- `src/claude_code_hooks_daemon/daemon/cli.py`: `_live_daemon_at_discovered_socket()`, called in `_start_under_launch_lock` before `enforce_single_daemon`. If the discovery file names a different socket whose sibling PID file is a verified live daemon and the socket is LIVE, `start` warns on stderr (both paths, stale override named) and returns 0 without enforcing or forking. Applies to explicit overrides too.
- `src/claude_code_hooks_daemon/daemon/enforcement.py`: defence in depth. The owner of the discovery file's live socket is removed from the kill list, so no new parameter was needed (it uses `project_root`).
- `init.sh`: `_hooks_daemon_drop_foreign_override` runs before the override is applied. It uses `$EUID` and `[[ -O ]]` (no subprocess), warns once per hook call, and unsets the variable. It runs for both variables.
- Tests: `tests/unit/daemon/test_start_never_kills_healthy.py` (new), three bash tests appended to `tests/integration/test_init_sh_discovery_pid_path.py`.
- Release note `165-start-never-kills-a-healthy-daemon.md` (renumbered from 163, which collided on main); Phase 1-2 tasks ticked in PLAN.md (Task 3.1 stays open: review, merge, close).

## RED (tests run against main's src, before the fix)

```
11 failed, 6 passed
FAILED ...::TestCmdStartReusesDiscoveredDaemon::test_start_with_stale_override_reuses_and_does_not_enforce
FAILED ...::TestEnforceSparesPublishedSocketOwner::test_spares_daemon_whose_published_socket_is_live
  AttributeError: <module '...enforcement'> does not have the attribute 'read_socket_discovery_file'
FAILED ...::TestForeignOverrideIgnored::test_other_uid_runtime_dir_socket_override_ignored
  AssertionError: assert not True  where '/run/user/1/hd/daemon.sock'.startswith('/run/user/1')
FAILED ...::TestForeignOverrideIgnored::test_directory_owned_by_another_uid_ignored
FAILED test_init_sh_discovery_pid_path.py::test_other_uid_runtime_dir_override_is_ignored_with_a_warning
FAILED test_init_sh_discovery_pid_path.py::test_other_uid_override_warning_names_the_variable
```

Others in the run failed with `no attribute 'foreign_override_reason'`. The cmd_start test failed on main because enforcement/fork proceeded (the first error was a MagicMock comparison further down that path). The two honour-the-override tests passed on main, as they should.

## GREEN and QA

- The touched tests plus the neighbouring suites (cli explicit paths, cmd_start, start reuse, enforcement, paths, init hot path): 209 passed. After the final edit: 132 passed on the four most relevant files. black and mypy clean on the touched modules.
- `llm_qa.py changed` (28 min): 39 of 43 passed. The failures were (a) black reformatting two test files, which it auto-fixed; (b) `error_hiding` return-none-on-error in `foreign_override_reason`, which I fixed by restructuring (`exists()` guard, no `except FileNotFoundError`); (c) `changed_tests` reported `init.sh`, `cli.py`, `enforcement.py` and `paths.py` as "unmapped [too-broad]" although 2188 tests passed, 0 failed. That is the QA tool's mapping, not a test failure; it needs `--allow-unmapped`. I did NOT rerun the 28-minute QA after fixes (b) and (a); the coordinator's full gate should.

## Disagreements and findings

- The trace held. One note: the worktree venv guard (`SourceTreeMismatch`) blocks pytest because the shared venv points at main's `src/`; I used `PYTHONPATH=<worktree>/src` for the runs, and `llm_qa.py` built its own venv.
- The daemon on the main checkout went down mid-session (cause not established; the hook told me to run `hooks-daemon restart`, which I did). It may be tied to the QA run's test processes; flagging it in case it recurs.
- Python skips the override only when the parent directory exists; a not-yet-created directory is honoured (as before). `/run/user/<own uid>` is honoured whether or not it exists.
- Warning wording is on stderr in both layers; `init.sh` warns each hook call as asked.

## Commit

See the final message.
