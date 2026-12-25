"""The install says why a check failed, also in a script that stops at the first error (#1175).

``install_version.sh`` runs with ``set -e``. The line that captured the validator's output ended
the script by itself when a check failed, so the install stopped without a reason.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.install.client_validator import ClientInstallValidator

_INSTALL = Path(__file__).resolve().parents[2] / "scripts" / "install"


@pytest.mark.parametrize("checks", ["run_pre_install_checks", "run_post_install_checks"])
@pytest.mark.parametrize("fatal", ["true", "false"])
def test_the_reason_of_a_failed_check_is_printed(tmp_path: Path, checks: str, fatal: str) -> None:
    python = tmp_path / "python"
    python.write_text("#!/bin/bash\necho 'the reason'\nexit 1\n", encoding="utf-8")
    python.chmod(0o755)
    script = (
        "set -euo pipefail\n"
        f"source '{_INSTALL}/output.sh'\n"
        f"source '{_INSTALL}/validation.sh'\n"
        f"{checks} '{tmp_path}' '{python}' '{tmp_path}' {fatal}\n"
        "echo 'went on'\n"
    )
    result = subprocess.run(
        ["bash", "-c", script],
        capture_output=True,
        text=True,
        check=False,
        timeout=Timeout.QA_TEST_TIMEOUT,
    )
    assert result.returncode != 0
    assert "the reason" in result.stdout + result.stderr
    assert re.search(r"(verification|validation) failed", result.stderr)
    assert "went on" not in result.stdout


def test_a_first_import_on_a_busy_machine_has_time(tmp_path: Path) -> None:
    python = tmp_path / "python"
    python.touch()
    expired = subprocess.TimeoutExpired("python", Timeout.INSTALL_IMPORT_CHECK)
    with patch(
        "claude_code_hooks_daemon.install.client_validator.subprocess.run", side_effect=expired
    ) as run:
        result = ClientInstallValidator.validate_daemon_can_start(tmp_path, venv_python=python)
    assert run.call_args.kwargs["timeout"] == Timeout.INSTALL_IMPORT_CHECK >= 30
    assert result.errors == [
        f"Import verification timed out after {Timeout.INSTALL_IMPORT_CHECK} seconds"
    ]


def test_the_reason_of_a_package_that_breaks_on_import_is_printed(tmp_path: Path) -> None:
    package = tmp_path / "src" / "claude_code_hooks_daemon"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("raise RuntimeError('the reason')\n", encoding="utf-8")
    venv = tmp_path / "venv"
    (venv / "bin").mkdir(parents=True)
    (venv / "bin" / "python").symlink_to(sys.executable)
    script = (
        "set -euo pipefail\n"
        f"source '{_INSTALL}/output.sh'\n"
        f"source '{_INSTALL}/venv.sh'\n"
        "venv_python_usable() { return 0; }\n"
        f"verify_venv '{venv}/bin/python' '{tmp_path}'\n"
    )
    result = subprocess.run(
        ["bash", "-c", script],
        capture_output=True,
        text=True,
        check=False,
        timeout=Timeout.QA_TEST_TIMEOUT,
    )
    assert result.returncode != 0
    assert "import test failed" in result.stderr
    assert "the reason" in result.stderr
