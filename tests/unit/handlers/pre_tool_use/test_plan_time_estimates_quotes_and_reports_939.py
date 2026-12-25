"""A refused time estimate is quoted, and a report may state a derived duration (GitHub #939).

A report under a plan holds analysis. A figure with a hedge word before it ("in about 23
months") is a result there, not a promise about the work. An effort or schedule statement
is refused in a report as in the plan itself.
"""

from typing import Any

import pytest

from claude_code_hooks_daemon.handlers.pre_tool_use.plan_time_estimates import (
    PlanTimeEstimatesHandler,
)

_PLAN = "/repo/CLAUDE/Plan/00042-drive-wear/PLAN.md"
_REPORT = "/repo/CLAUDE/Plan/00042-drive-wear/reports/review.md"
_DERIVED = "It runs at 2.6x the rated rate and spends the drive in about 23 months."


def _write(path: str, content: str) -> dict[str, Any]:
    return {"tool_name": "Write", "tool_input": {"file_path": path, "content": content}}


@pytest.fixture
def handler() -> PlanTimeEstimatesHandler:
    return PlanTimeEstimatesHandler()


@pytest.mark.parametrize(
    "line",
    [
        _DERIVED,
        "At that rate the disk is full in ~23 months.",
        "The outage lasted approximately 40 minutes.",
    ],
)
def test_a_report_may_state_a_derived_duration(
    handler: PlanTimeEstimatesHandler, line: str
) -> None:
    assert not handler.matches(_write(_REPORT, f"# Review\n\n{line}\n"))


@pytest.mark.parametrize(
    "line",
    [
        "**Estimated Effort**: 4 hours",
        "The migration takes about 3 days.",
        "Total: about 3 weeks",
        "ETA: 2 weeks",
        "The disk is full in about 23 months, and the fix needs 3 days.",
        "About 4 hours of work.",
        "Allow ~4h for this step.",
    ],
)
def test_a_report_may_not_state_an_effort(handler: PlanTimeEstimatesHandler, line: str) -> None:
    assert handler.matches(_write(_REPORT, f"# Review\n\n{line}\n"))


@pytest.mark.parametrize(
    "path",
    [
        _PLAN,
        "/repo/CLAUDE/Plan/00042-drive-wear/notes.md",
        "/repo/reports/Plan/00042-drive-wear/PLAN.md",
        "/repo/CLAUDE/Plan/00042-drive-wear/reports.md",
    ],
)
def test_the_same_line_outside_a_plans_reports_is_refused(
    handler: PlanTimeEstimatesHandler, path: str
) -> None:
    assert handler.matches(_write(path, _DERIVED))


def test_the_refusal_quotes_what_it_matched_and_its_line(handler: PlanTimeEstimatesHandler) -> None:
    result = handler.handle(_write(_PLAN, f"# Plan\n\nA line of text.\n{_DERIVED}\n"))
    assert "about 23 months" in (result.reason or "")
    assert "line 4 of the text" in (result.reason or "")
    assert "2.6x" not in (result.reason or "")


def test_the_quote_of_an_edit_comes_from_the_new_text(handler: PlanTimeEstimatesHandler) -> None:
    edit = {
        "tool_name": "Edit",
        "tool_input": {
            "file_path": _PLAN,
            "old_string": "takes 9 days",
            "new_string": "takes 8 hours",
        },
    }
    reason = handler.handle(edit).reason or ""
    assert "takes 8 hours" in reason
    assert "9 days" not in reason


def test_a_long_match_is_cut(handler: PlanTimeEstimatesHandler) -> None:
    line = f"Estimated Effort: {'word ' * 200}4 hours"
    reason = handler.handle(_write(_PLAN, line)).reason or ""
    assert "Estimated Effort: word" in reason
    assert "word " * 100 not in reason
