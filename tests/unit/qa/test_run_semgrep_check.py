"""The semgrep gate must fail when semgrep could not check something (00466 N21).

A rule that times out on a file has checked nothing in that file, but semgrep
reports the timeout as a ``warn`` entry in its JSON ``errors[]`` and still
exits 0. ``run_semgrep_check.sh`` used to read only ``results[]``, so the gate
passed: it failed OPEN, and the slower a rule, the likelier it was to be
skipped on exactly the large files it exists for. Found when a draft of the
``freshness-verdict-read-piecemeal`` rule timed out on ``daemon/cli.py`` -- the
one file holding the defect it was written to catch.

These tests drive the real wrapper end to end against a rule built to time
out, so the proof is the gate's own exit code, not a re-implementation of it.
"""

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from tests.support.running_environment import running_environment

_REPO_ROOT = Path(__file__).resolve().parents[3]
_WRAPPER = _REPO_ROOT / "scripts" / "qa" / "run_semgrep_check.sh"

# Four ellipsis-separated metavariables over a 300-argument call is a
# combinatorial match that cannot finish inside a one-second budget; the
# comparison can never hold, so a finished run would report nothing at all.
_SLOW_RULE = """rules:
  - id: forced-timeout
    languages: [python]
    severity: WARNING
    message: built to time out
    patterns:
      - pattern: foo(..., $A, ..., $B, ..., $C, ..., $D, ...)
      - metavariable-comparison:
          comparison: str($A) == "never"
"""
_SLOW_CALL_ARGUMENTS = 300
_FORCED_TIMEOUT_SECONDS = "1"
_WRAPPER_TIMEOUT_SECONDS = 300


def _run_gate(
    tmp_path: Path, target: Path, timeout: str = _FORCED_TIMEOUT_SECONDS
) -> tuple[subprocess.CompletedProcess[str], dict]:
    """Run the wrapper against ``target`` with the slow rule; return (process, output JSON).

    SECURITY: fixed argv, no shell, the repository's own QA wrapper.
    """
    rules = tmp_path / "rules"
    rules.mkdir(exist_ok=True)
    (rules / "slow.yaml").write_text(_SLOW_RULE, encoding="utf-8")
    output_dir = tmp_path / "qa"
    env = {
        **os.environ,
        **running_environment(),
        "QA_SEMGREP_RULES_DIR": str(rules),
        "QA_SEMGREP_TARGETS": str(target),
        "QA_SEMGREP_OUTPUT_DIR": str(output_dir),
        "QA_SEMGREP_TIMEOUT": timeout,
    }
    completed = subprocess.run(
        ["bash", str(_WRAPPER)],
        capture_output=True,
        text=True,
        env=env,
        timeout=_WRAPPER_TIMEOUT_SECONDS,
        check=False,
    )
    output = json.loads((output_dir / "semgrep.json").read_text(encoding="utf-8"))
    return completed, output


@pytest.fixture()
def slow_target(tmp_path: Path) -> Path:
    args = ", ".join(f"a{index}" for index in range(_SLOW_CALL_ARGUMENTS))
    target = tmp_path / "slow.py"
    target.write_text(f"foo({args})\n", encoding="utf-8")
    return target


_VERSION_FILE = _REPO_ROOT / "scripts" / "qa" / "semgrep-version.txt"
_PYTHON_FILE = _REPO_ROOT / "scripts" / "qa" / "semgrep-python.txt"


def _run_unobtainable(tmp_path: Path, **overrides: str) -> tuple[int, dict, str]:
    """Run the wrapper with semgrep resolution broken by ``overrides``."""
    output_dir = tmp_path / "qa"
    env = {
        **os.environ,
        **running_environment(),
        "QA_SEMGREP_OUTPUT_DIR": str(output_dir),
        **overrides,
    }
    completed = subprocess.run(
        ["bash", str(_WRAPPER)],
        capture_output=True,
        text=True,
        env=env,
        timeout=_WRAPPER_TIMEOUT_SECONDS,
        check=False,
    )
    output = json.loads((output_dir / "semgrep.json").read_text(encoding="utf-8"))
    return completed.returncode, output, completed.stderr


class TestSemgrepResolution:
    """Plan 00607: semgrep runs from a pinned uv tool environment, never the project venv."""

    def test_the_pin_is_one_exact_version_in_one_file(self) -> None:
        pin = _VERSION_FILE.read_text(encoding="utf-8").strip()
        assert re.fullmatch(r"\d+\.\d+\.\d+", pin), pin

    def test_semgrep_is_not_a_project_dependency(self) -> None:
        pyproject = (_REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        assert not re.search(r'^\s*"(semgrep|safety)\b', pyproject, re.MULTILINE)

    def test_the_wrapper_does_not_look_in_the_project_venv(self) -> None:
        text = _WRAPPER.read_text(encoding="utf-8")
        assert 'dirname "${VENV_PYTHON}")/semgrep' not in text
        assert "uv sync --frozen --all-extras" not in text

    @pytest.mark.parametrize(
        ("overrides", "fragment"),
        [
            pytest.param({"QA_SEMGREP_UV": "/nonexistent/uv"}, "uv not found", id="no-uv"),
            pytest.param(
                {"QA_SEMGREP_VERSION_FILE": "/nonexistent/version.txt"},
                "no semgrep version pinned",
                id="no-pin",
            ),
        ],
    )
    def test_an_unobtainable_semgrep_fails_the_gate_closed(
        self, tmp_path: Path, overrides: dict[str, str], fragment: str
    ) -> None:
        returncode, output, stderr = _run_unobtainable(tmp_path, **overrides)

        assert returncode == 1
        assert fragment in stderr
        assert output["summary"]["passed"] is False
        assert output["summary"]["error"].startswith("semgrep unavailable: ")
        assert fragment in output["summary"]["error"]

    def test_the_python_pin_is_one_minor_version_in_one_file(self) -> None:
        pin = _PYTHON_FILE.read_text(encoding="utf-8").strip()
        assert re.fullmatch(r"\d+\.\d+", pin), pin

    def test_a_missing_python_pin_fails_the_gate_closed(self, tmp_path: Path) -> None:
        returncode, output, stderr = _run_unobtainable(
            tmp_path, QA_SEMGREP_PYTHON_FILE="/nonexistent/python.txt"
        )

        assert returncode == 1
        assert "no semgrep python pinned" in stderr
        assert output["summary"]["passed"] is False
        assert "no semgrep python pinned" in output["summary"]["error"]

    def test_the_wrapper_passes_the_pinned_python_to_uv(self, tmp_path: Path) -> None:
        record = tmp_path / "argv.txt"
        fake_uv = tmp_path / "uv"
        fake_uv.write_text(
            f'#!/usr/bin/env bash\necho "$@" >> {record}\nexit 1\n', encoding="utf-8"
        )
        fake_uv.chmod(0o755)

        _run_unobtainable(tmp_path, QA_SEMGREP_UV=str(fake_uv))

        pin = _PYTHON_FILE.read_text(encoding="utf-8").strip()
        assert f"--python {pin}" in record.read_text(encoding="utf-8")

    def test_a_pin_uv_cannot_satisfy_fails_the_gate_closed(self, tmp_path: Path) -> None:
        version_file = tmp_path / "version.txt"
        version_file.write_text("0.0.0.dev0\n", encoding="utf-8")

        returncode, output, stderr = _run_unobtainable(
            tmp_path, QA_SEMGREP_VERSION_FILE=str(version_file), UV_OFFLINE="1"
        )

        assert returncode == 1
        assert "could not be obtained" in stderr
        assert output["summary"]["passed"] is False


class TestSemgrepGateFailsClosed:
    def test_a_rule_timeout_fails_the_gate_naming_rule_and_file(
        self, tmp_path: Path, slow_target: Path
    ) -> None:
        completed, output = _run_gate(tmp_path, slow_target)

        assert completed.returncode != 0, completed.stdout + completed.stderr
        assert output["summary"]["passed"] is False
        reported = " ".join(completed.stdout.split())
        assert "forced-timeout" in reported
        assert str(slow_target) in reported or slow_target.name in reported
        assert "Timeout" in reported
        assert output["summary"]["total_violations"] == 1
        assert "error" in output["summary"], "llm_qa must show the TOOL ERROR line"
        (entry,) = output["violations"]
        assert entry["rule"] == "forced-timeout"
        assert entry["error_type"] == "Timeout"
        assert entry["file"].endswith(slow_target.name)

    def test_a_clean_target_still_passes(self, tmp_path: Path) -> None:
        """No false alarm: a file the rule finishes on is a clean run."""
        target = tmp_path / "quick.py"
        target.write_text("foo(a, b)\n", encoding="utf-8")

        completed, output = _run_gate(tmp_path, target)

        assert completed.returncode == 0, completed.stdout + completed.stderr
        assert output["summary"]["passed"] is True
        assert output["violations"] == []
        assert "error" not in output["summary"]

    def test_a_semgrep_crash_never_reuses_the_previous_runs_output(self, tmp_path: Path) -> None:
        """A run that writes nothing must not be graded on the last run's file.

        A usage error (here an unparseable --timeout) makes semgrep exit 2 and
        write no output, while the previous clean run's raw JSON is still on
        disk.
        """
        target = tmp_path / "quick.py"
        target.write_text("foo(a, b)\n", encoding="utf-8")
        first, _ = _run_gate(tmp_path, target)
        assert first.returncode == 0, first.stdout + first.stderr

        crashed, output = _run_gate(tmp_path, target, timeout="not-a-number")

        assert crashed.returncode != 0, crashed.stdout + crashed.stderr
        assert output["summary"]["passed"] is False


_CAPLOG_RULE = _REPO_ROOT / "scripts" / "qa" / "semgrep-tests" / "caplog-unscoped-emptiness.yaml"
_UNSCOPED_TEST = "def test_it(caplog):\n    assert caplog.records == []\n"
_SCOPED_TEST = (
    "def test_it(caplog):\n    assert [r for r in caplog.records if r.name == 'x'] == []\n"
)


def _run_test_rules(
    tmp_path: Path, test_body: str
) -> tuple[subprocess.CompletedProcess[str], dict]:
    """Run the wrapper with the shipped test-suite rule over one planted test file.

    SECURITY: fixed argv, no shell, the repository's own QA wrapper.
    """
    rules = tmp_path / "rules"
    rules.mkdir()
    (rules / "slow.yaml").write_text(_SLOW_RULE, encoding="utf-8")
    test_rules = tmp_path / "test-rules"
    test_rules.mkdir()
    (test_rules / _CAPLOG_RULE.name).write_text(
        _CAPLOG_RULE.read_text(encoding="utf-8"), encoding="utf-8"
    )
    test_root = tmp_path / "suite"
    test_root.mkdir()
    (test_root / "test_planted.py").write_text(test_body, encoding="utf-8")
    target = tmp_path / "quick.py"
    target.write_text("foo(a, b)\n", encoding="utf-8")
    output_dir = tmp_path / "qa"
    env = {
        **os.environ,
        **running_environment(),
        "QA_SEMGREP_RULES_DIR": str(rules),
        "QA_SEMGREP_TEST_RULES_DIR": str(test_rules),
        "QA_SEMGREP_TEST_ROOT": str(test_root),
        "QA_SEMGREP_TARGETS": str(target),
        "QA_SEMGREP_OUTPUT_DIR": str(output_dir),
    }
    completed = subprocess.run(
        ["bash", str(_WRAPPER)],
        capture_output=True,
        text=True,
        env=env,
        timeout=_WRAPPER_TIMEOUT_SECONDS,
        check=False,
    )
    output = json.loads((output_dir / "semgrep.json").read_text(encoding="utf-8"))
    return completed, output


class TestTestSuiteRules:
    """The rules in ``semgrep-tests/`` run over the test files named one by one."""

    def test_an_unscoped_caplog_emptiness_assertion_fails_the_gate(self, tmp_path: Path) -> None:
        completed, output = _run_test_rules(tmp_path, _UNSCOPED_TEST)

        assert completed.returncode != 0, completed.stdout + completed.stderr
        (entry,) = output["violations"]
        assert entry["rule"] == "caplog-unscoped-emptiness"

    def test_an_assertion_scoped_to_one_logger_passes(self, tmp_path: Path) -> None:
        completed, output = _run_test_rules(tmp_path, _SCOPED_TEST)

        assert completed.returncode == 0, completed.stdout + completed.stderr
        assert output["violations"] == []
