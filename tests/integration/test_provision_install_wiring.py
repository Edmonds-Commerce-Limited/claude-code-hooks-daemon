"""Plan 00477 - install and upgrade record the expected version and deploy provision.sh.

The full install and upgrade are slow acceptance tests; this pins the two
seams they reach through, by sourcing the real libraries.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from claude_code_hooks_daemon.constants.timeout import Timeout

REPO_ROOT = Path(__file__).resolve().parents[2]
INSTALL_LIB = REPO_ROOT / "scripts" / "install"
BASH = shutil.which("bash") or "/bin/bash"


def _run(script: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [BASH, "-c", script],
        capture_output=True,
        text=True,
        check=False,
        timeout=Timeout.REQUEST_LONG,
        env={**os.environ, "NO_COLOR": "1"},
    )


class TestRecordExpectedVersionLibrary:
    def test_writes_the_running_daemon_version_through_the_venv_python(
        self, tmp_path: Path
    ) -> None:
        config = tmp_path / ".claude" / "hooks-daemon.yaml"
        config.parent.mkdir()
        config.write_text("daemon:\n  log_level: INFO\n")

        result = _run(
            f'source "{INSTALL_LIB}/output.sh"\n'
            f'source "{INSTALL_LIB}/expected_version.sh"\n'
            f'record_expected_version "{sys.executable}" "{tmp_path}"\n'
        )

        assert result.returncode == 0, result.stdout + result.stderr
        from claude_code_hooks_daemon.version import __version__

        assert yaml.safe_load(config.read_text())["daemon"]["expected_version"] == __version__

    def test_requires_both_arguments(self) -> None:
        result = _run(
            f'source "{INSTALL_LIB}/output.sh"\n'
            f'source "{INSTALL_LIB}/expected_version.sh"\n'
            'record_expected_version "" ""\n'
        )

        assert result.returncode != 0

    def test_both_the_install_and_the_upgrade_script_call_it(self) -> None:
        for name in ("install_version.sh", "upgrade_version.sh"):
            text = (REPO_ROOT / "scripts" / name).read_text()
            assert 'source "$INSTALL_LIB_DIR/expected_version.sh"' in text, name
            call = 'record_expected_version_or_refuse "$VENV_PYTHON" "$PROJECT_ROOT" || exit 1'
            assert call in text, name
            assert "record_expected_version " not in text, name

    def test_the_path_without_a_snapshot_asks_before_anything_is_built(self) -> None:
        text = (REPO_ROOT / "scripts" / "upgrade_version.sh").read_text()
        path = text.split('\nif [ "$ROLLBACK_REF" = "$TARGET_VERSION" ]', 1)[1]
        assert (
            path.index("\n    run_pre_deploy_phase\n")
            < path.index("\n    stop_if_the_pin_would_stay_behind\n")
            < path.index("$(ensure_venv ")
        )

    @pytest.mark.parametrize(
        ("python_status", "state", "stopped"),
        [(3, "", True), (0, "", False), (1, "", False), (3, "armed", False)],
    )
    def test_only_a_config_that_would_stay_ahead_stops_it(
        self, tmp_path: Path, python_status: int, state: str, stopped: bool
    ) -> None:
        text = (REPO_ROOT / "scripts" / "upgrade_version.sh").read_text()
        body = text.split("\nstop_if_the_pin_would_stay_behind() {", 1)[1].split("\n}\n", 1)[0]
        fake = tmp_path / "python"
        fake.write_text(f"#!{BASH}\nexit {python_status}\n")
        fake.chmod(0o755)

        result = _run(
            "set -euo pipefail\n"
            f'source "{INSTALL_LIB}/expected_version.sh"\n'
            "venv_python_usable() { return 0; }\n"
            'abort_before_deploy() { echo "ABORT $2"; exit "$1"; }\n'
            f'BRANCH_INSTALL_STATE="{state}"; VENV_PYTHON="{fake}"; PROJECT_ROOT="{tmp_path}"\n'
            f"stop_if_the_pin_would_stay_behind() {{{body}\n}}\n"
            "stop_if_the_pin_would_stay_behind\n"
        )

        assert ("ABORT" in result.stdout, result.returncode) == (stopped, int(stopped))

    def test_a_refusal_comes_while_the_previous_daemon_can_still_be_restored(self) -> None:
        """The rollback restarts the previous daemon, which needs its venv."""
        text = (REPO_ROOT / "scripts" / "upgrade_version.sh").read_text()
        started = text.split("\nUPGRADE_STARTED=true\n", 1)[1]
        assert (
            started.index("record_expected_version_or_refuse")
            < started.index("\n_record_tracking\n")
            < started.index("eager_cleanup_stale_venvs")
        )

    @pytest.mark.parametrize(
        ("python_status", "status", "said"),
        [(0, 0, ""), (1, 0, "Could not record"), (3, 1, "ahead of the version it names")],
    )
    def test_only_a_config_left_ahead_ends_the_deploy(
        self, tmp_path: Path, python_status: int, status: int, said: str
    ) -> None:
        fake = tmp_path / "python"
        fake.write_text(f"#!{BASH}\nexit {python_status}\n")
        fake.chmod(0o755)

        result = _run(
            "set -euo pipefail\n"
            f'source "{INSTALL_LIB}/output.sh"\n'
            f'source "{INSTALL_LIB}/expected_version.sh"\n'
            f'record_expected_version_or_refuse "{fake}" "{tmp_path}" || exit 1\n'
        )

        assert result.returncode == status, result.stdout + result.stderr
        assert said in result.stdout + result.stderr


class TestDeployProvisionScript:
    def _deploy(self, project: Path, mode: str) -> subprocess.CompletedProcess[str]:
        return _run(
            f'source "{INSTALL_LIB}/output.sh"\n'
            f'source "{INSTALL_LIB}/hooks_deploy.sh"\n'
            f'deploy_provision_script "{project}" "{REPO_ROOT}" "{mode}"\n'
        )

    def test_copies_an_executable_file_beside_init_sh(self, tmp_path: Path) -> None:
        (tmp_path / ".claude").mkdir()

        result = self._deploy(tmp_path, "normal")

        target = tmp_path / ".claude" / "provision.sh"
        assert result.returncode == 0, result.stdout + result.stderr
        assert target.read_bytes() == (REPO_ROOT / "provision.sh").read_bytes()
        assert not target.is_symlink()
        assert os.access(target, os.X_OK)

    def test_refreshes_a_stale_copy(self, tmp_path: Path) -> None:
        (tmp_path / ".claude").mkdir()
        (tmp_path / ".claude" / "provision.sh").write_text("# old\n")

        assert self._deploy(tmp_path, "normal").returncode == 0

        assert (tmp_path / ".claude" / "provision.sh").read_bytes() == (
            REPO_ROOT / "provision.sh"
        ).read_bytes()

    def test_self_install_leaves_the_repositorys_own_link_alone(self) -> None:
        link = REPO_ROOT / ".claude" / "provision.sh"
        assert link.is_symlink(), "the daemon repository links .claude/provision.sh to its own"

        result = self._deploy(REPO_ROOT, "self-install")

        assert result.returncode == 0, result.stdout + result.stderr
        assert link.is_symlink()

    def test_deploy_all_hooks_deploys_it(self) -> None:
        text = (INSTALL_LIB / "hooks_deploy.sh").read_text()

        assert 'deploy_provision_script "$project_root" "$daemon_dir" "$install_mode"' in text
