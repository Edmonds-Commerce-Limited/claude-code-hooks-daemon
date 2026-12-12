"""Judging the scripts a command runs is bounded: past its deadline or byte budget it denies.

A script is read once per evaluation (by its real path), every script judged
counts against one byte budget per command, and the whole recursive-read
evaluation runs against one deadline. Exceeding either is a deny with a
rephrase hint, never an allow and never a run past the hook's own timeout.
Synthetic fixtures only (see ``test_secret_file_guard_certain_roots``).
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_certain_roots import (
    _FROM_C,
    _REPHRASE,
    _judge,
    project,
)

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.utils import recursive_search

_ = project

#: How long a denied fan-out may take end to end: far under any hook timeout.
_FAST_SECONDS = 5.0


def _fan(root: Path) -> None:
    """``c/fan.sh`` is a large script with no read; ``c/manysrc.sh`` sources it thousands of times."""
    lines = "".join(f"echo line{i} && true\n" for i in range(3000))
    (root / "c" / "fan.sh").write_text(lines)
    (root / "c" / "manysrc.sh").write_text(". fan.sh\n" * 4000)


@pytest.mark.parametrize(
    "command",
    [
        f"{_FROM_C}. manysrc.sh",
        f"{_FROM_C}bash manysrc.sh",
        f"{_FROM_C}bash fan.sh && bash fan.sh && bash fan.sh && bash fan.sh",
    ],
)
def test_a_script_fan_out_finishes_fast_and_is_denied(project: Path, command: str) -> None:
    _fan(project)
    started = time.monotonic()
    decision, reason = _judge(command, project)
    assert time.monotonic() - started < _FAST_SECONDS
    assert decision == Decision.DENY
    assert _REPHRASE in reason


def test_passing_the_deadline_denies(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _judge(f"{_FROM_C}bash build.sh", project)[0] == Decision.ALLOW
    monkeypatch.setattr(recursive_search, "EVALUATION_DEADLINE_SECONDS", -1.0)
    decision, reason = _judge(f"{_FROM_C}bash build.sh", project)
    assert decision == Decision.DENY
    assert _REPHRASE in reason


def test_passing_the_deadline_denies_a_plain_read_too(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(recursive_search, "EVALUATION_DEADLINE_SECONDS", -1.0)
    assert _judge("grep -R foo src", project)[0] == Decision.DENY


def test_passing_the_byte_budget_denies(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    size = len((project / "c" / "build.sh").read_bytes())
    monkeypatch.setattr(recursive_search, "SCRIPT_BYTE_BUDGET", size)
    assert _judge(f"{_FROM_C}bash build.sh", project)[0] == Decision.ALLOW
    decision, reason = _judge(f"{_FROM_C}bash build.sh; bash build.sh", project)
    assert decision == Decision.DENY
    assert _REPHRASE in reason


def test_a_script_named_twice_is_read_from_disk_once(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[str] = []
    real = recursive_search._read_script_file

    def counting(path: str, name: str) -> str:
        opened.append(path)
        return real(path, name)

    monkeypatch.setattr(recursive_search, "_read_script_file", counting)
    assert _judge(f"{_FROM_C}bash build.sh; bash build.sh; . build.sh", project)[0] == (
        Decision.ALLOW
    )
    assert opened == [str(project / "c" / "build.sh")]


@pytest.mark.parametrize("command", ["grep -R foo src/", "make test", "pytest -q", "git grep foo"])
def test_a_command_that_runs_no_script_reads_no_script(
    project: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    def refuse(path: str, name: str) -> str:
        raise AssertionError(f"read {path}")

    monkeypatch.setattr(recursive_search, "_read_script_file", refuse)
    assert _judge(command, project)[0] == Decision.ALLOW
