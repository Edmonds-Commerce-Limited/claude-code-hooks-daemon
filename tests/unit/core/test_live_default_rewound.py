"""Merged means ancestry of the LIVE default: a rewound or unreachable remote keeps the branch.

Real git with a bare origin. The remote's main is rewound behind a branch that was merged
into it, and the clone is not fetched, so its tracking ref still says "merged". Every
automatic delete route must keep the branch.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_cleanup
from claude_code_hooks_daemon.core.active_wip import add_active_wip
from claude_code_hooks_daemon.core.branch_cleanup import clean_sweep, delete_if_merged
from claude_code_hooks_daemon.core.merged_worktree_disposal import default_merged_proof
from claude_code_hooks_daemon.core.worktree_reaping import (
    LandedProof,
    decided_branch_delete,
    landed_proof_fn,
)
from tests.support.commit_refusal import assert_commits_refused

_CONFIG = BranchesConfig()
_TARGETS = ("refs/remotes/origin/main", "main")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _has(repo: Path, name: str) -> bool:
    found = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", f"refs/heads/{name}"],
        capture_output=True,
        text=True,
        check=False,
    )
    return found.returncode == 0


@pytest.fixture
def merged(tmp_path: Path) -> Path:
    """A clone whose ``done`` branch is merged into main, with origin's main then rewound."""
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    root = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(remote), str(root))
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "config", "commit.gpgsign", "false")
    _git(root, "checkout", "-q", "-b", "main")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "push", "-q", "-u", "origin", "main")
    _git(root, "remote", "set-head", "origin", "main")
    base = _git(root, "rev-parse", "main")
    tree = _git(root, "rev-parse", "main^{tree}")
    tip = _git(root, "commit-tree", tree, "-p", base, "-m", "done work")
    _git(root, "update-ref", "refs/heads/done", tip)
    _git(root, "push", "-q", "origin", "done:done")
    _git(root, "merge", "-q", "--no-ff", "-m", "merge done", "done")
    _git(root, "push", "-q", "origin", "main")
    _git(remote, "update-ref", "refs/heads/main", base)
    return root


@pytest.fixture
def unreachable(merged: Path) -> Path:
    _git(merged, "remote", "set-url", "origin", str(merged.parent / "missing.git"))
    return merged


class TestRewoundRemote:
    def test_the_reaper_decision_keeps_the_branch(self, merged: Path) -> None:
        reason = decided_branch_delete(merged, "done")

        assert reason is not None
        assert _has(merged, "done")

    def test_the_reaper_proof_is_none(self, merged: Path) -> None:
        assert landed_proof_fn(merged, _TARGETS, config=_CONFIG)("done") is None

    def test_delete_if_merged_keeps_the_branch(self, merged: Path) -> None:
        report = delete_if_merged(merged, "done", config=_CONFIG, default="main")

        assert report.deleted == ()
        assert _has(merged, "done")

    def test_clean_sweep_keeps_the_branch(self, merged: Path) -> None:
        report = clean_sweep(merged, _CONFIG, dry_run=False, live_check=lambda _n, _t: None)

        assert report.deleted == ()
        assert _has(merged, "done")

    def test_the_disposal_proof_refuses(self, merged: Path) -> None:
        tree = merged.parent / "wt-done"
        _git(merged, "worktree", "add", "-q", str(tree), "done")

        reason = default_merged_proof(_CONFIG, "main")(tree)

        assert reason is not None
        assert "live" in reason


class TestSquashMerged:
    """A squash-merged branch is not an ancestor of the default; it is removable only as superseded."""

    @pytest.fixture
    def squashed(self, tmp_path: Path) -> Path:
        remote = tmp_path / "remote.git"
        _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
        root = tmp_path / "repo"
        _git(tmp_path, "clone", "-q", str(remote), str(root))
        _git(root, "config", "user.email", "t@example.com")
        _git(root, "config", "user.name", "t")
        _git(root, "config", "commit.gpgsign", "false")
        _git(root, "checkout", "-q", "-b", "main")
        _git(root, "commit", "-q", "--allow-empty", "-m", "root")
        _git(root, "push", "-q", "-u", "origin", "main")
        _git(root, "remote", "set-head", "origin", "main")
        _git(root, "checkout", "-q", "-b", "sq")
        (root / "f.txt").write_text("work\n")
        _git(root, "add", "f.txt")
        _git(root, "commit", "-q", "-m", "work")
        _git(root, "push", "-q", "origin", "sq:sq")
        _git(root, "checkout", "-q", "main")
        _git(root, "merge", "-q", "--squash", "sq")
        _git(root, "commit", "-q", "-m", "squash sq")
        _git(root, "push", "-q", "origin", "main")
        return root

    @pytest.fixture
    def squashed_with_extra(self, squashed: Path) -> Path:
        """The same, but ``sq`` has one more commit that the squash never took."""
        _git(squashed, "checkout", "-q", "sq")
        (squashed / "g.txt").write_text("more\n")
        _git(squashed, "add", "g.txt")
        _git(squashed, "commit", "-q", "-m", "more")
        _git(squashed, "push", "-q", "origin", "sq:sq")
        _git(squashed, "checkout", "-q", "main")
        return squashed

    # Owner rule (#628 item 5): the squash commit on the FRESH live default carries the
    # branch's only commit byte-exactly (its patch id is equal), so the work survives
    # there and the branch is removable. Origin's main is not rewound in this scenario.
    def test_the_reaper_decision_deletes_the_superseded_branch(self, squashed: Path) -> None:
        assert decided_branch_delete(squashed, "sq") is None
        assert not _has(squashed, "sq")

    def test_the_reaper_proof_is_superseded(self, squashed: Path) -> None:
        proof = landed_proof_fn(squashed, _TARGETS, config=_CONFIG)("sq")
        assert isinstance(proof, LandedProof)
        assert proof.tier == "superseded"

    def test_delete_if_merged_deletes_the_superseded_branch(self, squashed: Path) -> None:
        report = delete_if_merged(squashed, "sq", config=_CONFIG, default="main")

        assert report.deleted == ("sq",)
        assert not _has(squashed, "sq")

    def test_a_rewound_live_default_no_longer_holds_the_work(self, squashed: Path) -> None:
        """The tracking ref still holds the squash, the live default does not: keep it."""
        remote = squashed.parent / "remote.git"
        _git(remote, "update-ref", "refs/heads/main", _git(squashed, "rev-parse", "main~1"))

        assert decided_branch_delete(squashed, "sq") is not None
        assert_commits_refused(landed_proof_fn(squashed, _TARGETS, config=_CONFIG)("sq"))
        assert _has(squashed, "sq")

    def test_the_reaper_decision_keeps_a_branch_with_an_unpicked_commit(
        self, squashed_with_extra: Path
    ) -> None:
        assert decided_branch_delete(squashed_with_extra, "sq") is not None
        assert _has(squashed_with_extra, "sq")

    def test_the_reaper_proof_is_none_with_an_unpicked_commit(
        self, squashed_with_extra: Path
    ) -> None:
        answer = landed_proof_fn(squashed_with_extra, _TARGETS, config=_CONFIG)("sq")
        assert_commits_refused(answer)

    def test_delete_if_merged_keeps_a_branch_with_an_unpicked_commit(
        self, squashed_with_extra: Path
    ) -> None:
        report = delete_if_merged(squashed_with_extra, "sq", config=_CONFIG, default="main")

        assert report.deleted == ()
        assert _has(squashed_with_extra, "sq")

    def test_clean_sweep_keeps_a_branch_with_an_unpicked_commit(
        self, squashed_with_extra: Path
    ) -> None:
        report = clean_sweep(
            squashed_with_extra, _CONFIG, dry_run=False, live_check=lambda _n, _t: None
        )

        assert report.deleted == ()
        assert _has(squashed_with_extra, "sq")


class TestLedgeredBetweenPlanAndApply:
    """The remote copy of a branch ledgered after the plan was made is not deleted."""

    @pytest.fixture
    def landed(self, merged: Path) -> Path:
        # `merged` rewound origin's main; put it back so `done` is merged on the live default.
        remote = merged.parent / "remote.git"
        _git(remote, "update-ref", "refs/heads/main", _git(merged, "rev-parse", "main"))
        return merged

    def _plan(self, repo: Path) -> branch_cleanup._BulkPlan:
        return branch_cleanup._BulkPlan(
            repo=repo,
            config=_CONFIG,
            default="main",
            proven=frozenset(),
            remote_tips={"done": _git(repo, "rev-parse", "done")},
            worktrees={},
            untracked=repo.parent / "untracked",
        )

    def _remote_has(self, repo: Path) -> bool:
        return bool(_git(repo, "ls-remote", "--heads", "origin", "done"))

    def test_an_unledgered_branch_is_deleted_remotely(self, landed: Path) -> None:
        outcome = branch_cleanup._Outcome()

        branch_cleanup._run_batch(self._plan(landed), ["done"], outcome)

        assert not self._remote_has(landed)

    def test_a_ledgered_branch_keeps_its_remote_copy(self, landed: Path) -> None:
        plan = self._plan(landed)
        add_active_wip(landed, "done", "seat-a", "started late", remote="origin")
        outcome = branch_cleanup._Outcome()

        branch_cleanup._run_batch(plan, ["done"], outcome)

        assert self._remote_has(landed)
        assert any("active wip" in line for line in outcome.skipped)


class TestUnreachableRemote:
    def test_the_reaper_decision_keeps_the_branch(self, unreachable: Path) -> None:
        reason = decided_branch_delete(unreachable, "done")

        assert reason is not None
        assert _has(unreachable, "done")

    def test_the_reaper_proof_is_none(self, unreachable: Path) -> None:
        assert landed_proof_fn(unreachable, _TARGETS, config=_CONFIG)("done") is None

    def test_the_disposal_proof_refuses(self, unreachable: Path) -> None:
        tree = unreachable.parent / "wt-done"
        _git(unreachable, "worktree", "add", "-q", str(tree), "done")

        reason = default_merged_proof(_CONFIG, "main")(tree)

        assert reason is not None
        assert "could not be read" in reason
