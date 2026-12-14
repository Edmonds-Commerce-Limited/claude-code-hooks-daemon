"""The ledger's stale entries and the non-branch refs are reported, never acted on."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_creation
from claude_code_hooks_daemon.core.active_wip import add_active_wip, read_active_wip
from claude_code_hooks_daemon.core.branch_inventory import Pool, build_inventory
from claude_code_hooks_daemon.core.branch_sweep import pool_count
from claude_code_hooks_daemon.core.ledger_hygiene import (
    LedgerHygiene,
    hygiene_json,
    hygiene_lines,
    read_ledger_hygiene,
)

_CONFIG = BranchesConfig()


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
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
    return root


def _branch(repo: Path, name: str, *, merged: bool) -> None:
    tree = _git(repo, "rev-parse", "main^{tree}")
    tip = _git(repo, "commit-tree", tree, "-p", _git(repo, "rev-parse", "main"), "-m", name)
    _git(repo, "update-ref", f"refs/heads/{name}", tip)
    _git(repo, "push", "-q", "origin", f"{name}:{name}")
    if merged:
        _git(repo, "merge", "-q", "--no-ff", "-m", f"merge {name}", name)
        _git(repo, "push", "-q", "origin", "main")


class TestStaleEntries:
    def test_a_gone_branch_is_stale(self, repo: Path) -> None:
        add_active_wip(repo, "ghost", "seat-a", "was in progress")

        found = read_ledger_hygiene(repo, "origin")

        assert [name for name, _why in found.stale] == ["ghost"]
        reason = found.stale[0][1]
        assert "absent here and on the remote" in reason
        assert "another clone may still hold it" in reason

    def test_a_gone_entry_is_reported_only_and_keeps_counting(self, repo: Path) -> None:
        add_active_wip(repo, "ghost", "seat-a", "was in progress")

        read_ledger_hygiene(repo, "origin")

        held = read_active_wip(repo, remote="origin", fetch=False).entries
        assert [entry.branch for entry in held] == ["ghost"]

    def test_a_branch_held_only_on_the_live_remote_is_not_gone(self, repo: Path) -> None:
        _branch(repo, "elsewhere", merged=False)
        _git(repo, "update-ref", "-d", "refs/remotes/origin/elsewhere")
        _git(repo, "branch", "-D", "elsewhere")
        add_active_wip(repo, "elsewhere", "seat-a", "in progress")

        assert read_ledger_hygiene(repo, "origin").stale == ()

    def test_a_merged_branch_is_stale(self, repo: Path) -> None:
        _branch(repo, "done", merged=True)
        add_active_wip(repo, "done", "seat-a", "was in progress")

        found = read_ledger_hygiene(repo, "origin")

        assert [name for name, _why in found.stale] == ["done"]
        assert "merged" in found.stale[0][1]

    def test_a_live_unmerged_branch_is_not_stale(self, repo: Path) -> None:
        _branch(repo, "open", merged=False)
        add_active_wip(repo, "open", "seat-a", "in progress")

        assert read_ledger_hygiene(repo, "origin").stale == ()

    def test_reading_clears_nothing(self, repo: Path) -> None:
        add_active_wip(repo, "ghost", "seat-a", "was in progress")

        read_ledger_hygiene(repo, "origin")

        assert read_ledger_hygiene(repo, "origin").stale != ()


class TestNonBranchRefs:
    def test_every_ref_under_the_namespace_but_the_ledger_is_listed(self, repo: Path) -> None:
        add_active_wip(repo, "ghost", "seat-a", "was in progress")
        head = _git(repo, "rev-parse", "HEAD")
        _git(repo, "update-ref", "refs/hooks-daemon/scratch-one", head)
        _git(repo, "update-ref", "refs/hooks-daemon/nested/two", head)

        found = read_ledger_hygiene(repo, "origin")

        assert found.non_branch_refs == (
            "refs/hooks-daemon/nested/two",
            "refs/hooks-daemon/scratch-one",
        )

    def test_the_ledger_ref_alone_is_not_reported(self, repo: Path) -> None:
        add_active_wip(repo, "ghost", "seat-a", "was in progress")

        assert read_ledger_hygiene(repo, "origin").non_branch_refs == ()


class TestRemoteOnlyNonBranchRefs:
    def test_a_ref_that_exists_only_on_the_remote_is_listed(self, repo: Path) -> None:
        head = _git(repo, "rev-parse", "HEAD")
        _git(repo, "push", "-q", "origin", f"{head}:refs/hooks-daemon/only-remote")

        found = read_ledger_hygiene(repo, "origin")

        assert found.non_branch_refs == ("refs/hooks-daemon/only-remote",)
        assert found.remote_only_refs == ("refs/hooks-daemon/only-remote",)
        assert found.refs_unknown is None
        assert any("only-remote (remote only)" in line for line in hygiene_lines(found))

    def test_a_ref_held_on_both_sides_is_not_remote_only(self, repo: Path) -> None:
        head = _git(repo, "rev-parse", "HEAD")
        _git(repo, "update-ref", "refs/hooks-daemon/both", head)
        _git(repo, "push", "-q", "origin", "refs/hooks-daemon/both:refs/hooks-daemon/both")

        found = read_ledger_hygiene(repo, "origin")

        assert found.non_branch_refs == ("refs/hooks-daemon/both",)
        assert found.remote_only_refs == ()

    def test_the_remote_ledger_is_never_reported(self, repo: Path) -> None:
        add_active_wip(repo, "ghost", "seat-a", "was in progress")

        assert read_ledger_hygiene(repo, "origin").non_branch_refs == ()

    def test_a_failed_listing_says_unknown_not_clean(self, repo: Path, tmp_path: Path) -> None:
        _git(repo, "remote", "set-url", "origin", str(tmp_path / "no-such-remote.git"))

        found = read_ledger_hygiene(repo, "origin")

        assert found.refs_unknown is not None
        assert any("unknown, not clean" in line for line in hygiene_lines(found))
        assert hygiene_json(found)["non_branch_refs"] == {
            "count": 0,
            "refs": [],
            "unknown": found.refs_unknown,
        }

    def test_a_repository_with_no_remote_is_not_unknown(self, tmp_path: Path) -> None:
        solo = tmp_path / "solo"
        _git(tmp_path, "init", "-q", "-b", "main", str(solo))

        assert read_ledger_hygiene(solo, "origin").refs_unknown is None


class TestRendering:
    def test_a_clean_report_prints_nothing(self) -> None:
        assert hygiene_lines(LedgerHygiene()) == []

    def test_lines_name_each_stale_entry_with_its_fix_and_count_the_refs(self) -> None:
        found = LedgerHygiene(
            stale=(("ghost", "the branch is gone"),),
            non_branch_refs=("refs/hooks-daemon/x",),
        )

        lines = hygiene_lines(found)

        assert any("ghost" in line and "the branch is gone" in line for line in lines)
        assert any("active-wip clear ghost" in line for line in lines)
        assert any("1 non-branch ref" in line for line in lines)
        assert any("refs/hooks-daemon/x" in line for line in lines)

    def test_json_carries_both_lists_and_the_count(self) -> None:
        found = LedgerHygiene(
            stale=(("ghost", "the branch is gone"),), non_branch_refs=("refs/hooks-daemon/x",)
        )

        assert hygiene_json(found) == {
            "stale_entries": [{"branch": "ghost", "reason": "the branch is gone"}],
            "non_branch_refs": {"count": 1, "refs": ["refs/hooks-daemon/x"]},
        }


class TestALedgeredBranchIsCountedOnce:
    def test_the_sweep_counts_a_merged_ledgered_branch_in_the_open_pool_only(
        self, repo: Path
    ) -> None:
        _branch(repo, "done", merged=True)
        add_active_wip(repo, "done", "seat-a", "was in progress")
        inventory = build_inventory(repo, _CONFIG)

        assert pool_count(inventory, Pool.OPEN) == 1
        assert pool_count(inventory, Pool.MERGED) == 0

    def test_the_creation_guard_agrees(self, repo: Path) -> None:
        _branch(repo, "done", merged=True)
        add_active_wip(repo, "done", "seat-a", "was in progress")

        counts = branch_creation.read_pools(repo, _CONFIG).counts

        assert counts[Pool.OPEN] == 1
        assert counts[Pool.MERGED] == 0

    def test_an_unledgered_merged_branch_still_counts_as_merged(self, repo: Path) -> None:
        _branch(repo, "done", merged=True)

        assert pool_count(build_inventory(repo, _CONFIG), Pool.MERGED) == 1
