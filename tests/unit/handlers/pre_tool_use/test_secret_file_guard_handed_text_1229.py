"""A quoted text that a script only hands to a function of its own (GitHub #1229).

The text looks like a file pattern and may be a regular expression. It is refused only when a
protected file that fits it is there. The root holds one, under a plain name.
Synthetic fixtures only.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from tests.indexed_project import index_project
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    _SHEBANG,
    _SUFFIX,
    _judge,
    _write,
)
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    project as project,
)

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import protected_file_index

_CHECK = 'check() {\n  grep -q "$1" out.txt\n}\n'
#: Fits no file of the root, and fits the name that ``_FITTING`` has.
_TEXT = ".*does"
_FITTING = f"q.does{_SUFFIX}"
#: Names a protected file by its own letters, wherever that file is.
_NAMING = f"q*{_SUFFIX}"
#: The same with one of these letters in a bracket group.
_NAMING_IN_A_GROUP = f"q.[{_SUFFIX[1]}]{_SUFFIX[2:]}"
_ROOT = 'root="$(cd "$(dirname "$0")/.." && pwd)"\n'

_HANDED = {
    "single-quotes": f"check '{_TEXT}'\n",
    "double-quotes": f'check "{_TEXT}"\n',
    "third-argument": f"check a \"$n\" '{_TEXT}'\n",
    "words-beside-it": f'check "say {_TEXT} now"\n',
    "over-two-lines": f"check \"$n\" \\\n  '{_TEXT}'\n",
    "in-an-if": f"if check '{_TEXT}'; then\n  echo a\nfi\n",
    "behind-and": f"true && check '{_TEXT}'\n",
    "options-set": f"set -euo pipefail\ncheck '{_TEXT}'\n",
    "folder-in-brackets": f"{_ROOT}check '{_TEXT}'\n",
    "reads-lines": f"while IFS= read -r n; do\n  check '{_TEXT}'\ndone < a.txt\n",
    "pipe-in-quotes-elsewhere": f"echo 'a | b'\ncheck '{_TEXT}'\n",
}
_JUDGED = {
    "no-quotes": f"check {_TEXT}\n",
    "another-program": f"cat 'q.'*'{_SUFFIX}'\n",
    "read-beside-it": f"check '{_TEXT}'\ncat {_TEXT}\n",
    "folder-changed": f"cd real\ncheck '{_TEXT}'\n",
    "folder-changed-in-a-function": f"go() {{\n  cd real\n}}\ngo\ncheck '{_TEXT}'\n",
    "read-in-another-folder": f"cd real\ncheck '{_TEXT}'\ncat *\n",
    "name-in-full-beside-it": f"check '{_TEXT};y{_SUFFIX}'\n",
}

#: Functions that read in another place than this project, and the text each is given.
_ELSEWHERE = {
    "on-another-machine": ('run() {\n  ssh h "$1"\n}\n', "run 'cat {}'\n"),
    "in-a-container": ('run() {\n  podman exec c sh -c "$1"\n}\n', "run 'cat {}'\n"),
    "by-a-search": ('look() {\n  find /srv -name "$1" -exec cat {} +\n}\n', "look '{}'\n"),
    "behind-a-folder": ("show() {\n  cat /srv/$1\n}\n", "show '{}'\n"),
    "in-the-folder-above": ("show() {\n  cat ../$1\n}\n", "show '{}'\n"),
    "folder-changed-in-brackets": ("show() {\n  (cd /srv && cat $1)\n}\n", "show '{}'\n"),
    "folder-of-another-program": ("show() {\n  env -C /srv cat $1\n}\n", "show '{}'\n"),
    "through-a-list": ('add() {\n  echo "$1" >> list\n}\n', "add '{}'\ncat $(cat list)\n"),
}


def _edit(root: Path, before: str, old: str, new: str) -> Decision:
    script = root / "scripts" / "x.bash"
    script.write_text(_SHEBANG + before)
    return _judge(root, "Edit", {"file_path": str(script), "old_string": old, "new_string": new})


@pytest.mark.parametrize("call", _HANDED.values(), ids=_HANDED)
def test_a_text_no_protected_file_fits_is_allowed(project: Path, call: str) -> None:
    assert _write(project, _CHECK + call) == Decision.ALLOW
    assert _edit(project, _CHECK + "echo z\n", "echo z\n", call) == Decision.ALLOW


@pytest.mark.parametrize("folder", [".", "real"])
@pytest.mark.parametrize("call", _HANDED.values(), ids=_HANDED)
def test_the_same_text_is_refused_once_a_file_fits(project: Path, call: str, folder: str) -> None:
    (project / folder / _FITTING).touch()
    if folder != ".":
        # Elsewhere than in the listed folders a new file counts once the index is renewed.
        index_project(project, SecretFileGuardHandler()._patterns())
    assert _write(project, _CHECK + call) == Decision.DENY
    assert _edit(project, _CHECK + "echo z\n", "echo z\n", call) == Decision.DENY


@pytest.mark.parametrize(("function", "call"), _ELSEWHERE.values(), ids=_ELSEWHERE)
def test_a_text_that_names_a_protected_file_by_itself_is_refused(
    project: Path, function: str, call: str
) -> None:
    named = call.replace("{}", _NAMING)
    assert _write(project, function + named) == Decision.DENY
    assert _edit(project, function + "echo z\n", "echo z\n", named) == Decision.DENY


@pytest.mark.parametrize(("function", "call"), _ELSEWHERE.values(), ids=_ELSEWHERE)
def test_a_group_that_holds_a_letter_of_the_name_is_refused(
    project: Path, function: str, call: str
) -> None:
    named = call.replace("{}", _NAMING_IN_A_GROUP)
    assert _write(project, function + named) == Decision.DENY


@pytest.mark.parametrize(("function", "call"), _ELSEWHERE.values(), ids=_ELSEWHERE)
def test_a_text_that_names_none_may_go_to_the_same_function(
    project: Path, function: str, call: str
) -> None:
    plain = call.replace("{}", _TEXT)
    assert _write(project, function + plain) == Decision.ALLOW
    assert _edit(project, function + "echo z\n", "echo z\n", plain) == Decision.ALLOW


@pytest.mark.parametrize("call", _JUDGED.values(), ids=_JUDGED)
def test_what_stands_beside_it_is_judged_as_before(project: Path, call: str) -> None:
    assert _write(project, _CHECK + call) == Decision.DENY


@pytest.mark.parametrize(
    "defined",
    ["", _CHECK + _CHECK, f"{_CHECK}unset -f check\n", f"{_CHECK}eval 'check() {{ cat $1; }}'\n"],
    ids=["nowhere", "twice", "taken-away", "by-a-text-that-is-run"],
)
def test_a_function_that_is_not_known_in_full_says_nothing(project: Path, defined: str) -> None:
    assert _write(project, f"{defined}check '{_TEXT}'\n") == Decision.DENY


def test_an_edit_beside_such_a_text_is_allowed(project: Path) -> None:
    before = f"{_CHECK}check '{_TEXT}'\necho z\n"
    assert _edit(project, before, f"check '{_TEXT}'\necho z\n", f"check '{_TEXT}'\necho y\n") == (
        Decision.ALLOW
    )


def _note(root: Path, tool: str, fields: dict[str, str]) -> str:
    handler = SecretFileGuardHandler()
    hook_input = {
        "tool_name": tool,
        "tool_input": {"file_path": str(root / "scripts" / "x.bash"), **fields},
        "cwd": str(root),
        "transcript_path": str(root.parent / "transcript.jsonl"),
    }
    if not handler.matches(hook_input):
        return ""
    result = handler.handle(hook_input)
    assert result.decision == Decision.ALLOW
    return " ".join(result.context)


def test_a_note_says_why_the_text_was_let_through(project: Path) -> None:
    script = f"{_SHEBANG}{_CHECK}check '{_TEXT}'\n"
    note = _note(project, "Write", {"content": script})
    assert "no protected file fits it now" in note
    assert _SUFFIX not in note
    (project / "scripts" / "x.bash").write_text(f"{_SHEBANG}{_CHECK}echo z\n")
    added = {"old_string": "echo z\n", "new_string": f"check '{_TEXT}'\n"}
    assert "no protected file fits it now" in _note(project, "Edit", added)


def test_no_note_where_the_text_makes_no_difference(project: Path) -> None:
    assert _note(project, "Write", {"content": f"{_SHEBANG}{_CHECK}check 'a.*b'\n"}) == ""
    (project / "scripts" / "x.bash").write_text(f"{_SHEBANG}{_CHECK}check '{_TEXT}'\necho z\n")
    assert _note(project, "Edit", {"old_string": "echo z\n", "new_string": "echo y\n"}) == ""


def _without(root: Path, path: Path) -> str:
    handler = SecretFileGuardHandler()
    script = f"{_CHECK}check '{_TEXT}'\n"
    return handler._without_handed_texts(script, str(path), handler._patterns(), str(root))


@pytest.mark.parametrize("unknown", ["no-index", "not-a-folder", "too-many-names"])
def test_a_text_stays_when_it_is_not_known_what_fits(
    project: Path, monkeypatch: pytest.MonkeyPatch, unknown: str
) -> None:
    path = project / "scripts" / "x.bash"
    assert _TEXT not in _without(project, path)
    if unknown == "not-a-folder":
        path = project / "real" / f"x{_SUFFIX}" / "x.bash"
    elif unknown == "too-many-names":
        monkeypatch.setattr(protected_file_index, "MAX_NAMES_NOW", 1)
    has_index = patch.object(SecretFileGuardHandler, "_index", return_value=None)
    if unknown == "no-index":
        with has_index:
            assert _TEXT in _without(project, path)
    else:
        assert _TEXT in _without(project, path)
