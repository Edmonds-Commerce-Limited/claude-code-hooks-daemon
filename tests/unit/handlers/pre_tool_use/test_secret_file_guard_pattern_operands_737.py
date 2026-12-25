"""Plan 00672 case 5 (GitHub #737): the script-author scanner reads pattern operands as path globs.

A ``.bash`` file authored through ``Write`` is scanned for protected paths
(R-SECRET-SCRIPT-AUTHOR). A pattern operand is data, never a path: an ERE dot-star
inside a quoted ``grep`` regex, a ``.*`` token in an option value, a single-quoted
assignment value, and the right-hand side of ``==`` / ``!=`` inside ``[[ ]]`` (a
string match that never expands against the filesystem). Each is ALLOWED: no file is
named. The inverse tests keep a literal protected path in the same file denied.

The text a pattern operand carries is built to overlap a configured protected
pattern (the guard judges by pattern overlap, which is the defect), assembled at run
time because this file is itself judged by the guard. Fixtures come from
``test_secret_file_guard_script_unexpanded_glob``'s layout: protected dummies live
only in ``tmp_path``.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.evaluation_deadlines import lengthen_deadlines
from tests.indexed_project import index_project

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import link_index, path_exclusion, protected_file_index
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

_SUFFIX = "." + "sec" + "ret"
_VAULT = "vault" + "_pass"
_SHEBANG = "#!/usr/bin/env bash\n"
_RULE = "R-SECRET-SCRIPT-AUTHOR"
#: A literal protected path in the project built by the fixture.
_LITERAL = f".claude/dummy{_SUFFIX}"

#: Lines that name no file. Each is a pattern operand or a value, never a path word.
#: The two plain dot-star forms (``grep-ere-dot-star``, ``dot-star-set-var-token``) are
#: the field shapes, but with the default patterns their word does not overlap a protected
#: pattern, so they PASS now; the ``-vault`` twins carry a word that does, and are RED.
PATTERN_OPERANDS: dict[str, str] = {
    "grep-ere-dot-star": "grep -E '[(].*word 1[)] failed$' \"$out\"\n",
    "grep-ere-dot-star-vault": f"grep -E '[(].*{_VAULT} 1[)] failed$' \"$out\"\n",
    "grep-quoted-dot-star-vault": f"grep -q 'err.*{_VAULT}' \"$out\"\n",
    "dot-star-set-var-token": "grep -q '.*--set-var' \"$conf\"\n",
    "dot-star-set-var-vault": f"grep -q '.*--set-var-{_VAULT}' \"$conf\"\n",
    "unknown-command-dash-e-operand": (
        'in_file "${1:-$PLAY}" -e "example_units: .*if (...) else \\[\\]"\n'
    ),
    "single-quoted-assignment": "NOT_MOUNTED='|mountpoint: .*: No such file or directory'\n",
    "double-bracket-equals-substring": f'[[ $output == *"{_VAULT}"* ]] && echo hit\n',
    "double-bracket-not-equals-substring": '[[ "$a" != *"$b"* ]] && echo miss\n',
    "double-bracket-command-substitution-lhs": (
        f'[[ "$(< "$log")" == *"{_VAULT}"* ]] && echo hit\n'
    ),
}


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    root = tmp_path.resolve() / "proj"
    (root / "scripts").mkdir(parents=True)
    (root / ".claude").mkdir()
    (root / ".claude" / ("dummy" + _SUFFIX)).write_bytes(b"DUMMY\n")
    (root / ("x" + _SUFFIX)).write_bytes(b"DUMMY\n")
    (root / "scripts" / f"{_VAULT}_notes.txt").write_bytes(b"DUMMY\n")
    monkeypatch.chdir("/")
    protected_file_index.reset_index_cache()
    link_index.reset_link_indexes()
    lengthen_deadlines(monkeypatch)
    with (
        patch.object(guard_module, "resolve_project_root", return_value=str(root)),
        patch.object(sfm, "resolve_project_root", return_value=str(root)),
        patch.object(path_exclusion, "resolve_project_root", return_value=str(root)),
    ):
        index_project(root, SecretFileGuardHandler()._patterns())
        yield root
    link_index.reset_link_indexes()
    protected_file_index.reset_index_cache()


def _author(root: Path, body: str, tool: str = "Write") -> tuple[Decision, str]:
    """The decision on authoring a ``.bash`` file, and everything the guard said."""
    handler = SecretFileGuardHandler()
    target = str(root / "scripts" / "suite.bash")
    tool_input: dict[str, Any] = (
        {"file_path": target, "content": _SHEBANG + body}
        if tool == "Write"
        else {"file_path": target, "old_string": "# anchor", "new_string": body}
    )
    hook_input: dict[str, Any] = {
        "tool_name": tool,
        "tool_input": tool_input,
        "cwd": str(root),
        "transcript_path": str(root.parent / "transcript.jsonl"),
    }
    if tool == "Edit":
        (root / "scripts" / "suite.bash").write_text(_SHEBANG + "# anchor\n")
    if not handler.matches(hook_input):
        return Decision.ALLOW, ""
    result = handler.handle(hook_input)
    said = [result.reason or "", result.guidance or "", *(result.context or [])]
    return result.decision, "\n".join(said)


class TestAPatternOperandIsNotAPathGlob:
    """Written through Write or Edit, a pattern operand names no file and is allowed."""

    @pytest.mark.parametrize("body", PATTERN_OPERANDS.values(), ids=PATTERN_OPERANDS.keys())
    def test_a_write_is_allowed(self, project: Path, body: str) -> None:
        """RED now for each shape the scanner reads as a path glob."""
        decision, said = _author(project, body)
        assert decision == Decision.ALLOW, said

    @pytest.mark.parametrize("body", PATTERN_OPERANDS.values(), ids=PATTERN_OPERANDS.keys())
    def test_an_edit_is_allowed(self, project: Path, body: str) -> None:
        """RED now for each shape the scanner reads as a path glob (the Edit route)."""
        decision, said = _author(project, body, tool="Edit")
        assert decision == Decision.ALLOW, said


class TestARealProtectedPathInTheSameFileIsStillDenied:
    """Inverse safety, PASS now: the literal wins, in every spelling and beside every operand."""

    def test_a_literal_read_alone_is_denied(self, project: Path) -> None:
        decision, said = _author(project, f"cat {_LITERAL}\n")
        assert decision == Decision.DENY, said
        assert _RULE in said, said

    @pytest.mark.parametrize("body", PATTERN_OPERANDS.values(), ids=PATTERN_OPERANDS.keys())
    def test_a_literal_read_beside_a_pattern_operand_is_denied(
        self, project: Path, body: str
    ) -> None:
        decision, said = _author(project, body + f"cat {_LITERAL}\n")
        assert decision == Decision.DENY, said
        assert _RULE in said, said

    def test_an_unknown_command_given_the_literal_is_denied(self, project: Path) -> None:
        decision, said = _author(project, f'in_file "$PLAY" -e {_LITERAL}\n')
        assert decision == Decision.DENY, said

    @pytest.mark.parametrize(
        "body",
        [
            "x=$(true; grep '{n}' list); cat $x",
            "cat $(cd a && grep '{n}' list)",
            "cat `true; grep '{n}' list`",
            "while read -r f; do cat $f; done < <(true; grep '{n}' list)",
            "for i in a; do grep '{n}' $i; done | xargs cat",
            "if true; then grep '{n}' list; fi | xargs cat",
            "exec > >(xargs cat); grep '{n}' list",
            "grep '{n}' list > l2; xargs cat < l2",
            "grep() { cat \"$2\"; }; grep -q '{n}'",
            "alias grep=cat; grep '{n}'",
            "a=(\ngrep '{n}'\n); cat ${a[1]}",
        ],
    )
    def test_a_name_grep_prints_for_a_later_read_is_denied(self, project: Path, body: str) -> None:
        decision, said = _author(project, body.replace("{n}", _LITERAL) + "\n")
        assert decision == Decision.DENY, said

    def test_an_unquoted_glob_that_reaches_a_protected_file_is_denied(self, project: Path) -> None:
        decision, said = _author(project, f"cat .claude/*{_SUFFIX}\n")
        assert decision == Decision.DENY, said
