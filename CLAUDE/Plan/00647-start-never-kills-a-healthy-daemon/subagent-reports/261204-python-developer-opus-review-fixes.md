# Plan 00647 review fixes (#382)

Commits: f3a6387ae (Python side + tests), then the init.sh commit that follows it.

## Findings

1. Override validation (paths.py, init.sh): uid 0 exempt; directory tested by
   writability (`os.access(W_OK)` / bash `-w`), not ownership; foreign
   `/run/user/<N>` (N != uid) still rejected; `parent.exists()` moved inside the
   `try` with a narrow `OSError` branch returning the reason. init.sh's own computed
   paths sit in a writable directory, so they no longer warn.
2. `cli._resolve_effective_daemon` and `transport_verify.resolve_events_dir` use
   `usable_env_override`, so a rejected override no longer disables discovery.
3. init.sh `_hooks_daemon_follow_discovery`: a fitting override with no socket now
   follows the discovery file's live socket (`-S`/`-f` tests only); PID path follows
   unless the pinned PID file exists.
4. One predicate, `enforcement.live_discovered_daemon` (socket live AND pid verified),
   used by `cmd_start` reuse and the enforcement spare.
5. Tests: init.sh directory branch (setpriv uid 65534), writable-foreign-owned
   directory, root exemption, discovery fallback, fitting override with live
   socket kept; the enforcement test asserts which pids are stopped
   (`[orphan]`; and `[healthy, orphan]` when the pid is not verified).

## RED evidence

- Unit file: collection `ImportError: cannot import name 'live_discovered_daemon'`
  before the source change. Behaviour-level RED for paths/resolve tests was not
  observed separately (the file could not collect).
- init.sh: 5 failures against the old init.sh (committed Python side first, init.sh
  unchanged). Honest caveat: of those, the /run/user ones failed on a fixture
  permission problem (exec-bit touch as uid 65534), later fixed; the genuine
  behavioural REDs are the writable-directory, root-exempt and discovery-fallback tests.

## QA (targeted)

- tests/unit/daemon + tests/unit/install/test_transport_verify.py + tests/daemon/test_paths.py:
  4047 passed.
- tests/integration/test_init_sh_discovery_pid_path.py, test_init_sh_live_socket_reuse.py,
  test_init_sh_long_project_path_reaches_its_daemon.py: 15 passed.
- black, ruff, mypy clean on touched files.

## Round 2 fixes

1. init.sh keeps `_HOOKS_DAEMON_REQUESTED_SOCKET_PATH`/`_PID_PATH`; `cli start`
   receives those, while discovery only steers the forwarder's connect/poll.
   `_hooks_daemon_follow_discovery` re-derives from the requested paths on every
   call, so an adopted dead path never sticks once the requested socket exists.
2. The discovery file is read with the `read` builtin (no fork); a no-newline EOF
   still yields the value, only a failure that left nothing ends the follow.
3. Bash now matches `paths.foreign_override_reason`: parent of `/x.sock` is `/`,
   bare `x.sock` is `.`, and a missing parent whose nearest existing ancestor is
   not searchable counts as foreign ("cannot be inspected").
4. `live_discovered_daemon` requires `bound_socket_paths(pid)` to contain the
   published socket; an unreadable table is not proof (returns None).

RED (new tests against the old code): unit, 2 failures (pid bound to another
socket; sockets unreadable). Integration against the old init.sh, 3 failures:
`test_start_passes_the_original_override_not_the_followed_stale_path`,
`test_root_parent_override_is_ignored_like_the_python_side`,
`test_unsearchable_ancestor_override_is_ignored_like_the_python_side`. The
no-trailing-newline test passed on old code too (guards the new `read`).
GREEN: test_init_sh_discovery_pid_path, live_socket_reuse, long_project_path,
test_start_never_kills_healthy: 42 passed; `bash -n` and shellcheck clean;
black, ruff, mypy clean.
