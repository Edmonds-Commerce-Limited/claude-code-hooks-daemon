"""A3b: the sweep names a remote-only agent branch no local record accounts for (Plan 00665)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_inventory import build_inventory
from claude_code_hooks_daemon.core.branch_records import CREATOR_KEY
from claude_code_hooks_daemon.core.branch_sweep import (
    remote_agent_orphans,
    render_report,
    report_json,
    session_summary,
)

ORPHAN = "agent-orphan"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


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
    return root


def _pushed(repo: Path, name: str, *, keep_local: bool = False) -> None:
    _git(repo, "switch", "-q", "-c", name)
    (repo / f"{name}.txt").write_text("x\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", f"work {name}")
    _git(repo, "push", "-q", "-u", "origin", name)
    _git(repo, "switch", "-q", "main")
    if not keep_local:
        _git(repo, "branch", "-q", "-D", name)


def _names(repo: Path) -> list[str]:
    inventory = build_inventory(repo, BranchesConfig())
    return [r.name for r in remote_agent_orphans(repo, inventory)]


class TestRemoteAgentOrphans:
    def test_names_a_remote_only_unmerged_agent_branch(self, repo: Path) -> None:
        _pushed(repo, ORPHAN)
        assert _names(repo) == [ORPHAN]

    def test_a_merged_one_is_not_an_orphan(self, repo: Path) -> None:
        _pushed(repo, ORPHAN)
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge", f"origin/{ORPHAN}")
        _git(repo, "push", "-q", "origin", "main")
        assert _names(repo) == []

    def test_a_non_agent_remote_branch_is_not_named(self, repo: Path) -> None:
        _pushed(repo, "feature-x")
        assert _names(repo) == []

    def test_a_remote_agent_branch_with_a_local_copy_is_not_named(self, repo: Path) -> None:
        _pushed(repo, ORPHAN, keep_local=True)
        assert _names(repo) == []

    def test_a_creator_record_accounts_for_the_branch(self, repo: Path) -> None:
        _pushed(repo, ORPHAN)
        _git(repo, "config", f"branch.{ORPHAN}.{CREATOR_KEY}", "s:a")
        assert _names(repo) == []


class TestOrphanReporting:
    def test_report_names_it_with_a_runnable_no_push_no_delete_fix_line(self, repo: Path) -> None:
        _pushed(repo, ORPHAN)
        cfg = BranchesConfig()
        inventory = build_inventory(repo, cfg)
        orphans = remote_agent_orphans(repo, inventory)
        text = "\n".join(render_report(inventory, cfg, cap=5, orphans=orphans))
        assert ORPHAN in text
        assert f"branch-reject request {ORPHAN} --remote-only --reasons '" in text
        assert "git push" not in text

    def test_session_summary_names_it_on_a_resumed_session(self, repo: Path) -> None:
        _pushed(repo, ORPHAN)
        cfg = BranchesConfig()
        inventory = build_inventory(repo, cfg)
        orphans = remote_agent_orphans(repo, inventory)
        lines = session_summary(inventory, cfg, cap=5, new_session=False, orphans=orphans)
        assert any(ORPHAN in line and "--remote-only" in line for line in lines)

    def test_nothing_is_said_without_orphans(self, repo: Path) -> None:
        cfg = BranchesConfig()
        inventory = build_inventory(repo, cfg)
        assert session_summary(inventory, cfg, cap=5, new_session=False, orphans=()) == []

    def test_json_lists_them(self, repo: Path) -> None:
        _pushed(repo, ORPHAN)
        cfg = BranchesConfig()
        inventory = build_inventory(repo, cfg)
        orphans = remote_agent_orphans(repo, inventory)
        document = report_json(inventory, cap=5, config=cfg, orphans=orphans)
        assert document["remote_orphans"] == [ORPHAN]
