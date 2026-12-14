"""An unmerged line another branch is built on is never removed by an automatic path.

A branch held by another BRANCH is not merged. Only the remote default (or an
integration line, judged against the default) proves a tip merged for the automatic
paths: the handed-over sweep, the bulk clean with the remote half, and the
post-merge cleanup.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_cleanup import clean_sweep, cleanup_after_merge
from claude_code_hooks_daemon.core.branch_hygiene_runner import sweep_handed_over


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _commit_on(repo: Path, name: str, base: str, message: str) -> None:
    tree = _git(repo, "rev-parse", f"{base}^{{tree}}")
    parent = _git(repo, "rev-parse", base)
    tip = _git(repo, "commit-tree", tree, "-p", parent, "-m", message)
    _git(repo, "update-ref", f"refs/heads/{name}", tip)
    _git(repo, "push", "-q", "origin", f"{name}:{name}")


@pytest.fixture
def world(tmp_path: Path) -> tuple[Path, Path, Path]:
    """(repo, bare origin, release worktree): release/x unmerged, fix/y built on it."""
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    root = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(origin), str(root))
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "config", "commit.gpgsign", "false")
    _git(root, "checkout", "-q", "-b", "main")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "push", "-q", "-u", "origin", "main")
    _git(root, "remote", "set-head", "origin", "main")
    _commit_on(root, "release/x", "main", "release work")
    _commit_on(root, "fix/y", "release/x", "fix on the release")
    _git(root, "fetch", "-q", "origin")
    tree = tmp_path / "wt-release"
    _git(root, "worktree", "add", "-q", str(tree), "release/x")
    (tree / "notes.txt").write_text("keep me")
    (tree / "untracked-dir").mkdir()
    (tree / "untracked-dir" / "data.txt").write_text("keep me too")
    return root, origin, tree


def _survives(root: Path, origin: Path, tree: Path) -> None:
    assert _git(root, "rev-parse", "--verify", "refs/heads/release/x")
    assert _git(origin, "rev-parse", "--verify", "refs/heads/release/x")
    assert (tree / "notes.txt").read_text() == "keep me"
    assert (tree / "untracked-dir" / "data.txt").read_text() == "keep me too"


@pytest.mark.parametrize("declared", [False, True])
class TestUnmergedLineSurvives:
    def _config(self, declared: bool) -> BranchesConfig:
        return BranchesConfig(integration_lines=["release/*"] if declared else [])

    def test_the_handed_over_sweep(self, world: tuple[Path, Path, Path], declared: bool) -> None:
        root, origin, tree = world
        sweep_handed_over(
            root,
            self._config(declared),
            lambda _repo: frozenset(),
            live_check=lambda _name, _tree: None,
        )
        _survives(root, origin, tree)

    def test_the_bulk_clean_with_the_remote(
        self, world: tuple[Path, Path, Path], declared: bool
    ) -> None:
        root, origin, tree = world
        clean_sweep(
            root,
            self._config(declared),
            dry_run=False,
            remote=True,
            live_check=lambda _name, _tree: None,
        )
        _survives(root, origin, tree)

    def test_the_cleanup_after_merge(self, world: tuple[Path, Path, Path], declared: bool) -> None:
        root, origin, tree = world
        cleanup_after_merge(
            root,
            ["release/x", "fix/y"],
            config=self._config(declared),
            target="main",
            mode="act",
            default="main",
            live_check=lambda _name, _tree: None,
        )
        _survives(root, origin, tree)
