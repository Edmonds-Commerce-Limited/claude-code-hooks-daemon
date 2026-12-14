"""``branch-sweep --clean --apply`` never deletes a branch some worktree has checked out.

A field report: the sweep deleted the placeholder branch of LIVE agent worktrees
under ``.claude/worktrees/``, so each worktree's HEAD named a missing ref and the
agent's next commit started a parentless history.

The deleting call is ``git branch --delete`` in ``branch_safety.delete_branches``.
It refuses a checked-out branch only by what ``git worktree list`` shows, and git's
own delete trusts the same listing. A linked worktree whose admin dir lost its
``gitdir`` file (missing or empty) is absent from that listing, yet the worktree
itself still works and its HEAD still names the branch. Every shape is driven
through the real command entry against a real repository.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest
from tests.support.git_fixtures import age_branch_reflog

from claude_code_hooks_daemon.daemon import branch_safety
from claude_code_hooks_daemon.daemon.cli import cmd_branch_sweep

_HARNESS = ".claude/worktrees"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.com",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout


@pytest.fixture
def project(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    (path / ".claude" / "hooks-daemon").mkdir(parents=True)
    _git(path, "init", "-q", "-b", "main")
    (path / ".gitignore").write_text("untracked/\n.claude/worktrees/\n", encoding="utf-8")
    _git(path, "add", ".gitignore")
    _git(path, "commit", "-q", "-m", "base")
    # The remote default is the proof every delete accepts: an agent's fresh branch at its
    # tip is proven merged there, so only the checked-out guard can keep it.
    bare = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(bare))
    _git(path, "remote", "add", "origin", str(bare))
    _git(path, "push", "-q", "origin", "main")
    _git(path, "fetch", "-q", "origin")
    return path


def _placeholder(project: Path, name: str, *, under: str, aged: bool = True) -> Path:
    """A worktree whose fresh branch sits at main's tip, as an agent's does at spawn."""
    path = project / under / name
    path.parent.mkdir(parents=True, exist_ok=True)
    _git(project, "worktree", "add", "-q", "-b", name, str(path), "main")
    if aged:
        age_branch_reflog(project, name)
    return path


def _admin_dir(project: Path, name: str) -> Path:
    return project / ".git" / "worktrees" / name


def _sweep_apply(project: Path) -> int:
    return cmd_branch_sweep(
        argparse.Namespace(
            budget_ms=None,
            project_root=project,
            json=False,
            all=False,
            clean=True,
            dry_run=False,
            remote=False,
            apply=True,
        )
    )


def _heads(project: Path) -> set[str]:
    return set(_git(project, "for-each-ref", "--format=%(refname:short)", "refs/heads").split())


def _no_gitdir(project: Path, name: str) -> None:
    (_admin_dir(project, name) / "gitdir").unlink()


def _empty_gitdir(project: Path, name: str) -> None:
    (_admin_dir(project, name) / "gitdir").write_text("", encoding="utf-8")


def _locked(project: Path, name: str) -> None:
    _git(project, "worktree", "lock", str(project / "elsewhere" / name))


def _no_change(_project: Path, _name: str) -> None:
    """The worktree is left exactly as ``git worktree add`` made it."""


class TestInvisibleWorktreeKeepsItsBranch:
    """The field shape: a live worktree ``git worktree list`` does not show."""

    @pytest.mark.parametrize(
        "damage", [_no_gitdir, _empty_gitdir], ids=["gitdir-missing", "gitdir-empty"]
    )
    @pytest.mark.parametrize("under", [_HARNESS, "elsewhere"])
    def test_branch_survives_and_worktree_head_still_resolves(
        self,
        project: Path,
        under: str,
        damage: Callable[[Path, str], None],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        worktree = _placeholder(project, "agent-x", under=under)
        damage(project, "agent-x")
        assert "agent-x" not in _git(project, "worktree", "list", "--porcelain")

        assert _sweep_apply(project) == 0

        out = capsys.readouterr().out
        assert "agent-x" in _heads(project), out
        assert worktree.is_dir()
        assert _git(worktree, "rev-parse", "--verify", "HEAD").strip()
        assert "agent-x" in out and "checked out" in out


class TestTheChokePoint:
    """``checked_out_refusal`` and the delete loop that asks it before every delete."""

    def test_no_worktree_holds_a_plain_branch(self, project: Path) -> None:
        _git(project, "branch", "plain")
        assert branch_safety.checked_out_refusal(project, "plain") is None

    def test_invisible_worktree_is_named_by_its_admin_dir(self, project: Path) -> None:
        _placeholder(project, "agent-x", under=_HARNESS)
        _no_gitdir(project, "agent-x")
        held = branch_safety.checked_out_refusal(project, "agent-x")
        assert held is not None and str(_admin_dir(project, "agent-x")) in held

    def test_prunable_and_locked_records_are_named(self, project: Path) -> None:
        worktree = _placeholder(project, "agent-x", under="elsewhere")
        _git(project, "worktree", "lock", str(worktree))
        shutil.rmtree(worktree)
        held = branch_safety.checked_out_refusal(project, "agent-x")
        assert held is not None and "prunable" in held and "locked" in held

    def test_delete_refuses_a_worktree_made_after_classification(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _git(project, "branch", "late")
        real = branch_safety.tip_moved_since_proof

        def checkout_then_check(
            repo: Path, classification: branch_safety.BranchClassification
        ) -> str | None:
            _git(repo, "worktree", "add", "-q", str(repo / "elsewhere" / "late"), "late")
            _no_gitdir(repo, "late")
            return real(repo, classification)

        monkeypatch.setattr(branch_safety, "tip_moved_since_proof", checkout_then_check)
        report = branch_safety.delete_branches(project, ["late"], protected_ref="main")
        assert report.deleted == ()
        assert "late" in _heads(project)
        assert any("late: nothing deleted" in line for line in report.blockers)


class TestListedWorktreeKeepsItsBranch:
    """Every shape ``git worktree list`` does show: the sweep leaves the branch."""

    @pytest.mark.parametrize(
        ("under", "change"),
        [
            (_HARNESS, _no_change),
            ("elsewhere", _locked),
        ],
        ids=["harness-directory", "locked-elsewhere"],
    )
    def test_branch_survives(
        self, project: Path, under: str, change: Callable[[Path, str], None]
    ) -> None:
        worktree = _placeholder(project, "agent-x", under=under)
        change(project, "agent-x")
        assert _sweep_apply(project) == 0
        assert "agent-x" in _heads(project)
        assert worktree.is_dir()

    def test_young_placeholder_elsewhere_survives(self, project: Path) -> None:
        worktree = _placeholder(project, "agent-y", under="elsewhere", aged=False)
        assert _sweep_apply(project) == 0
        assert "agent-y" in _heads(project)
        assert worktree.is_dir()

    @pytest.mark.parametrize("under", [_HARNESS, "elsewhere"])
    def test_prunable_worktree_keeps_its_branch(self, project: Path, under: str) -> None:
        """The grey zone: the directory is gone, the record is not; kept, as git keeps it."""
        worktree = _placeholder(project, "agent-x", under=under)
        shutil.rmtree(worktree)
        assert "prunable" in _git(project, "worktree", "list", "--porcelain")
        assert _sweep_apply(project) == 0
        assert "agent-x" in _heads(project)


def _hidden_holder_then_second_worktree(project: Path) -> Path:
    """``x`` held by a worktree git cannot see; a second one is then added on ``x``."""
    _placeholder(project, "x", under="elsewhere", aged=False)
    _no_gitdir(project, "x")
    second = project / "elsewhere" / "w2"
    _git(project, "worktree", "add", "-q", str(second), "x")
    return second


class TestReapingNeverDeletesAHeldBranch:
    """``reap_worktree`` asks the same check before its own ``git branch -d``."""

    def test_branch_a_hidden_worktree_holds_survives_the_reap(self, project: Path) -> None:
        from claude_code_hooks_daemon.core.worktree_reaping import (
            MINIMUM_AGE_SECONDS,
            WorktreeState,
            reap_worktree,
        )

        second = _hidden_holder_then_second_worktree(project)
        state = WorktreeState(
            name="w2",
            path=second,
            branch="x",
            uncommitted_paths=(),
            commits_ahead_of_base=0,
            unlanded_patches=0,
            live_process_pids=(),
            age_seconds=MINIMUM_AGE_SECONDS + 1,
        )
        outcome = reap_worktree(project, state, blockers_fn=lambda _path: ())
        assert outcome.removed is True
        assert outcome.branch_removed is False
        assert "x" in _heads(project)
        assert "checked out" in outcome.detail


class TestUndoOfAFailedAddNeverDeletesAHeldBranch:
    def test_created_branch_a_hidden_worktree_holds_is_kept(self, project: Path) -> None:
        from claude_code_hooks_daemon.handlers.worktree_create.worktree_create_handler import (
            WorktreeCreateHandler,
        )

        _placeholder(project, "x", under="elsewhere", aged=False)
        _no_gitdir(project, "x")
        WorktreeCreateHandler._delete_created_branch(
            str(project), "x", _git(project, "rev-parse", "HEAD").strip()
        )
        assert "x" in _heads(project)

    def test_created_branch_nobody_holds_is_deleted(self, project: Path) -> None:
        from claude_code_hooks_daemon.handlers.worktree_create.worktree_create_handler import (
            WorktreeCreateHandler,
        )

        _git(project, "branch", "plain")
        WorktreeCreateHandler._delete_created_branch(
            str(project), "plain", _git(project, "rev-parse", "HEAD").strip()
        )
        assert "plain" not in _heads(project)


_UNDECODABLE = b"\xff\xfe\x00garbage"


class TestUndecodableAdminStateFailsClosed:
    """A corrupt git state file is a refusal reason, never a crash of the sweep."""

    def test_undecodable_head_refuses_every_branch(self, project: Path) -> None:
        _placeholder(project, "agent-x", under="elsewhere")
        (_admin_dir(project, "agent-x") / "HEAD").write_bytes(_UNDECODABLE)
        _git(project, "branch", "plain")
        held = branch_safety.checked_out_refusal(project, "plain")
        assert held is not None and str(_admin_dir(project, "agent-x")) in held

    def test_undecodable_rebase_state_refuses_the_branch(self, project: Path) -> None:
        state_dir = project / ".git" / "rebase-merge"
        state_dir.mkdir()
        (state_dir / "head-name").write_bytes(_UNDECODABLE)
        _git(project, "branch", "plain")
        held = branch_safety.checked_out_refusal(project, "plain")
        assert held is not None and "head-name" in held

    def test_sweep_does_not_crash_on_an_undecodable_head(self, project: Path) -> None:
        _placeholder(project, "agent-x", under="elsewhere")
        (_admin_dir(project, "agent-x") / "HEAD").write_bytes(_UNDECODABLE)
        assert _sweep_apply(project) == 0
        assert "agent-x" in _heads(project)
