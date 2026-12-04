"""A cd the guard cannot place is judged by what follows it, not denied alone (GitHub #406).

`echo "$(cd d/repo-a && pwd)"` and `for r in a b; do (cd d/$r && pwd); done` named
no protected path yet were denied as "could not be worked out" once the project's
link scan could not finish (a large project), while the same literal cd as a plain
statement was allowed. The cd operand and a bare command name are not paths the
shell reads; any other relative word after the move still is.

Synthetic fixtures only: the protected file is a dummy whose name is assembled
so this file never spells one.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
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

ALLOWED = [
    'echo "$(cd fx/repo-a && pwd)"',
    "x=$(cd fx/repo-a && pwd); echo $x",
    "cd fx/repo-a && pwd",
    "for r in $LIST; do (cd fx/$r && pwd); done",
    "for r in $LIST; do cd fx/$r && pwd; done",
    "cd fx/$R && pwd",
]

# The words of a loop's list are what `$r` later names, so they are judged as paths:
# allowed while the link scan is complete, named in a denial once it is not.
LOOP_LISTS = [
    "for r in repo-a repo-b; do (cd fx/$r && pwd); done",
    "for r in repo-a repo-b; do cd fx/$r && pwd; done",
]

DENIED = [
    f"for r in repo-a repo-b; do (cd fx/$r && cat {_PROTECTED}); done",
    f"for r in repo-a repo-b; do (cd fx/$r && cat ../{_PROTECTED}); done",
    f'echo "$(cd fx/repo-a && cat {_PROTECTED})"',
    f'echo "$(cd fx/repo-a && cat ../{_PROTECTED})"',
    f"cd fx/$R && cat {_PROTECTED}",
    f"cd fx/$R && cat ../*/{_PROTECTED}",
    "cd fx/$R && cat *",
    "cd fx/$R && cat ./*",
    "cd fx/$R && cat dl/*",
    "cd fx/$R && cat dl/" + _PROTECTED,
    "cd fx/repo-a && cat ../dl/" + _PROTECTED,
    "cd fx/$R && cat $(echo dl)/" + _PROTECTED,
    "for r in dl; do (cd fx/$r && cat " + _PROTECTED + "); done",
    "cd fx/repo-a; cat ../dl/" + _PROTECTED,
]

# Words that read nothing protected while the link scan is complete, but that the
# guard cannot place once it is not: only the unfinished scan denies them.
DENIED_UNSCANNED = [
    "cd fx/$R && cat dl",
    "cd fx/$R && cat repo-a",
    "cd fx/$R && source repo-a",
    "cd fx/$R && pwd; cat fx",
    "cd fx/$R && cat fx/repo-a; cd fx/repo-a",
]


@dataclass(frozen=True)
class Project:
    root: Path


@pytest.fixture()
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Project]:
    base = tmp_path.resolve()
    root = base / "proj"
    (root / "fx" / "repo-a").mkdir(parents=True)
    (root / "fx" / "repo-b").mkdir()
    (root / _PROTECTED).write_bytes(b"DUMMY\n")
    outside = base / "outside"
    outside.mkdir()
    (outside / _PROTECTED).write_bytes(b"DUMMY\n")
    (root / "fx" / "dl").symlink_to(outside)
    monkeypatch.chdir("/")
    protected_file_index.reset_index_cache()
    link_index.reset_link_indexes()
    with (
        patch.object(guard_module, "resolve_project_root", return_value=str(root)),
        patch.object(sfm, "resolve_project_root", return_value=str(root)),
        patch.object(path_exclusion, "resolve_project_root", return_value=str(root)),
    ):
        index_project(root, SecretFileGuardHandler()._patterns())
        link_index.prewarm(str(root))
        link_index.wait_for_link_index(60.0)
        yield Project(root=root)
    link_index.reset_link_indexes()
    protected_file_index.reset_index_cache()


@pytest.fixture(params=["scanned", "unscanned"])
def scanned_or_not(
    request: pytest.FixtureRequest, project: Project, monkeypatch: pytest.MonkeyPatch
) -> Project:
    """The project with its link scan finished, then with one that stops early (a large project)."""
    if request.param == "unscanned":
        monkeypatch.setattr(sfm, "_scan_from_index", lambda _root: None)
        monkeypatch.setattr(sfm, "LINK_SCAN_DIRECTORY_CAP", 1)
    return project


def _denial(project: Project, command: str) -> str | None:
    """The deny reason for ``command``, or None when the guard lets it through."""
    handler = SecretFileGuardHandler()
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(project.root),
    }
    if not handler.matches(hook_input):
        return None
    result = handler.handle(hook_input)
    return result.reason if result.decision is Decision.DENY else None


def _decision(project: Project, command: str) -> Decision:
    return Decision.ALLOW if _denial(project, command) is None else Decision.DENY


@pytest.mark.parametrize("command", ALLOWED)
def test_a_cd_that_reaches_no_protected_path_is_allowed(
    scanned_or_not: Project, command: str
) -> None:
    assert _denial(scanned_or_not, command) is None


@pytest.mark.parametrize("command", LOOP_LISTS)
def test_a_loop_list_is_allowed_while_the_link_scan_is_complete(
    project: Project, command: str
) -> None:
    assert _denial(project, command) is None


@pytest.mark.parametrize("command", LOOP_LISTS)
def test_a_loop_list_word_is_named_when_the_link_scan_is_not_complete(
    unscanned: Project, command: str
) -> None:
    reason = _denial(unscanned, command)
    assert reason is not None
    assert "`repo-a`" in reason


@pytest.mark.parametrize("command", DENIED)
def test_a_read_after_any_cd_is_still_denied(scanned_or_not: Project, command: str) -> None:
    assert _decision(scanned_or_not, command) is Decision.DENY


@pytest.fixture()
def unscanned(project: Project, monkeypatch: pytest.MonkeyPatch) -> Project:
    monkeypatch.setattr(sfm, "_scan_from_index", lambda _root: None)
    monkeypatch.setattr(sfm, "LINK_SCAN_DIRECTORY_CAP", 1)
    return project


@pytest.mark.parametrize("command", DENIED_UNSCANNED)
def test_a_relative_word_read_after_an_unplaced_cd_is_denied(
    unscanned: Project, command: str
) -> None:
    assert _decision(unscanned, command) is Decision.DENY


def test_an_unplaced_word_is_named_in_the_denial(unscanned: Project) -> None:
    project = unscanned
    handler = SecretFileGuardHandler()
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": "cd fx/$R && cat repo-a"},
        "cwd": str(project.root),
    }
    assert handler.matches(hook_input)
    reason = handler.handle(hook_input).reason
    assert "`repo-a`" in reason
    assert "could not place" in reason
    assert "could not be worked out" not in reason
