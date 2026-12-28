"""The dependency gate must fail when deptry -- or uv -- could not check something (00466 N21).

``run_dependency_check.sh`` discarded deptry's own exit code and read only its
JSON output file; a missing raw file (deptry writes JSON only after a full,
successful run) became ``issues_raw = []`` via the st_size guard and reported
``passed: true`` over a dependency check that never ran. Separately, when
``uv`` was not on PATH the ``uv lock --check`` freshness gate was SKIPPED
with a warning and the run still passed -- silently dropping the lockfile
gate rather than failing it.

These tests drive the real wrapper end to end (a fake deptry binary for the
exit-code/missing-output cases, ``QA_DEPENDENCY_FORCE_NO_UV`` for the uv
case, real deptry for the clean-run sanity check), so the proof is the
gate's own exit code, not a re-implementation of it.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
from pathlib import Path

from tests.support.running_environment import running_environment

_REPO_ROOT = Path(__file__).resolve().parents[3]
_WRAPPER = _REPO_ROOT / "scripts" / "qa" / "run_dependency_check.sh"
_WRAPPER_TIMEOUT_SECONDS = 300

_FAKE_DEPTRY_CLI_ERROR = """#!/bin/sh
# Simulates a deptry CLI usage error: exits 2, writes no JSON output at all.
echo "Error: Invalid value for 'ROOT...': path does not exist." >&2
exit 2
"""

_FAKE_DEPTRY_NO_OUTPUT = """#!/bin/sh
# Exits 0 (as if clean) but never writes the --json-output file at all.
exit 0
"""


#: `uv lock --check` passes; `uv sync ... --check` reports a drifted venv.
_FAKE_UV_SYNC_DRIFT = """#!/bin/sh
case "$1" in
  lock) exit 0 ;;
  *) echo "Would install 1 package" >&2; exit 1 ;;
esac
"""


#: `uv lock --check` reports a lockfile out of step with pyproject.toml.
_FAKE_UV_STALE_LOCK = """#!/bin/sh
echo "The lockfile at uv.lock needs to be updated" >&2
exit 1
"""

#: Exits 0 with an empty issue list, after recording the verdict file as it
#: stood at the moment deptry ran (the arguments are TARGET --json-output FILE).
_FAKE_DEPTRY_WITNESS = """#!/bin/sh
cp "$QA_DEPENDENCY_OUTPUT_DIR/dependencies.json" "$QA_DEPENDENCY_OUTPUT_DIR/witness.json"
echo "[]" > "$3"
exit 0
"""

#: A verdict left behind by a previous, successful run.
_PREVIOUS_PASSED_VERDICT = {
    "tool": "deptry",
    "summary": {"total_issues": 0, "missing_deps": 0, "misplaced_deps": 0, "passed": True},
    "issues": [],
}


def _run_gate(
    tmp_path: Path,
    *,
    targets: str,
    deptry_bin: str = "",
    force_no_uv: bool = False,
    path_prefix: str = "",
    previous_verdict: dict | None = None,
) -> tuple[subprocess.CompletedProcess[str], dict]:
    """Run the real wrapper with QA_DEPENDENCY_* overrides; return (process, JSON).

    The wrapper's venv-vs-``uv.lock`` comparison is switched off with its own
    documented opt-out: it measures the HOST's venv, which is not what these
    tests are about and differs between the checkout's primary venv and the
    matrix's extra interpreters. ``path_prefix`` puts a stub directory ahead
    on PATH.

    SECURITY: fixed argv, no shell, the repository's own QA wrapper.
    """
    output_dir = tmp_path / "qa"
    if previous_verdict is not None:
        output_dir.mkdir()
        (output_dir / "dependencies.json").write_text(
            json.dumps(previous_verdict), encoding="utf-8"
        )
    env = {
        **os.environ,
        **running_environment(),
        "QA_DEPENDENCY_OUTPUT_DIR": str(output_dir),
        "QA_DEPENDENCY_TARGETS": targets,
        "HOOKS_DAEMON_ALLOW_UNLOCKED_VENV": "1",
    }
    if path_prefix:
        env["PATH"] = f"{path_prefix}{os.pathsep}{env['PATH']}"
    if deptry_bin:
        env["QA_DEPENDENCY_DEPTRY_BIN"] = deptry_bin
    if force_no_uv:
        env["QA_DEPENDENCY_FORCE_NO_UV"] = "1"
    completed = subprocess.run(
        ["bash", str(_WRAPPER)],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        env=env,
        timeout=_WRAPPER_TIMEOUT_SECONDS,
        check=False,
    )
    output_path = output_dir / "dependencies.json"
    output = json.loads(output_path.read_text(encoding="utf-8")) if output_path.exists() else {}
    return completed, output


def _write_fake_deptry(tmp_path: Path, script: str) -> str:
    fake = tmp_path / "fake-deptry"
    fake.write_text(script, encoding="utf-8")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    return str(fake)


class TestDependencyGateFailsClosed:
    def test_uv_missing_fails_the_gate_instead_of_skipping(self, tmp_path: Path) -> None:
        """A missing uv used to warn and continue; it must now fail the run."""
        completed, _ = _run_gate(tmp_path, targets="src/", force_no_uv=True)

        assert completed.returncode != 0, completed.stdout + completed.stderr
        combined = completed.stdout + completed.stderr
        assert "uv" in combined.lower()

    def test_a_deptry_cli_error_fails_the_gate_naming_the_exit_code(self, tmp_path: Path) -> None:
        """Exit 2, no JSON output at all -- must not be read as zero issues."""
        target = tmp_path / "pkg"
        target.mkdir()
        (target / "mod.py").write_text("x = 1\n", encoding="utf-8")
        fake_bin = _write_fake_deptry(tmp_path, _FAKE_DEPTRY_CLI_ERROR)

        completed, output = _run_gate(tmp_path, targets=str(target), deptry_bin=fake_bin)

        assert completed.returncode != 0, completed.stdout + completed.stderr
        assert output["summary"]["passed"] is False
        assert "2" in output["summary"]["error"]
        assert output["issues"], "count without detail is the defect this fix removes"

    def test_a_missing_json_output_fails_the_gate(self, tmp_path: Path) -> None:
        """deptry exits 0 but never wrote --json-output -- nothing was checked."""
        target = tmp_path / "pkg"
        target.mkdir()
        (target / "mod.py").write_text("x = 1\n", encoding="utf-8")
        fake_bin = _write_fake_deptry(tmp_path, _FAKE_DEPTRY_NO_OUTPUT)

        completed, output = _run_gate(tmp_path, targets=str(target), deptry_bin=fake_bin)

        assert completed.returncode != 0, completed.stdout + completed.stderr
        assert output["summary"]["passed"] is False
        assert output["issues"], "count without detail is the defect this fix removes"

    def test_the_deptry_verdict_does_not_depend_on_the_host_venv_sync_state(
        self, tmp_path: Path
    ) -> None:
        """A venv out of step with uv.lock is a different gate's finding, not this one's.

        ``uv sync --check`` is stubbed to report drift. The deptry verdict must
        still be the one deptry gave: the venv-vs-lock claim has its own test in
        ``tests/integration/test_qa_venv_matches_lock.py``. Without this the
        extra-interpreter QA runs failed here whenever the primary venv had
        drifted, since only the extras are synced from ``uv.lock``.
        """
        stub_dir = tmp_path / "bin"
        stub_dir.mkdir()
        stub = stub_dir / "uv"
        stub.write_text(_FAKE_UV_SYNC_DRIFT, encoding="utf-8")
        stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
        target = tmp_path / "pkg"
        target.mkdir()
        (target / "mod.py").write_text("x = 1\n", encoding="utf-8")
        fake_bin = _write_fake_deptry(tmp_path, _FAKE_DEPTRY_CLI_ERROR)

        completed, output = _run_gate(
            tmp_path,
            targets=str(target),
            deptry_bin=fake_bin,
            path_prefix=str(stub_dir),
        )

        assert completed.returncode != 0
        assert "2" in output["summary"]["error"], completed.stdout + completed.stderr

    def test_a_stale_lockfile_replaces_the_previous_passing_verdict(self, tmp_path: Path) -> None:
        """Plan 00451: the gate exits non-zero, so the JSON must not still say passed."""
        stub_dir = tmp_path / "bin"
        stub_dir.mkdir()
        stub = stub_dir / "uv"
        stub.write_text(_FAKE_UV_STALE_LOCK, encoding="utf-8")
        stub.chmod(stub.stat().st_mode | stat.S_IEXEC)

        completed, output = _run_gate(
            tmp_path,
            targets="src/",
            path_prefix=str(stub_dir),
            previous_verdict=_PREVIOUS_PASSED_VERDICT,
        )

        assert completed.returncode != 0, completed.stdout + completed.stderr
        assert output["summary"]["passed"] is False
        assert "uv lock --check" in output["summary"]["error"]
        assert "uv.lock" in output["summary"]["error"]
        assert output["issues"], "count without detail is the defect this fix removes"

    def test_a_missing_uv_replaces_the_previous_passing_verdict(self, tmp_path: Path) -> None:
        completed, output = _run_gate(
            tmp_path,
            targets="src/",
            force_no_uv=True,
            previous_verdict=_PREVIOUS_PASSED_VERDICT,
        )

        assert completed.returncode != 0
        assert output["summary"]["passed"] is False
        assert "uv" in output["summary"]["error"]

    def test_no_previous_verdict_survives_into_the_run(self, tmp_path: Path) -> None:
        """An aborted run between steps must find a pending verdict, never the old pass."""
        target = tmp_path / "pkg"
        target.mkdir()
        (target / "mod.py").write_text("x = 1\n", encoding="utf-8")
        fake_bin = _write_fake_deptry(tmp_path, _FAKE_DEPTRY_WITNESS)

        completed, output = _run_gate(
            tmp_path,
            targets=str(target),
            deptry_bin=fake_bin,
            previous_verdict=_PREVIOUS_PASSED_VERDICT,
        )

        witness = json.loads((tmp_path / "qa" / "witness.json").read_text(encoding="utf-8"))
        assert witness["summary"]["passed"] is False, "a crash here would leave a stale pass"
        assert completed.returncode == 0, completed.stdout + completed.stderr
        assert output["summary"]["passed"] is True

    def test_the_real_project_scope_still_passes(self, tmp_path: Path) -> None:
        """No false alarm: the real gate, on the real tree, is still green."""
        completed, output = _run_gate(tmp_path, targets="src/")

        assert completed.returncode == 0, completed.stdout + completed.stderr
        assert output["summary"]["passed"] is True
        assert "error" not in output["summary"]
