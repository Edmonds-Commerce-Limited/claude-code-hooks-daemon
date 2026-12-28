"""Plan 00495 Task 3.1: the start-up budget check really measures a daemon start.

A real run on a throwaway project passes when the candidate costs what the baseline
costs, and fails once a slowdown is planted in the CANDIDATE only. The baseline is an
unslowed copy of the source (``--baseline-source``). The slowdown is a
``sitecustomize.py`` on ``PYTHONPATH`` that burns CPU in every Python process the check
starts, but only when ``claude_code_hooks_daemon`` resolves to this checkout's source,
so the baseline copy is not slowed and nothing in the script under test is stubbed.

The budget here is the test's own: a clean start costs about 1 s of CPU, the planted
burn adds 6 s and the margin is 1 s, so both verdicts keep a wide margin on a loaded
host (CPU seconds, unlike wall time, do not grow with the host's run queue). The load
limit is set out of reach so the refusal does not decide these runs.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "release" / "check_startup_budget.py"
TEST_BUDGET = {
    "cpu_seconds": 4.0,
    "samples": 1,
    "attempts": 1,
    "baseline_margin_seconds": 1.0,
    "absolute_blocking": False,
    "max_load_per_core": 1000.0,
}
PLANTED_BURN_SECONDS = 6.0
RUN_TIMEOUT_SECONDS = 900

pytestmark = pytest.mark.slow


def _clean_baseline_source(tmp_path: Path) -> Path:
    """An unslowed copy of the source the check treats as the previous release."""
    source = tmp_path / "baseline-source"
    shutil.copytree(
        REPO_ROOT / "src",
        source / "src",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    (source / ".claude").mkdir()
    shutil.copy(
        REPO_ROOT / ".claude" / "hooks-daemon.yaml.example",
        source / ".claude" / "hooks-daemon.yaml.example",
    )
    return source


def _run(tmp_path: Path, *, plant: bool) -> subprocess.CompletedProcess[str]:
    budget = tmp_path / "budget.json"
    budget.write_text(json.dumps(TEST_BUDGET), encoding="utf-8")
    env = {**os.environ}
    if plant:
        plant_dir = tmp_path / "plant"
        plant_dir.mkdir()
        (plant_dir / "sitecustomize.py").write_text(
            "import importlib.util, time\n"
            "_spec = importlib.util.find_spec('claude_code_hooks_daemon')\n"
            f"if _spec is not None and (_spec.origin or '').startswith({str(REPO_ROOT / 'src')!r}):\n"
            f"    _end = time.process_time() + {PLANTED_BURN_SECONDS}\n"
            "    while time.process_time() < _end:\n"
            "        pass\n",
            encoding="utf-8",
        )
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(plant_dir), env.get("PYTHONPATH")]))
    return subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--budget-file",
            str(budget),
            "--baseline-source",
            str(_clean_baseline_source(tmp_path)),
        ],
        capture_output=True,
        text=True,
        env=env,
        timeout=RUN_TIMEOUT_SECONDS,
        check=False,
    )


def test_an_unplanted_candidate_passes_against_the_baseline(tmp_path: Path) -> None:
    result = _run(tmp_path, plant=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "PASS" in result.stdout
    assert "startup-budget: diagnosis:" not in result.stdout


def test_a_planted_slowdown_in_the_candidate_fails_against_an_unslowed_baseline(
    tmp_path: Path,
) -> None:
    result = _run(tmp_path, plant=True)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "FAIL" in result.stdout
    # The burn sits in the interpreter's own start, and the diagnosis finds it there.
    phases = re.findall(r"diagnosis: (\w+).*: CPU by phase: interpreter (\S+),", result.stdout)
    spent = {side: float(cpu) for side, cpu in phases}
    assert spent["candidate"] >= PLANTED_BURN_SECONDS > spent["baseline"], result.stdout
    assert "candidate: collections of generation 2: import " in result.stdout
    assert "slowest imports by themselves: none" not in result.stdout
