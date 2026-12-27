"""The names a listing prints in place of an operand are judged as the operand's names."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.indexed_project import index_project

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import SecretFileGuardHandler
from claude_code_hooks_daemon.utils import protected_file_index
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

# Assembled so this file never spells a protected name itself.
_NAME = "demo." + "sec" + "ret"

#: Each runs in the project's root, which holds the protected file.
_READS_EVERY_NAME = {
    "a-listing": "head -n1 $(ls)",
    "in-backticks": "cat `ls`",
    "one-name-a-line": "cat $(ls -1)",
    "every-name": "cat $(ls -A)",
    "sorted": "cat $(ls | sort)",
    "the-folder-named": "cat $(ls .)",
    "a-found-name": "cat $(find . -type f)",
    "a-found-name-by-depth": "wc -l $(find . -maxdepth 1 -type f)",
    "kept-in-a-variable": "x=$(ls); cat $x",
    "after-a-move": "cd sub && cd .. && cat $(ls)",
    "in-a-loop": 'for f in $(ls); do cat "$f"; done',
}

#: None of them opens the protected file.
_OPENS_ANOTHER = {
    "a-folder-without-one": "cd sub && cat $(ls)",
    "chosen-by-ending": "cat $(ls *.txt)",
    "found-by-ending": "cat $(find . -name '*.txt')",
    "in-that-folder": "cat $(find sub -type f)",
    "only-printed": "echo $(ls)",
    "counted": 'n=$(ls | wc -l); echo "$n"',
    "a-text-of-a-message": 'git commit -m "$(ls sub)"',
    "in-double-quotes": 'echo "$(ls)"',
    "a-number-from-a-listing": "head -n $(ls | wc -l) notes.txt",
    "a-version": 'python3 run.py --version "$(git describe)"',
    "a-search-pattern": 'grep -c "$(ls sub)" notes.txt',
    "kept-and-printed": 'x=$(ls); echo "$x"',
    "kept-and-tested": 'x=$(ls); [ -n "$x" ] && echo full',
    "printed-by-a-loop": 'for f in $(ls); do echo "$f"; done',
    "written-as-a-note": "printf '%s\\n' 'run cat $(ls) there' > n.md",
    "sizes-only": "ls -l $(find . -type f)",
    "a-program-found": "file $(command -v python3)",
    "of-another-list": "cat $(git diff --name-only -- sub)",
}


@pytest.fixture()
def project(tmp_path: Path) -> Iterator[Path]:
    """A project with one protected file at its root and a folder without one."""
    root = tmp_path / "project"
    (root / "sub").mkdir(parents=True)
    (root / _NAME).write_bytes(b"not-a-real-one\n")
    (root / "notes.txt").write_text("a note\n", encoding="utf-8")
    (root / "sub" / "plain.txt").write_text("plain\n", encoding="utf-8")
    protected_file_index.reset_index_cache()
    with (
        patch.object(guard_module, "resolve_project_root", return_value=str(root)),
        patch.object(sfm, "resolve_project_root", return_value=str(root)),
    ):
        index_project(root, SecretFileGuardHandler()._patterns())
        yield root
    protected_file_index.reset_index_cache()


def _is_denied(root: Path, command: str) -> bool:
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(root),
    }
    handler = SecretFileGuardHandler()
    if not handler.matches(hook_input):
        return False
    return handler.handle(hook_input).decision == Decision.DENY


@pytest.mark.parametrize(
    "command", _READS_EVERY_NAME.values(), ids=lambda text: _id(text, _READS_EVERY_NAME)
)
def test_a_reader_of_every_listed_name_is_refused(project: Path, command: str) -> None:
    assert _is_denied(project, command)


@pytest.mark.parametrize(
    "command", _OPENS_ANOTHER.values(), ids=lambda text: _id(text, _OPENS_ANOTHER)
)
def test_a_listing_that_names_no_protected_file_is_allowed(project: Path, command: str) -> None:
    assert not _is_denied(project, command)


def _id(text: str, rows: dict[str, str]) -> str:
    return next(name for name, command in rows.items() if command == text)
