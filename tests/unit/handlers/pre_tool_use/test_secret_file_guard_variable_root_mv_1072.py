"""Plan 00672 case 6 (GitHub #1072): a ``mv`` inside a variable-rooted directory.

``S=<literal>; W=$S/x/y; mv $W/a $W/b`` (and ``mv <src> <dst> && cat <dst>/log.txt``) is
denied with "Root that reached it: the filesystem root (the protected file is behind a
link below it)" when no protected file and no link exist anywhere. The root is a
placeholder for a read the guard could not place after the move; the deny claims a
match it never found. With no protected file in the project the command is ALLOWED
(at most with a not-judged warning naming the case). The inverse: the same project WITH
a real protected file still denies a literal read of it.

Fixtures live in ``tmp_path``: protected names are assembled at run time because this
file is itself judged by the guard.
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

_PROTECTED = "id_" + "rsa"
_ROOT_CLAIM = "the filesystem root"
_LINK_CLAIM = "behind a link below it"


def _tree(root: Path, *, protected: bool) -> None:
    """``scratch/fx/runs/log.txt`` and ``w/x/y/a/log.txt``; a protected entry only if asked."""
    (root / "scratch" / "fx" / "runs").mkdir(parents=True)
    (root / "scratch" / "fx" / "runs" / "log.txt").write_text("x\n")
    (root / "w" / "x" / "y" / "a").mkdir(parents=True)
    (root / "w" / "x" / "y" / "a" / "log.txt").write_text("x\n")
    if protected:
        (root / "w" / "x" / "y" / "keep").mkdir()
        (root / "w" / "x" / "y" / "keep" / _PROTECTED).write_bytes(b"DUMMY\n")


def _setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, protected: bool) -> Iterator[Path]:
    root = tmp_path.resolve() / "proj"
    root.mkdir()
    _tree(root, protected=protected)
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


@pytest.fixture
def clean_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A project holding no protected file and no link."""
    yield from _setup(tmp_path, monkeypatch, protected=False)


@pytest.fixture
def protected_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """The same project with a real protected entry under ``w/x/y/keep``."""
    yield from _setup(tmp_path, monkeypatch, protected=True)


def _said(command: str, root: Path) -> tuple[Decision, str]:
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


def _variable_rooted_mv(root: Path) -> str:
    """``S=<root>/w; W=$S/x/y; mv $W/a $W/b``: the reported shape with the root a literal."""
    return f"S={root}/w; W=$S/x/y; mv $W/a $W/b"


class TestAMvInsideAVariableRootedDirectory:
    def test_the_mv_alone_is_allowed(self, clean_project: Path) -> None:
        """Regression, PASS now: a lone mv is allowed; only the read after it is denied."""
        decision, said = _said(_variable_rooted_mv(clean_project), clean_project)
        assert decision == Decision.ALLOW, said

    def test_a_read_after_the_mv_is_allowed(self, clean_project: Path) -> None:
        """RED now: the deny names a root `/` and a link below it that do not exist."""
        command = f"{_variable_rooted_mv(clean_project)} && cat $W/b/log.txt"
        decision, said = _said(command, clean_project)
        assert decision == Decision.ALLOW, said

    def test_the_reported_relative_form_is_allowed(self, clean_project: Path) -> None:
        """RED now: `mv <dir> <dir> && cat <dir>/log.txt` with no link anywhere."""
        decision, said = _said(
            "mv scratch/fx/runs scratch/moved && cat scratch/moved/log.txt", clean_project
        )
        assert decision == Decision.ALLOW, said

    def test_a_recursive_read_after_the_mv_is_allowed(self, clean_project: Path) -> None:
        """RED now: `grep -r` and `du` after the mv gave the same deny."""
        decision, said = _said(
            "mv scratch/fx/runs scratch/moved && grep -r x scratch/moved", clean_project
        )
        assert decision == Decision.ALLOW, said

    @pytest.mark.parametrize(
        "command",
        [
            "mv scratch/fx/runs scratch/moved && cat scratch/moved/log.txt",
            "mv scratch/fx/runs scratch/moved && grep -r x scratch/moved",
        ],
        ids=["cat", "grep-r"],
    )
    def test_no_claim_of_a_root_link_or_protected_class_that_was_not_found(
        self, clean_project: Path, command: str
    ) -> None:
        """RED now: the message names a matched class and a link below `/` it never found."""
        _decision, said = _said(command, clean_project)
        assert _LINK_CLAIM not in said, said
        assert f"Root that reached it: `/` ({_LINK_CLAIM}" not in said, said
        assert "Matched protected-path class" not in said, said


class TestARealProtectedFileIsStillDenied:
    """Inverse safety, PASS now: a literal protected path is denied in the same shape."""

    def test_a_literal_read_beside_the_mv_is_denied(self, protected_project: Path) -> None:
        command = (
            f"{_variable_rooted_mv(protected_project)}; "
            f"cat {protected_project}/w/x/y/keep/{_PROTECTED}"
        )
        decision, said = _said(command, protected_project)
        assert decision == Decision.DENY, said
        assert _PROTECTED in said or "Matched protected-path class" in said, said

    def test_a_literal_read_alone_is_denied(self, protected_project: Path) -> None:
        decision, said = _said(f"cat w/x/y/keep/{_PROTECTED}", protected_project)
        assert decision == Decision.DENY, said

    def test_a_recursive_read_of_the_directory_holding_it_is_denied(
        self, protected_project: Path
    ) -> None:
        decision, said = _said("grep -r x w/x/y", protected_project)
        assert decision == Decision.DENY, said
