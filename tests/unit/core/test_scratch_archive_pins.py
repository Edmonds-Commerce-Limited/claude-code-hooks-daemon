"""Pins an archived worktree's commits hold are dropped with its archive (issue #608).

Real repositories: refs under ``refs/scratch-archive/<id>/`` for two archives.
"""

from __future__ import annotations

from pathlib import Path

from claude_code_hooks_daemon.core.scratch_archive_pins import PIN_PREFIX, drop_archive_pins
from tests.support.scratch_tree import build_git_project, git


def _refs(project: Path) -> list[str]:
    return git(project, "for-each-ref", "--format=%(refname)", PIN_PREFIX).splitlines()


def test_only_the_named_archives_pins_are_deleted(tmp_path: Path) -> None:
    project = build_git_project(tmp_path).project
    head = git(project, "rev-parse", "HEAD")
    for ref in ("a1/head", "a1/index", "a1/worktree/worktree/x", "a2/head"):
        git(project, "update-ref", f"{PIN_PREFIX}{ref}", head)
    assert drop_archive_pins(project, "a1") == ""
    assert _refs(project) == [f"{PIN_PREFIX}a2/head"]


def test_an_archive_with_no_pins_is_fine(tmp_path: Path) -> None:
    project = build_git_project(tmp_path).project
    assert drop_archive_pins(project, "none") == ""


def test_a_failure_is_reported_not_raised(tmp_path: Path) -> None:
    (tmp_path / "plain").mkdir()
    assert "not dropped" in drop_archive_pins(tmp_path / "plain", "a1")
