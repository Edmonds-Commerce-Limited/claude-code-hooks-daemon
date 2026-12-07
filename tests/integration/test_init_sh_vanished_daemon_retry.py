"""A hook call that meets a daemon leaving mid-connect is retried once, never denied for it.

Plan 00648 Task 3.1 review. A recycling daemon removes its socket and PID file
at once, but a client that passed ``ensure_daemon`` a moment earlier still
connects to the path it saw. That connect fails (no such file, or refused), and
before the retry the PreToolUse was denied for safety although nothing was
wrong. The transport now starts a daemon and sends the same payload once more.

This drives the REAL ``init.sh`` (sourced) with ``start_daemon`` replaced by a
function that launches a fake daemon, so only the retry decision is under test.
Every failure that survives the one retry still denies.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.constants import Timeout
from tests.integration.test_init_sh_pretooluse_fail_closed import (
    BASH,
    _make_project,
)

#: Generous: a retry waits for a start that is itself bounded.
_SCRIPT_BOUND_SECONDS = Timeout.REQUEST_LONG

_FAKE_DAEMON = """\
import socket
import sys

path, received = sys.argv[1], sys.argv[2]
server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
server.bind(path)
server.listen(1)
conn, _ = server.accept()
data = b""
while not data.endswith(b"\\n"):
    chunk = conn.recv(4096)
    if not chunk:
        break
    data += chunk
with open(received, "wb") as handle:
    handle.write(data)
conn.sendall(b"{}\\n")
conn.close()
server.close()
"""

_COMMAND = "echo retried"
_HOOK_INPUT = {"tool_name": "Bash", "tool_input": {"command": _COMMAND}}

_STARTING_SCRIPT = """
source .claude/init.sh
start_daemon() {{
    echo started >> "$START_LOG"
    {start_body}
}}
printf '%s' '{payload}' | send_request_stdin '{event}'
"""

_LAUNCHING_BODY = """python3 "$FAKE_DAEMON" "$SOCKET_PATH" "$RECEIVED" &
    for _ in $(seq 100); do
        [[ -S "$SOCKET_PATH" ]] && return 0
        sleep 0.1
    done
    return 1"""


@pytest.fixture
def short_dir() -> Iterator[Path]:
    """A directory short enough for an AF_UNIX path."""
    directory = Path(tempfile.mkdtemp(prefix="hd-"))
    try:
        yield directory
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def _run(
    tmp_path: Path, short_dir: Path, *, start_body: str, event: str
) -> tuple[dict[str, Any], Path, Path]:
    project = _make_project(tmp_path / "proj")
    fake = short_dir / "fake_daemon.py"
    fake.write_text(_FAKE_DAEMON)
    start_log = short_dir / "start.log"
    received = short_dir / "received.json"
    env = {
        k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE_HOOKS_", "HOOKS_DAEMON_"))
    }
    env.update(
        {
            "HOSTNAME": "vanished-daemon-retry-fixture",
            "CLAUDE_HOOKS_SOCKET_PATH": str(short_dir / "d.sock"),
            "CLAUDE_HOOKS_PID_PATH": str(short_dir / "d.pid"),
            "FAKE_DAEMON": str(fake),
            "START_LOG": str(start_log),
            "RECEIVED": str(received),
        }
    )
    script = _STARTING_SCRIPT.format(
        start_body=start_body, payload=json.dumps(_HOOK_INPUT), event=event
    )
    result = subprocess.run(
        [BASH, "-c", script],
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        timeout=_SCRIPT_BOUND_SECONDS,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    parsed: dict[str, Any] = json.loads(result.stdout.strip())
    return parsed, start_log, received


def test_a_call_that_finds_no_socket_starts_a_daemon_and_is_answered_by_it(
    tmp_path: Path, short_dir: Path
) -> None:
    response, start_log, received = _run(
        tmp_path, short_dir, start_body=_LAUNCHING_BODY, event="PreToolUse"
    )

    assert response == {}, "the successor's answer, not a deny"
    assert start_log.read_text().count("started") == 1
    sent = json.loads(received.read_text())
    assert sent["event"] == "PreToolUse"
    assert sent["hook_input"]["tool_input"]["command"] == _COMMAND, "the same payload is resent"


def test_a_start_that_fails_still_denies_the_pretooluse(tmp_path: Path, short_dir: Path) -> None:
    response, start_log, _ = _run(tmp_path, short_dir, start_body="return 1", event="PreToolUse")

    hso = response["hookSpecificOutput"]
    assert hso["permissionDecision"] == "deny"
    assert "denied for safety" in hso["permissionDecisionReason"]
    assert start_log.read_text().count("started") == 1, "one retry, never a loop"


def test_a_start_that_binds_nothing_denies_after_exactly_one_retry(
    tmp_path: Path, short_dir: Path
) -> None:
    response, start_log, _ = _run(tmp_path, short_dir, start_body="return 0", event="PreToolUse")

    assert response["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert start_log.read_text().count("started") == 1


def test_the_status_line_is_not_retried(tmp_path: Path, short_dir: Path) -> None:
    """Only a hook call carrying a verdict is worth a start: status never starts one."""
    project = _make_project(tmp_path / "proj")
    env = {
        k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE_HOOKS_", "HOOKS_DAEMON_"))
    }
    env["CLAUDE_HOOKS_SOCKET_PATH"] = str(short_dir / "d.sock")
    env["CLAUDE_HOOKS_PID_PATH"] = str(short_dir / "d.pid")
    start_log = short_dir / "start.log"
    env["START_LOG"] = str(start_log)
    script = (
        "source .claude/init.sh\n"
        'start_daemon() { echo started >> "$START_LOG"; return 0; }\n'
        "printf '%s' '{}' | send_request_stdin Status status\n"
    )
    result = subprocess.run(
        [BASH, "-c", script],
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        timeout=_SCRIPT_BOUND_SECONDS,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert not start_log.exists()


def test_the_retry_is_in_init_sh_only_once() -> None:
    """The retry guard is exported to the second send, so it cannot recurse."""
    init_sh = (Path(__file__).resolve().parents[2] / "init.sh").read_text()
    assert init_sh.count("_HOOKS_DAEMON_CONNECT_RETRIED=1 send_request_stdin") == 1
