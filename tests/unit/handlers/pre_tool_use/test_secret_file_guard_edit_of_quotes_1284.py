"""An Edit that puts the quotes of a script right is judged by the script as it then stands (#1284).

Lines that stood in quotes, or beside a quote that never closed, are read anew after such an Edit.
By themselves they may begin inside a quoted text. When they seem to read a protected file, the
whole script decides.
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
from claude_code_hooks_daemon.utils import (
    link_index,
    path_exclusion,
    protected_file_index,
    shell_expansion,
)
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

_PROTECTED = "id_" + "rsa"
_HEAD = "#!/usr/bin/env bash\nset -eu\n"
_TWO_OPENERS = 'echo "--ours\necho "--theirs\n'
_ONE_OPENER = 'echo "--both\n'
_REST = 'more\nend"\n'
_AWK = 'found="$(awk \'!/^[[:space:]]*(#|$)/ { print }\' "$list_file")"\n'
_CONFLICT = (
    f"{'<' * 7} HEAD\n"
    + 'echo "--ours\n'
    + f"{'=' * 7}\n"
    + 'echo "--theirs\n'
    + f"{'>' * 7} topic\n"
)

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


def _edit(root: Path, script: str, old: str, new: str) -> tuple[Decision, str]:
    """The decision on an Edit of a script in ``root``, and all the agent sees of it."""
    path = root / "run.sh"
    path.write_text(script, encoding="utf-8")
    hook_input: dict[str, Any] = {
        "tool_name": "Edit",
        "tool_input": {"file_path": str(path), "old_string": old, "new_string": new},
        "cwd": str(root),
    }
    handler = SecretFileGuardHandler()
    if not handler.matches(hook_input):
        return Decision.ALLOW, ""
    result = handler.handle(hook_input)
    return result.decision, f"{result.reason or ''}{' '.join(result.context or [])}"


@pytest.mark.parametrize(
    ("old", "new"),
    [(_TWO_OPENERS, _ONE_OPENER), (_CONFLICT, _ONE_OPENER), (_TWO_OPENERS, "")],
    ids=["two openers", "a conflict", "no quote left open before"],
)
def test_an_edit_that_puts_the_quotes_right_is_allowed(project: Path, old: str, new: str) -> None:
    rest = _REST if new else ""
    script = _HEAD + old + rest + _AWK
    assert _edit(project, script, old + rest, new + rest) == (Decision.ALLOW, "")


@pytest.mark.parametrize("old", [_TWO_OPENERS, _CONFLICT], ids=["two openers", "a conflict"])
def test_the_same_edit_of_the_opening_lines_only_is_allowed(project: Path, old: str) -> None:
    script = _HEAD + old + _REST + _AWK
    assert _edit(project, script, old, _ONE_OPENER) == (Decision.ALLOW, "")


def test_an_edit_beside_right_quotes_is_allowed(project: Path) -> None:
    script = _HEAD + 'echo "--ours\n' + _REST + _AWK
    assert _edit(project, script, 'echo "--ours\n', _ONE_OPENER) == (Decision.ALLOW, "")


class TestWhatStaysRefused:
    @pytest.mark.parametrize("read", _READS.values(), ids=_READS)
    def test_a_read_below_that_is_read_anew(self, project: Path, read: str) -> None:
        script = _HEAD + _TWO_OPENERS + _REST + _AWK + read
        assert _edit(project, script, _TWO_OPENERS, _ONE_OPENER)[0] is Decision.DENY

    @pytest.mark.parametrize("read", _READS.values(), ids=_READS)
    def test_a_read_that_comes_free_while_another_quote_stays_open(
        self, project: Path, read: str
    ) -> None:
        script = _HEAD + _TWO_OPENERS + 'echo "--base\n' + read + _REST
        new = 'echo "--ours"\necho "--theirs\n'
        assert _edit(project, script, _TWO_OPENERS, new)[0] is Decision.DENY

    @pytest.mark.parametrize("read", _READS.values(), ids=_READS)
    def test_a_read_above_the_edit(self, project: Path, read: str) -> None:
        """A known limit: the Edit adds no read, but the whole script holds one."""
        script = _HEAD + read + _TWO_OPENERS + _REST + _AWK
        assert _edit(project, script, _TWO_OPENERS, _ONE_OPENER)[0] is Decision.DENY

    @pytest.mark.parametrize("read", _READS.values(), ids=_READS)
    def test_a_text_that_becomes_a_command(self, project: Path, read: str) -> None:
        opened = "cat <<'EOF'\n"
        assert _edit(project, _HEAD + opened + read + "EOF\n", opened, "")[0] is Decision.DENY

    @pytest.mark.parametrize("read", _READS.values(), ids=_READS)
    def test_a_quoted_text_that_loses_its_opening_quote(self, project: Path, read: str) -> None:
        script = _HEAD + 'echo "a\n' + read + 'b"\n'
        assert _edit(project, script, 'echo "a\n', "echo a\n")[0] is Decision.DENY

    @pytest.mark.parametrize("read", _READS.values(), ids=_READS)
    def test_an_edit_that_opens_a_quote(self, project: Path, read: str) -> None:
        """The quotes below change their places, and what stood in them is a command."""
        script = _HEAD + 'y=1\nprintf "%s" "\n' + read + '"\n'
        assert _edit(project, script, "y=1\n", 'y="1\n')[0] is Decision.DENY

    @pytest.mark.parametrize(
        "gives_up",
        [
            TimeoutError("no time left"),
            shell_expansion.UnresolvableBraceQuotingError("not read in full"),
        ],
        ids=["no time left", "not read in full"],
    )
    def test_the_whole_script_cannot_be_judged(self, project: Path, gives_up: Exception) -> None:
        """Then what was found in the lines read anew stands."""
        script = _HEAD + _TWO_OPENERS + _REST + _AWK
        with patch.object(SecretFileGuardHandler, "_without_handed_texts", side_effect=gives_up):
            decision, _ = _edit(project, script, _TWO_OPENERS, _ONE_OPENER)
        assert decision is Decision.DENY

    def test_a_value_the_edit_puts_to_use(self, project: Path) -> None:
        """It was only printed, and is read by the line that comes in with the right quotes."""
        front = _HEAD + "x='id_*'\necho \"$x\"\n"
        old = 'echo "a\necho "b\n'
        assert _edit(project, front + old, old, 'echo "a b"\n') == (Decision.ALLOW, "")
        assert _edit(project, front + old, old, 'echo "a b"\ncat $x\n')[0] is Decision.DENY

    def test_a_script_too_long_to_be_read_beside_the_edit(self, project: Path) -> None:
        with patch.object(guard_module, "_STDIN_FILE_MAX_BYTES", 10):
            script = _HEAD + _TWO_OPENERS + _REST
            new = _ONE_OPENER + _REST + "cat id_*\n"
            decision, _ = _edit(project, script, _TWO_OPENERS + _REST, new)
        assert decision is Decision.DENY


class TestWhatOnlyTheWholeScriptShows:
    """Beside its quotes: whom a text is handed to, and the folder the script goes to first."""

    _CHECK = 'check() {\n  grep -q "$1" out.txt\n}\n'
    _OPENED = "cat <<'EOF'\n"

    def _uncovered(self, root: Path, front: str, line: str, *, folder: str = ".") -> Decision:
        """The decision on an Edit that makes ``line``, a text until then, a command."""
        script = root / folder / "run.sh"
        script.parent.mkdir(exist_ok=True)
        script.write_text(_HEAD + front + self._OPENED + line + "EOF\n", encoding="utf-8")
        hook_input: dict[str, Any] = {
            "tool_name": "Edit",
            "tool_input": {
                "file_path": str(script),
                "old_string": self._OPENED,
                "new_string": "",
            },
            "cwd": str(root),
        }
        handler = SecretFileGuardHandler()
        return (
            handler.handle(hook_input).decision if handler.matches(hook_input) else Decision.ALLOW
        )

    def test_a_text_handed_to_a_function_that_fits_no_protected_file(self, project: Path) -> None:
        assert self._uncovered(project, self._CHECK, "check '.*does'\n") is Decision.ALLOW

    def test_the_same_text_once_a_protected_file_fits(self, project: Path) -> None:
        (project / ("q.does" + "." + "sec" + "ret")).touch()
        index_project(project, SecretFileGuardHandler()._patterns())
        assert self._uncovered(project, self._CHECK, "check '.*does'\n") is Decision.DENY

    def test_a_pattern_read_in_the_own_folder_is_refused_as_in_a_write(self, project: Path) -> None:
        """A known limit: the folder holds no protected file, and a Write is refused as well."""
        line = 'cd "$(dirname "${BASH_SOURCE[0]}")" && cat i*\n'
        written = {"file_path": str(project / "scripts" / "run.sh"), "content": _HEAD + line}
        hook_input = {"tool_name": "Write", "tool_input": written, "cwd": str(project)}
        handler = SecretFileGuardHandler()
        assert handler.matches(hook_input)
        assert handler.handle(hook_input).decision is Decision.DENY
        assert self._uncovered(project, "", line, folder="scripts") is Decision.DENY

    def test_a_read_in_the_own_folder_that_holds_one(self, project: Path) -> None:
        line = 'cd "$(dirname "${BASH_SOURCE[0]}")" && cat i*\n'
        assert self._uncovered(project, "", line) is Decision.DENY
