"""The relay-direct settings command runs the bash forwarder at most once (Plan 00652 Task 2.3a, F1).

On a connect failure the relay used to exec the ``--fallback`` forwarder, so the
forwarder's own exit status became the relay's. A forwarder run that read stdin
and then ended 126 or 127 (a command-not-found as the last status of its chain)
looked to the settings command's ``case`` like "the relay never ran", and the
forwarder ran a second time on an empty request.

These tests run the REAL command string through ``bash -c`` against the real
relay binary, counting forwarder runs with a marker file.
"""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.utils.hook_registration import (
    RelayDirectSpec,
    relay_direct_hook_command,
)
from tests.relay_gate_guard import host_relay_build_path

_RELAY_BINARY = host_relay_build_path()
_KEY = "pre-tool-use"
_SPEC = RelayDirectSpec(untracked_dir="untracked", timeout_ms=5000)
_UNUSED_LOG = "forwarder-relay-unused.txt"

pytestmark = [
    pytest.mark.usefixtures("fresh_relay_build"),
    pytest.mark.skipif(not _RELAY_BINARY.exists(), reason="no built relay binary on this machine"),
]


def _install_forwarder(root: Path, exit_code: int) -> tuple[Path, Path]:
    """A stand-in forwarder that records each run and its stdin, then exits `exit_code`."""
    hooks = root / ".claude" / "hooks"
    hooks.mkdir(parents=True)
    runs = root / "forwarder-runs.txt"
    stdin_log = root / "forwarder-stdin.txt"
    script = hooks / _KEY
    script.write_text(
        "#!/bin/bash\n"
        f'echo "$*" >> "{runs}"\n'
        f'echo "${{HOOKS_DAEMON_RELAY_UNUSED-unset}}" >> "{root / _UNUSED_LOG}"\n'
        f'cat >> "{stdin_log}"\n'
        f"exit {exit_code}\n",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return runs, stdin_log


def _run_command(root: Path, binary: str, payload: bytes) -> subprocess.CompletedProcess[bytes]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "CLAUDE_PROJECT_DIR": str(root),
        "HOOKS_DAEMON_RELAY_BINARY": binary,
    }
    return subprocess.run(
        ["bash", "-c", relay_direct_hook_command(_KEY, _SPEC)],
        input=payload,
        capture_output=True,
        env=env,
        timeout=Timeout.REQUEST_DEFAULT,
        check=False,
    )


@pytest.mark.parametrize("forwarder_exit", [0, 2, 126, 127])
def test_forwarder_runs_once_when_the_daemon_is_absent(tmp_path: Path, forwarder_exit: int) -> None:
    """No socket: the forwarder judges the request once, and its status is the command's."""
    runs, stdin_log = _install_forwarder(tmp_path, forwarder_exit)
    proc = _run_command(tmp_path, str(_RELAY_BINARY), b'{"k":1}')
    assert len(runs.read_text(encoding="utf-8").splitlines()) == 1, proc.stderr
    assert stdin_log.read_bytes() == b'{"k":1}'
    assert proc.returncode == forwarder_exit
    assert "--no-relay" in runs.read_text(encoding="utf-8")


def _fake_relay(root: Path, exit_code: int) -> Path:
    """A stand-in relay that exits `exit_code` without reading stdin."""
    script = root / "fake-relay"
    script.write_text(f"#!/bin/bash\nexit {exit_code}\n", encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script


def test_a_connect_failure_fallback_carries_no_relay_unused_marker(tmp_path: Path) -> None:
    """Exit 14: the relay ran and only the connect failed, so "relay unusable" would be false."""
    _install_forwarder(tmp_path, 0)
    proc = _run_command(tmp_path, str(_fake_relay(tmp_path, 14)), b"{}")
    assert proc.returncode == 0, proc.stderr
    assert (tmp_path / _UNUSED_LOG).read_text(encoding="utf-8").splitlines() == ["unset"]


def test_the_real_relay_connect_failure_carries_no_relay_unused_marker(tmp_path: Path) -> None:
    _install_forwarder(tmp_path, 0)
    _run_command(tmp_path, str(_RELAY_BINARY), b"{}")
    assert (tmp_path / _UNUSED_LOG).read_text(encoding="utf-8").splitlines() == ["unset"]


@pytest.mark.parametrize("relay_exit", [13, 126, 127])
def test_a_relay_that_cannot_run_still_carries_the_relay_unused_marker(
    tmp_path: Path, relay_exit: int
) -> None:
    _install_forwarder(tmp_path, 0)
    relay = _fake_relay(tmp_path, relay_exit)
    _run_command(tmp_path, str(relay), b"{}")
    assert (tmp_path / _UNUSED_LOG).read_text(encoding="utf-8").splitlines() == [str(relay)]


def test_forwarder_runs_once_when_the_relay_binary_is_missing(tmp_path: Path) -> None:
    """A binary that never ran (127): the forwarder is the substitute, once."""
    runs, stdin_log = _install_forwarder(tmp_path, 0)
    proc = _run_command(tmp_path, str(tmp_path / "no-such-relay"), b'{"k":2}')
    assert len(runs.read_text(encoding="utf-8").splitlines()) == 1, proc.stderr
    assert stdin_log.read_bytes() == b'{"k":2}'
    assert proc.returncode == 0
