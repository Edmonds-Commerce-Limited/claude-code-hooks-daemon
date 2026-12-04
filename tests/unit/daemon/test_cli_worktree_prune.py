"""``hooks-daemon worktree-prune``: the safe route the prune guard names (Plan 00646 Task 1.3)."""

from __future__ import annotations

import argparse
import shutil
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.worktree_side import mark_origin
from claude_code_hooks_daemon.daemon.cli import build_parser, cmd_worktree_prune

FOREIGN_ROOT = "/nonexistent-root"


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True
    ).stdout


@pytest.fixture
def main_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "main"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    (repo / "f.txt").write_text("x")
    _git(repo, "add", "f.txt")
    _git(repo, "commit", "-q", "-m", "init")
    return repo


def _add(repo: Path, name: str) -> Path:
    path = repo / "wts" / name
    _git(repo, "worktree", "add", "-q", "-b", name, str(path))
    return path


def _foreign(repo: Path, name: str) -> Path:
    wt = _add(repo, name)
    (wt / ".git").write_text(f"gitdir: {FOREIGN_ROOT}/.git/worktrees/{name}\n")
    recorded = Path(f"{FOREIGN_ROOT}/wts/{name}")
    (repo / ".git" / "worktrees" / name / "gitdir").write_text(f"{recorded}/.git\n")
    return recorded


def _run(repo: Path) -> argparse.Namespace:
    return argparse.Namespace(project_root=str(repo))


def test_spares_the_foreign_record_and_prunes_the_truly_gone_one(
    main_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    foreign = _foreign(main_repo, "wt-foreign")
    gone = _add(main_repo, "wt-gone")
    mark_origin(gone, main_repo)
    shutil.rmtree(gone)
    assert cmd_worktree_prune(_run(main_repo)) == 0
    out = capsys.readouterr().out
    assert f"spared: {foreign}" in out
    assert f"pruned: {gone}" in out
    listing = _git(main_repo, "worktree", "list", "--porcelain")
    assert str(foreign) in listing
    assert str(gone) not in listing


def test_nothing_to_prune_is_success(main_repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _add(main_repo, "wt-live")
    assert cmd_worktree_prune(_run(main_repo)) == 0
    assert "nothing to prune" in capsys.readouterr().out


def test_a_problem_exits_non_zero_and_is_printed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cmd_worktree_prune(_run(tmp_path / "not-a-repo")) == 1
    captured = capsys.readouterr()
    assert "not pruned" in captured.err


def test_the_subcommand_is_registered() -> None:
    parsed = build_parser().parse_args(["worktree-prune"])
    assert parsed.func is cmd_worktree_prune
