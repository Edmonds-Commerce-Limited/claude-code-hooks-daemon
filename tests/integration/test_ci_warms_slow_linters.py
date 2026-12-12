"""CI must warm every slow lint toolchain before the acceptance harness runs (N822).

The playbook harness is a blocking release gate. A lint probe whose linter
outlives lint_on_edit's 15 s budget never reaches the handler's verdict, so the
harness reports it INCONCLUSIVE and the gate goes red on runner speed alone.
The budget is deliberately not raised; instead each job that runs the harness
warms the cold toolchains first, so their files are in the page cache (a
separate process shares no JIT state, so a CPU-starved runner is not helped). Swift
and Go were warmed already; the Kotlin compiler (a JVM tool, slowest to start)
was not, and failed the gate twice on one day.

What is asserted is only that each such job still warms each tool before the
step that runs the tests: the warm-up is a few lines of YAML and nothing else
would notice it going away.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

_REPO_ROOT = Path(__file__).resolve().parents[2]
_WORKFLOWS = _REPO_ROOT / ".github" / "workflows"

#: (workflow file, job id, the step that runs the harness) for every job that
#: runs the playbook harness against a live daemon.
_HARNESS_JOBS = (
    ("qa.yml", "targeted", "Targeted QA (docs tier)"),
    ("qa.yml", "full-tools", "Targeted QA tools (the code tier's set)"),
    ("test-shards.yml", "tests", "Run the shards"),
)

#: The command text that warms each slow lint toolchain.
_WARMED_TOOLS = ("swiftc", "go vet", "kotlinc")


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


def _steps(workflow: str, job: str) -> list[dict[str, object]]:
    loaded = yaml.safe_load((_WORKFLOWS / workflow).read_text(encoding="utf-8"))
    return _expanded(list(loaded["jobs"][job]["steps"]))


@pytest.mark.parametrize(("workflow", "job", "test_step"), _HARNESS_JOBS)
@pytest.mark.parametrize("tool", _WARMED_TOOLS)
def test_each_slow_lint_toolchain_is_warmed_before_the_tests(
    workflow: str, job: str, test_step: str, tool: str
) -> None:
    steps = _steps(workflow, job)
    names = [str(step.get("name", "")) for step in steps]
    assert test_step in names, f"{workflow} job {job} has no step named {test_step!r}"
    before = steps[: names.index(test_step)]
    warming = [
        step
        for step in before
        if str(step.get("name", "")).startswith("Warm") and tool in str(step.get("run", ""))
    ]
    assert warming, (
        f"{workflow} job {job} does not warm {tool!r} in a 'Warm ...' step before "
        f"{test_step!r}; a cold toolchain can outlive the 15 s lint budget and turn "
        "the blocking playbook harness gate red (N822)"
    )
