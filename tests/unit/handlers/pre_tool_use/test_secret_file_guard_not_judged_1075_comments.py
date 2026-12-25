"""Plan 00672 case 4 (GitHub #1075 comment cases): recursive reads over roots a loop or chain names.

Three shapes the guard misjudges today:

- a ``for`` loop over a LITERAL directory list: each directory is known, so each
  is judged on its own (an allow when none holds a protected entry, a deny when one does);
- ``diff -r`` over a variable root whose value is unknown: the not-judged text must
  name a variable root, not a glob or ``..`` the command does not hold;
- ``diff -r`` whose root is assigned in the SAME ``&&`` chain: the literal is
  substituted and the call is judged (a protected entry under it denies).

Fixtures come from ``test_secret_file_guard_certain_roots`` (tree: ``x/sub`` holds a
protected entry, ``x/y`` and ``c`` hold none), built inside ``tmp_path``. RED tests
fail on v3.80.17 for the stated reason; ``inverse`` tests pass today.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tests.unit.handlers.pre_tool_use.test_secret_file_guard_certain_roots import (
    _PROTECTED,
    project,
)

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)

_ = project

_MENTION_HEADING = "mentions a protected path"
_UNKNOWN_ROOT = "a variable root whose value is unknown"
_WRONG_CAUSE = "beside a glob or `..`"


def _said(command: str, root: Path) -> tuple[Decision, str]:
    """The decision on one Bash command and everything the guard said about it."""
    handler = SecretFileGuardHandler()
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(root),
    }
    if not handler.matches(hook_input):
        return Decision.ALLOW, ""
    result = handler.handle(hook_input)
    said = [result.reason or "", result.guidance or "", *(result.context or [])]
    return result.decision, "\n".join(said)


class TestForLoopOverALiteralDirectoryList:
    """Each directory in the literal list is known; the loop is judged, not given up on."""

    def test_a_loop_over_directories_holding_nothing_protected_is_allowed(
        self, project: Path
    ) -> None:
        """RED now: `$d` is read as a variable root of unknown value, so the loop is denied."""
        decision, said = _said("for d in c x/y; do grep -r foo $d; done", project)
        assert decision == Decision.ALLOW, said

    def test_a_loop_whose_list_holds_a_protected_directory_is_denied(self, project: Path) -> None:
        """Inverse safety, PASS now: one listed directory holds a protected entry."""
        decision, said = _said("for d in c x/sub; do grep -r foo $d; done", project)
        assert decision == Decision.DENY, said

    def test_the_deny_for_a_protected_listed_directory_names_the_match(self, project: Path) -> None:
        """RED now: the deny is for an unplaced `$d` and says no protected name matched."""
        _decision, said = _said("for d in c x/sub; do grep -r foo $d; done", project)
        assert "No protected name matched" not in said, said
        assert "Root that reached it: `x/sub`" in said, said

    def test_a_literal_protected_read_beside_a_clean_loop_is_the_literals_own_deny(
        self, project: Path
    ) -> None:
        """Inverse safety, PASS now: the literal wins and carries the mention heading."""
        command = f"for d in c x/y; do grep -r foo $d; done; cat x/sub/{_PROTECTED}"
        decision, said = _said(command, project)
        assert decision == Decision.DENY, said
        assert _MENTION_HEADING in said, said
        assert _PROTECTED in said, said


class TestDiffRecursiveOverAVariableRootNamesTheRightCause:
    """`diff -r` over `$D/a $D/b` with D known only to the shell."""

    def test_the_cause_is_a_variable_root_not_a_glob(self, project: Path) -> None:
        """RED now: the deny blames a glob or `..` the command does not hold."""
        decision, said = _said("D=$(pwd); diff -r --exclude=x $D/a $D/b", project)
        assert decision == Decision.ALLOW, said
        assert _UNKNOWN_ROOT in said, said
        assert _WRONG_CAUSE not in said, said


class TestDiffRecursiveWithTheRootAssignedInTheSameChain:
    """`R=<literal> && diff -r $R/a $R/b`: the literal is substituted and the call judged."""

    def test_a_root_holding_a_protected_entry_is_denied_on_that_entry(self, project: Path) -> None:
        """RED now: the deny is for an unplaced word (`$R/sub`) and says no protected name matched."""
        decision, said = _said("R=x && diff -r $R/sub $R/y", project)
        assert decision == Decision.DENY, said
        assert "No protected name matched" not in said, said
        assert "Matched protected-path class" in said, said
        assert "Root that reached it: `x/sub`" in said, said

    def test_a_root_holding_nothing_protected_is_allowed_without_a_warning(
        self, project: Path
    ) -> None:
        """RED now: allowed or denied as an unknown root; a known literal is judged, silently."""
        decision, said = _said("R=x/y && diff -r $R c", project)
        assert decision == Decision.ALLOW, said
        assert _UNKNOWN_ROOT not in said, said

    def test_the_same_root_with_the_literal_written_out_is_judged(self, project: Path) -> None:
        """Inverse, PASS now: spelled out, the same read is judged and denied."""
        decision, said = _said("diff -r x/sub x/y", project)
        assert decision == Decision.DENY, said
