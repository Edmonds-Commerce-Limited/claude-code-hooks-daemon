"""A Bash scan that runs out of time, hits a cap or raises is allowed with a warning (Plan 00664 2a).

Owner rule: the secret guard denies only on a positive finding. A scan the
guard could not finish (RR-10a the deadline, RR-10b a cap, RR-10c an internal
error) is allowed with an advisory that says what was not checked. The literal
re-check still runs on that path and a literal protected path it finds is
still denied, so padding a command to make it slow does not let a named
protected file through. Unplaceable roots (RR-04 to RR-09) still deny until
phase 2b. Synthetic fixtures only (see ``test_secret_file_guard_certain_roots``).
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest
from tests.evaluation_deadlines import JUMP_SECONDS
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_certain_roots import (
    _PROTECTED,
    project,
)
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_evaluation_budget import (
    JUMP_POINTS,
    assert_warned_once_the_deadline_passes,
)

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.utils import recursive_search, shell_expansion
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

_ = project

#: What every advisory on the deadline path says, whether or not the literal
#: re-check then finished in its own grace.
TOO_LONG_ADVISORY = "the command took too long to judge"


def _raise(error: type[BaseException]) -> Any:
    def raiser(*_args: object, **_kwargs: object) -> None:
        raise error("synthetic")

    return raiser


def judge_with_context(command: str, root: Path) -> tuple[Decision, str]:
    """The decision and everything the guard said: its reason and its context lines."""
    handler = guard_module.SecretFileGuardHandler()
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(root),
    }
    if not handler.matches(hook_input):
        return Decision.ALLOW, ""
    result = handler.handle(hook_input)
    said = [result.reason or "", *(result.context or [])]
    return result.decision, "\n".join(said)


def _assert_warned(command: str, root: Path) -> None:
    decision, said = judge_with_context(command, root)
    assert decision == Decision.ALLOW
    assert TOO_LONG_ADVISORY in said


def test_rr_10a_a_mention_scan_timeout_warns(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sfm, "find_protected_mention_detail", _raise(TimeoutError))
    _assert_warned("echo hello", project)
    # The literal re-check had its own grace and finished: the warning says so.
    assert (
        "only literal protected names were checked" in judge_with_context("echo hello", project)[1]
    )


def test_rr_10a_a_scan_deadline_already_passed_warns_on_a_plain_command(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sfm, "SCAN_DEADLINE_SECONDS", -1.0)
    _assert_warned("cat c/clean.txt", project)


def test_rr_10a_a_timeout_still_denies_a_literal_protected_path(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The padding case: a command made slow to judge still names the file outright.
    monkeypatch.setattr(sfm, "find_protected_mention_detail", _raise(TimeoutError))
    decision, _said = judge_with_context(f"cat x/sub/{_PROTECTED}", project)
    assert decision == Decision.DENY


def test_rr_10a_a_timeout_beside_a_search_warns(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Review 614c P2 denied any give-up beside a recursive search or glob.
    monkeypatch.setattr(sfm, "find_protected_mention_detail", _raise(TimeoutError))
    _assert_warned("grep -r hello c", project)


def test_rr_10c_a_literal_recheck_that_times_out_warns(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # An internal error gives up the scan; its literal re-check then runs out of time.
    monkeypatch.setattr(sfm, "find_protected_mention_detail", _raise(RuntimeError))
    monkeypatch.setattr(sfm, "find_protected_mention_strict", _raise(TimeoutError))
    decision, _said = judge_with_context("echo hello", project)
    assert decision == Decision.ALLOW


def test_rr_10c_an_internal_error_beside_a_search_warns(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sfm, "find_protected_mention_detail", _raise(RuntimeError))
    decision, _said = judge_with_context("grep -r hello c", project)
    assert decision == Decision.ALLOW


def test_rr_10c_an_internal_error_still_denies_a_literal_protected_path(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sfm, "find_protected_mention_detail", _raise(RuntimeError))
    decision, _said = judge_with_context(f"cat x/sub/{_PROTECTED}", project)
    assert decision == Decision.DENY


def test_rr_10b_a_cap_beside_a_search_warns(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        sfm, "find_protected_mention_detail", _raise(shell_expansion.TooManyToEnumerateError)
    )
    decision, _said = judge_with_context("grep -r hello c", project)
    assert decision == Decision.ALLOW


def test_rr_10b_a_cap_still_denies_a_literal_protected_path(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        sfm, "find_protected_mention_detail", _raise(shell_expansion.TooManyToEnumerateError)
    )
    decision, _said = judge_with_context(f"cat x/sub/{_PROTECTED}", project)
    assert decision == Decision.DENY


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
    judge_with_context("echo hello", project)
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
def test_rr_10a_the_scan_deadline_stops_a_running_scan_and_warns(
    project: Path, monkeypatch: pytest.MonkeyPatch, command: str, jump_after: int
) -> None:
    # The clock moves past the deadline part way through the scan: a host fast enough
    # to finish first, or slow enough to cross it early, changes nothing.
    assert_warned_once_the_deadline_passes(command, project, monkeypatch, jump_after)


def test_rr_10a_a_recursive_read_search_past_its_deadline_is_a_timeout(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A slow search is the deadline route (RR-10a), not an unplaceable root.
    real_clock = time.monotonic
    skew = [0.0]

    def slow_search(*_args: object, **_kwargs: object) -> list[recursive_search.Read]:
        # Past every deadline, the fixture's generous ones included.
        skew[0] += JUMP_SECONDS
        return []

    monkeypatch.setattr(guard_module.recursive_search, "search_reads", slow_search)
    monkeypatch.setattr(guard_module.time, "monotonic", lambda: real_clock() + skew[0])
    handler = guard_module.SecretFileGuardHandler()
    with pytest.raises(TimeoutError):
        handler._search_reach("ls", handler._patterns(), str(project))
