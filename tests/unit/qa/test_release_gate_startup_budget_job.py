"""The start-up budget check as a job of the release workflow (RELEASING.md Step 8b, Plan 00495).

A busy release host cannot measure a start, so the release workflow runs the same script alone on a
runner. The job may only retry when nothing was measured (exit 3), and it must never turn "not
measured" or "slower" into a pass.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "release-gate.yml"
RELEASING = REPO_ROOT / "CLAUDE" / "development" / "RELEASING.md"
SCRIPT = "scripts/release/check_startup_budget.py"
JOB_NAME = "Start-up budget"
ATTEMPTS = 10


@pytest.fixture(scope="module")
def job() -> dict[str, Any]:
    loaded: dict[str, Any] = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    found: dict[str, Any] = loaded["jobs"]["startup-budget"]
    return found


def _measure_step(job: dict[str, Any]) -> dict[str, Any]:
    (step,) = [step for step in job["steps"] if SCRIPT in step.get("run", "")]
    return dict(step)


def _run_step(job: dict[str, Any], tmp_path: Path, codes: list[int]) -> tuple[int, int, str]:
    """(exit code, measurements made, output) of the step when the script exits with ``codes``."""
    tools = tmp_path / "bin"
    tools.mkdir()
    calls = tmp_path / "calls"
    calls.write_text("", encoding="utf-8")
    answers = " ".join(str(code) for code in codes)
    fake = tools / "python"
    fake.write_text(
        "#!/usr/bin/env bash\n"
        f'echo "$*" >> "{calls}"\n'
        f'made=$(wc -l < "{calls}")\n'
        f"answers=({answers})\n"
        'echo "measurement $made"\n'
        'exit "${answers[$((made - 1))]}"\n',
        encoding="utf-8",
    )
    fake.chmod(0o755)
    done = subprocess.run(
        ["bash", "-e", "-o", "pipefail", "-c", _measure_step(job)["run"]],
        cwd=tmp_path,
        env={
            **os.environ,
            "PATH": f"{tools}:{os.environ['PATH']}",
            "RETRY_SECONDS": "0",
            "GITHUB_STEP_SUMMARY": str(tmp_path / "summary.md"),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    made = calls.read_text(encoding="utf-8").splitlines()
    assert set(made) <= {SCRIPT}, "the script runs with its own margin and load limit"
    return done.returncode, len(made), done.stdout + done.stderr


class TestTheJobRunsTheSameCheck:
    def test_it_runs_alone_with_the_tags_the_baseline_needs(self, job: dict[str, Any]) -> None:
        checkout = job["steps"][0]
        assert checkout["uses"].startswith("actions/checkout@")
        assert checkout["with"]["fetch-depth"] == 0
        assert job["name"] == JOB_NAME
        assert job["needs"] == "layout"
        assert "strategy" not in job

    def test_it_waits_between_attempts(self, job: dict[str, Any]) -> None:
        assert int(_measure_step(job)["env"]["RETRY_SECONDS"]) >= 60


class TestTheVerdictIsTheScriptsOwn:
    @pytest.mark.parametrize("code", [0, 1, 2])
    def test_a_measurement_is_never_repeated(
        self, job: dict[str, Any], tmp_path: Path, code: int
    ) -> None:
        assert _run_step(job, tmp_path, [code, 0, 0, 0, 0])[:2] == (code, 1)

    @pytest.mark.parametrize("code", [0, 1])
    def test_a_loaded_host_is_tried_again(
        self, job: dict[str, Any], tmp_path: Path, code: int
    ) -> None:
        assert _run_step(job, tmp_path, [3, 3, code, 0, 0])[:2] == (code, 3)

    def test_never_measured_is_not_a_pass(self, job: dict[str, Any], tmp_path: Path) -> None:
        code, made, output = _run_step(job, tmp_path, [3] * ATTEMPTS)

        assert (code, made) == (3, ATTEMPTS)
        assert "NOT MEASURED" in output
        assert "NOT MEASURED" in (tmp_path / "summary.md").read_text(encoding="utf-8")

    def test_the_numbers_go_into_the_job_summary(self, job: dict[str, Any], tmp_path: Path) -> None:
        _run_step(job, tmp_path, [1])

        assert "measurement 1" in (tmp_path / "summary.md").read_text(encoding="utf-8")

    def test_it_is_no_part_of_the_release_gate_check(self, job: dict[str, Any]) -> None:
        """Not measured on a runner must leave a quiet host able to give the verdict (Step 8b)."""
        loaded = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
        assert "startup-budget" not in loaded["jobs"]["release-gate"]["needs"]


class TestTheReleaseProcedureNamesIt:
    def test_step_8b_says_the_job_may_give_the_verdict(self) -> None:
        text = RELEASING.read_text(encoding="utf-8")
        step = text[text.index("### Step 8b:") : text.index("### Step 8c:")]
        assert f"`{JOB_NAME}`" in step
        assert "release-gate.yml" in step
