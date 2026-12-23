"""``worktree-reap --reap --whole``: the reviewer's last two must-fixes (Plan 00665 Task 3.2a).

- a registration whose directory is gone is never answered with ``git worktree prune`` (which
  drops every gone registration, the other side's too): a landed one is removed alone with
  ``git worktree remove <path>`` after its reflog-only commits are pinned, and any other is
  kept naming that single-target command;
- the merged branch goes through the delete-branch core, at the tip that was judged: the
  line carries the restore command and the branch's config section goes with it.

Real repositories throughout.
"""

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
)

from claude_code_hooks_daemon.core.worktree_side import write_origin_marker

pytestmark = pytest.mark.usefixtures("default_branch_is_main")

_LANDED = "agent-gone-landed"
_UNLANDED = "agent-gone-unlanded"


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    git_environment(monkeypatch, tmp_path)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return make_repo(tmp_path)


def _gone(repo: Path, name: str, where: Path) -> None:
    """Make the registration of ``name`` one whose directory is truly gone from this side."""
    write_origin_marker(repo / ".git", name, repo)
    shutil.rmtree(where)


def _registered(repo: Path) -> str:
    return git(repo, "worktree", "list", "--porcelain")


def _unlanded_worktree(repo: Path, name: str) -> Path:
    where = repo / ".claude" / "worktrees" / name
    git(repo, "worktree", "add", "-b", name, str(where))
    (where / "mine.txt").write_text(f"{name}\n", encoding="utf-8")
    git(where, "add", "mine.txt")
    git(where, "commit", "-m", f"Unlanded work of {name}")
    return where


class TestAGoneRegistrationIsRemovedAlone:
    def test_a_landed_one_goes_and_an_unlanded_one_stays_kept_naming_its_remove_command(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        landed = add_done_worktree(repo, _LANDED, tracked="a.txt")
        unlanded = _unlanded_worktree(repo, _UNLANDED)
        _gone(repo, _LANDED, landed)
        _gone(repo, _UNLANDED, unlanded)

        code = run_reap(repo)

        out = capsys.readouterr().out
        listing = _registered(repo)
        assert str(landed) not in listing
        assert str(unlanded) in listing
        assert line_for(out, _LANDED).startswith("REAPED")
        kept = line_for(out, _UNLANDED)
        assert kept.startswith("KEEP")
        assert f"git worktree remove {unlanded}" in kept
        assert "prune" not in out
        assert code == 1

    def test_a_reflog_only_commit_is_pinned_before_the_registration_goes(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        landed = add_done_worktree(repo, _LANDED, tracked="a.txt")
        (landed / "lost.txt").write_text("lost\n", encoding="utf-8")
        git(landed, "add", "lost.txt")
        git(landed, "commit", "-m", "Only the reflog holds this")
        lost = git(landed, "rev-parse", "HEAD").strip()
        git(landed, "reset", "--hard", "HEAD~1")
        _gone(repo, _LANDED, landed)

        run_reap(repo)

        out = capsys.readouterr().out
        pin = f"refs/reaped/{_LANDED}/1"
        assert git(repo, "rev-parse", pin).strip() == lost
        assert str(landed) not in _registered(repo)
        reaped = line_for(out, _LANDED)
        assert reaped.startswith("REAPED")
        assert pin in reaped
        assert "prune" not in out


class TestTheMergedBranchGoesThroughTheDeleteBranchCore:
    def test_the_line_carries_the_restore_command_and_the_config_section_goes(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        add_done_worktree(repo)
        git(repo, "config", f"branch.{NAME}.remote", "origin")
        git(repo, "config", f"branch.{NAME}.merge", f"refs/heads/{NAME}")
        tip = git(repo, "rev-parse", NAME).strip()

        run_reap(repo)

        out = capsys.readouterr().out
        assert git(repo, "branch", "--list", NAME) == ""
        reaped = line_for(out)
        assert reaped.startswith("REAPED")
        assert f"git branch {NAME} {tip}" in reaped
        keys = git(repo, "config", "--local", "--name-only", "--list").splitlines()
        assert [key for key in keys if key.startswith(f"branch.{NAME}.")] == []
        assert "prune" not in out
