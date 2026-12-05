"""A successor started during a recycle's drain neither kills it nor deletes its files.

Plan 00648 Task 3.1 review. The recycling daemon unlinks its socket and PID file
at shutdown start and then drains the calls it already accepted. A hook call that
arrives meanwhile lazy-starts a successor, and in a container (where the generated
config turns ``enforce_single_daemon_process`` on) the successor's enforcement saw
the draining daemon, still bound to its unlinked path, as a serving peer: it SIGTERMed
it and, 2s later, SIGKILLed it, dropping the in-flight call. Separately, the old
daemon's exit removed the socket discovery file the successor had written, which the
AF_UNIX long-path fallback relies on.

This runs REAL daemons with enforcement ON (the container check is forced true in
the child), a project path deep enough that the socket falls back to a private
runtime dir, and a slow handler held in flight until the successor's enforcement
window has passed. The in-flight call must be answered BY the draining daemon, and
the discovery file must still name the successor's live socket afterwards.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from claude_code_hooks_daemon.constants import Timeout
from claude_code_hooks_daemon.daemon.paths import socket_path_overflow
from claude_code_hooks_daemon.daemon.rss_ceiling import RECYCLE_RECORD_FILENAME
from tests.daemon_teardown import stop_daemons_of
from tests.integration.test_init_sh_pretooluse_fail_closed import BASH, _make_project
from tests.load_scaling import scaled_seconds

_CLI = "claude_code_hooks_daemon.daemon.cli"
_PAYLOAD = json.dumps({"tool_name": "Bash", "tool_input": {"command": "echo hi"}})

_SITECUSTOMIZE = """\
import os
import time
from types import SimpleNamespace

from claude_code_hooks_daemon.daemon import controller, enforcement, rss_ceiling, server

_TRIGGER = os.environ["RSS_TRIGGER_FILE"]
_HOLD = os.environ["HOLD_FILE"]
_DONE = os.environ["DONE_PREFIX"]
_ENTERED = os.environ["ENTERED_FILE"]


def _read_process_memory(pid):
    return SimpleNamespace(rss_mib=900 if os.path.exists(_TRIGGER) else 100)


rss_ceiling.read_process_memory = _read_process_memory
_watch = server.watch_rss_ceiling


def _quickly(ceiling, reader, interval, recycle, untracked_dir, timestamp):
    return _watch(ceiling, reader, 0.05, recycle, untracked_dir, timestamp)


server.watch_rss_ceiling = _quickly
# The generated config enables enforcement in a container only.
enforcement.is_container_environment = lambda: True

_process = controller.DaemonController.process_request


def _held(self, *args, **kwargs):
    # A call made while the hold file exists is held until the test removes it.
    # There is no deadline: a bound that expired under load would release the
    # call before the successor's enforcement ran and let the test pass unfixed.
    if os.path.exists(_HOLD):
        open(_ENTERED, "w").write("entered")
        while os.path.exists(_HOLD):
            time.sleep(0.05)
        result = _process(self, *args, **kwargs)
        open(_DONE + "." + str(os.getpid()), "w").write("answered")
        return result
    return _process(self, *args, **kwargs)


controller.DaemonController.process_request = _held
"""

_CALL_SCRIPT = """
source .claude/init.sh
start_daemon() {{
    {python} -m {cli} --project-root "$PROJECT_PATH" start < /dev/null >> "$LOG_PREFIX.start-log" 2>&1
    _hooks_daemon_follow_discovery
    is_daemon_running
}}
if ! is_daemon_running; then
    start_daemon || true
fi
printf '%s' '{payload}' | send_request_stdin PreToolUse
"""


@dataclass
class _Rig:
    root: Path
    project: Path
    env: dict[str, str]

    @property
    def trigger(self) -> Path:
        return self.root / "rss-trigger"

    @property
    def hold(self) -> Path:
        return self.root / "hold"

    @property
    def done_prefix(self) -> str:
        return str(self.root / "done")

    @property
    def untracked(self) -> Path:
        return self.project / ".claude" / "hooks-daemon" / "untracked"


@pytest.fixture
def rig() -> Iterator[_Rig]:
    root = Path(tempfile.mkdtemp(prefix="hd-sd-"))
    # Deep enough that the natural socket path overflows AF_UNIX, so the daemon
    # binds under the private runtime dir and publishes a discovery file.
    project = _make_project(root / ("a" * 40) / ("b" * 40) / "project")
    subprocess.run(
        ["git", "remote", "add", "origin", "https://github.com/test/repo.git"],
        cwd=project,
        check=True,
        capture_output=True,
    )
    (project / ".claude" / "hooks-daemon.yaml").write_text(
        "version: '1.0'\n"
        "daemon:\n"
        "  idle_timeout_seconds: 600\n"
        "  self_install_mode: true\n"
        "  enforce_single_daemon_process: true\n"
        "  memory:\n"
        "    rss_ceiling_mib: 256\n"
        "handlers:\n"
        "  pre_tool_use: {}\n"
    )
    runtime = Path(tempfile.mkdtemp(prefix="hd-xdg-"))
    runtime.chmod(0o700)
    customize = root / "customize"
    customize.mkdir()
    (customize / "sitecustomize.py").write_text(_SITECUSTOMIZE)
    env = {
        k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE_HOOKS_", "HOOKS_DAEMON_"))
    }
    env.update(
        {
            "HOSTNAME": "rss-successor-drain-fixture",
            "XDG_RUNTIME_DIR": str(runtime),
            "PROJECT_PATH": str(project),
            "RSS_TRIGGER_FILE": str(root / "rss-trigger"),
            "HOLD_FILE": str(root / "hold"),
            "DONE_PREFIX": str(root / "done"),
            "ENTERED_FILE": str(root / "entered"),
            "LOG_PREFIX": str(root / "log"),
            "PYTHONPATH": os.pathsep.join(
                [str(customize), *filter(None, [os.environ.get("PYTHONPATH", "")])]
            ),
        }
    )
    try:
        yield _Rig(root=root, project=project, env=env)
    finally:
        stop_daemons_of(project, grace_seconds=Timeout.PROCESS_DEATH_WAIT)
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(runtime, ignore_errors=True)


def _one_call(rig: _Rig) -> dict[str, object]:
    script = _CALL_SCRIPT.format(python=sys.executable, cli=_CLI, payload=_PAYLOAD)
    result = subprocess.run(
        [BASH, "-c", script],
        cwd=rig.project,
        env=rig.env,
        capture_output=True,
        text=True,
        timeout=scaled_seconds(Timeout.REQUEST_LONG),
        check=False,
    )
    assert result.returncode == 0, result.stderr
    answer: dict[str, object] = json.loads(result.stdout.strip())
    return answer


def _is_deny(answer: dict[str, object]) -> bool:
    hso = answer.get("hookSpecificOutput")
    return isinstance(hso, dict) and hso.get("permissionDecision") == "deny"


def _pid_files(rig: _Rig) -> list[Path]:
    return sorted(rig.project.rglob("*.pid")) + sorted(
        Path(rig.env["XDG_RUNTIME_DIR"]).rglob("*.pid")
    )


def _current_pid(rig: _Rig) -> str | None:
    for pid_file in _pid_files(rig):
        text = pid_file.read_text().strip()
        if text.isdigit():
            return text
    return None


def _discovered_socket(rig: _Rig) -> Path | None:
    found = sorted(rig.untracked.glob("daemon*.socket-path"))
    if not found:
        return None
    text = found[0].read_text().strip()
    return Path(text) if text else None


def _is_live_socket(path: Path) -> bool:
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    probe.settimeout(scaled_seconds(2.0))
    try:
        probe.connect(str(path))
    except OSError:
        return False
    finally:
        probe.close()
    return True


def _is_alive(pid: int) -> bool:
    """True while ``pid`` runs; a zombie awaiting its parent's reap has exited."""
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except FileNotFoundError:
        return False
    return state != "Z"


def _wait_for(condition: object, seconds: float) -> bool:
    assert callable(condition)
    deadline = time.monotonic() + scaled_seconds(seconds)
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.1)
    return False


def test_a_successor_started_during_the_drain_spares_it_and_keeps_its_discovery_file(
    rig: _Rig,
) -> None:
    natural = rig.untracked / "daemon-rss-successor-drain-fixture.sock"
    assert socket_path_overflow(natural) > 0, "the project path must force the socket fallback"

    first = _one_call(rig)
    assert not _is_deny(first), first
    first_pid = _current_pid(rig)
    assert first_pid is not None

    # An in-flight call the first daemon holds past its recycle.
    rig.hold.write_text("held")
    in_flight: list[dict[str, object]] = []
    failures: list[BaseException] = []

    def _held_call() -> None:
        try:
            in_flight.append(_one_call(rig))
        except BaseException as exc:  # must reach the test
            failures.append(exc)

    caller = threading.Thread(target=_held_call)
    caller.start()
    assert _wait_for(
        lambda: (rig.root / "entered").exists(), Timeout.REQUEST_DEFAULT
    ), "the call never reached the daemon's handler"

    rig.trigger.write_text("over")
    assert _wait_for(
        lambda: bool(list(rig.project.rglob(RECYCLE_RECORD_FILENAME))), 30
    ), "the daemon never recycled"
    rig.trigger.unlink()

    # A hook call during the drain starts the successor, whose enforcement runs.
    successor_call: list[dict[str, object]] = []
    second = threading.Thread(target=lambda: successor_call.append(_one_call(rig)))
    second.start()
    assert _wait_for(
        lambda: _current_pid(rig) not in (None, first_pid), 60
    ), "no successor daemon appeared"

    # The successor's enforcement has run (its pid is published); the call is
    # still held, so a wrongly stopped daemon would already have dropped it.
    rig.hold.unlink()
    caller.join(timeout=scaled_seconds(60))
    second.join(timeout=scaled_seconds(60))

    assert not failures, failures
    assert in_flight and not _is_deny(in_flight[0]), in_flight
    assert Path(
        f"{rig.done_prefix}.{first_pid}"
    ).exists(), "the draining daemon was stopped before it answered its in-flight call"
    assert successor_call and not _is_deny(successor_call[0]), successor_call

    # The old daemon is gone; the successor's discovery file must have outlived it.
    assert _wait_for(lambda: not _is_alive(int(first_pid)), 15), "the old daemon never exited"
    discovered = _discovered_socket(rig)
    assert discovered is not None, "the successor's socket discovery file was deleted"
    assert _is_live_socket(discovered), f"{discovered} is not the successor's live socket"
