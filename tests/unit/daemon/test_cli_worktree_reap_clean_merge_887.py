"""A clean merge of two merged commits keeps no detached worktree (GitHub #887).

Such a merge has the tree git makes of its parents by itself, so it can be made again and
holds no work of its own. A merge with a resolved conflict or a hand edit is work.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.support.done_worktree import (
    NAME,
    add_done_worktree,
    git,
    git_environment,
    line_for,
    make_repo,
    run_reap,
    write,
)

pytestmark = pytest.mark.usefixtures("default_branch_is_main")

_FORMS = pytest.mark.parametrize("whole", [True, False], ids=["whole", "plain"])
_HEADS = pytest.mark.parametrize("detached", [False, True], ids=["branch", "detached"])


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    git_environment(monkeypatch, tmp_path)


def _commit(path: Path, name: str, text: str = "text\n") -> str:
    write(path / name, text)
    git(path, "add", name)
    git(path, "commit", "-m", f"Write {name}")
    return git(path, "rev-parse", "HEAD").strip()


def _merged_sides(tmp_path: Path) -> tuple[Path, Path, str]:
    """A worktree on a landed commit, and a second landed commit beside it, both on main."""
    repo = make_repo(tmp_path)
    fork = git(repo, "rev-parse", "main").strip()
    git(repo, "checkout", "--quiet", "-b", "other", fork)
    other = _commit(repo, "other.txt")
    git(repo, "checkout", "--quiet", "main")
    path = add_done_worktree(repo)
    git(repo, "merge", "--quiet", "--no-ff", "-m", "Merge other", other)
    git(repo, "push", "--quiet", "origin", "main")
    git(repo, "branch", "-D", "other")
    return repo, path, other


def _detach(repo: Path, path: Path) -> None:
    git(path, "checkout", "--quiet", "--detach")
    git(repo, "branch", "-D", NAME)


def _verdict(repo: Path, whole: bool, capsys: pytest.CaptureFixture[str]) -> str:
    capsys.readouterr()
    run_reap(repo, base_branch="main", whole=whole, only=[NAME])
    return capsys.readouterr().out


@_FORMS
@pytest.mark.parametrize("empties", [0, 1])
def test_a_clean_merge_of_landed_commits_is_reaped(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], whole: bool, empties: int
) -> None:
    repo, path, other = _merged_sides(tmp_path)
    git(path, "merge", "--quiet", "--no-ff", "-m", "Bring in main", other)
    for _ in range(empties):
        git(path, "commit", "--allow-empty", "-m", "park")
    tip = git(path, "rev-parse", "HEAD").strip()
    _detach(repo, path)
    out = _verdict(repo, whole, capsys)
    assert not path.exists(), out
    if whole:
        assert "is a clean merge of" in line_for(out)
        assert tip in git(repo, "for-each-ref", "--format=%(objectname)", "refs/reaped")


@_FORMS
def test_a_checked_out_branch_at_a_clean_merge_is_left_to_the_delete_decision(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], whole: bool
) -> None:
    repo, path, other = _merged_sides(tmp_path)
    git(path, "merge", "--quiet", "--no-ff", "-m", "Bring in main", other)
    out = _verdict(repo, whole, capsys)
    assert path.is_dir(), out
    assert "KEEP" in line_for(out), out


@_FORMS
@_HEADS
def test_a_merge_with_an_edit_of_its_own_keeps_the_worktree(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], whole: bool, detached: bool
) -> None:
    repo, path, other = _merged_sides(tmp_path)
    git(path, "merge", "--quiet", "--no-ff", "--no-commit", other)
    _commit(path, "extra.txt")
    if detached:
        _detach(repo, path)
    out = _verdict(repo, whole, capsys)
    assert path.is_dir(), out
    assert "KEEP" in line_for(out), out


@_FORMS
@_HEADS
def test_a_clean_merge_of_an_unlanded_commit_keeps_the_worktree(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], whole: bool, detached: bool
) -> None:
    repo, path, other = _merged_sides(tmp_path)
    _commit(path, "late.txt")
    git(path, "merge", "--quiet", "--no-ff", "-m", "Bring in main", other)
    if detached:
        _detach(repo, path)
    out = _verdict(repo, whole, capsys)
    assert path.is_dir(), out
    assert "KEEP" in line_for(out), out
