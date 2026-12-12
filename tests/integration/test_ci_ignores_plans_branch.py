"""No workflow runs on a push to the ``plans`` branch (Plan 00649, Task 2.3).

New plans, journals and ledgers are committed on the orphan ``plans`` branch so
that plan-only commits run no code CI (DESIGN.md, CI side-step). That holds only
while no workflow's ``push`` trigger matches the branch. This is the structural
half of "``gh run list --branch plans`` stays empty"; the live half is checked
after the first real push of ``plans``.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

WORKFLOWS_DIR = Path(__file__).resolve().parents[2] / ".github" / "workflows"
META_BRANCH = "plans"


def _glob_matches(pattern: str, name: str) -> bool:
    """GitHub's branch filter globs: ``*`` stays inside a path segment, ``**`` crosses them."""
    regex = ""
    index = 0
    while index < len(pattern):
        if pattern.startswith("**", index):
            regex += ".*"
            index += 2
        else:
            char = pattern[index]
            regex += "[^/]*" if char == "*" else "[^/]" if char == "?" else re.escape(char)
            index += 1
    return re.fullmatch(regex, name) is not None


def _events(document: dict[Any, Any]) -> dict[str, Any]:
    """The workflow's ``on`` block as a mapping (YAML reads the bare key ``on`` as True)."""
    triggers = document.get("on", document.get(True))
    if isinstance(triggers, str):
        return {triggers: None}
    if isinstance(triggers, list):
        return {str(event): None for event in triggers}
    assert isinstance(triggers, dict), "a workflow needs an `on` block"
    return {str(event): value for event, value in triggers.items()}


def runs_on_push_to(document: dict[Any, Any], branch: str) -> bool:
    """True when a push to ``branch`` (a branch, never a tag) would start this workflow."""
    events = _events(document)
    if "push" not in events:
        return False
    push = events["push"] or {}
    branches = push.get("branches")
    ignored = push.get("branches-ignore")
    if branches is not None:
        return any(_glob_matches(str(pattern), branch) for pattern in branches)
    if ignored is not None:
        return not any(_glob_matches(str(pattern), branch) for pattern in ignored)
    # Only a tags filter: a push of a branch matches nothing.
    return "tags" not in push and "tags-ignore" not in push


def _workflow_files() -> list[Path]:
    return sorted([*WORKFLOWS_DIR.glob("*.yml"), *WORKFLOWS_DIR.glob("*.yaml")])


class TestTheMatcher:
    """The check must be able to fail: it flags each shape that would run on ``plans``."""

    @pytest.mark.parametrize(
        "triggers",
        [
            {"push": None},
            {"push": {"branches": ["*"]}},
            {"push": {"branches": ["**"]}},
            {"push": {"branches": ["main", "plans"]}},
            {"push": {"branches-ignore": ["main"]}},
            {"push": {"paths": ["src/**"]}},
        ],
    )
    def test_flags_a_push_trigger_that_matches_plans(self, triggers: dict[str, Any]) -> None:
        assert runs_on_push_to({"on": triggers}, META_BRANCH)

    @pytest.mark.parametrize(
        "triggers",
        [
            {"push": {"branches": ["main"]}},
            {"push": {"branches": ["release/**"]}},
            {"push": {"tags": ["v*"]}},
            {"push": {"branches-ignore": ["plans"]}},
            {"pull_request": {"branches": ["main"]}},
            {"workflow_call": None},
            {"workflow_dispatch": None},
            {"schedule": [{"cron": "0 3 * * *"}]},
        ],
    )
    def test_passes_a_trigger_that_does_not(self, triggers: dict[str, Any]) -> None:
        assert not runs_on_push_to({"on": triggers}, META_BRANCH)

    def test_reads_the_bare_on_key_and_the_list_forms(self) -> None:
        assert runs_on_push_to(yaml.safe_load("on: push\njobs: {}\n"), META_BRANCH)
        assert runs_on_push_to(yaml.safe_load("on: [push, pull_request]\njobs: {}\n"), META_BRANCH)
        assert not runs_on_push_to(yaml.safe_load("on: workflow_call\njobs: {}\n"), META_BRANCH)


def test_there_are_workflows_to_check() -> None:
    assert _workflow_files(), f"no workflows under {WORKFLOWS_DIR}"


@pytest.mark.parametrize("workflow", _workflow_files(), ids=lambda path: path.name)
def test_no_workflow_runs_on_a_push_to_the_plans_branch(workflow: Path) -> None:
    document = yaml.safe_load(workflow.read_text(encoding="utf-8"))
    assert not runs_on_push_to(document, META_BRANCH), (
        f"{workflow.name} would run on a push to '{META_BRANCH}': plan commits must run no CI. "
        "Restrict its push trigger to `branches: [main]` or to tags."
    )
