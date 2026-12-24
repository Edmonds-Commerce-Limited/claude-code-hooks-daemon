"""``branch-sweep --clean`` leaves a live agent's worktree and branch alone.

A freshly spawned isolation worktree sits at the default branch's tip, so
containment calls its branch merged and the clean worktree has nothing to lose.
Three signals say it is not ours to remove: a ``running`` work-queue record, the
Claude Code harness's ``.claude/worktrees/`` directory, and a git ``locked``
marker. Real repositories throughout.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_cleanup
from claude_code_hooks_daemon.core.active_wip import add_active_wip
from claude_code_hooks_daemon.core.branch_cleanup import clean_sweep
from claude_code_hooks_daemon.core.worktree_verdict import read_proof
from claude_code_hooks_daemon.utils.work_queue import WORK_QUEUE_FILENAME, add_record
from tests.support.git_fixtures import age_branch_reflog

_ENV = {
    "GIT_AUTHOR_NAME": "Test Author",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test Author",
    "GIT_COMMITTER_EMAIL": "test@example.com",
    "PATH": "/usr/bin:/bin",
}
_CONFIG = BranchesConfig(default="main")


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env={**_ENV, "HOME": str(repo)},
    )
    return result.stdout


def _branches(repo: Path) -> set[str]:
    out = _git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads")
    return set(out.split())


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-b", "main")
    (path / ".gitignore").write_text("untracked/\n.claude/worktrees/\n", encoding="utf-8")
    _git(path, "add", ".gitignore")
    _git(path, "commit", "-m", "Initial commit")
    return path


def _fresh_worktree(repo: Path, name: str, *, under: str) -> Path:
    """A worktree whose branch sits at main's tip, as an agent's does at spawn."""
    path = repo / under / name
    path.parent.mkdir(parents=True, exist_ok=True)
    _git(repo, "worktree", "add", "-b", name, str(path), "main")
    age_branch_reflog(repo, name)
    return path


def _queue(untracked: Path, *, branch: str, worktree: str) -> None:
    untracked.mkdir(parents=True, exist_ok=True)
    add_record(
        untracked / WORK_QUEUE_FILENAME,
        "agent-1",
        worktree=worktree,
        branch=branch,
        brief="work",
        brief_file=None,
        last_sha="abc",
        now=1.0,
    )


def _sweep(repo: Path, tmp_path: Path, *, dry_run: bool = False) -> branch_cleanup.CleanupReport:
    return clean_sweep(
        repo,
        _CONFIG,
        dry_run=dry_run,
        untracked=tmp_path / "untracked",
    )


class TestRunningAgentsAreLeftAlone:
    def test_harness_directory_worktree_is_skipped(self, repo: Path, tmp_path: Path) -> None:
        path = _fresh_worktree(repo, "agent-a1", under=".claude/worktrees")
        report = _sweep(repo, tmp_path)
        assert path.is_dir()
        assert "agent-a1" in _branches(repo)
        assert report.deleted == ()
        assert report.removed_worktrees == ()
        assert any(
            line.startswith("agent-a1:") and ".claude/worktrees" in line for line in report.skipped
        )

    def test_dry_run_does_not_offer_the_harness_worktree(self, repo: Path, tmp_path: Path) -> None:
        _fresh_worktree(repo, "agent-a1", under=".claude/worktrees")
        report = _sweep(repo, tmp_path, dry_run=True)
        assert not any("agent-a1" in line for line in report.commands)

    def test_running_queue_record_by_branch_is_skipped(self, repo: Path, tmp_path: Path) -> None:
        path = _fresh_worktree(repo, "feat", under="elsewhere")
        _queue(tmp_path / "untracked", branch="feat", worktree="unrelated")
        report = _sweep(repo, tmp_path)
        assert path.is_dir()
        assert "feat" in _branches(repo)
        assert any(line.startswith("feat:") and "running" in line for line in report.skipped)

    def test_running_queue_record_by_worktree_is_skipped(self, repo: Path, tmp_path: Path) -> None:
        path = _fresh_worktree(repo, "feat", under="elsewhere")
        _queue(tmp_path / "untracked", branch="other", worktree=str(path))
        report = _sweep(repo, tmp_path)
        assert path.is_dir()
        assert "feat" in _branches(repo)
        assert any(line.startswith("feat:") and "running" in line for line in report.skipped)

    def test_running_queue_branch_without_worktree_is_kept(
        self, repo: Path, tmp_path: Path
    ) -> None:
        _git(repo, "branch", "queued")
        age_branch_reflog(repo, "queued")
        _queue(tmp_path / "untracked", branch="queued", worktree="gone")
        report = _sweep(repo, tmp_path)
        assert "queued" in _branches(repo)
        assert any(line.startswith("queued:") for line in report.skipped)

    def test_locked_worktree_is_skipped(self, repo: Path, tmp_path: Path) -> None:
        path = _fresh_worktree(repo, "feat", under="elsewhere")
        _git(repo, "worktree", "lock", str(path))
        report = _sweep(repo, tmp_path)
        assert path.is_dir()
        assert "feat" in _branches(repo)
        assert any(line.startswith("feat:") and "locked" in line for line in report.skipped)

    def test_remote_delete_spares_a_skipped_branch(self, repo: Path, tmp_path: Path) -> None:
        origin = tmp_path / "origin.git"
        subprocess.run(["git", "init", "--bare", "-b", "main", str(origin)], check=True)
        _git(repo, "remote", "add", "origin", str(origin))
        _git(repo, "push", "origin", "main")
        _fresh_worktree(repo, "agent-a1", under=".claude/worktrees")
        _git(repo, "push", "origin", "agent-a1")
        _git(repo, "fetch", "origin")
        report = clean_sweep(
            repo,
            _CONFIG,
            dry_run=False,
            remote=True,
            untracked=tmp_path / "untracked",
        )
        assert report.deleted_remote == ()
        assert "agent-a1" in _git(origin, "for-each-ref", "--format=%(refname:short)")

    def test_an_ordinary_merged_worktree_is_still_removed(self, repo: Path, tmp_path: Path) -> None:
        path = _fresh_worktree(repo, "feat", under="elsewhere")
        # A worktree goes only when the remote default holds its tip (Plan 00665 O10).
        bare = tmp_path / "origin.git"
        _git(tmp_path, "init", "--bare", "-b", "main", str(bare))
        _git(repo, "remote", "add", "origin", str(bare))
        _git(repo, "push", "--quiet", "origin", "main")
        _git(repo, "fetch", "--quiet", "origin")
        report = _sweep(repo, tmp_path)
        assert report.removed_worktrees == (path,)
        assert report.deleted == ("feat",)

    def test_a_branch_ledgered_between_plan_and_apply_keeps_its_worktree(
        self, repo: Path, tmp_path: Path
    ) -> None:
        path = _fresh_worktree(repo, "feat", under="elsewhere")
        bare = tmp_path / "origin.git"
        _git(tmp_path, "init", "--bare", "-b", "main", str(bare))
        _git(repo, "remote", "add", "origin", str(bare))
        _git(repo, "push", "--quiet", "origin", "main")
        _git(repo, "fetch", "--quiet", "origin")
        plan = branch_cleanup._BulkPlan(
            repo=repo,
            config=_CONFIG,
            default="main",
            proven=frozenset({"feat"}),
            remote_tips={},
            worktrees={"feat": path},
            untracked=tmp_path / "untracked",
        )
        # Ledgered AFTER the plan was made.
        add_active_wip(repo, "feat", "seat-a", "started late", remote="origin")
        outcome = branch_cleanup._Outcome()

        branch_cleanup._run_batch(plan, ["feat"], outcome)

        assert path.is_dir()
        assert "feat" in _branches(repo)
        assert outcome.removed == []
        assert any(line.startswith("feat ") and "active wip" in line for line in outcome.skipped)

    def test_the_fresh_recheck_before_a_removal_keeps_on_an_unreadable_queue(
        self, repo: Path, tmp_path: Path
    ) -> None:
        """A queue that breaks between plan and act must not let a removal through."""
        path = _fresh_worktree(repo, "feat", under="elsewhere")
        untracked = tmp_path / "untracked"
        untracked.mkdir()
        (untracked / WORK_QUEUE_FILENAME).write_text("not json", encoding="utf-8")
        plan = branch_cleanup._BulkPlan(
            repo=repo,
            config=_CONFIG,
            default="main",
            proven=frozenset({"feat"}),
            remote_tips={},
            worktrees={},
            untracked=untracked,
        )
        why = branch_cleanup._owned_now(plan, "feat", path)
        assert why is not None
        assert "cannot be determined" in why

    def test_the_fresh_recheck_is_clear_when_nothing_owns_the_branch(
        self, repo: Path, tmp_path: Path
    ) -> None:
        path = _fresh_worktree(repo, "feat", under="elsewhere")
        plan = branch_cleanup._BulkPlan(
            repo=repo,
            config=_CONFIG,
            default="main",
            proven=frozenset({"feat"}),
            remote_tips={},
            worktrees={},
            untracked=tmp_path / "untracked",
        )
        assert branch_cleanup._owned_now(plan, "feat", path) is None

    def test_the_apply_asks_who_owns_the_worktree_just_before_removing_it(
        self, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The plan saw no owner; the read at the removal cannot tell, so nothing goes."""
        path = _fresh_worktree(repo, "feat", under="elsewhere")
        origin = tmp_path / "origin.git"
        _git(repo, "init", "--bare", "-b", "main", str(origin))
        _git(repo, "remote", "add", "origin", str(origin))
        _git(repo, "push", "--quiet", "origin", "main")
        _git(repo, "fetch", "--quiet", "origin")
        monkeypatch.setattr(branch_cleanup, "read_running_holds", lambda *_args: None)

        report = _sweep(repo, tmp_path)

        assert path.is_dir()
        assert report.removed_worktrees == ()
        assert any("cannot be determined" in line for line in report.skipped)

    def _published_worktree(self, repo: Path, tmp_path: Path) -> Path:
        """A clean worktree on ``feat`` whose tip the remote default holds."""
        path = _fresh_worktree(repo, "feat", under="elsewhere")
        origin = tmp_path / "origin.git"
        _git(repo, "init", "--bare", "-b", "main", str(origin))
        _git(repo, "remote", "add", "origin", str(origin))
        _git(repo, "push", "--quiet", "origin", "main")
        _git(repo, "fetch", "--quiet", "origin")
        return path

    def _apply(self, repo: Path, tmp_path: Path, path: Path) -> branch_cleanup._Outcome:
        """Run the apply of a plan that was made while nothing owned ``path``."""
        proof = read_proof(path)
        assert proof is not None
        plan = branch_cleanup._BulkPlan(
            repo=repo,
            config=_CONFIG,
            default="main",
            proven=frozenset({"feat"}),
            remote_tips={},
            worktrees={"feat": path},
            untracked=tmp_path / "untracked",
            proofs={"feat": proof},
        )
        outcome = branch_cleanup._Outcome()
        branch_cleanup._run_batch(plan, ["feat"], outcome)
        return outcome

    def test_the_apply_removes_a_worktree_nobody_claimed(self, repo: Path, tmp_path: Path) -> None:
        """The control of the two tests below: only the claim keeps their worktree."""
        path = self._published_worktree(repo, tmp_path)
        assert self._apply(repo, tmp_path, path).removed == [path]

    def test_a_queue_record_made_after_the_plan_keeps_the_worktree(
        self, repo: Path, tmp_path: Path
    ) -> None:
        path = self._published_worktree(repo, tmp_path)
        _queue(tmp_path / "untracked", branch="other", worktree=str(path))
        outcome = self._apply(repo, tmp_path, path)
        assert path.is_dir()
        assert outcome.removed == []
        assert any("running" in line for line in outcome.skipped)

    def test_a_lock_made_after_the_plan_keeps_the_worktree(
        self, repo: Path, tmp_path: Path
    ) -> None:
        path = self._published_worktree(repo, tmp_path)
        _git(repo, "worktree", "lock", str(path))
        outcome = self._apply(repo, tmp_path, path)
        assert path.is_dir()
        assert outcome.removed == []
        assert any("locked" in line for line in outcome.skipped)

    def test_a_worktree_that_left_the_branch_since_the_listing_is_not_called_free(
        self, repo: Path, tmp_path: Path
    ) -> None:
        """Looked up by branch, a detached worktree has no record: its lock would go unread."""
        path = self._published_worktree(repo, tmp_path)
        _git(path, "checkout", "--quiet", "--detach")
        _git(repo, "worktree", "lock", str(path))
        plan = branch_cleanup._BulkPlan(
            repo=repo,
            config=_CONFIG,
            default="main",
            proven=frozenset({"feat"}),
            remote_tips={},
            worktrees={"feat": path},
            untracked=tmp_path / "untracked",
        )
        why = branch_cleanup._owned_now(plan, "feat", path)
        assert why is not None
        assert str(path) in why

    def test_an_unreadable_queue_keeps_the_branch(self, repo: Path, tmp_path: Path) -> None:
        """An unreadable queue cannot say no agent is running, so nothing is removed."""
        path = _fresh_worktree(repo, "feat", under="elsewhere")
        untracked = tmp_path / "untracked"
        untracked.mkdir()
        (untracked / WORK_QUEUE_FILENAME).write_text("not json", encoding="utf-8")
        report = _sweep(repo, tmp_path)
        assert report.deleted == ()
        assert path.is_dir()
        assert any(
            line.startswith("feat:") and "cannot be determined" in line for line in report.skipped
        )
