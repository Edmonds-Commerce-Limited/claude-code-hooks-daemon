"""N957: the full CI tier runs every QA tool the code tier runs.

Main's pushes usually classify as the full tier, and its static job ran only
black, ruff, mypy, pyright, bandit, deptry and the project-handler tests. The
~35 other tools that ``llm_qa.py changed`` carries (semgrep,
authored_path_stat, docs_qa, ...) ran only on the code and docs tiers, so a
landing that introduced a finding was green on main and failed the NEXT pull
request (#642's findings surfaced on #647).

Both tiers must name their tool set through the same expression: the code
tier's whole-suite branch reads it from ``llm_qa.CHANGED_TOOL_NAMES``, and the
full tier's static job must run that same line, on one Python of its matrix.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "qa.yml"
TOOL_SET_MARKER = "llm_qa.CHANGED_TOOL_NAMES"


def _jobs() -> dict[str, Any]:
    jobs = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]
    assert isinstance(jobs, dict)
    return jobs


def _tool_set_lines(job: dict[str, Any]) -> list[str]:
    """Every run line in the job that reads the changed tool set."""
    return [
        line.strip()
        for step in job.get("steps", [])
        for line in str(step.get("run", "")).splitlines()
        if TOOL_SET_MARKER in line
    ]


def _steps_running(job: dict[str, Any], line: str) -> list[dict[str, Any]]:
    return [step for step in job.get("steps", []) if line in str(step.get("run", ""))]


class TestFullTierRunsTheChangedTools:
    def test_the_code_tier_reads_the_changed_tool_set(self) -> None:
        lines = _tool_set_lines(_jobs()["targeted"])
        assert len(lines) == 1, lines

    def test_the_full_tier_runs_the_same_tool_set_line(self) -> None:
        jobs = _jobs()
        (code_tier_line,) = _tool_set_lines(jobs["targeted"])
        assert code_tier_line in _tool_set_lines(jobs["qa"]), (
            "the full tier's static job must run the code tier's tool set "
            f"line unchanged: {code_tier_line}"
        )

    def test_the_full_tier_runs_it_on_exactly_one_python(self) -> None:
        jobs = _jobs()
        (code_tier_line,) = _tool_set_lines(jobs["targeted"])
        (step,) = _steps_running(jobs["qa"], code_tier_line)
        condition = str(step.get("if", ""))
        versions = jobs["qa"]["strategy"]["matrix"]["python-version"]
        named = [version for version in versions if f"'{version}'" in condition]
        assert named == [versions[-1]], condition

    def test_the_full_tier_step_survives_an_earlier_failure(self) -> None:
        jobs = _jobs()
        (code_tier_line,) = _tool_set_lines(jobs["targeted"])
        (step,) = _steps_running(jobs["qa"], code_tier_line)
        assert "!cancelled()" in str(step.get("if", ""))
