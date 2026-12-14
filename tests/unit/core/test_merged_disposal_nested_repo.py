"""A nested git repository among a merged worktree's leftovers is kept (issue #679)."""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import ScratchConfig
from claude_code_hooks_daemon.core import merged_worktree_disposal as disposal
from claude_code_hooks_daemon.core.merged_worktree_disposal import (
    dispose_leftovers,
    merged_leftovers_disposable,
)

#: The scratch these fixtures build is past the default 24h TTL two days on.
_SCRATCH = ScratchConfig()
_NOW = time.time() + 48 * 3600


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.fixture
def worktree(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / ".gitignore").write_text("untracked/\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "init")
    tree = tmp_path / "wt"
    _git(repo, "worktree", "add", "-q", "-b", "done", str(tree))
    return tree


def _nested_clone(worktree: Path, relative: str) -> Path:
    upstream = worktree.parent / "upstream.git"
    _git(worktree.parent, "init", "-q", "--bare", "-b", "main", str(upstream))
    clone = worktree / relative
    clone.parent.mkdir(parents=True)
    _git(clone.parent, "clone", "-q", str(upstream), clone.name)
    (clone / "work").write_text("unpushed")
    _git(clone, "add", ".")
    _git(clone, "commit", "-q", "-m", "only here")
    return clone


def _scratch(worktree: Path) -> None:
    (worktree / "untracked" / "scratch" / "out.txt").parent.mkdir(parents=True, exist_ok=True)
    (worktree / "untracked" / "scratch" / "out.txt").write_text("report")


_SCRATCH_BLOCKERS = ("untracked/scratch/",)


class TestNestedRepository:
    def test_plain_leftovers_stay_disposable(self, worktree: Path) -> None:
        _scratch(worktree)
        assert (
            merged_leftovers_disposable(worktree, _SCRATCH_BLOCKERS, scratch=_SCRATCH, now=_NOW)
            is True
        )

    def test_a_deep_nested_clone_is_not_disposable(self, worktree: Path) -> None:
        _nested_clone(worktree, "untracked/scratch/s-1/entry/clone")
        assert (
            merged_leftovers_disposable(worktree, _SCRATCH_BLOCKERS, scratch=_SCRATCH, now=_NOW)
            is False
        )

    def test_a_nested_bare_repository_is_not_disposable(self, worktree: Path) -> None:
        bare = worktree / "untracked" / "scratch" / "mirror.git"
        bare.parent.mkdir(parents=True)
        _git(worktree.parent, "init", "-q", "--bare", str(bare))
        assert (
            merged_leftovers_disposable(worktree, _SCRATCH_BLOCKERS, scratch=_SCRATCH, now=_NOW)
            is False
        )

    def test_dispose_keeps_the_clone_and_names_why(self, worktree: Path, tmp_path: Path) -> None:
        clone = _nested_clone(worktree, "untracked/scratch/repos/other")
        result = dispose_leftovers(
            worktree,
            events_path=tmp_path / "events.jsonl",
            regenerable=(),
            prove_merged=lambda _worktree: None,
            process_cwds=lambda: {1: Path("/")},
            scratch=_SCRATCH,
            now=_NOW,
        )
        assert result.deleted is False
        assert "git repository" in result.lines[0]
        assert (clone / ".git").exists()

    def test_a_walk_over_its_budget_counts_as_holding_one(
        self, worktree: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _scratch(worktree)
        for index in range(5):
            (worktree / "untracked" / "scratch" / f"f{index}").write_text("x")
        monkeypatch.setattr(disposal, "_REPO_WALK_BUDGET", 3)
        assert (
            merged_leftovers_disposable(worktree, _SCRATCH_BLOCKERS, scratch=_SCRATCH, now=_NOW)
            is False
        )
