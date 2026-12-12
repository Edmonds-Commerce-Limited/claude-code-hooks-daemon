"""N957: the full CI tier runs every QA tool the code tier runs.

Main's pushes usually classify as the full tier, and its static job ran only
black, ruff, mypy, pyright, bandit, deptry and the project-handler tests. The
~35 other tools that ``llm_qa.py changed`` carries (semgrep,
authored_path_stat, docs_qa, ...) ran only on the code and docs tiers, so a
landing that introduced a finding was green on main and failed the NEXT pull
request (#642's findings surfaced on #647).

Both tiers must name their tool set through the same expression: the code
tier's whole-suite branch reads it from ``llm_qa.CHANGED_TOOL_NAMES``, and the
full tier's tools job must run that same line. The tools need a running daemon,
the relay and warm toolchains, or their acceptance and transport gates skip and
a skipped gate reads as a pass. So both jobs take that setup from one composite
action, and neither carries a copy of its own that could drift.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from claude_code_hooks_daemon.core.release_slate import STATIC_JOB_PREFIX

REPO_ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "qa.yml"
SETUP_ACTION = "./.github/actions/qa-gate-setup"
SETUP_ACTION_FILE = REPO_ROOT / ".github" / "actions" / "qa-gate-setup" / "action.yml"
TOOL_SET_MARKER = "llm_qa.CHANGED_TOOL_NAMES"
FULL_TOOLS_JOB = "full-tools"
DAEMON_START = "./bin/hooks-daemon restart"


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


def _uses(job: dict[str, Any]) -> list[str]:
    return [str(step.get("uses", "")) for step in job.get("steps", [])]


def _code_tier_line() -> str:
    (line,) = _tool_set_lines(_jobs()["targeted"])
    return line


class TestFullTierRunsTheChangedTools:
    def test_the_code_tier_reads_the_changed_tool_set(self) -> None:
        lines = _tool_set_lines(_jobs()["targeted"])
        assert len(lines) == 1, lines

    def test_the_full_tier_tools_job_runs_the_same_tool_set_line(self) -> None:
        job = _jobs()[FULL_TOOLS_JOB]
        assert _code_tier_line() in _tool_set_lines(job), (
            "the full tier's tools job must run the code tier's tool set "
            f"line unchanged: {_code_tier_line()}"
        )

    def test_the_tools_job_runs_only_on_the_full_tier(self) -> None:
        assert "tier == 'full'" in str(_jobs()[FULL_TOOLS_JOB].get("if", ""))

    def test_the_matrix_job_does_not_run_the_tool_set_three_times(self) -> None:
        assert _tool_set_lines(_jobs()["qa"]) == []

    def test_the_tools_step_survives_an_earlier_failure(self) -> None:
        (step,) = _steps_running(_jobs()[FULL_TOOLS_JOB], _code_tier_line())
        assert "!cancelled()" in str(step.get("if", ""))

    def test_the_tools_job_counts_as_a_full_tier_job_for_the_release_slate(self) -> None:
        assert str(_jobs()[FULL_TOOLS_JOB]["name"]).startswith(STATIC_JOB_PREFIX)

    def test_the_qa_gate_waits_for_the_tools_job(self) -> None:
        assert FULL_TOOLS_JOB in _jobs()["qa-gate"]["needs"]


class TestTheToolsGetTheirSetup:
    def test_both_jobs_take_the_shared_setup_action(self) -> None:
        jobs = _jobs()
        assert SETUP_ACTION in _uses(jobs["targeted"])
        assert SETUP_ACTION in _uses(jobs[FULL_TOOLS_JOB])

    def test_the_setup_comes_before_the_tools(self) -> None:
        job = _jobs()[FULL_TOOLS_JOB]
        steps = job["steps"]
        setup = next(i for i, step in enumerate(steps) if step.get("uses") == SETUP_ACTION)
        (tools,) = _steps_running(job, _code_tier_line())
        assert setup < steps.index(tools)

    def test_the_action_starts_the_daemon_builds_the_relay_and_warms_toolchains(self) -> None:
        text = SETUP_ACTION_FILE.read_text(encoding="utf-8")
        for needed in (
            DAEMON_START,
            "keep_daemon_alive.bash",
            "relay/build.sh",
            "swiftc",
            "go vet",
            "kotlinc",
        ):
            assert needed in text, needed

    def test_no_job_keeps_its_own_copy_of_the_daemon_start(self) -> None:
        jobs = _jobs()
        for name in ("targeted", FULL_TOOLS_JOB):
            copies = [
                step for step in jobs[name]["steps"] if DAEMON_START in str(step.get("run", ""))
            ]
            assert copies == [], name
