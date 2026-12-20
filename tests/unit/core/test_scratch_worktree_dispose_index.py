"""A nested repository whose only copy of some work is its index is never disposed (GitHub #874).

``git fsck --unreachable`` treats the index as a reachability root, so a staged-only blob
is never reported unreachable: the landed-store proof alone would release a store whose
staged content exists nowhere else. These pin that the entry is kept in each shape.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.scratch_session import ensure_session_dir
from claude_code_hooks_daemon.core.scratch_worktree_dispose import (
    DisposeResult,
    dispose_worktree_scratch,
)
from tests.support.scratch_tree import GitProject, build_git_project, git

_SESSION_ID = "aaaaaaaa11112222"
_ELSEWHERE: Mapping[int, Path] = {1: Path("/elsewhere")}
_UNIQUE = "staged work that exists nowhere else\n"


@pytest.fixture
def gp(tmp_path: Path) -> GitProject:
    gp = build_git_project(tmp_path)
    (gp.project / ".claude" / "hooks-daemon").mkdir(parents=True)
    return gp


@pytest.fixture
def worktree(gp: GitProject) -> Path:
    path = gp.tree.base / "wt-done"
    git(gp.project, "worktree", "add", "-q", "-b", "topic", str(path))
    return path


def _session(worktree: Path) -> Path:
    return ensure_session_dir(
        worktree / "untracked" / "scratch",
        _SESSION_ID,
        now=datetime(2026, 12, 1, tzinfo=UTC),
        checkout=str(worktree),
        branch="topic",
    ).path


def _dispose(gp: GitProject, worktree: Path) -> DisposeResult:
    return dispose_worktree_scratch(gp.project, worktree, process_cwds=lambda: _ELSEWHERE)


def _staged_blobs(repo: Path) -> list[str]:
    listing = git(repo, "ls-files", "--stage")
    return [line.split()[1] for line in listing.splitlines() if line]


class TestAStagedOnlyBlobKeepsItsRepository:
    def test_a_related_clone_with_a_staged_change_and_a_clean_work_tree_is_kept(
        self, gp: GitProject, worktree: Path
    ) -> None:
        clone = _session(worktree) / "clone"
        git(gp.project, "clone", "-q", "--no-local", str(gp.project), str(clone))
        tracked = next(p for p in sorted(clone.iterdir()) if p.is_file())
        original = tracked.read_bytes()
        tracked.write_text(_UNIQUE)
        git(clone, "add", tracked.name)
        tracked.write_bytes(original)
        result = _dispose(gp, worktree)
        assert clone.exists()
        assert result.refused

    def test_an_empty_standalone_repository_whose_index_alone_holds_a_file_is_kept(
        self, gp: GitProject, worktree: Path
    ) -> None:
        repo = _session(worktree) / "notes"
        repo.mkdir()
        git(repo, "init", "-q")
        draft = repo / "draft.md"
        draft.write_text(_UNIQUE)
        git(repo, "add", "draft.md")
        draft.unlink()
        blobs = _staged_blobs(repo)
        result = _dispose(gp, worktree)
        assert repo.exists()
        assert blobs == _staged_blobs(repo)
        assert result.refused

    def test_a_standalone_repository_whose_work_tree_holds_only_project_content_is_kept(
        self, gp: GitProject, worktree: Path
    ) -> None:
        """The work-tree file is covered by the project; the staged blob is the only copy."""
        known = next(p for p in sorted(gp.project.iterdir()) if p.is_file())
        repo = _session(worktree) / "notes"
        repo.mkdir()
        git(repo, "init", "-q")
        draft = repo / known.name
        draft.write_text(_UNIQUE)
        git(repo, "add", known.name)
        draft.write_bytes(known.read_bytes())
        blobs = _staged_blobs(repo)
        result = _dispose(gp, worktree)
        assert repo.exists()
        assert blobs == _staged_blobs(repo)
        assert result.refused
