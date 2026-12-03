"""Evacuation accepts a worktree whose scratch holds session directories (Plan 00646 Task 2.7, N691).

A session child's archive restores only into a session directory that already
exists in the main checkout, so evacuation first makes the same-named one there
(carrying the worktree session's manifest over), then archives each child
through the same gate and apply path as a root-level entry, then removes the
worktree's now manifest-only session directory. Every test runs on a real
repository, a real linked worktree, the real classification, archive store and
GNU tar, and proves the gap closed by restoring after the worktree is gone.
"""

from __future__ import annotations

import os
import shutil
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pytest
from tests.support.scratch_tree import build_git_project, git

from claude_code_hooks_daemon.core.scratch_session import (
    MANIFEST_NAME,
    ensure_session_dir,
    read_manifest,
)
from claude_code_hooks_daemon.core.scratch_verdict import KEEP_MARKER
from claude_code_hooks_daemon.daemon.cli import build_parser
from claude_code_hooks_daemon.daemon.worktree_evacuate import (
    EvacuateSeams,
    Evacuation,
    evacuate_scratch,
)

_DAY = 86400.0
_NAME = "agent-sessions"
_RELATIVE = f"untracked/worktrees/{_NAME}"
_SESSION = "s-20261121T000000Z-abcdefgh"
_SESSION_ID = "abcdefgh-1234-5678"


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Test Author")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@example.com")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Test Author")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@example.com")
    monkeypatch.setenv("HOME", str(tmp_path))


@pytest.fixture
def main(tmp_path: Path) -> Path:
    project = build_git_project(tmp_path).project
    (project / ".claude" / "hooks-daemon").mkdir(parents=True, exist_ok=True)
    git(project, "worktree", "add", "-q", "-b", _NAME, str(project / _RELATIVE))
    return project


def _scratch(main: Path) -> Path:
    return main / _RELATIVE / "untracked" / "scratch"


def _old(path: Path, content: bytes, now: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    for item in (path, *path.parents):
        os.utime(item, (now - 5 * _DAY, now - 5 * _DAY))
        if item.name == "scratch":
            break


def _manifest(main: Path, now: float) -> None:
    """A real manifest in the worktree's session directory."""
    ensure_session_dir(
        _scratch(main),
        _SESSION_ID,
        now=datetime.fromtimestamp(now - 6 * _DAY, UTC),
        checkout="the-worktree",
        branch=_NAME,
        name=_SESSION,
    )


@dataclass(frozen=True)
class _Target:
    name: str
    path: Path


def _evacuate(main: Path, now: float) -> Evacuation:
    return evacuate_scratch(
        main,
        _Target(_NAME, main / _RELATIVE),
        reap=True,
        seams=EvacuateSeams(
            confirm=lambda _relative, _gate: True,
            wall_clock=lambda: now,
            process_cwds=lambda: {1: Path("/elsewhere")},
        ),
    )


def _archive_ids(result: Evacuation) -> list[str]:
    ids = []
    for line in result.lines:
        if line.startswith("ARCHIVED"):
            ids.append(line.split(" archive ", 1)[1].split(";", 1)[0])
    return ids


def test_session_children_are_archived_and_restore_once_the_worktree_is_gone(
    main: Path,
) -> None:
    now = time.time() + 3 * _DAY
    _manifest(main, now)
    _old(_scratch(main) / _SESSION / "work" / "a.txt", b"alpha", now)

    result = _evacuate(main, now)

    assert result.evacuated, result.lines
    (archive_id,) = _archive_ids(result)
    assert not (_scratch(main) / _SESSION).exists()
    manifest = read_manifest(main / "untracked" / "scratch" / _SESSION)
    assert manifest is not None
    assert manifest.session_id == _SESSION_ID
    assert manifest.checkout == "the-worktree"

    shutil.rmtree(main / _RELATIVE)
    git(main, "worktree", "prune")
    args = build_parser().parse_args(["scratch-sweep", "restore", archive_id])
    args.project_root = main
    assert (
        args.func(
            args,
            wall_clock=time.time,
            process_cwds=lambda: {1: Path("/elsewhere")},
            confirm_apply=lambda _root, _notice: True,
        )
        == 0
    )
    restored = main / "untracked" / "scratch" / _SESSION / "work" / "a.txt"
    assert restored.read_bytes() == b"alpha"


def test_a_session_without_a_manifest_is_mirrored_and_removed(main: Path) -> None:
    now = time.time() + 3 * _DAY
    _old(_scratch(main) / _SESSION / "work" / "a.txt", b"alpha", now)

    result = _evacuate(main, now)

    assert result.evacuated, result.lines
    assert not (_scratch(main) / _SESSION).exists()
    assert (main / "untracked" / "scratch" / _SESSION / MANIFEST_NAME).is_file()


def test_root_entries_and_session_children_are_archived_together(main: Path) -> None:
    now = time.time() + 3 * _DAY
    _manifest(main, now)
    _old(_scratch(main) / _SESSION / "work" / "a.txt", b"alpha", now)
    _old(_scratch(main) / "loose" / "b.txt", b"beta", now)

    result = _evacuate(main, now)

    assert result.evacuated, result.lines
    assert len(_archive_ids(result)) == 2


def test_a_keep_marker_on_the_session_directory_keeps_the_worktree(main: Path) -> None:
    now = time.time() + 3 * _DAY
    _manifest(main, now)
    _old(_scratch(main) / _SESSION / "work" / "a.txt", b"alpha", now)
    (_scratch(main) / _SESSION / KEEP_MARKER).write_text("keep\n")

    result = _evacuate(main, now)

    assert not result.evacuated
    assert (_scratch(main) / _SESSION / "work" / "a.txt").is_file()
    assert not (main / "untracked" / "scratch-archive").exists()
    assert not (main / "untracked" / "scratch" / _SESSION).exists()


def test_a_keep_marker_on_an_empty_session_directory_keeps_it(main: Path) -> None:
    now = time.time() + 3 * _DAY
    _manifest(main, now)
    (_scratch(main) / _SESSION / KEEP_MARKER).write_text("keep\n")

    result = _evacuate(main, now)

    assert not result.evacuated
    assert (_scratch(main) / _SESSION / KEEP_MARKER).is_file()


def test_a_kept_child_keeps_the_whole_worktree_and_archives_nothing(main: Path) -> None:
    now = time.time() + 3 * _DAY
    _manifest(main, now)
    _old(_scratch(main) / _SESSION / "work" / "a.txt", b"alpha", now)
    _old(_scratch(main) / _SESSION / "held" / "b.txt", b"beta", now)
    (_scratch(main) / _SESSION / "held" / KEEP_MARKER).write_text("keep\n")

    result = _evacuate(main, now)

    assert not result.evacuated
    assert (_scratch(main) / _SESSION / "work" / "a.txt").is_file()
    assert not (main / "untracked" / "scratch-archive").exists()
    assert not (main / "untracked" / "scratch" / _SESSION).exists()


def test_a_session_named_link_is_still_refused(main: Path) -> None:
    now = time.time() + 3 * _DAY
    _scratch(main).mkdir(parents=True)
    (_scratch(main) / _SESSION).symlink_to("/elsewhere")

    result = _evacuate(main, now)

    assert not result.evacuated
    assert any(_SESSION in line for line in result.lines)
