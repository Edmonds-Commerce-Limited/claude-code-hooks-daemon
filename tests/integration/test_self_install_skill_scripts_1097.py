"""The health scripts and the CLI wrapper of the skill work in a self-install (GitHub #1097).

There ``.claude/hooks-daemon/`` holds one link to the repository's own ``bin/hooks-daemon`` and
nothing else, so the daemon's scripts and venv are those of the project root.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from claude_code_hooks_daemon.constants import Timeout

_ROOT = Path(__file__).resolve().parents[2]
_SKILL = _ROOT / "src" / "claude_code_hooks_daemon" / "skills" / "hooks-daemon" / "scripts"


def _self_install(root: Path) -> Path:
    """A checkout of the daemon with its scripts, a config and the generated link."""
    shutil.copytree(_ROOT / "scripts" / "lib", root / "scripts" / "lib")
    shutil.copytree(_ROOT / "scripts" / "install", root / "scripts" / "install")
    shutil.copy(_ROOT / "scripts" / "health_check.sh", root / "scripts" / "health_check.sh")
    paths = Path("src", "claude_code_hooks_daemon", "daemon", "paths.py")
    (root / paths).parent.mkdir(parents=True)
    shutil.copy(_ROOT / paths, root / paths)
    (root / "bin").mkdir()
    (root / "bin" / "hooks-daemon").write_text("#!/bin/bash\n", encoding="utf-8")
    link = root / ".claude" / "hooks-daemon" / "bin" / "hooks-daemon"
    link.parent.mkdir(parents=True)
    link.symlink_to("../../../bin/hooks-daemon")
    (root / ".claude" / "hooks-daemon.yaml").write_text(
        "daemon:\n  self_install_mode: true\n", encoding="utf-8"
    )
    venv = root / "untracked" / "venv"
    (venv / "bin").mkdir(parents=True)
    (venv / "bin" / "python").symlink_to(_stand_in_python(root))
    return root


def _stand_in_python(root: Path) -> Path:
    """An interpreter that prints what it asks the daemon's CLI, and is one otherwise."""
    script = root / "python"
    script.write_text(
        "#!/bin/bash\n"
        'if [ "$1" = "-m" ] && [ "$2" = "claude_code_hooks_daemon.daemon.cli" ]; then\n'
        '    echo "asked ${*:3} \\"valid\\": true"\n'
        "    exit 0\n"
        "fi\n"
        f'exec "{sys.executable}" "$@"\n',
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def _run(root: Path, script: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(script), *args],
        cwd=root,
        env={
            "PATH": "/usr/bin:/bin:/usr/local/bin",
            "HOME": str(root),
            "HOOKS_DAEMON_PYTHON": str(_stand_in_python(root)),
        },
        capture_output=True,
        text=True,
        timeout=Timeout.REQUEST_LONG,
        check=False,
    )


@pytest.mark.parametrize(
    ("name", "verb"),
    [
        ("health-check.sh", "status"),
        ("daemon-cli.sh", "status"),
        ("init-handlers.sh", "init-project-handlers"),
    ],
)
def test_a_skill_script_finds_the_scripts_of_the_checkout(
    tmp_path: Path, name: str, verb: str
) -> None:
    root = _self_install(tmp_path)
    result = _run(root, _SKILL / name, "--already-bootstrapped", "status")
    assert "venv resolver missing" not in result.stderr
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(rf"^asked .*\b{verb}\b", result.stdout, re.MULTILINE)


def test_the_health_script_names_the_wrapper_of_the_checkout(tmp_path: Path) -> None:
    root = _self_install(tmp_path)
    result = _run(root, _SKILL / "health-check.sh", "--already-bootstrapped")
    assert f"{root}/bin/hooks-daemon logs" in result.stdout


@pytest.mark.parametrize("name", ["health-check.sh", "daemon-cli.sh", "init-handlers.sh"])
def test_a_broken_client_install_is_still_reported(tmp_path: Path, name: str) -> None:
    (tmp_path / ".claude" / "hooks-daemon").mkdir(parents=True)
    (tmp_path / ".claude" / "hooks-daemon.yaml").write_text("daemon: {}\n", encoding="utf-8")
    result = _run(tmp_path, _SKILL / name, "--already-bootstrapped", "status")
    assert result.returncode == 5
    assert ".claude/hooks-daemon/scripts/lib/resolve_venv.sh" in result.stderr


def test_the_installer_health_check_reads_the_config_of_a_self_install(tmp_path: Path) -> None:
    root = _self_install(tmp_path)
    asked = _run(root, root / "scripts" / "health_check.sh", "--project-root", str(root))
    assert "No resolved Python interpreter" not in asked.stdout
    assert "Self-install mode" in asked.stdout
