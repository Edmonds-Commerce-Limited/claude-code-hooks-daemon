"""The active-wip ledger counts against ``branches.wip.cap`` (Plan 00665)."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig, BranchWipConfig
from claude_code_hooks_daemon.core import branch_creation, branch_stacks, branch_sweep
from claude_code_hooks_daemon.core.active_wip import ActiveWipError, add_active_wip
from claude_code_hooks_daemon.core.branch_inventory import Pool, build_inventory
from claude_code_hooks_daemon.core.branch_stacks import (
    LedgerCharge,
    WorkStack,
    active_wip_json,
    active_wip_line,
    ledger_charge,
    open_work_charge,
)
from tests.conftest import HERMETIC_GIT_EMAIL


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env={**os.environ},
    ).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.email", HERMETIC_GIT_EMAIL)
    _git(path, "config", "user.name", "t")
    (path / "base.txt").write_text("base\n", encoding="utf-8")
    _git(path, "add", "base.txt")
    _git(path, "commit", "-q", "-m", "base")
    return path


def _branch(repo: Path, name: str) -> None:
    _git(repo, "checkout", "-q", "-b", name, "main")
    (repo / f"{name.replace('/', '-')}.txt").write_text(name, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", name)
    _git(repo, "checkout", "-q", "main")


def _config(cap: int = 5) -> BranchesConfig:
    return BranchesConfig(
        default="main",
        remote="origin",
        wip=BranchWipConfig(cap=cap, count_remote=True, creation_grace=0),
    )


def _ledger(repo: Path, *names: str) -> None:
    for name in names:
        add_active_wip(repo, name, "seat-a", "held on purpose", remote="origin")


class TestOpenWorkChargeExtra:
    def test_extra_adds_to_the_stack_charge(self) -> None:
        stacks = [WorkStack(("a",)), WorkStack(("b",))]
        assert open_work_charge(stacks, 5, ledger_extra=3) == 5

    def test_extra_defaults_to_nothing(self) -> None:
        assert open_work_charge([WorkStack(("a",))], 5) == 1


class TestLedgerCharge:
    def test_ledgered_branch_already_open_is_not_counted_twice(self, repo: Path) -> None:
        _branch(repo, "work-a")
        _ledger(repo, "work-a")
        charge = ledger_charge(repo, "origin", {"work-a"})
        assert (charge.entries, charge.extra, charge.stale) == (1, 0, False)

    def test_ledgered_name_with_no_branch_still_counts(self, repo: Path) -> None:
        _ledger(repo, "held-elsewhere")
        charge = ledger_charge(repo, "origin", set())
        assert (charge.entries, charge.extra) == (1, 1)

    def test_empty_ledger_counts_nothing(self, repo: Path) -> None:
        assert ledger_charge(repo, "origin", set()) == LedgerCharge(0, 0, False)

    def test_unreadable_ledger_is_marked_unreadable_not_empty(self, repo: Path) -> None:
        with patch.object(branch_stacks, "read_active_wip", side_effect=ActiveWipError("boom")):
            charge = ledger_charge(repo, "origin", set())
        assert charge == LedgerCharge(0, 0, True, unreadable=True, error="boom")

    def test_a_corrupt_ledger_ref_is_unreadable(self, repo: Path) -> None:
        tree = _git(repo, "rev-parse", "HEAD^{tree}").strip()
        _git(repo, "update-ref", "refs/hooks-daemon/active-wip", tree)
        charge = ledger_charge(repo, "origin", set())
        assert charge.unreadable

    def test_failed_fetch_counts_the_last_local_copy_and_marks_it_stale(self, repo: Path) -> None:
        _ledger(repo, "held-elsewhere")
        _git(repo, "remote", "add", "origin", str(repo / "no-such-remote"))
        charge = ledger_charge(repo, "origin", set(), fetch=True)
        assert (charge.entries, charge.extra, charge.stale) == (1, 1, True)


class TestPoolCount:
    def test_creation_count_includes_held_wip(self, repo: Path) -> None:
        _branch(repo, "work-a")
        _ledger(repo, "work-a", "held-elsewhere")
        assert branch_creation.open_work_charge(repo, _config()) == 2

    def test_creation_count_unchanged_without_a_ledger(self, repo: Path) -> None:
        _branch(repo, "work-a")
        assert branch_creation.open_work_charge(repo, _config()) == 1

    def test_creation_report_refuses_when_the_ledger_fills_the_cap(self, repo: Path) -> None:
        _branch(repo, "work-a")
        _ledger(repo, "held-1", "held-2")
        report = branch_creation.creation_report(repo, _config(cap=3), "new-work")
        assert not report.may_create

    def test_creation_is_refused_when_the_ledger_cannot_be_read(self, repo: Path) -> None:
        _branch(repo, "work-a")
        with patch.object(branch_stacks, "read_active_wip", side_effect=ActiveWipError("boom")):
            report = branch_creation.creation_report(repo, _config(cap=10), "new-work")
        assert not report.may_create
        text = "\n".join(branch_creation.render_creation_report(report))
        assert "active-wip ledger cannot be read (boom)" in text

    def test_creation_with_the_wip_mode_off_ignores_an_unreadable_ledger(self, repo: Path) -> None:
        config = BranchesConfig(default="main", remote="origin", wip=BranchWipConfig(mode="off"))
        with patch.object(branch_stacks, "read_active_wip", side_effect=ActiveWipError("boom")):
            assert branch_creation.creation_report(repo, config, "new-work").may_create


class TestSweepAndPreflightAgree:
    def test_one_number_with_a_ledgered_branch_present(self, repo: Path) -> None:
        _branch(repo, "work-a")
        _ledger(repo, "work-a", "held-elsewhere")
        inventory = build_inventory(repo, _config())
        expected = branch_creation.open_work_charge(repo, _config())
        assert expected == 2
        assert branch_sweep.pool_count(inventory, Pool.OPEN) == expected
        assert branch_sweep.open_work_count(inventory) == expected

    def test_the_rendered_pool_line_carries_the_ledger_charge(self, repo: Path) -> None:
        _ledger(repo, "held-elsewhere")
        lines = branch_sweep.pool_count_lines(build_inventory(repo, _config()), _config(), cap=5)
        assert any(": 1 of 5" in line for line in lines)


class TestRendering:
    def test_line_labels_the_held_list_and_never_prints_it_against_the_cap(self) -> None:
        line = active_wip_line(LedgerCharge(2, 1, False))
        assert (
            line
            == "Held-open list (active wip): 2 entries, 1 of them charged on top of the open pool"
        )
        assert "cap" not in line

    def test_line_marks_a_stale_count(self) -> None:
        line = active_wip_line(LedgerCharge(2, 1, True))
        assert line.endswith("open pool (possibly stale)")

    def test_json_carries_count_cap_and_stale(self) -> None:
        document = active_wip_json(LedgerCharge(2, 1, True), 10)
        assert json.loads(json.dumps(document)) == {"count": 2, "cap": 10, "stale": True}
