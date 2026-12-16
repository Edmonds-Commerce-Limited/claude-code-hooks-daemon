"""A Bash scan that runs out of time is denied, and the deadline stops a running scan.

An allow after a timeout is a fail-open: the part of the command the scan did not
reach is not known to be harmless. The mention scan, the literal re-check after a
give-up and the recursive-read resolver each deny past their deadline, and the
whole evaluation answers well inside the daemon's own chain deadline. Synthetic
fixtures only (see ``test_secret_file_guard_certain_roots``).
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest
from tests.evaluation_deadlines import JUMP_SECONDS
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_certain_roots import (
    _judge,
    project,
)
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_evaluation_budget import (
    JUMP_POINTS,
    assert_denied_once_the_deadline_passes,
)

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.utils import recursive_search
from claude_code_hooks_daemon.utils import secret_file_matching as sfm
from claude_code_hooks_daemon.utils.resolution_failure import UncertainReadRootError

_ = project


def _raise(error: type[BaseException]) -> Any:
    def raiser(*_args: object, **_kwargs: object) -> None:
        raise error("synthetic")

    return raiser


def test_a_mention_scan_timeout_denies(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sfm, "find_protected_mention_detail", _raise(TimeoutError))
    assert _judge("echo hello", project)[0] == Decision.DENY


def test_a_scan_deadline_already_passed_denies_a_plain_command(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sfm, "SCAN_DEADLINE_SECONDS", -1.0)
    assert _judge("cat c/clean.txt", project)[0] == Decision.DENY


def test_a_literal_recheck_that_times_out_denies(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # An internal error gives up the scan; its literal re-check then runs out of time.
    monkeypatch.setattr(sfm, "find_protected_mention_detail", _raise(RuntimeError))
    monkeypatch.setattr(sfm, "find_protected_mention_strict", _raise(TimeoutError))
    assert _judge("echo hello", project)[0] == Decision.DENY


def test_the_literal_recheck_is_given_a_deadline(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[object] = []
    real = sfm.find_protected_mention_strict

    def recording(*args: Any, **kwargs: Any) -> Any:
        seen.append(kwargs.get("deadline"))
        return real(*args, **kwargs)

    monkeypatch.setattr(sfm, "find_protected_mention_detail", _raise(RuntimeError))
    monkeypatch.setattr(sfm, "find_protected_mention_strict", recording)
    _judge("echo hello", project)
    assert seen
    assert all(isinstance(deadline, float) for deadline in seen)


def test_the_strict_mention_check_raises_past_its_deadline() -> None:
    with pytest.raises(TimeoutError):
        sfm.find_protected_mention_strict(
            "cat " + " ".join(f"f{n}" for n in range(5_000)),
            ("*.never-matches",),
            "/",
            deadline=time.monotonic() - 1.0,
        )


@pytest.mark.parametrize("jump_after", JUMP_POINTS)
@pytest.mark.parametrize(
    "command",
    [
        "echo " + "a " * 200_000,
        "cat <<'EOF'\n" + "hello world 'a' \"b\"\n" * 20_000 + "EOF",
        " && ".join(["cd src", "cd .."] * 2_000) + " && ls",
    ],
    ids=["long-echo", "long-heredoc", "long-cd-chain"],
)
def test_the_scan_deadline_stops_a_running_scan(
    project: Path, monkeypatch: pytest.MonkeyPatch, command: str, jump_after: int
) -> None:
    # The clock moves past the deadline part way through the scan: a host fast enough
    # to finish first, or slow enough to cross it early, changes nothing.
    assert_denied_once_the_deadline_passes(command, project, monkeypatch, jump_after)


def test_a_recursive_read_search_that_finds_nothing_past_its_deadline_denies(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_clock = time.monotonic
    skew = [0.0]

    def slow_search(*_args: object, **_kwargs: object) -> list[recursive_search.Read]:
        # Past every deadline, the fixture's generous ones included.
        skew[0] += JUMP_SECONDS
        return []

    monkeypatch.setattr(guard_module.recursive_search, "search_reads", slow_search)
    monkeypatch.setattr(guard_module.time, "monotonic", lambda: real_clock() + skew[0])
    handler = guard_module.SecretFileGuardHandler()
    with pytest.raises(UncertainReadRootError):
        handler._search_reach("ls", handler._patterns(), str(project))
