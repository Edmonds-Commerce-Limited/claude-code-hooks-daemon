"""A standing rescue is in no pool of the inventory either (#821).

The creation guard leaves a standing rescue out of the pools. The inventory behind the
stop guard, the sweep and the preflight must use the same rule: otherwise the branch the
stop guard advises (`git branch <name> <sha>`, a rescue) takes the open pool past the cap
and holds the stop it was advised to clear.
"""

from __future__ import annotations

import logging
import subprocess
import time
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_rescue_record
from claude_code_hooks_daemon.core.branch_creation import creation_report, read_pools
from claude_code_hooks_daemon.core.branch_inventory import BranchState, Pool, build_inventory
from claude_code_hooks_daemon.core.branch_records import TOUCHED_KEY
from claude_code_hooks_daemon.core.branch_rescue import rescue_proof
from claude_code_hooks_daemon.core.branch_rescue_record import RescueProof, record_rescue
from claude_code_hooks_daemon.core.branch_stop_gate import StopDecision, decide_stop
from claude_code_hooks_daemon.core.branch_stop_guard import StopCheck
from claude_code_hooks_daemon.core.branch_sweep import open_work_count, render_report
from claude_code_hooks_daemon.utils.git_branch_creation import created_branches
from tests.support.git_fixtures import git_setup_timeout

SESSION = "sess-rescue-inventory"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    ).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    root = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(remote), str(root))
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "config", "commit.gpgsign", "false")
    (root / ".git" / "info" / "exclude").write_text("untracked/\n")
    _git(root, "checkout", "-q", "-b", "main")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "push", "-q", "-u", "origin", "main")
    _git(root, "remote", "set-head", "origin", "main")
    return root


@pytest.fixture
def untracked(tmp_path: Path) -> Path:
    path = tmp_path / "untracked"
    path.mkdir()
    return path


def _own_open_branch(repo: Path, name: str) -> None:
    """An open branch one commit past main, pushed, touched by this session."""
    _git(repo, "switch", "-q", "-c", name, "main")
    (repo / f"{name}.txt").write_text(name)
    _git(repo, "add", f"{name}.txt")
    _git(repo, "commit", "-q", "-m", name)
    _git(repo, "push", "-q", "origin", name)
    _git(repo, "switch", "-q", "main")
    _git(repo, "config", "--add", f"branch.{name}.{TOUCHED_KEY}", f"{SESSION}:")


def _rescue(repo: Path, tmp_path: Path, config: BranchesConfig) -> str:
    """Make a reflog-only commit in a detached worktree and rescue it as ``rescued``."""
    tree = tmp_path / "det"
    _git(repo, "worktree", "add", "-q", "--detach", str(tree), "main")
    (tree / "w.txt").write_text("w")
    _git(tree, "add", "w.txt")
    _git(tree, "commit", "-q", "-m", "work")
    sha = _git(tree, "rev-parse", "HEAD").strip()
    _git(tree, "checkout", "-q", "--detach", "main")
    proof = rescue_proof(tree, created_branches(f"git branch rescued {sha}")[0], config)
    assert isinstance(proof, RescueProof), proof
    _git(tree, "branch", "rescued", sha)
    record_rescue(tree, "rescued", proof, config)
    return sha


def _decide(repo: Path, untracked: Path, config: BranchesConfig) -> StopDecision:
    return decide_stop(
        repo,
        config,
        untracked,
        session_id=SESSION,
        agent_id=None,
        handoff=False,
        now=time.time(),
    )


def _config() -> BranchesConfig:
    return BranchesConfig.model_validate(
        {"default": "main", "wip": {"cap": 2, "creation_grace": 0, "mode": "block"}}
    )


class TestTheInventoryLeavesAStandingRescueOut:
    def test_it_is_not_open_work(self, repo: Path, tmp_path: Path) -> None:
        config = _config()
        _own_open_branch(repo, "work-a")
        before = open_work_count(build_inventory(repo, config))
        _rescue(repo, tmp_path, config)
        inventory = build_inventory(repo, config)
        assert inventory.records["rescued"].state is BranchState.RESCUED
        assert open_work_count(inventory) == before

    def test_a_new_commit_makes_it_open_work_again(self, repo: Path, tmp_path: Path) -> None:
        config = _config()
        _own_open_branch(repo, "work-a")
        before = open_work_count(build_inventory(repo, config))
        _rescue(repo, tmp_path, config)
        _git(repo, "switch", "-q", "rescued")
        (repo / "more.txt").write_text("more")
        _git(repo, "add", "more.txt")
        _git(repo, "commit", "-q", "-m", "more")
        _git(repo, "switch", "-q", "main")
        assert open_work_count(build_inventory(repo, config)) == before + 1

    def test_it_is_open_work_after_its_window(
        self, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        config = _config()
        _own_open_branch(repo, "work-a")
        before = open_work_count(build_inventory(repo, config))
        _rescue(repo, tmp_path, config)
        later = time.time() + 25 * 3600
        monkeypatch.setattr(time, "time", lambda: later)
        assert open_work_count(build_inventory(repo, config)) == before + 1


class TestTheSweepShowsAStandingRescue:
    def test_the_report_lists_it_with_when_it_ends(self, repo: Path, tmp_path: Path) -> None:
        """In no pool, so it must be in the report: the agent has to land it in its window."""
        config = _config()
        _rescue(repo, tmp_path, config)
        report = render_report(build_inventory(repo, config), config, cap=config.wip.cap)
        title = next(i for i, line in enumerate(report) if line.startswith("Rescued"))
        assert "max_age_hours" in report[title]
        assert report[title + 1].lstrip().startswith("rescued")


class TestAPushedRescue:
    """Pushing a rescue is the natural next step; the remote copy is the same rescue."""

    def test_the_inventory_and_the_creation_guard_both_leave_it_out(
        self, repo: Path, tmp_path: Path
    ) -> None:
        config = _config()
        _own_open_branch(repo, "work-a")
        inventory_before = open_work_count(build_inventory(repo, config))
        guard_before = read_pools(repo, config).counts[Pool.OPEN]
        _rescue(repo, tmp_path, config)
        _git(repo, "push", "-q", "origin", "rescued")
        inventory = build_inventory(repo, config)
        assert inventory.records["rescued"].state is BranchState.RESCUED
        assert open_work_count(inventory) == inventory_before
        pools = read_pools(repo, config)
        assert all("rescued" not in work.names for work in pools.groups[Pool.OPEN])
        assert pools.counts[Pool.OPEN] == guard_before
        assert guard_before < config.wip.cap
        assert creation_report(repo, config, "next-work").may_create

    def test_a_remote_copy_past_the_rescued_commit_is_open_work_in_both(
        self, repo: Path, tmp_path: Path
    ) -> None:
        config = _config()
        _own_open_branch(repo, "work-a")
        inventory_before = open_work_count(build_inventory(repo, config))
        guard_before = read_pools(repo, config).counts[Pool.OPEN]
        sha = _rescue(repo, tmp_path, config)
        later = tmp_path / "later"
        _git(repo, "worktree", "add", "-q", "--detach", str(later), sha)
        (later / "later.txt").write_text("later")
        _git(later, "add", "later.txt")
        _git(later, "commit", "-q", "-m", "later work")
        _git(later, "push", "-q", "origin", "HEAD:refs/heads/rescued")
        _git(repo, "fetch", "-q", "origin")
        inventory = build_inventory(repo, config)
        assert inventory.records["rescued"].state is not BranchState.RESCUED
        assert open_work_count(inventory) == inventory_before + 1
        pools = read_pools(repo, config)
        assert any("rescued" in work.names for work in pools.groups[Pool.OPEN])
        assert pools.counts[Pool.OPEN] == guard_before + 1
        assert guard_before + 1 == config.wip.cap
        assert not creation_report(repo, config, "next-work").may_create


class TestTheRecordReader:
    def test_a_complete_record_reads_with_no_warning(
        self, repo: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """git config -z ends in a NUL; that empty tail is not a nameless broken record."""
        config = _config()
        sha = _rescue(repo, tmp_path, config)
        caplog.clear()
        with caplog.at_level(logging.DEBUG, logger=branch_rescue_record.__name__):
            records = branch_rescue_record.read_rescue_records(repo)
        assert set(records) == {"rescued"}
        assert records["rescued"].sha == sha
        assert [r.getMessage() for r in caplog.records] == []


class TestTheStopAfterARescue:
    def test_the_rescue_the_stop_guard_advises_does_not_hold_the_stop(
        self, repo: Path, untracked: Path, tmp_path: Path
    ) -> None:
        config = _config()
        _own_open_branch(repo, "work-a")
        _own_open_branch(repo, "work-b")
        # At the cap (2 of 2): the session's own open branches are not over it.
        decision = _decide(repo, untracked, config)
        assert StopCheck.OVER_CAP.value not in (decision.reason or "")
        _rescue(repo, tmp_path, config)
        decision = _decide(repo, untracked, config)
        assert StopCheck.OVER_CAP.value not in (decision.reason or "")
        assert not any(StopCheck.OVER_CAP.value in line for line in decision.context)
