"""The branch stop guard flags uncommitted plan work in the meta worktree (Plan 00649, DESIGN T5c).

It never demands a push or a park for the `plans` branch the way it does for a work branch:
the finding is advisory and points at `plans commit`.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_inventory import build_inventory
from claude_code_hooks_daemon.core.branch_stop_guard import StopCheck, judge_stop


def git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, timeout=60)


def _make(repo: Path, storage: str) -> Path:
    config = repo / ".claude" / "hooks-daemon.yaml"
    config.parent.mkdir(parents=True)
    config.write_text(f"version: '2.0'\nplan_workflow:\n  storage: {storage}\n")
    meta = repo / "untracked" / "plan-meta"
    git(repo, "worktree", "add", "-b", "plans", str(meta))
    return meta


def _judge(repo: Path, exempt: list[str]) -> tuple[tuple[str, StopCheck, bool, str], ...]:
    cfg = BranchesConfig(exempt=exempt)
    judgement = judge_stop(
        repo, build_inventory(repo, cfg), cfg, session_id="s-meta", agent_id=None
    )
    return tuple((f.branch, f.check, f.advisory, " ".join(f.commands)) for f in judgement.findings)


@pytest.fixture
def hybrid(tmp_git_repo: Path) -> tuple[Path, Path]:
    return tmp_git_repo, _make(tmp_git_repo, "hybrid")


def test_uncommitted_plan_work_is_flagged_with_a_plans_commit_pointer(
    hybrid: tuple[Path, Path],
) -> None:
    repo, meta = hybrid
    (meta / "00700-x").mkdir()
    (meta / "00700-x" / "PLAN.md").write_text("x")
    findings = _judge(repo, ["plans"])
    assert len(findings) == 1
    branch, check, advisory, commands = findings[0]
    assert (branch, check, advisory) == ("plans", StopCheck.META_UNCOMMITTED, True)
    assert "plans commit" in commands


def test_a_clean_meta_worktree_is_not_flagged(hybrid: tuple[Path, Path]) -> None:
    repo, _meta = hybrid
    assert _judge(repo, ["plans"]) == ()


def test_committed_plan_work_never_demands_a_push_or_park(hybrid: tuple[Path, Path]) -> None:
    repo, meta = hybrid
    (meta / "PLAN.md").write_text("x")
    git(meta, "add", "PLAN.md")
    git(meta, "commit", "-q", "-m", "plan")
    assert _judge(repo, ["plans"]) == ()


def test_tree_storage_has_no_meta_check(tmp_git_repo: Path) -> None:
    meta = _make(tmp_git_repo, "tree")
    (meta / "PLAN.md").write_text("x")
    assert all(
        check is not StopCheck.META_UNCOMMITTED for _b, check, _a, _c in _judge(tmp_git_repo, [])
    )
