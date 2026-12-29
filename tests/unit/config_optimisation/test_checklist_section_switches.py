"""A handler whose config section is switched off is not called optimal (GitHub #1275)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config_optimisation.checklist import (
    ChecklistItem,
    ItemStatus,
    _probe,
    build_checklist,
    render_report,
    report_as_json,
)
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.core.relevance import RelevanceContext
from claude_code_hooks_daemon.handlers.post_tool_use.merge_qa_report import (
    MergeQaReportHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.plan_number_helper import (
    PlanNumberHelperHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.plan_qa_edit import PlanQaEditHandler

_REPO_ROOT = Path(__file__).resolve().parents[3]
_ON = {
    "plan_workflow": {"enabled": True},
    "documentation": {"enabled": True},
    "reference_repos": {"enabled": True},
}
_DOCS = [
    "pre_tool_use.docs_qa_edit",
    "pre_tool_use.docs_qa_commit_gate",
    "session_start.docs_qa_sweep",
]
_PLANS = [
    "pre_tool_use.plan_qa_edit",
    "pre_tool_use.plan_qa_commit_gate",
    "pre_tool_use.plan_journal_guard",
    "pre_tool_use.plan_number_helper",
    "session_start.plan_qa_sweep",
    "session_start.plan_workflow_asset_checker",
]
_REPOS = ["pre_tool_use.reference_repo_freshness", "session_start.reference_repo_sweep"]
_BOTH = "post_tool_use.merge_qa_report"


@pytest.fixture(autouse=True)
def _project_context() -> None:
    ProjectContext.initialize(_REPO_ROOT / ".claude" / "hooks-daemon.yaml")


def _items(root: Path, **sections: Any) -> dict[str, ChecklistItem]:
    config = {"handlers": {}, **_ON, **sections}
    context = RelevanceContext(project_root=root, languages=frozenset())
    items = build_checklist(config, context)
    return {item.config_path.removeprefix("handlers."): item for item in items}


@pytest.mark.parametrize(
    ("sections", "switch", "idle"),
    [
        ({"documentation": {"enabled": False}}, "documentation.enabled", _DOCS),
        ({"documentation": {}}, "documentation.enabled", _DOCS),
        ({"plan_workflow": {"enabled": False}}, "plan_workflow.enabled", _PLANS),
        ({"plan_workflow": {}}, "plan_workflow.enabled", _PLANS),
        ({"reference_repos": {"enabled": False}}, "reference_repos.enabled", _REPOS),
    ],
    ids=["docs-off", "docs-unset", "plans-off", "plans-unset", "repos-off"],
)
def test_a_handler_behind_a_switch_that_is_off_is_a_shortfall(
    tmp_path: Path, sections: dict[str, Any], switch: str, idle: list[str]
) -> None:
    items = _items(tmp_path, **sections)
    waiting = {path for path, item in items.items() if switch in item.switches_off}
    assert waiting == {*idle, _BOTH} - ({_BOTH} if switch == "reference_repos.enabled" else set())
    for path in idle:
        if items[path].relevance.applicable:
            assert items[path].status is ItemStatus.SHORTFALL


def test_with_every_switch_on_nothing_waits(tmp_path: Path) -> None:
    items = _items(tmp_path)
    assert [path for path, item in items.items() if item.switches_off] == []
    assert items["pre_tool_use.docs_qa_edit"].status is ItemStatus.OPTIMAL


def test_a_section_that_is_on_by_default_may_be_left_out(tmp_path: Path) -> None:
    items = _items(tmp_path, reference_repos={})
    assert items[_REPOS[0]].switches_off == ()


def test_a_handler_with_two_policies_works_with_one_of_them(tmp_path: Path) -> None:
    one = _items(tmp_path, documentation={"enabled": False})[_BOTH]
    none = _items(tmp_path, documentation={"enabled": False}, plan_workflow={"enabled": False})
    assert one.status is ItemStatus.OPTIMAL
    assert none[_BOTH].status is ItemStatus.SHORTFALL


def test_the_report_recommends_the_switch_once(tmp_path: Path) -> None:
    items = _items(tmp_path, documentation={"enabled": False})
    report = render_report(list(items.values()))
    recommended = report[report.index("Recommendations") :]
    assert recommended.count("documentation.enabled") == 1
    for path in _DOCS:
        assert path.rpartition(".")[2] in recommended
        assert f"enable handlers.{path}" not in recommended


def test_a_handler_that_is_off_and_waits_as_well_needs_two_things(tmp_path: Path) -> None:
    off = {"pre_tool_use": {"docs_qa_edit": {"enabled": False}}}
    items = _items(tmp_path, documentation={"enabled": False}, handlers=off)
    report = render_report(list(items.values()))
    head, *lines = report[report.index("Recommendations") :].splitlines()
    numbered = [line for line in lines if line.startswith("  [")]
    assert len([line for line in numbered if "docs_qa_edit" in line]) == 2
    assert f"({len(numbered)} improvements available)" in head
    assert [line.split("]")[0] for line in numbered] == [
        f"  [{number}" for number in range(1, len(numbered) + 1)
    ]


class _NamesItsSectionTwice(PlanQaEditHandler):
    """It is given the policy object of a section, and names that section as well."""

    stands_down_without = ("plan_workflow",)


class _NamesTheOtherWayRound(PlanNumberHelperHandler):
    stands_down_without = ("plan_workflow", "documentation")


def test_a_section_known_in_two_ways_is_named_once(tmp_path: Path) -> None:
    context = RelevanceContext(project_root=tmp_path, languages=frozenset())
    assert _probe(_NamesItsSectionTwice, context).sections == ("plan_workflow",)


def test_the_same_sections_in_another_order_make_one_entry(tmp_path: Path) -> None:
    context = RelevanceContext(project_root=tmp_path, languages=frozenset())
    given = _probe(MergeQaReportHandler, context).sections
    assert given == _probe(_NamesTheOtherWayRound, context).sections
    assert given == ("documentation", "plan_workflow")


def test_the_machine_readable_report_counts_as_the_printed_one(tmp_path: Path) -> None:
    items = list(_items(tmp_path, documentation={"enabled": False}).values())
    data = report_as_json(items)
    optimal = [item for item in items if item.status is ItemStatus.OPTIMAL]
    assert data["summary"]["enabled"] == len(optimal)
    assert f"Overall: {len(optimal)}/{data['summary']['relevant']} " in render_report(items)
    row = next(item for item in data["items"] if item["config_key"] == "docs_qa_edit")
    assert row["switches_off"] == ["documentation.enabled"]
    assert row["status"] == "shortfall"


def test_the_printed_procedure_names_every_switch() -> None:
    for skills in (".claude/skills", "src/claude_code_hooks_daemon/skills"):
        script = _REPO_ROOT / skills / "hooks-daemon" / "scripts" / "optimise-invoke.sh"
        text = script.read_text(encoding="utf-8")
        for section in _ON:
            assert f"{section}.enabled" in text
