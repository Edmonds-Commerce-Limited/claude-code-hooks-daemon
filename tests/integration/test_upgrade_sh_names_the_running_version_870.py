"""``upgrade.sh`` ends by naming the version the running daemon serves (GitHub #870).

A reader of only the exit status and the last lines has to see that a daemon which kept
running still serves the previous version. The block under test is lifted verbatim out of
the real script.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Final

_REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[2]
_UPGRADE_SH: Final[Path] = _REPO_ROOT / "scripts" / "upgrade.sh"
_BASH: Final[str] = shutil.which("bash") or "/bin/bash"
_TIMEOUT_SECONDS: Final[int] = 60
_START: Final[str] = "# The version the running daemon serves (GitHub #870)"
_END: Final[str] = "# 0, or 4 when Layer 2's relay binary step failed"
_PRELUDE: Final[str] = """\
set -euo pipefail
_info() { echo ">>> $1"; }
_warn() { echo "WARN $1"; }
_ok() { echo "OK $1"; }
"""


def _block() -> str:
    source = _UPGRADE_SH.read_text(encoding="utf-8")
    start = source.index(_START)
    return source[start : source.index(_END, start)]


def _run(tmp_path: Path, status: str, code: int) -> str:
    """The block's output for a ``status`` verb printing ``status`` and exiting ``code``."""
    answer = tmp_path / "status.txt"
    answer.write_text(status, encoding="utf-8")
    fake = tmp_path / "python"
    fake.write_text(f'#!/bin/bash\ncat "{answer}"\nexit {code}\n', encoding="utf-8")
    fake.chmod(0o755)
    script = (
        _PRELUDE
        + f'_metadata_python_path="{fake}"\nPROJECT_ROOT="{tmp_path}"\n'
        + f'DAEMON_DIR="{tmp_path}"\nTARGET_DISPLAY="v3.80.5"\n'
        + _block()
    )
    result = subprocess.run(
        [_BASH, "-c", script],
        capture_output=True,
        text=True,
        check=False,
        timeout=_TIMEOUT_SECONDS,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_a_daemon_on_the_new_version_is_said_to_serve_it(tmp_path: Path) -> None:
    out = _run(tmp_path, "Daemon: RUNNING\nVersion: v3.80.5\nPID: 12\n", 0)

    assert out.splitlines() == ["OK The running daemon serves v3.80.5."]


def test_a_daemon_still_on_the_old_version_is_the_last_thing_said(tmp_path: Path) -> None:
    warning = (
        "WARNING: the running daemon has loaded version v3.80.4, but v3.80.5 is installed. "
        "Load the installed version with: hooks-daemon restart"
    )
    out = _run(tmp_path, f"Daemon: RUNNING\n{warning}\nPID: 12\n", 0)

    assert out.splitlines()[-1].startswith("WARN ")
    assert "v3.80.4" in out
    assert "hooks-daemon restart" in out


def test_a_daemon_that_is_not_running_is_said(tmp_path: Path) -> None:
    out = _run(tmp_path, "Daemon: NOT RUNNING\nSocket: x\n", 1)

    assert out.startswith("WARN ")
    assert "not running" in out
    assert f"{tmp_path}/bin/hooks-daemon restart" in out


def test_a_target_that_names_no_version_is_not_taken_for_a_match(tmp_path: Path) -> None:
    out = _run(tmp_path, "Daemon: RUNNING\nPID: 12\n", 0)

    assert "OK" not in out
    assert "does not say which version" in out


def test_the_block_comes_after_the_metadata_block() -> None:
    source = _UPGRADE_SH.read_text(encoding="utf-8")

    assert source.index(_START) > source.index("printf 'UPGRADE_METADATA>>>")
