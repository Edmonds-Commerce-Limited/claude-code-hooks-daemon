"""A shell script with an escaped character in an expansion is judged in full.

Such a script is read to its end like any other: a read of a protected file in it is refused,
and a script that reads none is allowed without a note.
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
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import link_index, path_exclusion, protected_file_index
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

_PROTECTED = "id_" + "rsa"
_PLAIN = "notes.txt"
_TOP = "#!/usr/bin/env bash\nset -euo pipefail\n"
#: The two things a script may hold: an escape in an expansion, and a pair of braces below it.
_ESCAPE = 'name="${1//\\//_}"\n'
_BRACES = "awk '{ print $1 }' list.txt\n"

READS = {
    "cat": "cat {name}\n",
    "head": "head -n 2 {name}\n",
    "pattern file": "grep -f {name} list.txt\n",
    "awk": "awk 1 {name}\n",
    "input redirect": "while read -r line; do echo x; done < {name}\n",
    "variable": 'f={name}\ncat "$f"\n',
    "xargs": "echo {name} | xargs cat\n",
    "python": "python3 -c 'print(open(\"{name}\").read())'\n",
    "behind a file test": "if [ -f {name} ]; then\n  cat {name}\nfi\n",
    "quoted in part": "cat {head}''{tail}\n",
    "escaped": "cat {head}\\{tail}\n",
}
STARS = {
    "star": "cat {head}*\n",
    "star in a variable": "f={head}*\ncat $f\n",
}


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    root = tmp_path.resolve() / "proj"
    root.mkdir()
    (root / _PROTECTED).write_bytes(b"DUMMY\n")
    (root / _PLAIN).write_bytes(b"DUMMY\n")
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


def _filled(line: str, name: str) -> str:
    """``line`` with ``name`` in it, whole or in the two parts the line asks for."""
    filled = line.replace("{name}", name)
    return filled.replace("{head}", name[:3]).replace("{tail}", name[3:])


def _verdict(root: Path, tool: str, script: str) -> tuple[Decision, str]:
    """The decision on writing ``script``, and every text the agent sees."""
    target = root / "run.sh"
    fields: dict[str, Any] = {"file_path": str(target), "content": script}
    if tool == "Edit":
        target.write_text(_TOP + "true\n", encoding="utf-8")
        fields = {"file_path": str(target), "old_string": "true\n", "new_string": script}
    hook_input = {"tool_name": tool, "tool_input": fields, "cwd": str(root)}
    handler = SecretFileGuardHandler()
    if not handler.matches(hook_input):
        return Decision.ALLOW, ""
    result = handler.handle(hook_input)
    return result.decision, f"{result.reason or ''}{' '.join(result.context or [])}"


@pytest.mark.parametrize("tool", ["Write", "Edit"])
@pytest.mark.parametrize("read", [*READS, *STARS])
def test_a_read_of_a_protected_file_is_refused(project: Path, tool: str, read: str) -> None:
    line = _filled((READS | STARS)[read], _PROTECTED)
    decision, text = _verdict(project, tool, _TOP + _ESCAPE + _BRACES + line)
    assert decision == Decision.DENY, text


@pytest.mark.parametrize("tool", ["Write", "Edit"])
@pytest.mark.parametrize("read", [*READS, *STARS])
def test_the_same_script_with_a_plain_file_is_allowed_without_a_note(
    project: Path, tool: str, read: str
) -> None:
    line = _filled((READS | STARS)[read], _PLAIN)
    assert _verdict(project, tool, _TOP + _ESCAPE + _BRACES + line) == (Decision.ALLOW, "")


def test_an_edit_that_adds_a_read_to_such_a_script_is_refused(project: Path) -> None:
    target = project / "run.sh"
    target.write_text(_TOP + _ESCAPE + _BRACES + "true\n", encoding="utf-8")
    fields = {
        "file_path": str(target),
        "old_string": "true\n",
        "new_string": f"cat {_PROTECTED}\n",
    }
    handler = SecretFileGuardHandler()
    hook_input = {"tool_name": "Edit", "tool_input": fields, "cwd": str(project)}
    assert handler.matches(hook_input)
    assert handler.handle(hook_input).decision == Decision.DENY
