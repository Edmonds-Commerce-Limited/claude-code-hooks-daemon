"""A7: every branch-hygiene refusal names a fix that loses nothing and publishes nothing.

One row per refusal. Each provokes the refusal on a throwaway repository with a bare
remote, where ``work`` is UNPUBLISHED and holds unmerged commits, and checks the text the
refusal gives the agent. The table is compared with the rule registry, so a new
``R-BRANCH-*`` rule ID with no row (and no recorded reason it needs none) fails here.
"""

from __future__ import annotations

import re
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import (
    BranchesConfig,
    BranchMergedConfig,
    BranchParkedConfig,
    BranchWipConfig,
)
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import branch_stop_gate as gate
from claude_code_hooks_daemon.core.branch_creation import creation_report
from claude_code_hooks_daemon.core.branch_inventory import build_inventory
from claude_code_hooks_daemon.core.branch_removal_request import FiledRemoval, RemovalNotFiled
from claude_code_hooks_daemon.core.branch_stop_gate import decide_stop
from claude_code_hooks_daemon.core.branch_sweep import render_report, report_json, session_summary
from claude_code_hooks_daemon.handlers.pre_tool_use.branch_creation_guard import (
    BranchCreationGuardHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler
from tests.unit.core.test_branch_stop_guard_removal import AGENT, SESSION, _git, _work, repo

__all__ = ["repo"]

Row = Callable[[Path, Path, pytest.MonkeyPatch], list[str]]

#: What a fix line must never contain while the branch is unpublished and unmerged:
#: a push (it publishes, or deletes a remote ref), a force delete, a forced or hard
#: history change.
_FORBIDDEN = {
    "a push": re.compile(r"\bgit\s+(?:-C\s+\S+\s+)?push\b"),
    "a force branch delete": re.compile(r"\bgit\b[^\n`]*\bbranch\s+-[a-zA-Z]*D"),
    "a forced command": re.compile(r"--force(?![-\w])"),
    "a hard reset": re.compile(r"\breset\s+--hard\b"),
    "a ref delete": re.compile(r"\bupdate-ref\s+-d\b"),
}

#: R-BRANCH rules that are not a refusal to lose or publish an unmerged branch.
_NO_ROW_NEEDED = {
    RuleID.BRANCH_SINGLE_BRANCH_MODE: "refuses a branch creation; the fix is commit on the default",
    RuleID.BRANCH_REJECT_DISPATCH: "gates a reviewer dispatch; it names no fix for a branch",
}


def _unpublished_work(repo: Path, tmp_path: Path) -> None:
    """``work`` (unmerged, never pushed), plus a parked and a merged branch for the pools."""
    _work(repo, "work", creator=f"{SESSION}:{AGENT}")
    _work(repo, "work2", creator=f"{SESSION}:{AGENT}")
    tree = _git(repo, "rev-parse", "main^{tree}").strip()
    main = _git(repo, "rev-parse", "main").strip()
    unique = _git(repo, "commit-tree", tree, "-p", main, "-m", "held work").strip()
    parked = _git(
        repo,
        "commit-tree",
        tree,
        "-p",
        unique,
        "-m",
        "park\n\nParked-Reason: waiting\nParked-By: t\n",
    ).strip()
    _git(repo, "update-ref", "refs/heads/held", parked)
    _git(repo, "update-ref", "refs/heads/done", main)
    _git(repo, "commit", "-q", "--allow-empty", "-m", "main moves on")
    assert _git(repo, "ls-remote", "--heads", "origin", "work").strip() == ""


def _creation_texts(rule_id: str) -> Row:
    def row(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
        _unpublished_work(repo, tmp_path)
        config = BranchesConfig(
            wip=BranchWipConfig(cap=1, mode="block", creation_grace=0),
            parked=BranchParkedConfig(cap=1),
            merged=BranchMergedConfig(cap=1),
        )
        inventory = build_inventory(repo, config, cache_path=None)
        labels = {
            str(entry["name"]): {
                key: (None if entry.get(key) is None else str(entry[key]))
                for key in ("group", "action", "local_tip", "remote_tip")
            }
            for entry in report_json(inventory, cap=1, config=config)["branches"]
        }
        report = creation_report(
            repo, config, "fresh", labels=labels, now=time.time() + 400 * 86400
        )
        texts = [
            "\n".join((*section.lines, *section.fixes))
            for section in report.sections
            if section.rule_id == rule_id
        ]
        guard = BranchCreationGuardHandler()
        texts.extend(
            f"{rule.fix}\n{rule.blocked}" for rule in guard.get_rules() if rule.rule_id == rule_id
        )
        assert texts, f"{rule_id} was not provoked"
        return texts

    return row


def _stop_text(agent: str | None) -> Row:
    def row(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
        def refuse(*_args: object, **_kwargs: object) -> FiledRemoval:
            raise RemovalNotFiled("the no-value route is unavailable here")

        monkeypatch.setattr(gate, "file_removal", refuse)
        _work(repo, "work", creator=f"{SESSION}:{agent or ''}")
        decision = decide_stop(
            repo,
            BranchesConfig(),
            tmp_path / "untracked",
            session_id=SESSION,
            agent_id=agent,
            handoff=False,
            now=time.time(),
        )
        assert decision.reason is not None
        return [decision.reason]

    return row


def _destructive_text(command: str) -> Row:
    def row(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
        _work(repo, "work", creator=None)
        hook_input: dict[str, Any] = {
            "tool_name": "Bash",
            "tool_input": {"command": command},
            "cwd": str(repo),
        }
        result = DestructiveGitHandler().handle(hook_input)
        assert result.reason is not None
        return [_without_the_refused_command(result.reason)]

    return row


def _without_the_refused_command(reason: str) -> str:
    """The reason less its header and every `<name>` template: those describe what was refused."""
    body = "\n".join(reason.splitlines()[1:])
    return re.sub(r"`[^`\n]*<[^`\n]*>[^`\n]*`", "", body)


def _session_start_text(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    _unpublished_work(repo, tmp_path)
    config = BranchesConfig()
    inventory = build_inventory(repo, config, cache_path=None)
    lines = session_summary(inventory, config, cap=1, new_session=True)
    lines.extend(render_report(inventory, config, cap=1))
    assert any("work" in line for line in lines)
    return ["\n".join(lines)]


#: The table: refusal -> provoker returning the text that carries its fix lines.
ROWS: dict[str, Row] = {
    RuleID.BRANCH_WIP_CAP: _creation_texts(RuleID.BRANCH_WIP_CAP),
    RuleID.BRANCH_DORMANT: _creation_texts(RuleID.BRANCH_DORMANT),
    RuleID.BRANCH_PARKED_POOL: _creation_texts(RuleID.BRANCH_PARKED_POOL),
    RuleID.BRANCH_MERGED_POOL: _creation_texts(RuleID.BRANCH_MERGED_POOL),
    RuleID.BRANCH_STOP_GUARD: _stop_text(None),
    RuleID.BRANCH_SUBAGENT_STOP_GUARD: _stop_text(AGENT),
    RuleID.GIT_PUSH_DELETE_REMOTE: _destructive_text("git push origin --delete work"),
    RuleID.GIT_BRANCH_FORCE_DELETE: _destructive_text("git branch -D work"),
    "session-start": _session_start_text,
}


def _registered_branch_rules() -> set[str]:
    return {
        value
        for value in vars(RuleID).values()
        if isinstance(value, str) and value.startswith("R-BRANCH-")
    }


def test_every_branch_hygiene_rule_has_a_row() -> None:
    registered = _registered_branch_rules()
    missing = registered - set(ROWS) - set(_NO_ROW_NEEDED)
    assert not missing, f"branch-hygiene rule IDs with no A7 row: {sorted(missing)}"
    stale = (set(_NO_ROW_NEEDED) | {r for r in ROWS if r.startswith("R-BRANCH-")}) - registered
    assert not stale, f"rows for rule IDs that are not registered: {sorted(stale)}"


@pytest.mark.parametrize("rule_id", sorted(ROWS))
def test_the_fix_loses_nothing_and_publishes_nothing(
    rule_id: str, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    texts = ROWS[rule_id](repo, tmp_path, monkeypatch)
    for text in texts:
        for what, pattern in _FORBIDDEN.items():
            assert not pattern.search(text), f"{rule_id} offers {what}:\n{text}"
    assert (
        subprocess.run(
            ["git", "-C", str(repo), "ls-remote", "--heads", "origin", "work"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        == ""
    )
