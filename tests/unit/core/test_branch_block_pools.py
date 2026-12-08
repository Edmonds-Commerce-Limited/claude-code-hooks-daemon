"""A blocked branch has its own line, no pool and no park clock; the CLI writes it (Plan 00637 4.7)."""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_creation as creation_module
from claude_code_hooks_daemon.core import branch_inventory as inventory_module
from claude_code_hooks_daemon.core.branch_block import (
    BranchBlockError,
    announce_ended_blocks,
    default_lookups,
)
from claude_code_hooks_daemon.core.branch_creation import read_pools
from claude_code_hooks_daemon.core.branch_inventory import (
    BranchState,
    Pool,
    build_inventory,
    pool_of,
)
from claude_code_hooks_daemon.core.branch_sweep import pool_count, render_report
from claude_code_hooks_daemon.daemon import cli
from claude_code_hooks_daemon.daemon.cli import cmd_branch_block
from tests.support.git_fixtures import age_branch_reflog, git_setup_timeout

_CONFIG = BranchesConfig(default="main")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "commit.gpgsign=false", *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    root = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(remote), str(root))
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    (root / ".git" / "info" / "exclude").write_text("untracked/\n")
    _git(root, "checkout", "-q", "-b", "main")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "push", "-q", "-u", "origin", "main")
    _git(root, "remote", "set-head", "origin", "main")
    for name in ("work", "dep"):
        _git(root, "checkout", "-q", "-b", name, "main")
        (root / f"{name}.txt").write_text(name)
        _git(root, "add", f"{name}.txt")
        _git(root, "commit", "-q", "-m", name)
        age_branch_reflog(root, name)
    _git(root, "checkout", "-q", "main")
    return root


@pytest.fixture(autouse=True)
def _project_is_the_repo(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The CLI resolves the project root by installation markers; the fixture repo has none."""
    monkeypatch.setattr(cli, "get_project_path", lambda *_args, **_kwargs: repo)


def _args(repo: Path, name: str, on: str | None = None, lift: bool = False) -> argparse.Namespace:
    return argparse.Namespace(name=name, on=on, lift=lift, project_root=repo)


class TestPools:
    def test_a_blocked_branch_is_in_no_capped_pool(self, repo: Path) -> None:
        assert cmd_branch_block(_args(repo, "work", "dep")) == 0
        inventory = build_inventory(repo, _CONFIG)
        record = inventory.records["work"]
        assert (record.state, record.blocked_on) == (BranchState.BLOCKED, "branch:dep")
        assert pool_of(record.state) is None
        assert pool_count(inventory, Pool.OPEN) == 1
        assert [work.name for work in read_pools(repo, _CONFIG).groups[Pool.OPEN]] == ["dep"]

    def test_the_sweep_gives_it_its_own_line(self, repo: Path) -> None:
        cmd_branch_block(_args(repo, "work", "dep"))
        text = "\n".join(render_report(build_inventory(repo, _CONFIG), _CONFIG, cap=12))
        assert "Blocked (" in text
        assert "work:" in text
        assert "blocked on branch:dep" in text

    def test_it_returns_to_open_work_when_the_blocker_merges(self, repo: Path) -> None:
        cmd_branch_block(_args(repo, "work", "dep"))
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge dep", "dep")
        inventory = build_inventory(repo, _CONFIG)
        assert inventory.records["work"].state != BranchState.BLOCKED
        assert pool_of(inventory.records["work"].state) == Pool.OPEN
        assert "work" in [work.name for work in read_pools(repo, _CONFIG).groups[Pool.OPEN]]

    def test_an_unblocked_branch_is_ordinary_open_work(self, repo: Path) -> None:
        inventory = build_inventory(repo, _CONFIG)
        assert pool_of(inventory.records["work"].state) == Pool.OPEN


class TestUnreadableBlocks:
    """An unreadable block counts the branch as open work and never crashes a guard."""

    @staticmethod
    def _broken(*_args: object, **_kwargs: object) -> dict[str, object]:
        raise BranchBlockError("git config --get-regexp failed: boom")

    def test_the_inventory_counts_the_branch_open(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cmd_branch_block(_args(repo, "work", "dep"))
        monkeypatch.setattr(inventory_module, "read_block_records", self._broken)
        record = build_inventory(repo, _CONFIG).records["work"]
        assert pool_of(record.state) == Pool.OPEN

    def test_the_creation_guard_counts_the_branch_open(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cmd_branch_block(_args(repo, "work", "dep"))
        monkeypatch.setattr(creation_module, "read_block_records", self._broken)
        names = [work.name for work in read_pools(repo, _CONFIG).groups[Pool.OPEN]]
        assert "work" in names

    def test_an_unreadable_plan_tree_counts_the_branch_open(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from claude_code_hooks_daemon.core import branch_block

        def unreadable(_repo: Path) -> object:
            def read(_number: int) -> str | None:
                raise BranchBlockError("the plan tree could not be read")

            return read

        monkeypatch.setattr(branch_block, "_plan_status_reader", unreadable)
        _git(repo, "config", "branch.work.hooksDaemonBlockedOn", "plan:7")
        _git(repo, "config", "branch.work.hooksDaemonBlockedAt", "1000000000")
        record = build_inventory(repo, _CONFIG).records["work"]
        assert pool_of(record.state) == Pool.OPEN


class TestSweepAnnouncesEndedBlocks:
    def test_a_resolved_block_is_said_once_and_its_record_goes(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        cmd_branch_block(_args(repo, "work", "dep"))
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge dep", "dep")
        lines = announce_ended_blocks(repo, default_lookups(repo, "refs/heads/main"))
        assert lines == ["Block ended: work (branch:dep)"]
        assert announce_ended_blocks(repo, default_lookups(repo, "refs/heads/main")) == []


class TestCli:
    def test_lift_removes_the_block(self, repo: Path) -> None:
        cmd_branch_block(_args(repo, "work", "dep"))
        assert cmd_branch_block(_args(repo, "work", lift=True)) == 0
        assert build_inventory(repo, _CONFIG).records["work"].state != BranchState.BLOCKED

    def test_free_text_is_refused_and_writes_nothing(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert cmd_branch_block(_args(repo, "work", "waiting for the vendor")) == 1
        assert "names no checkable blocker" in capsys.readouterr().err
        assert build_inventory(repo, _CONFIG).records["work"].state != BranchState.BLOCKED

    def test_a_parked_branch_blocker_is_refused(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        from claude_code_hooks_daemon.core.branch_park import park_branch

        park_branch(repo, "dep", reason="waiting", remote="origin", commit=False, push=False)
        assert cmd_branch_block(_args(repo, "work", "dep")) == 1
        assert "parked" in capsys.readouterr().err

    def test_on_is_required_to_block(self, repo: Path) -> None:
        assert cmd_branch_block(_args(repo, "work")) == 2

    def test_lift_takes_no_on(self, repo: Path) -> None:
        assert cmd_branch_block(_args(repo, "work", "dep", lift=True)) == 2
