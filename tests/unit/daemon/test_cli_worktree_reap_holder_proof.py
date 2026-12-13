"""A worktree whose branch is held only by a live remote holder ref is reaped (Plan 00656 R1).

The tip is in no integration line: it sits under ``refs/archive/*`` on the remote. A stale
holder (deleted or moved on the live remote) proves nothing, so the worktree stays.
"""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_handover, worktree_reaping
from claude_code_hooks_daemon.core.branch_handover import live_holder_proof
from claude_code_hooks_daemon.core.stack_bottom import BottomVerdict, OpenPrState
from claude_code_hooks_daemon.core.worktree_reaping import (
    HELD_BY_REMOTE_BRANCH,
    LandedProof,
    landed_proof_fn,
)
from claude_code_hooks_daemon.daemon.branch_safety import TIER_REMOTE_HELD, BranchClassification
from claude_code_hooks_daemon.daemon.cli import cmd_worktree_reap
from claude_code_hooks_daemon.utils.github_issue_validity import GhError

pytestmark = pytest.mark.usefixtures("default_branch_is_main")

_NAME = "agent-held-1"


#: The archive namespace is not a default holder; this proof configures it explicitly.
_ARCHIVE_CONFIG = BranchesConfig.model_validate(
    {"holder_namespaces": ["refs/heads/*", "refs/archive/*"]}
)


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


@pytest.fixture(autouse=True)
def _no_open_pull_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    """The fixture remote is not a forge: gh would fail, which keeps every branch."""
    monkeypatch.setattr(branch_handover, "open_pr_branches", lambda *_a, **_k: frozenset())


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A clone with a worktree whose one commit is pushed only as ``refs/archive/held``."""
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    root = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(remote), str(root))
    (root / ".gitignore").write_text(".claude/worktrees/\n", encoding="utf-8")
    _git(root, "add", ".gitignore")
    _git(root, "commit", "-q", "-m", "root")
    _git(root, "push", "-q", "-u", "origin", "main")
    _git(root, "remote", "set-head", "origin", "main")
    tree = root / ".claude" / "worktrees" / _NAME
    _git(root, "worktree", "add", "-q", "-b", _NAME, str(tree))
    (tree / "work.txt").write_text("work\n", encoding="utf-8")
    _git(tree, "add", "work.txt")
    _git(tree, "commit", "-q", "-m", "work")
    _git(root, "push", "-q", "origin", f"{_NAME}:refs/archive/held")
    return root


def _reap(repo: Path) -> int:
    args = argparse.Namespace(
        project_root=str(repo), base_branch="main", reap=True, only=None, reap_branches=True
    )
    return cmd_worktree_reap(
        args, age_fn=lambda _p: 999_999.0, process_cwds_fn=lambda: {1: Path("/elsewhere")}
    )


def _delete_holder_upstream(repo: Path) -> None:
    _git(repo, "push", "-q", "origin", "--delete", "refs/archive/held")


def test_the_proof_names_the_live_holder(repo: Path) -> None:
    proof = landed_proof_fn(
        repo,
        ("main",),
        remote=None,
        holder_fn=live_holder_proof(
            repo, _ARCHIVE_CONFIG, "main", pr_lookup=lambda _repo: frozenset()
        ),
    )(_NAME)
    assert proof is not None
    assert proof.tier == HELD_BY_REMOTE_BRANCH
    assert proof.tip == _git(repo, "rev-parse", _NAME)


def _gated(repo: Path, prs: OpenPrState) -> LandedProof | None:
    return landed_proof_fn(
        repo,
        ("main",),
        remote=None,
        holder_fn=live_holder_proof(
            repo, _ARCHIVE_CONFIG, "main", pr_lookup=lambda _repo: frozenset()
        ),
        pr_state_fn=lambda: prs,
    )(_NAME)


class TestHeldBottomGate:
    """Plan 00665 C8: a held proof clears a reap only where the shared predicate allows it."""

    def test_no_open_pull_request_keeps_the_proof(self, repo: Path) -> None:
        assert _gated(repo, OpenPrState.known(frozenset())) is not None

    def test_an_open_pull_request_naming_the_branch_withholds_the_proof(self, repo: Path) -> None:
        assert _gated(repo, OpenPrState.known(frozenset({_NAME}))) is None

    def test_an_unreadable_pull_request_state_withholds_the_proof_and_says_why(
        self, repo: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level("INFO"):
            assert _gated(repo, OpenPrState.unreadable("gh timed out")) is None
        assert "gh timed out" in caplog.text

    def test_the_withheld_proof_is_reported_to_kept_fn(self, repo: Path) -> None:
        kept: list[tuple[str, str]] = []
        landed = landed_proof_fn(
            repo,
            ("main",),
            remote=None,
            holder_fn=live_holder_proof(
                repo, _ARCHIVE_CONFIG, "main", pr_lookup=lambda _repo: frozenset()
            ),
            pr_state_fn=lambda: OpenPrState.unreadable("gh timed out"),
            kept_fn=lambda branch, reason: kept.append((branch, reason)),
        )
        assert landed(_NAME) is None
        assert len(kept) == 1
        assert kept[0][0] == _NAME
        assert "gh timed out" in kept[0][1]

    def test_the_engines_remote_held_tier_is_not_gated(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        tip = _git(repo, "rev-parse", _NAME)
        fake = BranchClassification(
            name=_NAME, tier=TIER_REMOTE_HELD, detail="held", tip=tip, held_by="origin: main"
        )
        monkeypatch.setattr(worktree_reaping, "classify_branch", lambda *a, **k: fake)
        landed = landed_proof_fn(
            repo, ("main",), remote=None, pr_state_fn=lambda: OpenPrState.known(frozenset({_NAME}))
        )
        proof = landed(_NAME)
        assert proof is not None
        assert proof.tier == TIER_REMOTE_HELD

    def test_the_gate_asks_the_shared_predicate(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        asked: list[str] = []
        real = worktree_reaping.stack_bottom_verdict

        def spy(name: str, *, held_by: str | None, prs: OpenPrState) -> BottomVerdict:
            asked.append(name)
            return real(name, held_by=held_by, prs=prs)

        monkeypatch.setattr(worktree_reaping, "stack_bottom_verdict", spy)
        _gated(repo, OpenPrState.known(frozenset()))
        assert asked == [_NAME]


def test_no_holder_function_means_no_proof(repo: Path) -> None:
    assert landed_proof_fn(repo, ("main",), remote=None)(_NAME) is None


def test_a_stale_holder_proves_nothing(repo: Path) -> None:
    _git(
        repo, "fetch", "-q", "origin", "+refs/archive/*:refs/hooks-daemon/holders/origin/archive/*"
    )
    _delete_holder_upstream(repo)
    proof = landed_proof_fn(
        repo,
        ("main",),
        remote=None,
        holder_fn=live_holder_proof(
            repo, _ARCHIVE_CONFIG, "main", pr_lookup=lambda _repo: frozenset()
        ),
    )(_NAME)
    assert proof is None


def test_reap_removes_a_worktree_held_only_by_another_remote_ref(repo: Path) -> None:
    assert _reap(repo) == 0
    assert not (repo / ".claude" / "worktrees" / _NAME).exists()
    assert _git(repo, "branch", "--list", _NAME) == ""


@pytest.fixture
def stacked(repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The same worktree, its tip held by a child branch pushed as ``refs/heads/child``.

    The delete-branch engine is made to prove nothing, so only the holder proof can
    clear the reap (the engine would otherwise call the tip remote-held first).
    """
    unproven = BranchClassification(name=_NAME, tier=None, detail="unproven", tip="")
    monkeypatch.setattr(worktree_reaping, "classify_branch", lambda *a, **k: unproven)
    _git(repo, "push", "-q", "origin", "--delete", "refs/archive/held")
    child = repo.parent / "child"
    _git(repo, "worktree", "add", "-q", "-b", "child", str(child), _NAME)
    (child / "more.txt").write_text("more\n", encoding="utf-8")
    _git(child, "add", "more.txt")
    _git(child, "commit", "-q", "-m", "more")
    _git(repo, "push", "-q", "origin", "child")
    return repo


def test_reap_with_gh_unreadable_keeps_the_worktree_and_prints_why(
    stacked: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = stacked

    def unreadable(*_a: object, **_k: object) -> frozenset[str]:
        raise GhError("gh is not installed")

    monkeypatch.setattr(branch_handover, "open_pr_branches", unreadable)
    _reap(repo)
    assert (repo / ".claude" / "worktrees" / _NAME).exists()
    out = capsys.readouterr().out
    assert "KEPT: pull request state unreadable (gh is not installed)" in out


def test_one_reap_reads_the_open_pull_requests_once(
    stacked: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = stacked
    calls: list[Path] = []

    def counted(repo_arg: Path, *_a: object, **_k: object) -> frozenset[str]:
        calls.append(repo_arg)
        return frozenset()

    monkeypatch.setattr(branch_handover, "open_pr_branches", counted)
    _reap(repo)
    assert len(calls) == 1


def test_reap_keeps_the_worktree_when_the_holder_is_gone(repo: Path) -> None:
    _delete_holder_upstream(repo)
    _reap(repo)
    assert (repo / ".claude" / "worktrees" / _NAME).exists()
    assert _git(repo, "branch", "--list", _NAME) != ""
