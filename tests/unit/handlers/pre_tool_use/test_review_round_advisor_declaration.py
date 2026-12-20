"""The review round key honours the dispatch declaration (#1002).

A plan cited only as evidence in a review prompt is not the key: a dispatch that
declares it is not plan work keys on the issue its declaration names (or a work
branch, or nothing), and a declared plan-folder path keys on that plan even when
another plan is cited first.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.review_round_advisor import (
    ReviewRoundAdvisorHandler,
    review_key,
)

_ISSUE_PROMPT = (
    "Not plan work: destination is issue #12, write findings to untracked/scratch/rr/out.md\n"
    "background: Plan 00276 explains the parser"
)


@pytest.mark.parametrize(
    ("description", "prompt", "key"),
    [
        ("review the parser fix", _ISSUE_PROMPT, "issue-12"),
        (
            "review the parser fix",
            "This is not plan work; save to untracked/scratch/rr/out.md. See Plan 00276.",
            None,
        ),
        (
            "review",
            "Not plan work. Branch worktree-parser-fix, cf. Plan 00276.",
            "branch-worktree-parser-fix",
        ),
        (
            "review round 2",
            "Background: Plan 00276. Write reports to CLAUDE/Plan/00500-parser/subagent-reports/.",
            "plan-500",
        ),
        ("Review plan 00463 branch", "", "plan-463"),
        ("review", "Logs are in untracked/logs/2026-12-20/run.txt; see Plan 00276.", "plan-276"),
        # A cited plan FILE is evidence too: the declaration still wins over its path.
        (
            "review",
            "Not plan work: review issue #1009; report to untracked/scratch/r.md. Context: "
            "CLAUDE/Plan/00652-hot-path-performance/DESIGN-hotspot3-narrowing.md",
            "issue-1009",
        ),
        # A numbered directory that is not a five-digit plan folder is not a plan.
        (
            "review",
            "Review the change to docs/02-setup/install.md on worktree-docs-x",
            "branch-worktree-docs-x",
        ),
        ("review src/01-a/x.py", "", None),
        ("review", "Plan work for CLAUDE/Plan/00500-parser/: review it", "plan-500"),
    ],
)
def test_the_declaration_decides_the_key(description: str, prompt: str, key: str | None) -> None:
    assert review_key(description, prompt) == key


def _dispatch(prompt: str) -> dict[str, Any]:
    return {
        "session_id": "s1",
        "tool_name": "Agent",
        "tool_input": {"description": "review the parser fix", "prompt": prompt},
    }


def test_rounds_of_non_plan_reviews_are_not_added_up_on_a_cited_plan(tmp_path: Path) -> None:
    handler = ReviewRoundAdvisorHandler()
    handler._untracked_override = tmp_path
    for _ in range(3):
        handler.commit_side_effects(_dispatch(_ISSUE_PROMPT), Decision.ALLOW)
    plan_round = _dispatch("Review Plan 00276.")
    assert handler.handle(plan_round).context == []
