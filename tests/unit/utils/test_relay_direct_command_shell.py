"""Run the relay-direct hook command through ``sh -c``, as Claude Code does.

The fallback matrix of DESIGN-relay-direct.md section 6: a binary that never
runs (126, 127) or that does not know ``--event`` (13) hands the call, stdin
intact, to the bash forwarder with ``--no-relay`` and the unused marker; a
relay that ran keeps its own exit code and the forwarder is not touched.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.utils.hook_registration import (
    RelayDirectSpec,
    relay_direct_hook_command,
)

_KEY = "pre-tool-use"
_PAYLOAD = b'{"tool_name":"Read"}'
_SPEC = RelayDirectSpec(untracked_dir="untracked", timeout_ms=30000)


def _project(tmp_path: Path) -> Path:
    hooks = tmp_path / ".claude" / "hooks"
    hooks.mkdir(parents=True)
    forwarder = hooks / _KEY
    forwarder.write_text(
        '#!/bin/bash\nprintf "%s|%s" "$*" "${HOOKS_DAEMON_RELAY_UNUSED:-}" > "$CLAUDE_PROJECT_DIR/fwd-args"\n'
        'cat > "$CLAUDE_PROJECT_DIR/fwd-stdin"\nprintf \'{"via":"forwarder"}\'\n',
        encoding="utf-8",
    )
    return tmp_path


def _run(project: Path, binary: Path) -> subprocess.CompletedProcess[bytes]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "CLAUDE_PROJECT_DIR": str(project),
        "HOOKS_DAEMON_RELAY_BINARY": str(binary),
    }
    return subprocess.run(
        ["sh", "-c", relay_direct_hook_command(_KEY, _SPEC)],
        input=_PAYLOAD,
        capture_output=True,
        env=env,
        check=False,
        timeout=Timeout.REQUEST_DEFAULT,
    )


def _fake_binary(path: Path, exit_code: int) -> Path:
    path.write_text(f'#!/bin/sh\necho relay-ran "$@"\nexit {exit_code}\n', encoding="utf-8")
    path.chmod(0o755)
    return path


@pytest.mark.parametrize("exit_code", [13])
def test_old_binary_exit_13_falls_back_with_stdin_and_marker(
    tmp_path: Path, exit_code: int
) -> None:
    project = _project(tmp_path)
    binary = _fake_binary(tmp_path / "relay", exit_code)
    proc = _run(project, binary)
    assert proc.returncode == 0
    assert proc.stdout.endswith(b'{"via":"forwarder"}')
    assert (project / "fwd-stdin").read_bytes() == _PAYLOAD
    args, marker = (project / "fwd-args").read_text(encoding="utf-8").split("|")
    assert args.endswith("--no-relay")
    assert marker == str(binary)


def test_missing_binary_127_falls_back(tmp_path: Path) -> None:
    project = _project(tmp_path)
    proc = _run(project, tmp_path / "does-not-exist")
    assert proc.stdout == b'{"via":"forwarder"}'
    assert (project / "fwd-stdin").read_bytes() == _PAYLOAD


def test_non_executable_binary_126_falls_back(tmp_path: Path) -> None:
    project = _project(tmp_path)
    binary = tmp_path / "relay"
    binary.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    binary.chmod(0o644)
    proc = _run(project, binary)
    assert proc.stdout == b'{"via":"forwarder"}'


@pytest.mark.parametrize("exit_code", [0, 2, 10, 11, 12])
def test_a_relay_that_ran_keeps_its_exit_code_and_skips_the_forwarder(
    tmp_path: Path, exit_code: int
) -> None:
    project = _project(tmp_path)
    binary = _fake_binary(tmp_path / "relay", exit_code)
    proc = _run(project, binary)
    assert proc.returncode == exit_code
    assert proc.stdout.startswith(b"relay-ran --event pre-tool-use --untracked untracked")
    assert not (project / "fwd-args").exists()
