"""An edit of a script that only its first line makes one is judged like a write of it."""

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
_PLAIN = "notes.txt"
_TOP = "#!/usr/bin/env bash\nset -euo pipefail\n"
_NOTE = "could NOT fully judge"

READS = {
    "cat": "cat {name}\n",
    "input redirect": "while read -r line; do echo x; done < {name}\n",
    "behind a file test": "if [ -f {name} ]; then\n  cat {name}\nfi\n",
    "quoted in part": "cat {head}''{tail}\n",
    "variable": 'f={name}\ncat "$f"\n',
    "compared as a whole name": 'if [[ "$1" == {name} ]]; then\n  echo x\nfi\n',
    "star": "cat {head}*\n",
    "star in a variable": "f={head}*\ncat $f\n",
}
#: Each names the protected file and reads nothing from it.
HARMLESS = {
    "only a file test": "if [ -f {name} ]; then\n  echo there\nfi\n",
    "the text of a search": "grep -n '{name}' list.txt\n",
    "compared as an ending": 'if [[ "$1" == *{name} ]]; then\n  echo x\nfi\n',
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


def _edit(root: Path, before: str, old: str, new: str, name: str = "run") -> dict[str, Any]:
    target = root / name
    target.write_text(before, encoding="utf-8")
    fields = {"file_path": str(target), "old_string": old, "new_string": new}
    return {"tool_name": "Edit", "tool_input": fields, "cwd": str(root)}


def _verdict(hook_input: dict[str, Any]) -> tuple[Decision, str]:
    """The decision on one call, and every text the agent sees."""
    handler = SecretFileGuardHandler()
    if not handler.matches(hook_input):
        return Decision.ALLOW, ""
    result = handler.handle(hook_input)
    return result.decision, f"{result.reason or ''}{' '.join(result.context or [])}"


def _write(root: Path, script: str, name: str) -> dict[str, Any]:
    fields = {"file_path": str(root / name), "content": script}
    return {"tool_name": "Write", "tool_input": fields, "cwd": str(root)}


def _calls(root: Path, top: str, line: str, name: str) -> dict[str, dict[str, Any]]:
    """The same script made in one go, and by an edit of the script without ``line``."""
    return {
        "Write": _write(root, top + line, name),
        "Edit": _edit(root, top + "true\n", "true\n", line, name),
    }


@pytest.mark.parametrize("tool", ["Write", "Edit"])
@pytest.mark.parametrize("name", ["run.sh", "run"])
@pytest.mark.parametrize("top", [_TOP, "#!/bin/sh\n"], ids=["bash", "sh"])
@pytest.mark.parametrize("read", READS)
class TestWithAndWithoutAnEnding:
    def test_a_read_of_a_protected_file_is_refused(
        self, project: Path, tool: str, name: str, top: str, read: str
    ) -> None:
        line = _filled(READS[read], _PROTECTED)
        decision, text = _verdict(_calls(project, top, line, name)[tool])
        assert decision == Decision.DENY, text

    def test_a_read_of_a_plain_file_is_allowed(
        self, project: Path, tool: str, name: str, top: str, read: str
    ) -> None:
        line = _filled(READS[read], _PLAIN)
        assert _verdict(_calls(project, top, line, name)[tool]) == (Decision.ALLOW, "")


@pytest.mark.parametrize(
    ("name", "before", "line"),
    [
        ("Makefile", "all:\n\ttrue\n", "\tcat {name}\n"),
        (".github/workflows/x.yml", "steps:\n  - run: true\n", "  - run: cat {name}\n"),
    ],
    ids=["makefile", "workflow"],
)
def test_an_edit_of_a_file_known_by_its_name_is_judged_as_before(
    project: Path, name: str, before: str, line: str
) -> None:
    old = before.splitlines(keepends=True)[-1]
    (project / name).parent.mkdir(parents=True, exist_ok=True)
    refused = _edit(project, before, old, _filled(line, _PROTECTED), name)
    assert _verdict(refused)[0] == Decision.DENY
    plain = _edit(project, before, old, _filled(line, _PLAIN), name)
    assert _verdict(plain) == (Decision.ALLOW, "")


def test_an_edit_that_puts_in_the_first_line_as_well_is_refused(project: Path) -> None:
    hook_input = _edit(project, "true\n", "true\n", f"{_TOP}cat {_PROTECTED}\n")
    assert _verdict(hook_input)[0] == Decision.DENY
    plain = _edit(project, "true\n", "true\n", f"{_TOP}cat {_PLAIN}\n")
    assert _verdict(plain) == (Decision.ALLOW, "")


@pytest.mark.parametrize("line", HARMLESS)
def test_an_edit_that_only_names_the_file_is_allowed(project: Path, line: str) -> None:
    text = _filled(HARMLESS[line], _PROTECTED)
    assert _verdict(_edit(project, _TOP + "true\n", "true\n", text)) == (Decision.ALLOW, "")


def test_an_edit_beside_a_read_that_stood_there_is_allowed(project: Path) -> None:
    before = f"{_TOP}cat {_PROTECTED}\ntrue\n"
    assert _verdict(_edit(project, before, "true\n", "echo done\n")) == (Decision.ALLOW, "")


def test_an_edit_that_takes_a_read_out_is_allowed(project: Path) -> None:
    line = f"cat {_PROTECTED}\n"
    assert _verdict(_edit(project, _TOP + line, line, "true\n")) == (Decision.ALLOW, "")


@pytest.mark.parametrize(
    ("before", "name"),
    [
        ("Some notes\ntrue\n", "run"),
        ("one.txt\ntrue\n", "files.lst"),
        ("#!/usr/bin/env ruby\ntrue\n", "run"),
        (_TOP + "true\n", "notes.txt"),
    ],
    ids=["no first line of a script", "a list", "another language", "a text by its ending"],
)
def test_a_file_that_is_no_shell_script_is_judged_as_before(
    project: Path, before: str, name: str
) -> None:
    hook_input = _edit(project, before, "true\n", f"cat {_PROTECTED}\n", name)
    assert _verdict(hook_input) == (Decision.ALLOW, "")


def test_an_edit_of_a_python_file_is_judged_as_before(project: Path) -> None:
    top = "#!/usr/bin/env python3\nimport re\n"
    line = _filled('PATTERN = "{head}*"\n', _PROTECTED)
    answers = _calls(project, top, line, "tool.py")
    assert _verdict(answers["Edit"]) == _verdict(answers["Write"]) == (Decision.ALLOW, "")


def test_an_edit_that_takes_the_shell_line_out_is_judged_like_a_write_of_what_is_left(
    project: Path,
) -> None:
    left = f"Some notes\ncat {_PROTECTED}\n"
    assert _verdict(_edit(project, _TOP + "true\n", _TOP + "true\n", left)) == (Decision.ALLOW, "")
    assert _verdict(_write(project, left, "run")) == (Decision.ALLOW, "")


def test_a_script_behind_a_link_that_leads_out_of_the_project_is_judged(project: Path) -> None:
    """The edit goes through the link, so the file it changes is the one that is asked."""
    (project / "run").symlink_to(project.parent / "elsewhere")
    hook_input = _edit(project, _TOP + "true\n", "true\n", f"cat {_PROTECTED}\n")
    assert _verdict(hook_input)[0] == Decision.DENY


def test_what_is_no_read_or_no_script_behind_such_a_link_is_allowed(project: Path) -> None:
    (project / "run").symlink_to(project.parent / "elsewhere")
    plain = _edit(project, _TOP + "true\n", "true\n", f"cat {_PLAIN}\n")
    assert _verdict(plain) == (Decision.ALLOW, "")
    notes = _edit(project, "Some notes\ntrue\n", "true\n", f"cat {_PROTECTED}\n")
    assert _verdict(notes) == (Decision.ALLOW, "")


def test_a_link_to_a_file_with_a_protected_name_is_refused_for_that_name(project: Path) -> None:
    """The new text reads nothing: the file the edit changes is protected itself."""
    (project / "run").symlink_to(project.parent / _PROTECTED)
    hook_input = _edit(project, _TOP + "true\n", "true\n", "echo done\n")
    assert _verdict(hook_input)[0] == Decision.DENY


def test_a_file_that_cannot_be_read_keeps_the_answer(project: Path) -> None:
    fields = {
        "file_path": str(project / "run"),
        "old_string": "true\n",
        "new_string": f"cat {_PROTECTED}\n",
    }
    hook_input = {"tool_name": "Edit", "tool_input": fields, "cwd": str(project)}
    assert _verdict(hook_input) == (Decision.ALLOW, "")


def test_an_edit_that_cannot_be_read_in_full_is_judged_by_name(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def give_up(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("synthetic")

    monkeypatch.setattr(SecretFileGuardHandler, "_evaluate", give_up)
    refused = _edit(project, _TOP + "true\n", "true\n", f"cat {_PROTECTED}\n")
    assert _verdict(refused)[0] == Decision.DENY
    decision, text = _verdict(_edit(project, _TOP + "true\n", "true\n", f"cat {_PLAIN}\n"))
    assert decision == Decision.ALLOW
    assert _NOTE in text
