"""Every CI job that runs the live-daemon acceptance gates must keep the daemon alive.

The daemon exits after daemon.idle_timeout_seconds (600) with no connection. The
targeted QA job starts it, then runs static checks and thousands of mapped
tests before the playbook harness reaches it, so the release gate found no
socket and errored (PR 561). The handler-to-harness mapping in
scripts/qa/changed_tests_map.yaml is right: a handler's declared probes run only
there. What is asserted is that each job that runs the harness carries a
keep-alive step, after the daemon starts and before the tests, and that it
calls the one shared script.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

_REPO_ROOT = Path(__file__).resolve().parents[2]
_WORKFLOWS = _REPO_ROOT / ".github" / "workflows"
_SCRIPT = "scripts/ci/keep_daemon_alive.bash"

#: (workflow file, job id, the step that starts the daemon, the step that runs the tests)
_DAEMON_JOBS = (
    ("qa.yml", "targeted", "Start daemon (for the acceptance gates)", "Targeted QA (docs tier)"),
    (
        "qa.yml",
        "full-tools",
        "Start daemon (for the acceptance gates)",
        "Targeted QA tools (the code tier's set)",
    ),
    ("test-shards.yml", "tests", "Start daemon", "Run the shards"),
)


def _expanded(steps: list[dict[str, object]]) -> list[dict[str, object]]:
    """The job's steps, with each local composite action replaced by its own steps."""
    flat: list[dict[str, object]] = []
    for step in steps:
        uses = str(step.get("uses", ""))
        if uses.startswith("./"):
            action = yaml.safe_load((_REPO_ROOT / uses / "action.yml").read_text(encoding="utf-8"))
            flat.extend(action["runs"]["steps"])
        else:
            flat.append(step)
    return flat


def _names(workflow: str, job: str) -> tuple[list[str], list[dict[str, object]]]:
    loaded = yaml.safe_load((_WORKFLOWS / workflow).read_text(encoding="utf-8"))
    steps = _expanded(list(loaded["jobs"][job]["steps"]))
    return [str(step.get("name", "")) for step in steps], steps


@pytest.mark.parametrize(("workflow", "job", "start_step", "test_step"), _DAEMON_JOBS)
def test_keepalive_sits_between_daemon_start_and_tests(
    workflow: str, job: str, start_step: str, test_step: str
) -> None:
    names, steps = _names(workflow, job)
    keepalive = [i for i, step in enumerate(steps) if _SCRIPT in str(step.get("run", ""))]
    assert len(keepalive) == 1, f"{workflow} job {job} must call {_SCRIPT} exactly once"
    assert names.index(start_step) < keepalive[0] < names.index(test_step)


def test_the_script_exists_and_is_strict() -> None:
    text = (_REPO_ROOT / _SCRIPT).read_text(encoding="utf-8")
    assert "set -euo pipefail" in text
    assert "hooks-daemon start" in text
    assert "hooks-daemon ping" in text
    assert "python" not in text.replace("HOOKS_DAEMON_PYTHON", "")
