"""Every branch-limit refusal lists the valid routes, and none offers a destructive one."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
from tests.support.ladder_repo import add_open_branches, init_repo

from claude_code_hooks_daemon.config.models import (
    BranchesConfig,
    BranchParkedConfig,
    BranchWipConfig,
)
from claude_code_hooks_daemon.constants.branch_guard import (
    BRANCH_LIMIT_PRINCIPLE,
    VALID_ROUTES,
)
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.branch_creation import creation_report, render_creation_report
from claude_code_hooks_daemon.handlers.pre_tool_use.branch_creation_guard import (
    BranchCreationGuardHandler,
)

#: One stable phrase per route, in the order the refusal states them.
ROUTE_PHRASES = (
    "land it",
    "release/*",
    "branches.integration_lines",
    "branch-reject request",
    "park it with a reason",
    "raise the limit",
    "branches.wip.cap",
)

#: Forced or destructive forms no refusal may suggest.
FORBIDDEN = ("--force", "push -f", "reset --hard", "branch -D", " -D ", "worktree remove")


def _assert_routes(text: str) -> None:
    assert "Valid routes, in order" in text
    routes = text[text.index("Valid routes, in order") :]
    for phrase in ROUTE_PHRASES:
        assert phrase in routes, phrase
    positions = [routes.index(phrase) for phrase in ROUTE_PHRASES]
    assert positions == sorted(positions)
    for word in FORBIDDEN:
        assert word not in text, word


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


def _handler(root: Path, config: BranchesConfig) -> BranchCreationGuardHandler:
    handler = BranchCreationGuardHandler()
    handler._branches = config
    handler._project_root_override = root
    return handler


def _bash(command: str, cwd: Path) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


def test_the_shared_route_list_states_every_route() -> None:
    _assert_routes(VALID_ROUTES)
    assert "\n" not in VALID_ROUTES


def test_the_principle_carries_the_route_list() -> None:
    assert VALID_ROUTES in BRANCH_LIMIT_PRINCIPLE
    _assert_routes(BRANCH_LIMIT_PRINCIPLE)


def test_the_wip_cap_refusal_lists_the_routes(tmp_path: Path) -> None:
    root = init_repo(tmp_path)
    add_open_branches(root, 3)
    handler = _handler(root, BranchesConfig(wip=BranchWipConfig(cap=2, creation_grace=0)))
    result = handler.handle(_bash("git checkout -b fresh", root))
    assert result.decision == Decision.DENY
    assert result.reason is not None
    assert result.reason.startswith("BLOCKED [R-BRANCH-WIP-CAP]")
    _assert_routes(result.reason)


def test_the_new_work_refusal_lists_the_routes(tmp_path: Path) -> None:
    root = init_repo(tmp_path)
    add_open_branches(root, 11)
    handler = _handler(
        root, BranchesConfig(wip=BranchWipConfig(cap=10, creation_grace=2, count_remote=False))
    )
    hook_input = {
        "session_id": "s1",
        "tool_name": "Agent",
        "tool_input": {"prompt": "do work", "subagent_type": "general-purpose"},
        "cwd": str(root),
    }
    assert handler.matches(hook_input) is True
    result = handler.handle(hook_input)
    assert result.decision == Decision.DENY
    assert result.reason is not None
    _assert_routes(result.reason)


def test_the_parked_pool_refusal_and_preflight_report_list_the_routes(tmp_path: Path) -> None:
    root = init_repo(tmp_path)
    tree = _git(root, "rev-parse", "HEAD^{tree}").strip()
    head = _git(root, "rev-parse", "HEAD").strip()
    message = "park\n\nParked-Reason: waiting\nParked-By: t\n"
    for name in ("held", "held2"):
        work = _git(root, "commit-tree", tree, "-p", head, "-m", f"{name} work").strip()
        sha = _git(root, "commit-tree", tree, "-p", work, "-m", message).strip()
        _git(root, "update-ref", f"refs/heads/{name}", sha)
    config = BranchesConfig(wip=BranchWipConfig(cap=9, mode="block"), parked=BranchParkedConfig(cap=1))
    result = _handler(root, config).handle(_bash("git checkout -b fresh", root))
    assert result.reason is not None
    assert result.reason.startswith("BLOCKED [R-BRANCH-PARKED-POOL]")
    _assert_routes(result.reason)
    report = creation_report(root, config, None)
    _assert_routes("\n".join(render_creation_report(report)))


@pytest.mark.parametrize(
    "rule_id",
    ["R-BRANCH-WIP-CAP", "R-BRANCH-DORMANT", "R-BRANCH-PARKED-POOL", "R-BRANCH-MERGED-POOL"],
)
def test_no_rule_fix_offers_a_destructive_route(rule_id: str) -> None:
    by_id = {rule.rule_id: rule for rule in BranchCreationGuardHandler().get_rules()}
    for word in FORBIDDEN:
        assert word not in by_id[rule_id].fix
