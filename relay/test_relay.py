#!/usr/bin/env python3
"""Test harness for the hooks-relay binary (Plan 00290, Task 3.2).

Runs the built relay binary against a stub Unix-socket server that speaks the
per-event EOF framing from DESIGN-socket-relay.md section 2: the client streams
the payload and half-closes; the server reads to EOF, writes a response, and
closes. No daemon is involved — full end-to-end acceptance against the real
daemon is Phase 6.

Usage:
    python3 relay/test_relay.py [path-to-relay-binary]

The binary defaults to the build script's output location
(untracked/relay-build/hooks-relay-x86_64-unknown-linux-musl).
Exit code 0 iff every test passes.
"""

from __future__ import annotations

import hashlib
import os
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_BINARY = REPO_ROOT / "untracked" / "relay-build" / "hooks-relay-x86_64-unknown-linux-musl"

# Mirrors the relay's diagnostic exit codes (DESIGN-socket-relay.md section 3.1).
EXIT_CONNECT_FAIL = 10
EXIT_TIMEOUT = 11
EXIT_IO = 12
EXIT_USAGE = 13
EXIT_CONNECT_STDIN_UNREAD = 14

RESPONSE_CAP_BYTES = 16 * 1024 * 1024  # SocketLimit.REQUEST_BUFFER_BYTES twin


class StubServer:
    """One-shot Unix-socket server implementing the EOF framing.

    mode:
      "echo"    — read request to EOF, send `response`, close.
      "silent"  — read request to EOF, then hold the connection open without
                  responding (forces the relay's read timeout).
      "abort"   — accept and close immediately (mid-exchange disconnect).
    """

    def __init__(self, sock_path: str, mode: str, response: bytes = b"") -> None:
        self.sock_path = sock_path
        self.mode = mode
        self.response = response
        self.received: bytes = b""
        self.error: BaseException | None = None
        self._listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._listener.bind(sock_path)
        self._listener.listen(1)
        self._listener.settimeout(30.0)
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        try:
            conn, _ = self._listener.accept()
            with conn:
                if self.mode == "abort":
                    return  # close without reading: relay sees EPIPE/ECONNRESET
                conn.settimeout(30.0)
                chunks: list[bytes] = []
                while True:
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    chunks.append(chunk)
                self.received = b"".join(chunks)
                if self.mode == "silent":
                    # Hold the socket open past any sane test timeout; the
                    # relay must give up on its own, not on our close.
                    time.sleep(20.0)
                    return
                conn.sendall(self.response)
        except BaseException as exc:  # surfaced via self.error in join()
            self.error = exc
        finally:
            self._listener.close()

    def join(self) -> None:
        self._thread.join(timeout=30.0)
        if self._thread.is_alive() and self.mode != "silent":
            raise AssertionError(f"stub server thread hung (mode={self.mode})")
        if self.error is not None and self.mode != "silent":
            raise AssertionError(f"stub server error: {self.error!r}")


def run_relay(
    binary: str,
    argv: list[str],
    payload: bytes,
    timeout: float = 25.0,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [binary, *argv],
        input=payload,
        capture_output=True,
        timeout=timeout,
        check=False,
        env=env,
    )


def make_fallback_script(tmp: str) -> tuple[str, str, str]:
    """Write a stand-in bash forwarder that records its argv and stdin."""
    stdin_file = str(Path(tmp) / "fallback-stdin.bin")
    args_file = str(Path(tmp) / "fallback-args.txt")
    script = str(Path(tmp) / "fake-forwarder.sh")
    with open(script, "w", encoding="utf-8") as fh:
        fh.write(
            "#!/bin/bash\n"
            f"printf '%s' \"$*\" > {args_file}\n"
            f"cat > {stdin_file}\n"
            'printf \'{"via":"fallback"}\'\n'
        )
    Path(script).chmod(stat.S_IRWXU)
    return script, stdin_file, args_file


# ---------------------------------------------------------------- test cases


def test_happy_path_roundtrip(binary: str, tmp: str) -> None:
    sock = str(Path(tmp) / "pre-tool-use.sock")
    payload = b'{"tool_name":"Bash","tool_input":{"command":"true"}}'
    response = b'{"decision":"allow","reason":"stub"}'
    server = StubServer(sock, "echo", response)
    proc = run_relay(binary, [sock], payload)
    server.join()
    assert proc.returncode == 0, f"exit={proc.returncode} stderr={proc.stderr!r}"
    assert proc.stdout == response, f"stdout={proc.stdout!r}"
    assert server.received == payload, f"server got {server.received!r}"


def test_daemon_absent_exec_fallback(binary: str, tmp: str) -> None:
    sock = str(Path(tmp) / "no-daemon.sock")  # never created
    payload = b'{"hook_event_name":"PreToolUse"}'
    script, stdin_file, args_file = make_fallback_script(tmp)
    proc = run_relay(binary, [sock, "--fallback", script], payload)
    assert proc.returncode == 0, f"exit={proc.returncode} stderr={proc.stderr!r}"
    assert proc.stdout == b'{"via":"fallback"}', f"stdout={proc.stdout!r}"
    with open(stdin_file, "rb") as fh:
        assert fh.read() == payload, "fallback did not receive stdin intact"
    with open(args_file, encoding="utf-8") as fh:
        assert "--no-relay" in fh.read(), "fallback not invoked with --no-relay"


def test_connect_fail_diagnostic_exit(binary: str, tmp: str) -> None:
    sock = str(Path(tmp) / "no-daemon-diag.sock")
    proc = run_relay(binary, [sock], b"{}")
    assert proc.returncode == EXIT_CONNECT_FAIL, f"exit={proc.returncode}"
    assert proc.stdout == b"", f"stdout={proc.stdout!r}"
    assert b"hooks-relay: connect:" in proc.stderr, f"stderr={proc.stderr!r}"


def test_timeout_fail_open(binary: str, tmp: str) -> None:
    sock = str(Path(tmp) / "silent.sock")
    StubServer(sock, "silent")
    start = time.monotonic()
    proc = run_relay(binary, [sock, "--timeout-ms", "500"], b'{"k":1}')
    elapsed = time.monotonic() - start
    assert proc.returncode == 0, f"exit={proc.returncode} stderr={proc.stderr!r}"
    assert proc.stdout == b"{}", f"stdout={proc.stdout!r}"
    assert elapsed < 5.0, f"timeout took {elapsed:.1f}s for a 500ms budget"
    assert b"hooks-relay: timeout:" in proc.stderr, f"stderr={proc.stderr!r}"


def test_timeout_diagnostic_exit(binary: str, tmp: str) -> None:
    sock = str(Path(tmp) / "silent-diag.sock")
    StubServer(sock, "silent")
    proc = run_relay(binary, [sock, "--timeout-ms", "500", "--no-fallback"], b'{"k":1}')
    assert proc.returncode == EXIT_TIMEOUT, f"exit={proc.returncode}"
    assert proc.stdout == b"", f"stdout={proc.stdout!r}"


def test_mid_exchange_disconnect_fail_open(binary: str, tmp: str) -> None:
    sock = str(Path(tmp) / "abort.sock")
    server = StubServer(sock, "abort")
    # 4 MiB payload: far beyond socket buffers, so the relay is still writing
    # when the server side is already closed and hits EPIPE/ECONNRESET.
    payload = b"x" * (4 * 1024 * 1024)
    proc = run_relay(binary, [sock], payload)
    server.join()
    assert proc.returncode == 0, f"exit={proc.returncode} stderr={proc.stderr!r}"
    assert proc.stdout == b"{}", f"stdout={proc.stdout!r}"


def test_mid_exchange_disconnect_diagnostic_exit(binary: str, tmp: str) -> None:
    sock = str(Path(tmp) / "abort-diag.sock")
    server = StubServer(sock, "abort")
    payload = b"x" * (4 * 1024 * 1024)
    proc = run_relay(binary, [sock, "--no-fallback"], payload)
    server.join()
    assert proc.returncode == EXIT_IO, f"exit={proc.returncode} stderr={proc.stderr!r}"
    assert proc.stdout == b"", f"stdout={proc.stdout!r}"


def test_large_payload_roundtrip(binary: str, tmp: str) -> None:
    sock = str(Path(tmp) / "large.sock")
    payload = os.urandom(2 * 1024 * 1024)  # 2 MiB, larger than the 64 KiB pump
    response = os.urandom(2 * 1024 * 1024)  # large response direction too
    server = StubServer(sock, "echo", response)
    proc = run_relay(binary, [sock], payload)
    server.join()
    assert proc.returncode == 0, f"exit={proc.returncode} stderr={proc.stderr!r}"
    assert hashlib.sha256(proc.stdout).digest() == hashlib.sha256(response).digest()
    assert hashlib.sha256(server.received).digest() == hashlib.sha256(payload).digest()


def test_oversized_response_diagnostic_exit(binary: str, tmp: str) -> None:
    sock = str(Path(tmp) / "oversize.sock")
    response = b"y" * (RESPONSE_CAP_BYTES + 1)
    server = StubServer(sock, "echo", response)
    proc = run_relay(binary, [sock, "--no-fallback"], b"{}")
    server.join()
    assert proc.returncode == EXIT_IO, f"exit={proc.returncode} stderr={proc.stderr!r}"
    assert proc.stdout == b"", f"stdout={proc.stdout!r}"
    assert b"oversize" in proc.stderr, f"stderr={proc.stderr!r}"


def _assert_pre_tool_use_deny(stdout: bytes) -> None:
    text = stdout.decode("utf-8")
    assert '"permissionDecision":"deny"' in text, f"stdout={stdout!r}"
    assert '"hookEventName":"PreToolUse"' in text, f"stdout={stdout!r}"
    assert stdout != b"{}", "must not be the ambiguous fail-open shape"


def test_timeout_fail_closed_for_pre_tool_use(binary: str, tmp: str) -> None:
    """Plan 00466 N40 review 2 MA3: a PreToolUse timeout must DENY, not `{}`.

    `{}` is ALSO the shape a genuinely-judged "allow, nothing to add"
    verdict takes (``HookResult.to_json``'s documented empty case), so
    fabricating it on a transport failure is indistinguishable from a real
    judged allow to whatever reads stdout next. Only a socket named for
    PreToolUse is affected — the event's identity is already encoded in
    which socket a connection arrived on (module docs).
    """
    sock = str(Path(tmp) / "pre-tool-use.sock")
    StubServer(sock, "silent")
    proc = run_relay(binary, [sock, "--timeout-ms", "500"], b'{"k":1}')
    assert proc.returncode == 0, f"exit={proc.returncode} stderr={proc.stderr!r}"
    _assert_pre_tool_use_deny(proc.stdout)
    assert b"hooks-relay: timeout:" in proc.stderr, f"stderr={proc.stderr!r}"
    # Plan 00466 N69: the reason names the timeout, not EAGAIN's errno text.
    assert b"timed out" in proc.stdout, f"stdout={proc.stdout!r}"
    assert b"os error" not in proc.stdout, f"stdout={proc.stdout!r}"


def test_mid_exchange_disconnect_fail_closed_for_pre_tool_use(binary: str, tmp: str) -> None:
    sock = str(Path(tmp) / "pre-tool-use.sock")
    server = StubServer(sock, "abort")
    payload = b"x" * (4 * 1024 * 1024)
    proc = run_relay(binary, [sock], payload)
    server.join()
    assert proc.returncode == 0, f"exit={proc.returncode} stderr={proc.stderr!r}"
    _assert_pre_tool_use_deny(proc.stdout)


def test_empty_response_fail_closed_for_pre_tool_use(binary: str, tmp: str) -> None:
    """An EMPTY response (daemon closed cleanly, zero bytes) is a transport
    fault, not the two-byte `{}` real verdict shape -- passing it through
    untouched left any early daemon-side close read as a silent allow."""
    sock = str(Path(tmp) / "pre-tool-use.sock")
    server = StubServer(sock, "echo", b"")
    proc = run_relay(binary, [sock], b'{"k":1}')
    server.join()
    assert proc.returncode == 0, f"exit={proc.returncode} stderr={proc.stderr!r}"
    _assert_pre_tool_use_deny(proc.stdout)


def test_timeout_fail_open_for_non_pre_tool_use_socket(binary: str, tmp: str) -> None:
    """A non-PreToolUse socket keeps the original fail-open `{}` contract."""
    sock = str(Path(tmp) / "session-start.sock")
    StubServer(sock, "silent")
    proc = run_relay(binary, [sock, "--timeout-ms", "500"], b'{"k":1}')
    assert proc.returncode == 0, f"exit={proc.returncode} stderr={proc.stderr!r}"
    assert proc.stdout == b"{}", f"stdout={proc.stdout!r}"


# ------------------------------------------------- --event (relay-direct) mode

PROC_HOSTNAME_FILE = Path("/proc/sys/kernel/hostname")
UNTRACKED_REL = "untracked"
EVENT_KEY = "pre-tool-use"


def _host_suffix(raw: str) -> str:
    """The events-dir suffix for a raw hostname: spaces to `-`, ASCII lowercase."""
    return raw.strip().replace(" ", "-").lower()


def _proc_host() -> str:
    return _host_suffix(PROC_HOSTNAME_FILE.read_text(encoding="utf-8"))


def _direct_env(root: str, **extra: str) -> dict[str, str]:
    """A minimal environment for `--event` mode: no HOSTNAME, no events-dir pin."""
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "CLAUDE_PROJECT_DIR": root}
    env.update(extra)
    return env


def _direct_argv(script: str | None = None, *rest: str) -> list[str]:
    argv = ["--event", EVENT_KEY, "--untracked", UNTRACKED_REL]
    if script is not None:
        argv += ["--fallback", script]
    return [*argv, *rest]


def _events_dir_for(root: str, host: str) -> str:
    path = Path(root) / UNTRACKED_REL / f"events-{host}"
    path.mkdir(parents=True)
    return str(path)


def test_event_mode_roundtrip_uses_proc_hostname(binary: str, tmp: str) -> None:
    events = _events_dir_for(tmp, _proc_host())
    server = StubServer(str(Path(events) / f"{EVENT_KEY}.sock"), "echo", b'{"ok":1}')
    proc = run_relay(binary, _direct_argv(), b'{"k":1}', env=_direct_env(tmp))
    server.join()
    assert proc.returncode == 0, f"exit={proc.returncode} stderr={proc.stderr!r}"
    assert proc.stdout == b'{"ok":1}', f"stdout={proc.stdout!r}"
    assert server.received == b'{"k":1}'


def test_event_mode_proc_hostname_wins_over_hostname_env(binary: str, tmp: str) -> None:
    """Ruling 3: /proc/sys/kernel/hostname first, then HOSTNAME."""
    events = _events_dir_for(tmp, _proc_host())
    server = StubServer(str(Path(events) / f"{EVENT_KEY}.sock"), "echo", b'{"ok":2}')
    env = _direct_env(tmp, HOSTNAME="Some Other Host")
    proc = run_relay(binary, _direct_argv(), b"{}", env=env)
    server.join()
    assert proc.stdout == b'{"ok":2}', f"stdout={proc.stdout!r} stderr={proc.stderr!r}"


def test_event_mode_hostname_mismatch_falls_back(binary: str, tmp: str) -> None:
    """The daemon bound under another name (HOSTNAME pinned there): the relay
    finds no socket, so the call reaches the bash forwarder, never a wrong answer."""
    other = _events_dir_for(tmp, "pinned-elsewhere")
    StubServer(str(Path(other) / f"{EVENT_KEY}.sock"), "echo", b'{"wrong":1}')
    script, stdin_file, _ = make_fallback_script(tmp)
    env = _direct_env(tmp, HOSTNAME="pinned-elsewhere")
    proc = run_relay(binary, _direct_argv(script), b'{"k":3}', env=env)
    assert proc.returncode == EXIT_CONNECT_STDIN_UNREAD, f"exit={proc.returncode}"
    assert proc.stdout == b"", f"stdout={proc.stdout!r}"
    assert not Path(stdin_file).exists(), "--event mode must not exec the forwarder"


def test_event_mode_events_dir_env_wins(binary: str, tmp: str) -> None:
    pinned = Path(tmp) / "pinned"
    pinned.mkdir()
    server = StubServer(str(pinned / f"{EVENT_KEY}.sock"), "echo", b'{"ok":3}')
    env = _direct_env(tmp, HOOKS_DAEMON_EVENTS_DIR=str(pinned))
    proc = run_relay(binary, _direct_argv(), b"{}", env=env)
    server.join()
    assert proc.stdout == b'{"ok":3}', f"stdout={proc.stdout!r} stderr={proc.stderr!r}"


def _write_location(root: str, untracked_dir: str, events_dir: str) -> None:
    location = Path(root) / UNTRACKED_REL / f"events-{_proc_host()}.location"
    location.parent.mkdir(parents=True, exist_ok=True)
    location.write_text(f"{untracked_dir}\n{events_dir}\n", encoding="utf-8")


def test_event_mode_location_file_for_this_checkout(binary: str, tmp: str) -> None:
    short = Path(tmp) / "short"
    short.mkdir()
    server = StubServer(str(short / f"{EVENT_KEY}.sock"), "echo", b'{"ok":4}')
    _write_location(tmp, str(Path(tmp) / UNTRACKED_REL), str(short))
    proc = run_relay(binary, _direct_argv(), b"{}", env=_direct_env(tmp))
    server.join()
    assert proc.stdout == b'{"ok":4}', f"stdout={proc.stdout!r} stderr={proc.stderr!r}"


def test_event_mode_location_file_for_another_checkout_is_ignored(binary: str, tmp: str) -> None:
    short = Path(tmp) / "short"
    short.mkdir()
    StubServer(str(short / f"{EVENT_KEY}.sock"), "echo", b'{"wrong":2}')
    _write_location(tmp, "/somewhere/else/untracked", str(short))
    script, _, _ = make_fallback_script(tmp)
    proc = run_relay(binary, _direct_argv(script), b"{}", env=_direct_env(tmp))
    assert proc.returncode == EXIT_CONNECT_STDIN_UNREAD, f"exit={proc.returncode}"
    assert proc.stdout == b"", f"stdout={proc.stdout!r}"


def test_event_mode_daemon_absent_exits_14_without_running_the_forwarder(
    binary: str, tmp: str
) -> None:
    """The settings command runs the forwarder once; the relay must not (Plan 00652 F1)."""
    script, stdin_file, args_file = make_fallback_script(tmp)
    proc = run_relay(binary, _direct_argv(script), b'{"k":5}', env=_direct_env(tmp))
    assert proc.returncode == EXIT_CONNECT_STDIN_UNREAD, f"exit={proc.returncode}"
    assert proc.stdout == b"", f"stdout={proc.stdout!r}"
    assert not Path(stdin_file).exists() and not Path(args_file).exists()
    assert b"hooks-relay: connect:" in proc.stderr, f"stderr={proc.stderr!r}"


def test_event_mode_pre_tool_use_still_fails_closed(binary: str, tmp: str) -> None:
    events = _events_dir_for(tmp, _proc_host())
    StubServer(str(Path(events) / f"{EVENT_KEY}.sock"), "silent")
    proc = run_relay(
        binary, _direct_argv(None, "--timeout-ms", "500"), b'{"k":1}', env=_direct_env(tmp)
    )
    assert proc.returncode == 0, f"exit={proc.returncode} stderr={proc.stderr!r}"
    _assert_pre_tool_use_deny(proc.stdout)


def _timeout_deny_text(binary: str, root: str, untracked_rel: str) -> str:
    """The PreToolUse timeout deny `--event` mode prints for a checkout at `root`.

    The checkout has its forwarder under `.claude/hooks/`, as an install does,
    so the relay can tell which project it serves.
    """
    hooks = Path(root) / ".claude" / "hooks"
    hooks.mkdir(parents=True)
    forwarder = hooks / "pre-tool-use"
    forwarder.write_text("#!/bin/bash\n", encoding="utf-8")
    events = Path(root) / untracked_rel / f"events-{_proc_host()}"
    events.mkdir(parents=True)
    StubServer(str(events / f"{EVENT_KEY}.sock"), "silent")
    argv = ["--event", EVENT_KEY, "--untracked", untracked_rel]
    argv += ["--fallback", str(forwarder), "--timeout-ms", "500"]
    proc = run_relay(binary, argv, b'{"k":1}', env=_direct_env(root))
    assert proc.returncode == 0, f"exit={proc.returncode} stderr={proc.stderr!r}"
    _assert_pre_tool_use_deny(proc.stdout)
    return proc.stdout.decode("utf-8")


def _make_launcher(path: Path) -> None:
    path.parent.mkdir(parents=True)
    path.write_text("#!/bin/bash\n", encoding="utf-8")
    path.chmod(stat.S_IRWXU)


def test_event_mode_deny_names_launcher_for_client_install(binary: str, tmp: str) -> None:
    """Untracked dir `.claude/hooks-daemon/untracked`: the daemon root is its parent."""
    root = str(Path(tmp).resolve())
    launcher = Path(root) / ".claude" / "hooks-daemon" / "bin" / "hooks-daemon"
    _make_launcher(launcher)
    text = _timeout_deny_text(binary, root, ".claude/hooks-daemon/untracked")
    assert f"run: {launcher} restart" in text, f"text={text!r}"


def test_event_mode_deny_names_launcher_for_self_install(binary: str, tmp: str) -> None:
    """Untracked dir `untracked` (a self-install): the daemon root is the checkout itself."""
    root = str(Path(tmp).resolve())
    launcher = Path(root) / "bin" / "hooks-daemon"
    _make_launcher(launcher)
    (Path(root) / ".claude" / "hooks-daemon").mkdir(parents=True)  # a launcher-less dir
    text = _timeout_deny_text(binary, root, UNTRACKED_REL)
    assert f"run: {launcher} restart" in text, f"text={text!r}"
    assert "A human must restart" not in text, f"text={text!r}"


def test_event_mode_usage_errors_exit_13(binary: str, tmp: str) -> None:
    """Exit 13 is the settings command's "fall back to bash" code; stdin stays unread."""
    cases: list[tuple[list[str], dict[str, str]]] = [
        (["--event", EVENT_KEY], _direct_env(tmp)),  # no --untracked
        (["--untracked", UNTRACKED_REL], _direct_env(tmp)),  # no --event
        (_direct_argv(), {"PATH": "/usr/bin:/bin"}),  # no CLAUDE_PROJECT_DIR
        (_direct_argv(), _direct_env("relative/root")),  # root not absolute
        (["--event", "../escape", "--untracked", UNTRACKED_REL], _direct_env(tmp)),
        (["--event", EVENT_KEY, "--untracked", "/abs", "--fallback", "x"], _direct_env(tmp)),
        ([*_direct_argv(), str(Path(tmp) / "a.sock")], _direct_env(tmp)),  # socket AND --event
    ]
    for argv, env in cases:
        proc = run_relay(binary, argv, b"{}", env=env)
        assert proc.returncode == EXIT_USAGE, f"argv={argv} exit={proc.returncode}"
        assert proc.stdout == b"", f"argv={argv} stdout={proc.stdout!r}"
        assert b"hooks-relay: usage:" in proc.stderr, f"stderr={proc.stderr!r}"


def test_event_mode_never_exits_126_or_127(binary: str, tmp: str) -> None:
    """126/127 mean "the binary never ran"; a relay that ran must not use them."""
    proc = run_relay(binary, _direct_argv(), b"{}", env=_direct_env(tmp))
    assert proc.returncode == 10, f"exit={proc.returncode}"  # connect failed, no fallback


TESTS: list[Callable[[str, str], None]] = [
    test_event_mode_roundtrip_uses_proc_hostname,
    test_event_mode_proc_hostname_wins_over_hostname_env,
    test_event_mode_hostname_mismatch_falls_back,
    test_event_mode_events_dir_env_wins,
    test_event_mode_location_file_for_this_checkout,
    test_event_mode_location_file_for_another_checkout_is_ignored,
    test_event_mode_daemon_absent_exits_14_without_running_the_forwarder,
    test_event_mode_pre_tool_use_still_fails_closed,
    test_event_mode_deny_names_launcher_for_client_install,
    test_event_mode_deny_names_launcher_for_self_install,
    test_event_mode_usage_errors_exit_13,
    test_event_mode_never_exits_126_or_127,
    test_happy_path_roundtrip,
    test_daemon_absent_exec_fallback,
    test_connect_fail_diagnostic_exit,
    test_timeout_fail_open,
    test_timeout_diagnostic_exit,
    test_mid_exchange_disconnect_fail_open,
    test_mid_exchange_disconnect_diagnostic_exit,
    test_large_payload_roundtrip,
    test_oversized_response_diagnostic_exit,
    test_timeout_fail_closed_for_pre_tool_use,
    test_mid_exchange_disconnect_fail_closed_for_pre_tool_use,
    test_empty_response_fail_closed_for_pre_tool_use,
    test_timeout_fail_open_for_non_pre_tool_use_socket,
]


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else str(DEFAULT_BINARY)
    if not os.access(binary, os.X_OK):
        print(f"relay binary not found/executable: {binary}", file=sys.stderr)
        print("build it first: bash relay/build.sh", file=sys.stderr)
        return 2
    failures = 0
    for test in TESTS:
        # Fresh short tmpdir per test keeps unix socket paths under the
        # AF_UNIX 108-byte path limit and isolates leftover sockets.
        with tempfile.TemporaryDirectory(prefix="relay-t-") as tmp:
            try:
                test(binary, tmp)
            except AssertionError as exc:
                failures += 1
                print(f"FAIL {test.__name__}: {exc}")
            except Exception as exc:  # counted and reported, never hidden
                failures += 1
                print(f"ERROR {test.__name__}: {exc!r}")
            else:
                print(f"PASS {test.__name__}")
    print(f"{len(TESTS) - failures}/{len(TESTS)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
