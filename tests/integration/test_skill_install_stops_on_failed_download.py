"""The skill's ``install.sh`` stops when a download does not succeed.

Drives the REAL script with a fake ``curl`` that answers one address with an error
status, as the real one does: ``-f`` makes it exit 22 and write nothing, and without
that flag it saves the reply's body.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Final

import pytest

from tests.venv_bootstrap_sandbox import BASH, REPO_ROOT, Sandbox, snapshot

_INSTALL_SH: Final[Path] = (
    REPO_ROOT / "src/claude_code_hooks_daemon/skills/hooks-daemon/scripts/install.sh"
)
#: Files that tell a reader to download one of this project's scripts.
_DOCUMENTS: Final[tuple[str, ...]] = (
    "README.md",
    "install.sh",
    "scripts/upgrade.sh",
    "CLAUDE/LLM-INSTALL.md",
    "CLAUDE/LLM-UPDATE.md",
    "docs/guides/GETTING_STARTED.md",
    "src/claude_code_hooks_daemon/skills/hooks-daemon/references/troubleshooting.md",
    "src/claude_code_hooks_daemon/skills/hooks-daemon/scripts/install.sh",
)
_DOWNLOAD: Final[re.Pattern[str]] = re.compile(r"\bcurl\s+(-\S+)[^\n|]*\s-o\s")


def _plant_curl(box: Sandbox, failing: str) -> None:
    curl = box.root / "tools" / "curl"
    curl.write_text(f"""#!/bin/bash
out="" url="" fail=no
while [ "$#" -gt 0 ]; do
    case "$1" in
        -o) out="$2"; shift 2 ;;
        --fail) fail=yes; shift ;;
        --*) shift ;;
        -*f*) fail=yes; shift ;;
        -*) shift ;;
        *) url="$1"; shift ;;
    esac
done
case "$url" in
    */{failing})
        [ "$fail" = yes ] && exit 22
        echo 'touch "{box.root}/reply-was-run"' > "$out" ;;
    */pyproject.toml) cat "{REPO_ROOT}/pyproject.toml" > "$out" ;;
    */python_discovery.sh) cat "{REPO_ROOT}/scripts/lib/python_discovery.sh" > "$out" ;;
    */install.sh) echo 'touch "{box.root}/installer-was-run"' > "$out" ;;
    *) exit 6 ;;
esac
""")
    curl.chmod(0o755)


@pytest.fixture
def sandbox(tmp_path: Path) -> Iterator[Sandbox]:
    box = Sandbox(tmp_path)
    yield box
    box.cleanup()


def _force_install(box: Sandbox) -> subprocess.CompletedProcess[str]:
    return box.run([BASH, str(_INSTALL_SH), "--force"])


@pytest.mark.parametrize(
    ("failing", "message"),
    [
        ("pyproject.toml", "Failed to fetch pyproject.toml"),
        ("python_discovery.sh", "Failed to fetch python_discovery.sh"),
        ("install.sh", "Failed to download installer"),
    ],
)
def test_a_failed_download_stops_with_the_scripts_own_error(
    sandbox: Sandbox, failing: str, message: str
) -> None:
    _plant_curl(sandbox, failing)
    before = snapshot(sandbox.clone)

    result = _force_install(sandbox)

    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert message in output
    assert not (sandbox.root / "reply-was-run").exists()
    assert not (sandbox.root / "installer-was-run").exists()
    assert snapshot(sandbox.clone) == before


def test_the_installer_runs_when_every_download_succeeds(sandbox: Sandbox) -> None:
    _plant_curl(sandbox, "nothing-asks-for-this")

    result = _force_install(sandbox)

    assert (sandbox.root / "installer-was-run").exists(), result.stdout + result.stderr


@pytest.mark.parametrize("name", _DOCUMENTS)
def test_every_download_command_fails_on_an_error_status(name: str) -> None:
    commands = list(_DOWNLOAD.finditer((REPO_ROOT / name).read_text(encoding="utf-8")))
    assert commands, "the file no longer documents a download: drop it from the list"
    assert [m.group(0) for m in commands if "f" not in m.group(1)] == []
