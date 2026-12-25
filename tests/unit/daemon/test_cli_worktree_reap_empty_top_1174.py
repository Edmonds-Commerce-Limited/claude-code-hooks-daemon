"""An empty commit on top of merged work keeps no worktree, in either form (GitHub #1174)."""

from __future__ import annotations

import shutil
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
    worktree_of,
    write,
    write_config,
)

from claude_code_hooks_daemon.core.worktree_side import write_origin_marker

pytestmark = pytest.mark.usefixtures("default_branch_is_main")

_LINE = "release/9.9"
_FORMS = pytest.mark.parametrize("whole", [True, False], ids=["whole", "plain"])
_BASES = pytest.mark.parametrize("base", ["main", _LINE])
_HEADS = pytest.mark.parametrize("detached", [False, True], ids=["branch", "detached"])


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    git_environment(monkeypatch, tmp_path)


def _finished(tmp_path: Path, base: str) -> tuple[Path, Path]:
    """A worktree whose one commit is pushed on ``base``: the default or a declared line."""
    repo = make_repo(tmp_path)
    if base == "main":
        return repo, add_done_worktree(repo)
    write_config(repo, 'branches:\n  integration_lines: ["release/*"]\n')
    path = worktree_of(repo)
    git(repo, "worktree", "add", "-b", NAME, str(path))
    _commit(path, "work.txt")
    git(repo, "push", "--quiet", "origin", f"{NAME}:refs/heads/{base}")
    git(repo, "fetch", "--quiet", "origin")
    return repo, path


def _commit(path: Path, name: str) -> str:
    write(path / name, "text\n")
    git(path, "add", name)
    git(path, "commit", "-m", f"Add {name}")
    return git(path, "rev-parse", "HEAD").strip()


def _empty(path: Path, message: str = "park") -> str:
    git(path, "commit", "--allow-empty", "-m", message)
    return git(path, "rev-parse", "HEAD").strip()


def _detach(repo: Path, path: Path) -> None:
    git(path, "checkout", "--quiet", "--detach")
    git(repo, "branch", "-D", NAME)


def _verdict(repo: Path, base: str, whole: bool, capsys: pytest.CaptureFixture[str]) -> str:
    capsys.readouterr()
    run_reap(repo, base_branch=base, whole=whole, only=[NAME])
    return capsys.readouterr().out


@_FORMS
@_BASES
@_HEADS
@pytest.mark.parametrize("empties", [1, 3])
def test_a_finished_worktree_with_empty_commits_on_top_is_reaped(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    whole: bool,
    base: str,
    detached: bool,
    empties: int,
) -> None:
    repo, path = _finished(tmp_path, base)
    for number in range(empties):
        _empty(path, f"park {number}")
    if detached:
        _detach(repo, path)
    out = _verdict(repo, base, whole, capsys)
    assert not path.exists(), out
    assert git(repo, "branch", "--list", NAME).strip() == "", out


@_FORMS
@_BASES
@_HEADS
def test_a_commit_with_content_beneath_the_empty_one_keeps_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], whole: bool, base: str, detached: bool
) -> None:
    repo, path = _finished(tmp_path, base)
    _commit(path, "late.txt")
    _empty(path)
    if detached:
        _detach(repo, path)
    out = _verdict(repo, base, whole, capsys)
    assert path.is_dir(), out
    assert "KEEP" in line_for(out), out


@_FORMS
@_HEADS
def test_a_commit_with_content_above_the_empty_one_keeps_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], whole: bool, detached: bool
) -> None:
    repo, path = _finished(tmp_path, "main")
    _empty(path)
    _commit(path, "late.txt")
    if detached:
        _detach(repo, path)
    out = _verdict(repo, "main", whole, capsys)
    assert path.is_dir(), out


@_FORMS
def test_content_only_the_reflog_holds_beside_the_empty_one_is_not_lost(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], whole: bool
) -> None:
    """The plain form keeps the worktree; the whole form pins the commit first."""
    repo, path = _finished(tmp_path, "main")
    _detach(repo, path)
    landed = git(path, "rev-parse", "HEAD").strip()
    lone = _commit(path, "lone.txt")
    git(path, "checkout", "--quiet", "--detach", landed)
    _empty(path)
    out = _verdict(repo, "main", whole, capsys)
    if whole:
        assert lone in git(repo, "for-each-ref", "--format=%(objectname)", "refs/reaped"), out
    else:
        assert path.is_dir(), out


def test_the_whole_form_says_what_it_set_aside_and_keeps_a_detached_one_reachable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, path = _finished(tmp_path, "main")
    merged = git(path, "rev-parse", "HEAD").strip()
    tip = _empty(path)
    _detach(repo, path)
    line = line_for(_verdict(repo, "main", True, capsys))
    assert f"tip {merged[:12]} merged" in line
    assert "1 empty commit above it" in line
    assert tip in git(repo, "for-each-ref", "--format=%(objectname)", "refs/reaped")


def test_a_gone_worktree_at_an_empty_commit_loses_its_registration(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, path = _finished(tmp_path, "main")
    tip = _empty(path)
    write_origin_marker(repo / ".git", NAME, repo)
    shutil.rmtree(path)
    out = _verdict(repo, "main", True, capsys)
    assert f"1 empty commit above it ({tip[:12]})" in line_for(out)
    assert str(path) not in git(repo, "worktree", "list", "--porcelain"), out
