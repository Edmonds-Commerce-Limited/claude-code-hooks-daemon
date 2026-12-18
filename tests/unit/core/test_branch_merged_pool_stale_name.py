"""R-BRANCH-MERGED-POOL: a stale group names its stale member, never a kept sibling (#730)."""

from __future__ import annotations

from pathlib import Path

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_creation as creation
from claude_code_hooks_daemon.core.branch_creation import Labels

TIP = "a" * 40
NOW = 2_000_000_000.0


def _ref(name: str) -> creation._Ref:
    return creation._Ref(
        name=name, tip=TIP, committed=NOW - 86400, local=True, refname=f"refs/heads/{name}"
    )


def _label(*, stale: bool) -> dict[str, str | None]:
    return {
        "group": "merged",
        "local_tip": TIP,
        "stale": "true" if stale else None,
    }


def _lines(names: list[str], labels: Labels, worktrees: dict[str, Path]) -> list[str]:
    groups = creation._work_groups([_ref(n) for n in names], labels=labels)
    stale = creation._stale_merged(groups)
    lines, _fixes = creation._merged_pool_lines(groups, stale, BranchesConfig(), NOW, worktrees)
    return lines


def test_group_names_the_stale_member_not_the_kept_first_one() -> None:
    labels = {"branch-a": _label(stale=False), "branch-b": _label(stale=True)}
    lines = _lines(["branch-a", "branch-b"], labels, {"branch-a": Path("/wt/a")})
    entry = next(line for line in lines if "[STALE]" in line)
    assert "branch-b" in entry
    assert "branch-a" not in entry
    text = "\n".join(lines)
    assert "branch-keep branch-b --reason" in text
    assert "branch-keep branch-a" not in text


def test_keeping_the_first_member_leaves_the_line_naming_the_stale_one() -> None:
    labels = {"branch-a": _label(stale=False), "branch-b": _label(stale=True)}
    lines = _lines(["branch-a", "branch-b"], labels, {})
    entry = next(line for line in lines if "[STALE]" in line)
    assert "branch-b" in entry
    assert "branch-keep branch-b --reason" in "\n".join(lines)


def test_deleting_the_stale_member_clears_the_stale_line() -> None:
    labels = {"branch-a": _label(stale=False)}
    lines = _lines(["branch-a"], labels, {"branch-a": Path("/wt/a")})
    assert not any("[STALE]" in line for line in lines)


def test_first_member_stale_alone_is_still_named() -> None:
    labels = {"branch-a": _label(stale=True), "branch-b": _label(stale=False)}
    lines = _lines(["branch-a", "branch-b"], labels, {})
    entry = next(line for line in lines if "[STALE]" in line)
    assert "branch-a" in entry
    assert "branch-keep branch-a --reason" in "\n".join(lines)
