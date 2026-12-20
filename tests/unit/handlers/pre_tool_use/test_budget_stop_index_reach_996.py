"""A spent deadline still denies a literal-operand reach the full evaluation denies (GitHub #996).

The inverse of ``test_budget_stop_never_stricter_994``: the give-up re-check must not
be looser than the full evaluation for a read the in-memory index places under its
literal operand. Two shapes slipped it: a reader named by its path (``/usr/bin/grep``),
which the re-check read as a script run, and ``find`` running a reader through an
``-exec`` family action, which it never judged.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.handlers.pre_tool_use.test_budget_stop_never_stricter_994 import (
    TestTheSecretGuard,
    _assert_never_stricter,
    _verdicts,
)

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)

#: Each reaches the protected file under ``{d}`` through a reader the full evaluation judges.
_REACHES: tuple[str, ...] = (
    "/usr/bin/grep -r DUMMY {d}",
    "/bin/cat {d}/*",
    "/usr/bin/head -n1 {d}/*",
    "find {d} -exec cat {{}} +",
    "find {d} -type f -exec grep DUMMY {{}} \\;",
    "find {d} -execdir head -n1 {{}} \\;",
    "find {d} -name '*' -ok cat {{}} \\;",
    "find {d} -exec /bin/cat {{}} +",
)

#: Shapes the re-check must still leave to the advisory (never stricter).
_NOT_READS: tuple[str, ...] = (
    "find {d} -exec ls {{}} +",
    "find {d} -exec echo {{}} +",
    "find {d} -name '*' -print",
    "/usr/bin/ls {d}",
    "/bin/echo {d}",
)


def _judge(project: Path, text: str) -> Decision:
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": text},
        "cwd": str(project),
    }
    guard = SecretFileGuardHandler()
    if not guard.matches(hook_input):
        return Decision.ALLOW
    return guard.handle(hook_input).decision


class TestTheSecretGuardStillDeniesAPlacedReach(TestTheSecretGuard):
    @pytest.mark.parametrize("shape", _REACHES)
    def test_a_reach_denied_in_time_is_denied_with_the_deadline_spent(
        self, project: Path, monkeypatch: pytest.MonkeyPatch, shape: str
    ) -> None:
        command = shape.format(d="keys")
        in_time, spent = _verdicts(lambda text: _judge(project, text), monkeypatch, command)
        assert in_time is Decision.DENY, f"{command!r}: the full evaluation should deny"
        assert spent is Decision.DENY, f"{command!r}: allowed with the deadline spent"

    @pytest.mark.parametrize("shape", _REACHES + _NOT_READS)
    def test_a_spent_deadline_is_never_stricter(
        self, project: Path, monkeypatch: pytest.MonkeyPatch, shape: str
    ) -> None:
        command = shape.format(d="keys")
        in_time, spent = _verdicts(lambda text: _judge(project, text), monkeypatch, command)
        _assert_never_stricter(in_time, spent, command)

    def test_a_spent_deadline_denies_only_what_the_full_evaluation_denies(
        self, project: Path, monkeypatch: pytest.MonkeyPatch, shape: str = "grep x {d}"
    ) -> None:
        """The inherited corpus test runs in its own module; not repeated here."""
        _ = (project, monkeypatch, shape)
