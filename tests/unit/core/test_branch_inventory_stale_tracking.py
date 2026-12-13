"""A remote-tracking ref whose branch the remote no longer has is not a branch (issue #245).

A branch deleted on the remote leaves ``refs/remotes/origin/<name>`` behind until a fetch
prunes it. The offline inventory cannot know, so it counts the ref as a merged branch
awaiting deletion. When the caller asked the remote (``branch-sweep``), that listing
settles it: the stale name leaves the records and is reported as already gone.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_sweep
from claude_code_hooks_daemon.core.branch_inventory import build_inventory
from claude_code_hooks_daemon.utils import remote_refs
from tests.support.git_fixtures import run_git

_CONFIG = BranchesConfig()


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """`gone` and `kept` are merged remote-only branches; `gone` is then deleted on the remote."""
    origin = tmp_path / "origin.git"
    work = tmp_path / "work"
    run_git(tmp_path, "init", "--bare", "--initial-branch=main", str(origin))
    run_git(tmp_path, "init", "--initial-branch=main", str(work))
    run_git(work, "config", "user.email", "t@example.invalid")
    run_git(work, "config", "user.name", "Tester")
    run_git(work, "config", "commit.gpgsign", "false")
    run_git(work, "remote", "add", "origin", str(origin))
    run_git(work, "commit", "--allow-empty", "-m", "base")
    run_git(work, "push", "-u", "origin", "main")
    run_git(work, "remote", "set-head", "origin", "main")
    for name in ("gone", "kept"):
        run_git(work, "branch", name, "main")
        run_git(work, "push", "origin", name)
        run_git(work, "branch", "-d", name)
    run_git(work, "fetch", "origin")
    # Deleted on the remote behind this clone's back: its tracking ref is now stale.
    run_git(origin, "branch", "-D", "gone")
    return work


def test_offline_the_stale_ref_still_counts_as_a_remote_only_branch(clone: Path) -> None:
    """No listing, no network: the inventory cannot tell, and says nothing about it."""
    inventory = build_inventory(clone, _CONFIG)
    assert "gone" in inventory.records
    assert inventory.stale_tracking == ()


def test_a_listing_drops_the_stale_ref_from_the_records(clone: Path) -> None:
    listing = remote_refs.list_remote_refs(clone, "origin")
    inventory = build_inventory(clone, _CONFIG, remote_refs=listing)
    assert "gone" not in inventory.records
    assert "kept" in inventory.records
    assert inventory.stale_tracking == ("gone",)


def test_a_lazy_listing_is_asked_when_a_remote_only_branch_exists(clone: Path) -> None:
    lazy = remote_refs.LazyRemoteRefs(clone, "origin")
    inventory = build_inventory(clone, _CONFIG, remote_refs=lazy)
    assert inventory.stale_tracking == ("gone",)


def test_a_failed_listing_leaves_every_record_in_place(clone: Path) -> None:
    failed = remote_refs.RemoteRefs("origin", failure="unreachable")
    inventory = build_inventory(clone, _CONFIG, remote_refs=failed)
    assert "gone" in inventory.records
    assert inventory.stale_tracking == ()


def test_the_json_report_names_the_stale_tracking_refs(clone: Path) -> None:
    listing = remote_refs.list_remote_refs(clone, "origin")
    inventory = build_inventory(clone, _CONFIG, remote_refs=listing)
    document = branch_sweep.report_json(inventory, cap=5, config=_CONFIG)
    assert document["stale_tracking"] == ["gone"]
    assert "gone" not in [entry["name"] for entry in document["branches"]]


def test_the_json_report_has_an_empty_stale_tracking_list_offline(clone: Path) -> None:
    document = branch_sweep.report_json(build_inventory(clone, _CONFIG), cap=5, config=_CONFIG)
    assert document["stale_tracking"] == []


def test_the_sweep_report_says_the_stale_name_is_already_gone(clone: Path) -> None:
    listing = remote_refs.list_remote_refs(clone, "origin")
    inventory = build_inventory(clone, _CONFIG, remote_refs=listing)
    text = "\n".join(branch_sweep.render_report(inventory, _CONFIG, cap=5))
    assert "Already gone from origin" in text
    assert "origin/gone" in text
    assert "git fetch --prune origin" in text
