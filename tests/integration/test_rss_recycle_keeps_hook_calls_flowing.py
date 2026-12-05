"""Hook calls keep being answered while a real daemon recycles itself (Plan 00648 Task 3.1).

The promise of the RSS ceiling is that no hook call is lost. This runs a REAL
daemon child (the CLI's own ``start``) whose memory reading is driven by a file
(a ``sitecustomize`` on its ``PYTHONPATH``: growing real memory past the
256 MiB floor would only slow the test), and fires PreToolUse calls through
the REAL deployed client transport (``init.sh``'s ``send_request_stdin``)
from several concurrent callers while the daemon crosses its ceiling, drains
and is replaced. Every call must get a real, non-deny answer.

Only ``start_daemon`` is a stand-in: it runs the real CLI ``start`` with this
test's own paths, because a throwaway project has no daemon clone and venv for
the real function to resolve. ``is_daemon_running``, the lazy-start decision
and the transport, including its one resend, are the deployed code.

The successor is over the ceiling from its first reading (the trigger file is
still there), so this also proves the recycle cannot loop: it logs an ERROR and
keeps serving.
"""

from __future__ import annotations

import json
import os
import shutil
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
from claude_code_hooks_daemon.daemon.rss_ceiling import RECYCLE_RECORD_FILENAME
from tests.daemon_teardown import stop_daemons_of
from tests.integration.test_init_sh_pretooluse_fail_closed import BASH, _make_project
from tests.load_scaling import scaled_seconds

_CLI = "claude_code_hooks_daemon.daemon.cli"
_CEILING_MIB = 256
_CALLERS = 4
#: Calls each caller still makes after the recycle has been seen, so the
#: successor is exercised too.
_CALLS_AFTER_RECYCLE = 3
_PAYLOAD = json.dumps({"tool_name": "Bash", "tool_input": {"command": "echo hi"}})

_SITECUSTOMIZE = """\
import os
from types import SimpleNamespace

from claude_code_hooks_daemon.daemon import rss_ceiling, server

_TRIGGER = os.environ["RSS_TRIGGER_FILE"]


def _read_process_memory(pid):
    return SimpleNamespace(rss_mib=900 if os.path.exists(_TRIGGER) else 100)


rss_ceiling.read_process_memory = _read_process_memory

_watch = server.watch_rss_ceiling


def _quickly(ceiling, reader, interval, recycle, untracked_dir, timestamp):
    return _watch(ceiling, reader, 0.05, recycle, untracked_dir, timestamp)


server.watch_rss_ceiling = _quickly
"""

_CALL_SCRIPT = """
source .claude/init.sh
start_daemon() {{
    {python} -m {cli} --project-root "$PROJECT_PATH" start < /dev/null >> "$RSS_TRIGGER_FILE.start-log" 2>&1
    [[ -S "$SOCKET_PATH" ]]
}}
if ! is_daemon_running; then
    start_daemon || true
fi
printf '%s' '{payload}' | send_request_stdin PreToolUse
"""


@dataclass
class _Rig:
    project: Path
    env: dict[str, str]
    trigger: Path


@pytest.fixture
def rig() -> Iterator[_Rig]:
    root = Path(tempfile.mkdtemp(prefix="hd-rc-"))
    project = _make_project(root / "project")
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
        "  memory:\n"
        f"    rss_ceiling_mib: {_CEILING_MIB}\n"
        "handlers:\n"
        "  pre_tool_use: {}\n"
    )
    customize = root / "customize"
    customize.mkdir()
    (customize / "sitecustomize.py").write_text(_SITECUSTOMIZE)
    trigger = root / "rss-trigger"
    env = {
        k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE_HOOKS_", "HOOKS_DAEMON_"))
    }
    env.update(
        {
            "HOSTNAME": "rss-recycle-flow-fixture",
            "CLAUDE_HOOKS_SOCKET_PATH": str(root / "d.sock"),
            "CLAUDE_HOOKS_PID_PATH": str(root / "d.pid"),
            "CLAUDE_HOOKS_LOG_PATH": str(root / "d.log"),
            "PROJECT_PATH": str(project),
            "RSS_TRIGGER_FILE": str(trigger),
            "PYTHONPATH": os.pathsep.join(
                [str(customize), *filter(None, [os.environ.get("PYTHONPATH", "")])]
            ),
        }
    )
    try:
        yield _Rig(project=project, env=env, trigger=trigger)
    finally:
        stop_daemons_of(project, grace_seconds=Timeout.PROCESS_DEATH_WAIT)
        shutil.rmtree(root, ignore_errors=True)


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


def _recycle_record(rig: _Rig) -> Path | None:
    found = list(rig.project.rglob(RECYCLE_RECORD_FILENAME))
    return found[0] if found else None


def _start_log(rig: _Rig) -> str:
    """What the CLI's ``start`` printed, for a failure message."""
    log = Path(f"{rig.trigger}.start-log")
    return log.read_text() if log.exists() else "(start never ran)"


def _is_deny(answer: dict[str, object]) -> bool:
    hso = answer.get("hookSpecificOutput")
    return isinstance(hso, dict) and hso.get("permissionDecision") == "deny"


def test_calls_are_answered_by_a_daemon_through_a_recycle(rig: _Rig) -> None:
    pid_path = Path(rig.env["CLAUDE_HOOKS_PID_PATH"])
    answers: list[dict[str, object]] = []
    failures: list[BaseException] = []
    lock = threading.Lock()
    recycled = threading.Event()
    deadline = time.monotonic() + scaled_seconds(120)

    # The first call starts the daemon, so the recycle is of a live one.
    first = _one_call(rig)
    assert not _is_deny(first), (first, _start_log(rig))
    first_pid = pid_path.read_text().strip()

    def _caller() -> None:
        after = 0
        try:
            while time.monotonic() < deadline and after < _CALLS_AFTER_RECYCLE:
                answer = _one_call(rig)
                with lock:
                    answers.append(answer)
                if recycled.is_set():
                    after += 1
        except BaseException as exc:  # a caller's failure must reach the test
            with lock:
                failures.append(exc)

    callers = [threading.Thread(target=_caller) for _ in range(_CALLERS)]
    for thread in callers:
        thread.start()
    time.sleep(0.5)
    rig.trigger.write_text("over")

    while time.monotonic() < deadline and not recycled.is_set():
        record = _recycle_record(rig)
        if record is not None:
            recycled.set()
        time.sleep(0.1)
    for thread in callers:
        thread.join(timeout=max(1.0, deadline - time.monotonic()))

    assert not failures, failures
    assert recycled.is_set(), "the daemon never recycled"
    record = _recycle_record(rig)
    assert record is not None
    assert json.loads(record.read_text())["ceiling_mib"] == _CEILING_MIB
    assert answers, "no calls were made"
    denied = [a for a in answers if _is_deny(a)]
    assert not denied, f"{len(denied)} of {len(answers)} calls were denied: {denied[:1]}"
    assert pid_path.read_text().strip() != first_pid, "a successor daemon serves now"
    assert not _is_deny(_one_call(rig)), "the successor keeps serving though it is over the ceiling"
