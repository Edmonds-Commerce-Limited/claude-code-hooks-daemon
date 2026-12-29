"""A quoted text below a marker line of a conflict is read as without it (GitHub #1283).

git writes a line of seven signs and a name above each side of a conflict. In a shell script the
first of them looks like the start of a here-string, but nothing is handed over there. What stands
around such a line is judged as it is without it.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.indexed_project import index_project

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import SecretFileGuardHandler
from claude_code_hooks_daemon.utils import link_index, path_exclusion, protected_file_index
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

_PROTECTED = "id_" + "rsa"
_OPEN, _BASE, _MIDDLE, _CLOSE = "<" * 7, "|" * 7, "=" * 7, ">" * 7
_FIRST = "#!/usr/bin/env bash\nset -eu\n"

#: Lines that hold no file name, though a shell would read a pattern in them without the quotes.
_ONE_LINE = 'found="$(awk \'!/^[[:space:]]*(#|$)/ { print }\' "$list_file")"\n'
_MORE_LINES = "awk '\n    !/^[[:space:]]*(#|$)/ {\n        print\n    }\n' \"$list_file\"\n"
_HARMLESS = {"one line": _ONE_LINE, "more lines": _MORE_LINES}

#: Reads of the protected file: by its name, and by a pattern that the shell expands.
_READS = {"by name": f"cat {_PROTECTED}\n", "by a pattern": "cat id_*\n"}


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    root = tmp_path.resolve() / "proj"
    root.mkdir()
    (root / _PROTECTED).write_bytes(b"DUMMY\n")
    (root / "notes.txt").write_bytes(b"DUMMY\n")
    monkeypatch.chdir("/")
    protected_file_index.reset_index_cache()
    link_index.reset_link_indexes()
    with (
        patch.object(guard_module, "resolve_project_root", return_value=str(root)),
        patch.object(sfm, "resolve_project_root", return_value=str(root)),
        patch.object(path_exclusion, "resolve_project_root", return_value=str(root)),
    ):
        index_project(root, SecretFileGuardHandler()._patterns())
        yield root
    link_index.reset_link_indexes()
    protected_file_index.reset_index_cache()


def _conflict(ours: str, theirs: str, name: str = "HEAD") -> str:
    return f"{_OPEN} {name}\n{ours}{_MIDDLE}\n{theirs}{_CLOSE} topic\n"


def _is_let_pass(root: Path, tool: str, **fields: str) -> bool:
    """Whether the call is judged in full and allowed: no refusal and no note."""
    hook_input = {
        "tool_name": tool,
        "tool_input": {"file_path": str(root / "run.sh"), **fields},
        "cwd": str(root),
    }
    return not SecretFileGuardHandler().matches(hook_input)


def _decision(root: Path, tool: str, **fields: str) -> Decision:
    hook_input: dict[str, Any] = {
        "tool_name": tool,
        "tool_input": {"file_path": str(root / "run.sh"), **fields},
        "cwd": str(root),
    }
    handler = SecretFileGuardHandler()
    return handler.handle(hook_input).decision if handler.matches(hook_input) else Decision.ALLOW


def _is_let_pass_as(root: Path, route: str, text: str) -> bool:
    """The same for ``text`` as a whole new script, and as what an Edit puts into one."""
    if route == "Write":
        return _is_let_pass(root, "Write", content=_FIRST + text)
    (root / "run.sh").write_text(f"{_FIRST}echo old\n", encoding="utf-8")
    return _is_let_pass(root, "Edit", old_string="echo old\n", new_string=text)


def _decision_as(root: Path, route: str, text: str) -> Decision:
    if route == "Write":
        return _decision(root, "Write", content=_FIRST + text)
    (root / "run.sh").write_text(f"{_FIRST}echo old\n", encoding="utf-8")
    return _decision(root, "Edit", old_string="echo old\n", new_string=text)


@pytest.mark.parametrize("route", ["Write", "Edit"])
@pytest.mark.parametrize("line", _HARMLESS.values(), ids=_HARMLESS)
class TestWhatStandsAroundAMarkerLine:
    def test_it_passes_without_a_marker(self, project: Path, line: str, route: str) -> None:
        assert _is_let_pass_as(project, route, line)

    def test_below_an_open_conflict(self, project: Path, line: str, route: str) -> None:
        assert _is_let_pass_as(project, route, f"{_OPEN} HEAD\necho a\n{line}")

    def test_below_a_whole_conflict(self, project: Path, line: str, route: str) -> None:
        assert _is_let_pass_as(project, route, _conflict("echo a\n", "echo b\n") + line)

    def test_on_both_sides_of_a_conflict(self, project: Path, line: str, route: str) -> None:
        assert _is_let_pass_as(project, route, _conflict(line, line + "echo b\n"))

    def test_below_a_conflict_with_its_base(self, project: Path, line: str, route: str) -> None:
        text = f"{_OPEN} ours\necho a\n{_BASE} 1a2b3c4\necho o\n{_MIDDLE}\necho b\n{_CLOSE} topic\n"
        assert _is_let_pass_as(project, route, text + line)


@pytest.mark.parametrize("line", _HARMLESS.values(), ids=_HARMLESS)
class TestAnEditThatSettlesAConflict:
    def test_another_conflict_stays_open(self, project: Path, line: str) -> None:
        settled = _conflict("echo a\n", "echo b\n")
        content = _FIRST + settled + line + _conflict("echo c\n", "echo d\n")
        (project / "run.sh").write_text(content, encoding="utf-8")
        assert _is_let_pass(
            project, "Edit", old_string=settled + line, new_string="echo a\n" + line
        )

    def test_it_was_the_last_conflict(self, project: Path, line: str) -> None:
        settled = _conflict("echo a\n", "echo b\n")
        (project / "run.sh").write_text(_FIRST + settled + line, encoding="utf-8")
        assert _is_let_pass(project, "Edit", old_string=settled, new_string="echo a\n")


@pytest.mark.parametrize("route", ["Write", "Edit"])
class TestWhatStaysRefused:
    @pytest.mark.parametrize("read", _READS.values(), ids=_READS)
    def test_a_read_below_an_open_conflict(self, project: Path, read: str, route: str) -> None:
        text = f"{_OPEN} HEAD\necho a\n{read}"
        assert _decision_as(project, route, text) is Decision.DENY

    @pytest.mark.parametrize("read", _READS.values(), ids=_READS)
    @pytest.mark.parametrize("side", ["ours", "theirs"])
    def test_a_read_on_one_side(self, project: Path, side: str, read: str, route: str) -> None:
        text = _conflict(*((read, "echo b\n") if side == "ours" else ("echo a\n", read)))
        assert _decision_as(project, route, text) is Decision.DENY

    def test_a_read_beside_the_harmless_line(self, project: Path, route: str) -> None:
        text = f"{_OPEN} HEAD\n{_ONE_LINE}cat id_*\n"
        assert _decision_as(project, route, text) is Decision.DENY

    def test_a_text_for_a_shell_that_holds_a_marker(self, project: Path, route: str) -> None:
        text = f"bash <<'EOF'\n{_OPEN} HEAD\ncat id_*\nEOF\n"
        assert _decision_as(project, route, text) is Decision.DENY

    @pytest.mark.parametrize("name", ["$(cat id_*)", "id_*"], ids=["a read", "a pattern"])
    def test_a_name_that_reads(self, project: Path, name: str, route: str) -> None:
        """Only the signs are taken out, so the name behind them stays judged."""
        assert _decision_as(project, route, f"{_OPEN} {name}\necho a\n") is Decision.DENY

    def test_a_read_behind_a_text_that_holds_a_marker(self, project: Path, route: str) -> None:
        text = f"cat <<'EOF'\n{_OPEN} HEAD\necho a\nEOF\ncat id_*\n"
        assert _decision_as(project, route, text) is Decision.DENY

    @pytest.mark.parametrize("marker", ["", f"{_OPEN} HEAD\n"], ids=["alone", "below a marker"])
    def test_a_text_that_awk_hands_to_a_shell(self, project: Path, marker: str, route: str) -> None:
        text = f"{marker}awk '{{ print }}' <<< 'cat id_@(rsa|x)' | bash\n"
        assert _decision_as(project, route, text) is Decision.DENY


@pytest.mark.parametrize("route", ["Write", "Edit"])
@pytest.mark.parametrize(
    "first",
    [
        "<" * 6 + " HEAD",
        "<" * 8 + " HEAD",
        _OPEN,
        f"{_OPEN}HEAD",
        f" {_OPEN} HEAD",
        "cat <<< HEAD",
    ],
    ids=["six signs", "eight signs", "no name", "no blank", "not at the start", "a here-string"],
)
def test_a_line_that_git_does_not_write_so_is_judged_as_before(
    project: Path, first: str, route: str
) -> None:
    """Today's answer: refused. Only the exact line is taken out."""
    assert _decision_as(project, route, f"{first}\n{_ONE_LINE}") is Decision.DENY
