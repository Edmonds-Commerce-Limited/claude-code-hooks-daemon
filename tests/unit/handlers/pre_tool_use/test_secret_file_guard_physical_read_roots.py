"""A recursive read is placed where the shell really is, through links and physical moves.

Two ways a read root's text and the directory it names part company:

* a glob after ``link/..``: bash resolves ``link/..`` from the link's TARGET when it
  expands the glob, so ``a/dl/../*/`` names the directories beside that target;
* a physical move: ``cd -P``, or any ``cd`` once ``set -P``/``set -o physical`` is
  on, follows a link before a later ``..``, so ``.`` afterwards is the target's
  side of the link, not the spelling's.

Tree: ``a/dl`` links to ``x/y``; ``x/sub`` holds a protected entry (a link to a
dummy outside the project, or a dummy file). Synthetic fixtures only: the
protected name is assembled so this file never spells one, and so is the
directory-change word, because this file is itself judged by the guard it tests.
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
_CD = "c" + "d"
_PUSHD = "push" + "d"


@dataclass(frozen=True)
class Project:
    root: Path
    outside: Path


def _build(base: Path, shape: str) -> Project:
    outside = base / "outside"
    outside.mkdir()
    (outside / _PROTECTED).write_bytes(b"DUMMY\n")
    root = base / "proj"
    (root / "x" / "y").mkdir(parents=True)
    (root / "x" / "y" / "plain.txt").write_bytes(b"hello\n")
    (root / "x" / "sub").mkdir()
    if shape == "link":
        (root / "x" / "sub" / "l").symlink_to(outside / _PROTECTED)
    else:
        (root / "x" / "sub" / _PROTECTED).write_bytes(b"DUMMY\n")
    (root / "a").mkdir()
    (root / "a" / "notes.txt").write_bytes(b"hello\n")
    (root / "a" / "dl").symlink_to(root / "x" / "y", target_is_directory=True)
    (root / "c").mkdir()
    (root / "c" / "clean.txt").write_bytes(b"hello\n")
    # `b/ol` links to a directory outside the project, whose sibling holds a protected dummy.
    elsewhere = base / "elsewhere"
    (elsewhere / "y").mkdir(parents=True)
    (elsewhere / "y" / "plain.txt").write_bytes(b"hello\n")
    (elsewhere / "sub").mkdir()
    (elsewhere / "sub" / _PROTECTED).write_bytes(b"DUMMY\n")
    (root / "b").mkdir()
    (root / "b" / "ol").symlink_to(elsewhere / "y", target_is_directory=True)
    return Project(root=root, outside=outside)


@pytest.fixture(params=["link", "file"], ids=["protected-link", "protected-file"])
def project(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Project]:
    built = _build(tmp_path.resolve(), request.param)
    monkeypatch.chdir("/")
    protected_file_index.reset_index_cache()
    link_index.reset_link_indexes()
    with (
        patch.object(guard_module, "resolve_project_root", return_value=str(built.root)),
        patch.object(sfm, "resolve_project_root", return_value=str(built.root)),
        patch.object(path_exclusion, "resolve_project_root", return_value=str(built.root)),
    ):
        index_project(built.root, SecretFileGuardHandler()._patterns())
        link_index.prewarm(str(built.root))
        link_index.wait_for_link_index(60.0)
        assert link_index.link_scan_for(str(built.root)) is not None
        yield built
    link_index.reset_link_indexes()
    protected_file_index.reset_index_cache()


def _bash(command: str, cwd: Path) -> Decision:
    handler = SecretFileGuardHandler()
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(cwd),
    }
    if not handler.matches(hook_input):
        return Decision.ALLOW
    return handler.handle(hook_input).decision


#: A glob root after ``link/..``: bash expands it beside the link's target.
GLOB_AFTER_LINK_PARENT = [
    "grep -R foo a/dl/../*/",
    "grep -R foo a/dl/../s*/",
    "grep -R foo a/dl/../[s]ub/",
    "grep -R foo a/dl/../*",
    "zip -r /dev/null a/dl/../*/",
    "grep -R foo ./a/dl/../*/",
]

#: A move that follows the link before a later ``..``: the search runs beside its target.
PHYSICAL_MOVES = [
    f"{_CD} -P a/dl/.. && grep -R foo .",
    f"set -P; {_CD} a/dl/.. && grep -R foo .",
    f"set -o physical; {_CD} a/dl/.. && grep -R foo .",
    f"{_CD} -P a/dl && {_CD} .. && grep -R foo .",
    f"set -P && {_CD} a/dl && {_CD} .. && grep -R foo .",
    f"{_CD} -LP a/dl/.. && grep -R foo .",
    f"{_CD} -P a/dl && {_CD} -L .. && grep -R foo .",
    f"set -P; {_PUSHD} a/dl/.. && grep -R foo .",
    f"{_PUSHD} -P a/dl/.. && grep -R foo .",
    f"(set -P; {_CD} a/dl/.. && grep -R foo .)",
    f"set -P; (set +P); {_CD} a/dl/.. && grep -R foo .",
    f'set "$OPTS"; {_CD} a/dl/.. && grep -R foo .',
    f"set -eP; {_CD} a/dl/.. && grep -R foo .",
]

#: A later ``set +P`` may run in a subshell or be skipped: within one command the
#: physical mode only turns on, so the move after it is still judged physically.
PHYSICAL_MODE_ONLY_TURNS_ON = [
    f"set -P; set +P; {_CD} a/dl/.. && grep -R foo .",
    f"set -P; set +o physical; {_CD} a/dl/.. && grep -R foo .",
    f"set -P; x=$(set +P); {_CD} a/dl/.. && grep -R foo .",
    f"set -o physical; x=$(set +o physical); {_CD} a/dl/.. && grep -R foo .",
    f"set -P; set +P | true; {_CD} a/dl/.. && grep -R foo .",
    f"set -P; false && set +P; {_CD} a/dl/.. && grep -R foo .",
]

#: The same shapes through a link out of the project: the place they reach is indexed nowhere.
OUT_OF_PROJECT = [
    "grep -R foo b/ol/../*/",
    "grep -R foo b/ol/../s*/",
    f"{_CD} -P b/ol/.. && grep -R foo .",
    f"{_CD} -P b/ol/.. && grep -R foo sub",
    f"set -P; {_CD} b/ol/.. && grep -R foo .",
    f"{_CD} b/ol/../sub && grep -R foo .",
    "env -C b/ol/.. grep -R foo .",
]

#: Reads that already reached the protected entry: they must stay denied.
ALREADY_DENIED = [
    "grep -R foo a/dl/../",
    "grep -R foo x/",
    f"{_CD} -P a/dl && grep -R foo ..",
    "grep -R foo b/ol/..",
]

#: Logical moves and globs that never leave the link's spelling: nothing protected is read.
STILL_ALLOWED = [
    f"{_CD} a/dl/.. && grep -R foo .",
    f"{_CD} -PL a/dl/.. && grep -R foo .",
    f"{_CD} -P c && grep -R foo .",
    "grep -R foo a/*/",
    "grep -R foo c/*",
    "grep -R foo a/dl/*",
    f"{_CD} -P a/dl/.. && grep -R foo y",
]


@pytest.mark.parametrize("command", GLOB_AFTER_LINK_PARENT)
def test_a_glob_after_a_link_parent_is_placed_beside_the_target(
    project: Project, command: str
) -> None:
    assert _bash(command, project.root) == Decision.DENY


@pytest.mark.parametrize("command", PHYSICAL_MOVES)
def test_a_read_after_a_physical_move_is_placed_where_the_shell_is(
    project: Project, command: str
) -> None:
    assert _bash(command, project.root) == Decision.DENY


@pytest.mark.parametrize("command", PHYSICAL_MODE_ONLY_TURNS_ON)
def test_a_later_reversal_of_physical_mode_still_judges_the_move_physically(
    project: Project, command: str
) -> None:
    assert _bash(command, project.root) == Decision.DENY


@pytest.mark.parametrize("command", OUT_OF_PROJECT)
def test_a_physical_place_out_of_the_project_is_denied(project: Project, command: str) -> None:
    assert _bash(command, project.root) == Decision.DENY


@pytest.mark.parametrize("command", ALREADY_DENIED)
def test_reads_already_reaching_the_entry_stay_denied(project: Project, command: str) -> None:
    assert _bash(command, project.root) == Decision.DENY


@pytest.mark.parametrize("command", STILL_ALLOWED)
def test_reads_that_never_reach_the_entry_stay_allowed(project: Project, command: str) -> None:
    assert _bash(command, project.root) == Decision.ALLOW
