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

from claude_code_hooks_daemon.utils.hook_registration import (
    RelayDirectSpec,
    relay_direct_hook_command,
)
from tests.relay_gate_guard import host_relay_build_path

_RELAY_BINARY = host_relay_build_path()
_KEY = "pre-tool-use"
_SPEC = RelayDirectSpec(untracked_dir="untracked", timeout_ms=5000)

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
        "#!/bin/bash\n" f'echo "$*" >> "{runs}"\n' f'cat >> "{stdin_log}"\n' f"exit {exit_code}\n",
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
        timeout=30,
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


def test_forwarder_runs_once_when_the_relay_binary_is_missing(tmp_path: Path) -> None:
    """A binary that never ran (127): the forwarder is the substitute, once."""
    runs, stdin_log = _install_forwarder(tmp_path, 0)
    proc = _run_command(tmp_path, str(tmp_path / "no-such-relay"), b'{"k":2}')
    assert len(runs.read_text(encoding="utf-8").splitlines()) == 1, proc.stderr
    assert stdin_log.read_bytes() == b'{"k":2}'
    assert proc.returncode == 0
