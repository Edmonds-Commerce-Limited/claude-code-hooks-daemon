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


class UnjudgeablePattern(Exception):
    """A branch filter this check cannot read; the check then fails closed."""


def _glob_regex(pattern: str) -> str:
    """GitHub's filter glob as a regex: ``*`` stays in a segment, ``**`` crosses them,
    ``?`` is zero or one of the previous character, ``+`` one or more, ``[...]`` a class."""
    atoms: list[str] = []
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if pattern.startswith("**", index):
            atoms.append(".*")
            index += 2
            continue
        if char == "*":
            atoms.append("[^/]*")
        elif char in "?+":
            if not atoms:
                raise UnjudgeablePattern(pattern)
            atoms[-1] = f"(?:{atoms[-1]}){char}"
        elif char == "[":
            end = pattern.find("]", index + 2)
            if end == -1:
                raise UnjudgeablePattern(pattern)
            body = pattern[index + 1 : end]
            if body.startswith("!"):
                body = "^" + body[1:]
            atoms.append(f"[{body}]")
            index = end
        elif char == "\\":
            raise UnjudgeablePattern(pattern)
        else:
            atoms.append(re.escape(char))
        index += 1
    return "".join(atoms)


def _filter_matches(patterns: list[Any], branch: str) -> bool:
    """Patterns are applied in order; a ``!`` pattern un-matches what came before."""
    matched = False
    for raw in patterns:
        pattern = str(raw)
        negated = pattern.startswith("!")
        try:
            hit = re.fullmatch(_glob_regex(pattern[1:] if negated else pattern), branch)
        except re.error as error:
            raise UnjudgeablePattern(pattern) from error
        if hit is not None:
            matched = not negated
    return matched


def _events(document: dict[Any, Any]) -> dict[str, Any]:
    """The workflow's ``on`` block as a mapping (YAML reads the bare key ``on`` as True)."""
    triggers = document.get("on", document.get(True))
    if isinstance(triggers, str):
        return {triggers: None}
    if isinstance(triggers, list):
        return {str(event): None for event in triggers}
    assert isinstance(triggers, dict), "a workflow needs an `on` block"
    return {str(event): value for event, value in triggers.items()}


#: Events whose ``branches`` filter names the branch the event is about (the pushed branch, or
#: the base a pull request targets), and so can start a run for ``plans``.
_BRANCH_FILTERED = ("push", "pull_request", "pull_request_target")
#: Events that take no branch filter: a run starts for any branch they concern.
_UNFILTERED = ("create", "delete")


def runs_for_branch(document: dict[Any, Any], branch: str) -> bool:
    """True when an event about ``branch`` (a push, a branch creation, a PR to it) starts a run.

    Raises:
        UnjudgeablePattern: A filter this check cannot read.
    """
    events = _events(document)
    if any(event in events for event in _UNFILTERED):
        return True
    for event in _BRANCH_FILTERED:
        if event not in events:
            continue
        spec = events[event] or {}
        if "branches" in spec:
            if _filter_matches(spec["branches"], branch):
                return True
        elif "branches-ignore" in spec:
            if not _filter_matches(spec["branches-ignore"], branch):
                return True
        elif event != "push" or ("tags" not in spec and "tags-ignore" not in spec):
            # No branch filter (a push with only a tags filter matches no branch push).
            return True
    return False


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
            {"create": None},
            {"delete": None},
            {"pull_request": None},
            {"pull_request": {"types": ["opened"]}},
            {"pull_request_target": {"branches": ["plans"]}},
            {"push": {"branches": ["**", "!main"]}},
            {"push": {"branches": ["plan[a-z]"]}},
            {"push": {"branches": ["plan+s"]}},
            {"push": {"branches": ["plan?s"]}},
            {"push": {"branches": ["plan[!x]"]}},
            {"push": {"branches": ["p*s"]}},
        ],
    )
    def test_flags_a_push_trigger_that_matches_plans(self, triggers: dict[str, Any]) -> None:
        assert runs_for_branch({"on": triggers}, META_BRANCH)

    @pytest.mark.parametrize(
        "triggers",
        [
            {"push": {"branches": ["main"]}},
            {"push": {"branches": ["release/**"]}},
            {"push": {"tags": ["v*"]}},
            {"push": {"branches-ignore": ["plans"]}},
            {"push": {"branches": ["**", "!plans"]}},
            {"push": {"branches": ["plans*", "!plans"]}},
            {"push": {"branches": ["plan[a-r]"]}},
            {"push": {"branches": ["pla+ns2"]}},
            {"push": {"branches": ["*/plans"]}},
            {"pull_request_target": {"branches": ["main"]}},
            {"pull_request": {"branches": ["main"]}},
            {"workflow_call": None},
            {"workflow_dispatch": None},
            {"schedule": [{"cron": "0 3 * * *"}]},
        ],
    )
    def test_passes_a_trigger_that_does_not(self, triggers: dict[str, Any]) -> None:
        assert not runs_for_branch({"on": triggers}, META_BRANCH)

    @pytest.mark.parametrize("pattern", ["plans[", "\\plans", "?plans"])
    def test_a_pattern_it_cannot_read_is_not_judged_clean(self, pattern: str) -> None:
        with pytest.raises(UnjudgeablePattern):
            runs_for_branch({"on": {"push": {"branches": [pattern]}}}, META_BRANCH)

    def test_reads_the_bare_on_key_and_the_list_forms(self) -> None:
        assert runs_for_branch(yaml.safe_load("on: push\njobs: {}\n"), META_BRANCH)
        assert runs_for_branch(yaml.safe_load("on: [push, pull_request]\njobs: {}\n"), META_BRANCH)
        assert not runs_for_branch(yaml.safe_load("on: workflow_call\njobs: {}\n"), META_BRANCH)


def test_there_are_workflows_to_check() -> None:
    assert _workflow_files(), f"no workflows under {WORKFLOWS_DIR}"


@pytest.mark.parametrize("workflow", _workflow_files(), ids=lambda path: path.name)
def test_no_workflow_runs_on_a_push_to_the_plans_branch(workflow: Path) -> None:
    document = yaml.safe_load(workflow.read_text(encoding="utf-8"))
    assert not runs_for_branch(document, META_BRANCH), (
        f"{workflow.name} would run on a push to '{META_BRANCH}': plan commits must run no CI. "
        "Restrict its push trigger to `branches: [main]` or to tags."
    )
