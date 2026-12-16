"""A detached worktree whose tip a pushed declared line holds is reaped (owner ruling Q33).

Batch worktrees are usually detached: no branch name exists to ask the branch delete
decision about, so the landed proof must be asked of the tip itself. The same safety
rules apply as for a branch: an undeclared or ordinary holder, a line the remote has
moved past this clone's copy of, an unpushed tip and a dirty worktree keep it.
"""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.daemon.cli import cmd_worktree_reap

pytestmark = pytest.mark.usefixtures("default_branch_is_main")

_NAME = "batch-detached-1"
_LINE = "release/9.9"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture(autouse=True)
def _identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for key, value in (("NAME", "T"), ("EMAIL", "t@example.com")):
        monkeypatch.setenv(f"GIT_AUTHOR_{key}", value)
        monkeypatch.setenv(f"GIT_COMMITTER_{key}", value)
    monkeypatch.setenv("HOME", str(tmp_path))


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A clone whose detached worktree holds a commit pushed to a declared ``release/9.9``."""
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    root = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(remote), str(root))
    (root / ".gitignore").write_text(".claude/worktrees/\n.claude/hooks-daemon.yaml\n")
    _git(root, "add", ".gitignore")
    _git(root, "commit", "-q", "-m", "root")
    _git(root, "push", "-q", "-u", "origin", "main")
    _git(root, "remote", "set-head", "origin", "main")
    config = root / ".claude" / "hooks-daemon.yaml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text('branches:\n  integration_lines: ["release/*"]\n', encoding="utf-8")
    tree = root / ".claude" / "worktrees" / _NAME
    _git(root, "worktree", "add", "-q", "--detach", str(tree))
    (tree / "work.txt").write_text("work\n", encoding="utf-8")
    _git(tree, "add", "work.txt")
    _git(tree, "commit", "-q", "-m", "work")
    _git(root, "push", "-q", "origin", f"{_tip(root)}:refs/heads/{_LINE}")
    _git(root, "fetch", "-q", "origin")
    return root


def _tip(root: Path) -> str:
    return _git(root / ".claude" / "worktrees" / _NAME, "rev-parse", "HEAD")


def _reap(repo: Path, capsys: pytest.CaptureFixture[str]) -> str:
    args = argparse.Namespace(
        project_root=str(repo), base_branch="main", reap=False, only=[_NAME], reap_branches=False
    )
    cmd_worktree_reap(
        args, age_fn=lambda _p: 999_999.0, process_cwds_fn=lambda: {1: Path("/elsewhere")}
    )
    return capsys.readouterr().out


def test_a_detached_tip_held_by_a_pushed_declared_line_is_reapable(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = _reap(repo, capsys)
    assert "DRY-RUN" in out, out
    assert "KEEP" not in out, out


def test_a_detached_tip_held_only_by_an_undeclared_line_is_kept(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repo / ".claude" / "hooks-daemon.yaml").write_text("branches: {}\n", encoding="utf-8")
    assert "KEEP" in _reap(repo, capsys)


def test_a_detached_tip_held_only_by_an_ordinary_branch_is_kept(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _git(repo, "push", "-q", "origin", f"{_tip(repo)}:refs/heads/feat-holder")
    _git(repo, "push", "-q", "origin", "--delete", _LINE)
    _git(repo, "fetch", "-q", "--prune", "origin")
    assert "KEEP" in _reap(repo, capsys)


def test_a_detached_tip_whose_declared_line_moved_on_the_remote_is_kept(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    other = repo.parent / "other"
    _git(repo.parent, "clone", "-q", str(repo.parent / "remote.git"), str(other))
    _git(other, "config", "user.email", "t@example.com")
    _git(other, "config", "user.name", "t")
    _git(other, "checkout", "-q", "-B", _LINE, "origin/main")
    _git(other, "commit", "-q", "--allow-empty", "-m", "rewritten")
    _git(other, "push", "-q", "--force", "origin", _LINE)
    assert "KEEP" in _reap(repo, capsys)


def test_an_unpushed_detached_tip_is_kept(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    tree = repo / ".claude" / "worktrees" / _NAME
    (tree / "more.txt").write_text("more\n", encoding="utf-8")
    _git(tree, "add", "more.txt")
    _git(tree, "commit", "-q", "-m", "unpushed")
    assert "KEEP" in _reap(repo, capsys)


def test_a_detached_tip_held_by_a_declared_line_is_kept_when_its_reflog_holds_an_unheld_commit(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tree = repo / ".claude" / "worktrees" / _NAME
    tip = _tip(repo)
    (tree / "orphan.txt").write_text("orphan\n", encoding="utf-8")
    _git(tree, "add", "orphan.txt")
    _git(tree, "commit", "-q", "-m", "held by no ref")
    _git(tree, "checkout", "-q", "--detach", tip)
    assert _tip(repo) == tip
    assert "KEEP" in _reap(repo, capsys)


def test_a_detached_tip_held_only_by_a_tag_named_like_the_line_is_kept(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _git(repo, "push", "-q", "origin", f"{_tip(repo)}:refs/tags/{_LINE}")
    _git(repo, "push", "-q", "origin", "--delete", f"refs/heads/{_LINE}")
    _git(repo, "fetch", "-q", "--prune", "origin")
    assert "KEEP" in _reap(repo, capsys)


def test_a_detached_tip_held_only_by_a_local_line_branch_is_kept(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _git(repo, "branch", _LINE, _tip(repo))
    _git(repo, "push", "-q", "origin", "--delete", _LINE)
    _git(repo, "fetch", "-q", "--prune", "origin")
    assert "KEEP" in _reap(repo, capsys)


def test_a_dirty_detached_worktree_held_by_a_declared_line_is_kept(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repo / ".claude" / "worktrees" / _NAME / "scratch.txt").write_text("x\n", encoding="utf-8")
    assert "KEEP" in _reap(repo, capsys)
