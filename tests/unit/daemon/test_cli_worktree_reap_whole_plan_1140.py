"""``worktree-reap --whole`` without ``--reap`` lists what the reap would do (GitHub #1140).

It gives each worktree the verdict ``--reap --whole`` gives it, with the scratch entries that
would move, the ignored files that would go and the commits that would be pinned, and it changes
nothing.
"""

from __future__ import annotations

import shutil
import time
from collections.abc import Callable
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
    tree_names,
    worktree_of,
    write,
)

from claude_code_hooks_daemon.core.worktree_side import write_origin_marker


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    git_environment(monkeypatch, tmp_path)
    return make_repo(tmp_path)


def _state(repo: Path) -> tuple[str, str, list[str]]:
    """The refs, the registrations and the files of the worktrees and the scratch."""
    return (
        git(repo, "for-each-ref"),
        git(repo, "worktree", "list", "--porcelain"),
        [name for name in tree_names(repo) if not name.startswith(".git/")],
    )


def _plan(
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    *,
    now: Callable[[], float] | None = None,
    only: list[str] | None = None,
) -> tuple[int, str]:
    """The exit code and the text of a plan, which must leave the repository as it was."""
    capsys.readouterr()
    before = _state(repo)
    code = run_reap(repo, now=now, reap=False, only=only)
    assert _state(repo) == before
    return code, capsys.readouterr().out


def _reset_away(path: Path) -> str:
    """Leave one commit in the worktree's reflog alone; returns its id."""
    write(path / "aside.txt")
    git(path, "add", "aside.txt")
    git(path, "commit", "-m", "Aside")
    aside = git(path, "rev-parse", "HEAD").strip()
    git(path, "checkout", "--quiet", "--detach", "origin/main")
    git(path, "branch", "-f", NAME, "origin/main")
    git(path, "checkout", "--quiet", NAME)
    return aside


def test_a_done_worktree_is_listed_with_what_goes_and_what_moves(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = add_done_worktree(repo)
    write(path / "untracked" / "scratch" / "n.log")
    write(path / ".ruff_cache" / "a")
    write(path / ".ruff_cache" / "b")

    code, out = _plan(repo, capsys)

    line = line_for(out)
    assert line.startswith(f"WOULD REAP {NAME}: ")
    assert "1 scratch entry" in line
    assert "2 ignored files" in line
    assert "pin" not in line
    assert "judged 1 of 1 listed; 0 skipped" in out
    assert "worktree-reap --reap --whole" in out
    assert code == 0


def test_a_kept_worktree_has_the_line_the_reap_gives_it(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    add_done_worktree(repo)
    write(worktree_of(repo) / "new.txt")

    code, out = _plan(repo, capsys)
    planned = line_for(out)
    acted_code = run_reap(repo)
    acted = line_for(capsys.readouterr().out)

    assert planned == acted
    assert planned.startswith("KEEP")
    assert code == acted_code == 1


def test_the_commits_it_would_pin_are_named(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    aside = _reset_away(add_done_worktree(repo))

    _code, out = _plan(repo, capsys)
    line = line_for(out)
    assert f"pin commit {aside[:12]}" in line

    run_reap(repo)
    assert f"commit {aside[:12]}" in line_for(capsys.readouterr().out)
    assert aside in git(repo, "for-each-ref", "refs/reaped")


def test_a_registration_whose_folder_is_gone_is_listed(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = add_done_worktree(repo)
    write_origin_marker(repo / ".git", NAME, repo)
    shutil.rmtree(path)

    code, out = _plan(repo, capsys)

    assert line_for(out).startswith(f"WOULD REAP {NAME}: directory gone")
    assert code == 0


def test_only_picks_one(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    add_done_worktree(repo)
    add_done_worktree(repo, "agent-done-2", tracked="two.txt")

    _code, out = _plan(repo, capsys, only=["agent-done-2"])

    assert "agent-done-2" in out
    assert NAME not in out


def test_a_worktree_inside_its_quiet_period_waits(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    add_done_worktree(repo)

    code, out = _plan(repo, capsys, now=time.time)

    assert "WOULD REAP" not in out
    assert code == 1


def test_the_pins_of_an_earlier_reap_do_not_expire(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    aside = _reset_away(add_done_worktree(repo))
    run_reap(repo)

    _plan(repo, capsys, now=lambda: time.time() + 60 * 86400.0)

    assert aside in git(repo, "for-each-ref", "refs/reaped")
