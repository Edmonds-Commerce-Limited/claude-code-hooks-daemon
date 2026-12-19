"""The branch-limit principle is printed once per creation report (#391, Plan 00668 Task 2.2).

Each full pool's section carries the principle so it can stand alone, but a report
with several full pools printed the same paragraph once per section, in one message.
"""

from __future__ import annotations

from claude_code_hooks_daemon.constants.branch_guard import BRANCH_LIMIT_PRINCIPLE
from claude_code_hooks_daemon.core.branch_creation import (
    CreationReport,
    ReportSection,
    creation_report_json,
    render_creation_report,
)


def _section(rule_id: str, head: str) -> ReportSection:
    return ReportSection(rule_id, True, True, (head, BRANCH_LIMIT_PRINCIPLE), ())


def test_several_full_pools_print_the_principle_once() -> None:
    report = CreationReport(
        (
            _section("R-BRANCH-WIP-CAP", "cap"),
            _section("R-BRANCH-DORMANT", "dormant"),
            _section("R-BRANCH-PARKED-POOL", "parked"),
        )
    )
    lines = render_creation_report(report)
    assert lines.count(BRANCH_LIMIT_PRINCIPLE) == 1
    assert [line for line in lines if line != BRANCH_LIMIT_PRINCIPLE] == [
        "cap",
        "dormant",
        "parked",
    ]


def test_one_full_pool_still_carries_the_principle() -> None:
    lines = render_creation_report(CreationReport((_section("R-BRANCH-WIP-CAP", "cap"),)))
    assert lines == ["cap", BRANCH_LIMIT_PRINCIPLE]


def test_the_json_sections_keep_their_own_lines() -> None:
    """A machine reader takes one blocker at a time, so each keeps its full text."""
    report = CreationReport(
        (_section("R-BRANCH-WIP-CAP", "cap"), _section("R-BRANCH-DORMANT", "dormant"))
    )
    blockers = creation_report_json(report)["blockers"]
    assert isinstance(blockers, list)
    assert all(BRANCH_LIMIT_PRINCIPLE in blocker["lines"] for blocker in blockers)
