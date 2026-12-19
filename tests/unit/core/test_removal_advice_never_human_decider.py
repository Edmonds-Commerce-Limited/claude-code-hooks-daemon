"""Guard (#862): worktree and branch removal advice never makes a human the decider.

The owner's ruling: the daemon must in no way suggest a human has to sign off removing
a merged worktree. Every refusal names an agent action. This reads the REAL advice
strings and renderings, so a new human-decider wording fails the build.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import worktree_reaping
from claude_code_hooks_daemon.core.worktree_reaping import (
    MINIMUM_AGE_SECONDS,
    WorktreeState,
    reap_refusal_reason,
)
from claude_code_hooks_daemon.core.worktree_verdict import VerdictCounts, verdict_summary
from claude_code_hooks_daemon.handlers.pre_tool_use import destructive_git

_HUMAN_DECIDER = re.compile(
    r"(a|the) human('s)?\s+(decision|decides|decide|must|needs?|approv\w*|sign\w*)"
    r"|human'?s? (decision|approval|sign.?off)"
    r"|(ask|asks|asking) (a|the) human"
    r"|human is needed"
    r"|never an agent"
    r"|sign.?off"
    r"|human-only",
    re.IGNORECASE,
)


def _state(
    *,
    uncommitted_paths: tuple[str, ...] = (),
    commits_ahead_of_base: int = 0,
    live_process_pids: tuple[int, ...] = (),
    age_seconds: float = MINIMUM_AGE_SECONDS + 1,
    base_unread: bool = False,
    reflog_unheld: str = "",
) -> WorktreeState:
    return WorktreeState(
        name="wt",
        path=Path("/repo/.claude/worktrees/wt"),
        branch="wt",
        uncommitted_paths=uncommitted_paths,
        commits_ahead_of_base=commits_ahead_of_base,
        unlanded_patches=0,
        live_process_pids=live_process_pids,
        age_seconds=age_seconds,
        base_unread=base_unread,
        reflog_unheld=reflog_unheld,
    )


def _rendered_refusals() -> dict[str, str]:
    """One refusal per KEEP reason, rendered by the real code."""
    cases: dict[str, WorktreeState] = {
        "dirty": _state(uncommitted_paths=("a.log",)),
        "unmerged": _state(commits_ahead_of_base=3),
        "remote-unread": _state(base_unread=True),
        "live-process": _state(live_process_pids=(42,)),
        "young": _state(age_seconds=1.0),
        "reflog": _state(reflog_unheld="a" * 40),
    }
    rendered: dict[str, str] = {}
    for label, state in cases.items():
        reason = reap_refusal_reason(state)
        assert reason is not None, label
        rendered[label] = reason
    return rendered


def _all_advice() -> dict[str, str]:
    advice = {f"reap refusal ({k})": v for k, v in _rendered_refusals().items()}
    advice["destructive_git worktree-remove verbose"] = destructive_git._WORKTREE_REMOVE_VERBOSE
    advice["verdict summary"] = "\n".join(
        verdict_summary(
            VerdictCounts(kept=1, removable=1, human=1, foreign_side=1), reap_command="reap"
        )
    )
    return advice


@pytest.mark.parametrize("label", sorted(_all_advice()))
def test_no_removal_advice_makes_a_human_the_decider(label: str) -> None:
    text = _all_advice()[label]
    match = _HUMAN_DECIDER.search(text)
    found = match.group(0) if match else None
    assert found is None, f"{label}: human-decider wording {found!r}"


def test_the_guard_pattern_catches_the_wording_it_exists_for() -> None:
    for bad in (
        "is a human's decision, never an agent's",
        "Ask a human if none of those fits.",
        "A human is needed for the rest",
        "needs human sign-off",
    ):
        assert _HUMAN_DECIDER.search(bad), bad


def test_the_module_constant_is_read_not_copied() -> None:
    assert worktree_reaping._REFUSAL_ADVICE  # the advice the renderings are built from


class TestTheAgentRoute:
    def test_a_dirty_worktree_gets_the_inspect_land_rm_remove_route(self) -> None:
        text = _rendered_refusals()["dirty"]
        for needle in (
            "Inspect the listed paths",
            "commit",
            "push",
            "merge",
            "`rm`",
            "separate command",
            "150 paths",
            "git worktree remove <path>",
        ):
            assert needle in text, needle

    def test_unproven_commits_get_a_land_action(self) -> None:
        assert "push the branch and merge it" in _rendered_refusals()["unmerged"]

    def test_an_unreadable_remote_gets_a_reachability_action(self) -> None:
        assert "git ls-remote" in _rendered_refusals()["remote-unread"]

    def test_a_live_process_gets_a_stop_action(self) -> None:
        assert "exit" in _rendered_refusals()["live-process"]
