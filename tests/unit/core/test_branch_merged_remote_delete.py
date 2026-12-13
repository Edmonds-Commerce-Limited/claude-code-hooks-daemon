"""A provably merged remote branch is deleted automatically, with no backup (Plan 00665 M1).

Owner rule: a remote branch whose tip is an ancestor of the remote default branch is
deleted without a prompt and WITHOUT leaving a backup or archive copy anywhere; the run
says it did so; and a branch whose live remote tip moved past the proven tip is refused
and left at the moved tip. Real repositories with a bare remote.
"""

from __future__ import annotations

import subprocess
from collections.abc import Collection
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_cleanup
from claude_code_hooks_daemon.core.branch_cleanup import delete_remote_branches
from claude_code_hooks_daemon.core.branch_handover import handed_over, remove_handed_over
from claude_code_hooks_daemon.core.branch_hygiene_runner import HygieneRunner, sweep_handed_over
from claude_code_hooks_daemon.core.remote_branch_proof import RemoteProof
from claude_code_hooks_daemon.core.scratch_apply import ScratchApplyResult


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def bare(tmp_path: Path) -> Path:
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    return remote


def _identify(root: Path) -> None:
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "config", "commit.gpgsign", "false")


@pytest.fixture
def repo(tmp_path: Path, bare: Path) -> Path:
    root = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(bare), str(root))
    _identify(root)
    _git(root, "checkout", "-q", "-b", "main")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "push", "-q", "-u", "origin", "main")
    _git(root, "remote", "set-head", "origin", "main")
    return root


def _merged_feature(repo: Path, name: str = "feat") -> str:
    """Push ``name`` and merge it into the remote default; return its tip."""
    _git(repo, "checkout", "-q", "-b", name)
    _git(repo, "commit", "-q", "--allow-empty", "-m", name)
    _git(repo, "push", "-q", "origin", name)
    tip = _git(repo, "rev-parse", name)
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "--no-ff", "-m", f"merge {name}", name)
    _git(repo, "push", "-q", "origin", "main")
    return tip


def _move_remote_past(tmp_path: Path, bare: Path, name: str) -> str:
    """Push one more commit to the remote ``name`` from a second clone; return its tip."""
    other = tmp_path / "other"
    _git(tmp_path, "clone", "-q", str(bare), str(other))
    _identify(other)
    _git(other, "checkout", "-q", name)
    _git(other, "commit", "-q", "--allow-empty", "-m", "moved on")
    _git(other, "push", "-q", "origin", name)
    return _git(other, "rev-parse", "HEAD")


def _refs(repo: Path) -> dict[str, str]:
    """Every ref of ``repo`` as ``refname -> object``."""
    out = _git(repo, "for-each-ref", "--format=%(refname) %(objectname)")
    return {line.split(" ")[0]: line.split(" ")[1] for line in out.splitlines()}


def _assert_only_deletions(before: dict[str, str], after: dict[str, str]) -> None:
    """No ref was added or moved: the delete left no backup, archive or copy."""
    assert set(after) <= set(before), f"refs added: {sorted(set(after) - set(before))}"
    assert all(before[ref] == sha for ref, sha in after.items())


def _no_prs(_repo: Path) -> frozenset[str]:
    return frozenset()


class TestNoBackup:
    def test_remote_only_delete_branch_adds_no_ref_anywhere(self, repo: Path, bare: Path) -> None:
        _merged_feature(repo)
        local_before, remote_before = _refs(repo), _refs(bare)
        report = delete_remote_branches(repo, BranchesConfig(), "main", ["feat"])
        assert report.deleted_remote == ("origin/feat",)
        local_after, remote_after = _refs(repo), _refs(bare)
        _assert_only_deletions(local_before, local_after)
        _assert_only_deletions(remote_before, remote_after)
        assert set(remote_before) - set(remote_after) == {"refs/heads/feat"}

    def test_the_handover_delete_adds_no_ref_anywhere(self, repo: Path, bare: Path) -> None:
        _merged_feature(repo)
        config = BranchesConfig()
        local_before, remote_before = _refs(repo), _refs(bare)
        removal = remove_handed_over(repo, config, "main", handed_over(repo, config, "main"))
        assert removal.remote == ("origin/feat",)
        local_after, remote_after = _refs(repo), _refs(bare)
        _assert_only_deletions(local_before, local_after)
        _assert_only_deletions(remote_before, remote_after)
        assert set(remote_before) - set(remote_after) == {"refs/heads/feat"}
        assert not [
            ref for ref in {*local_after, *remote_after} if "archive" in ref or "backup" in ref
        ]


class TestRunnerReport:
    def test_a_merged_remote_tip_is_deleted_with_no_prompt_and_the_report_says_so(
        self, repo: Path, bare: Path
    ) -> None:
        _merged_feature(repo)
        runner = HygieneRunner(
            sweep=lambda r, c: sweep_handed_over(r, c, pr_lookup=_no_prs),
            scratch=lambda _r, _s: ScratchApplyResult(),
            start=lambda job: job(),
            clock=lambda: 0.0,
        )
        before = _refs(bare)
        runner.kick(repo, BranchesConfig())
        after = _refs(bare)
        assert "refs/heads/feat" not in after
        _assert_only_deletions(before, after)
        line = runner.take_report(repo)
        assert line is not None
        assert "removed 1 merged" in line
        assert "feat" in line
        assert "1 remote" in line
        assert runner.take_report(repo) is None


def _move_after_proof(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, bare: Path, name: str
) -> dict[str, str]:
    """Let the real proof pass, then move the remote ``name``: only the lease can refuse it.

    The proof's own live check runs before the move, so a refusal can come only from the
    ``--force-with-lease`` push. Returns a dict that holds the moved tip once the proof ran.
    """
    real = branch_cleanup.prove_remote_merged
    moved: dict[str, str] = {}

    def prove_then_move(
        directory: Path,
        remote: str,
        names: list[str],
        default: str,
        branches: BranchesConfig,
        also_deleting: Collection[str] = (),
    ) -> RemoteProof:
        proof = real(directory, remote, names, default, branches, also_deleting)
        assert not proof.problems, proof.problems
        moved["tip"] = _move_remote_past(tmp_path, bare, name)
        return proof

    monkeypatch.setattr(branch_cleanup, "prove_remote_merged", prove_then_move)
    return moved


class TestLease:
    def test_a_tip_moved_after_the_proof_is_refused_by_the_lease_on_the_handover_path(
        self, repo: Path, bare: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _merged_feature(repo)
        config = BranchesConfig()
        found = handed_over(repo, config, "main")
        assert [h.name for h in found] == ["feat"]
        moved = _move_after_proof(monkeypatch, tmp_path, bare, "feat")
        removal = remove_handed_over(repo, config, "main", found)
        assert "tip" in moved, "the proof never ran, so the lease was never reached"
        assert removal.remote == ()
        assert any(line.startswith("feat") or "origin/feat" in line for line in removal.kept)
        assert _git(bare, "rev-parse", "refs/heads/feat") == moved["tip"]

    def test_a_tip_moved_after_the_proof_is_refused_by_the_lease_on_the_runner_path(
        self, repo: Path, bare: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _merged_feature(repo)
        moved = _move_after_proof(monkeypatch, tmp_path, bare, "feat")
        removal = sweep_handed_over(repo, BranchesConfig(), pr_lookup=_no_prs)
        assert "tip" in moved, "the sweep found nothing to prove, so the lease was never reached"
        assert removal.remote == ()
        assert any(line.startswith("feat") or "origin/feat" in line for line in removal.kept)
        assert _git(bare, "rev-parse", "refs/heads/feat") == moved["tip"]
