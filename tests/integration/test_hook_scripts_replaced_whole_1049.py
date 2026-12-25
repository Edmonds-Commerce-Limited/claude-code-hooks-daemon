"""A deployed hook script is replaced whole, never rewritten in place (GitHub #1049).

Claude Code can start a hook at any moment of an upgrade, and bash reads a script while it
runs it. A script truncated and written again is therefore a syntax error for a call that
starts, or is under way, in that window.

Each case holds a second name on the old file. A rewrite in place changes what that name
shows; a new file moved over the old one leaves it alone.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.install.forwarder_generator import regenerate_deployed_hooks
from claude_code_hooks_daemon.install.repair_install import repair_install
from tests.load_scaling import scaled_seconds

_REPO_ROOT = Path(__file__).resolve().parents[2]
_LIBRARY = _REPO_ROOT / "scripts" / "install"
_HOOKS = ("pre-tool-use", "post-tool-use", "status-line")
_OLD = "#!/bin/bash\necho old\n"
_BASH = shutil.which("bash") or "/bin/bash"


@pytest.fixture
def daemon(tmp_path: Path) -> Path:
    """An installed daemon's templates, inside the project that uses it."""
    daemon = tmp_path / "project" / ".claude" / "hooks-daemon"
    (daemon / ".claude" / "hooks").mkdir(parents=True)
    for name in _HOOKS:
        shutil.copy(_REPO_ROOT / ".claude" / "hooks" / name, daemon / ".claude" / "hooks" / name)
    for name in ("init.sh", "provision.sh"):
        shutil.copy(_REPO_ROOT / name, daemon / name)
    return daemon


@pytest.fixture
def project(daemon: Path) -> Path:
    """The project, its deployed scripts from an older release."""
    project = daemon.parent.parent
    (project / ".claude" / "hooks").mkdir()
    for script in _deployed(project):
        script.write_text(_OLD)
        script.chmod(0o755)
    (project / ".claude" / "settings.json").write_text("{}")
    return project


def _deployed(project: Path) -> list[Path]:
    claude = project / ".claude"
    return [*(claude / "hooks" / name for name in _HOOKS), claude / "init.sh"]


def _held(scripts: list[Path], where: Path) -> list[Path]:
    """A second name on each script's present file."""
    where.mkdir()
    held = [where / script.name for script in scripts]
    for script, name in zip(scripts, held, strict=True):
        os.link(script, name)
    return held


def _bash(library: str, call: str) -> None:
    result = subprocess.run(
        [
            _BASH,
            "-c",
            "set -euo pipefail\nresolve_existing_venv_python() { :; }\n"
            f"source '{_LIBRARY / library}'\n{call}",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=scaled_seconds(60),
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _assert_replaced(scripts: list[Path], held: list[Path]) -> None:
    for script, old in zip(scripts, held, strict=True):
        assert script.read_text() != _OLD, script
        assert old.read_text() == _OLD, f"{script.name} was rewritten in place"
        assert stat.S_IMODE(script.stat().st_mode) == 0o755, script
    folders = {script.parent for script in scripts}
    left = [entry.name for folder in folders for entry in folder.iterdir() if "." in entry.name[:1]]
    assert left == []


def test_the_installer_and_the_upgrade_replace_every_script(
    project: Path, daemon: Path, tmp_path: Path
) -> None:
    scripts = [*_deployed(project), project / ".claude" / "provision.sh"]
    scripts[-1].write_text(_OLD)
    scripts[-1].chmod(0o755)
    held = _held(scripts, tmp_path / "held")
    _bash("hooks_deploy.sh", f"deploy_all_hooks '{project}' '{daemon}' normal ''")
    _assert_replaced(scripts, held)


def test_a_first_install_makes_the_scripts_executable(daemon: Path) -> None:
    project = daemon.parent.parent
    _bash("hooks_deploy.sh", f"deploy_all_hooks '{project}' '{daemon}' normal ''")
    assert all(os.access(script, os.X_OK) for script in _deployed(project)[:-1])


def test_the_repair_replaces_every_script(project: Path, tmp_path: Path) -> None:
    held = _held(_deployed(project), tmp_path / "held")
    repair_install(project, check=False)
    _assert_replaced(_deployed(project), held)


def test_the_transport_step_replaces_a_script(project: Path, daemon: Path, tmp_path: Path) -> None:
    hook = _deployed(project)[0]
    hook.write_text((daemon / ".claude" / "hooks" / hook.name).read_text())
    before = hook.read_text()
    (project / ".claude" / "hooks-daemon.yaml").write_text(
        "daemon:\n  transport:\n    relay_enabled: false\n    nc_enabled: false\n"
    )
    [held] = _held([hook], tmp_path / "held")
    assert hook.name in regenerate_deployed_hooks(project, hook.parent)
    assert hook.read_text() != before
    assert held.read_text() == before
    assert os.access(hook, os.X_OK)


def test_a_rollback_replaces_every_script(project: Path, daemon: Path, tmp_path: Path) -> None:
    scripts = _deployed(project)
    snapshot = daemon / "untracked" / "upgrade-snapshots" / "one"
    (snapshot / "files" / "hooks").mkdir(parents=True)
    (snapshot / "files" / "init").mkdir()
    (snapshot / "manifest.json").write_text('{\n  "git_ref": "unknown"\n}\n')
    for script in scripts:
        kind = "init" if script.name == "init.sh" else "hooks"
        restored = snapshot / "files" / kind / script.name
        restored.write_text("#!/bin/bash\necho restored\n")
        restored.chmod(0o755)
    held = _held(scripts, tmp_path / "held")
    _bash("rollback.sh", f"restore_state_snapshot '{project}' '{daemon}' one normal")
    _assert_replaced(scripts, held)
    assert all("restored" in script.read_text() for script in scripts)


def test_a_linked_script_stays_a_link(project: Path, daemon: Path, tmp_path: Path) -> None:
    hook = _deployed(project)[0]
    elsewhere = tmp_path / "shared-hook"
    hook.rename(elsewhere)
    hook.symlink_to(elsewhere)
    _bash("hooks_deploy.sh", f"deploy_all_hooks '{project}' '{daemon}' normal ''")
    assert hook.is_symlink()
    assert elsewhere.read_text() != _OLD
    elsewhere.write_text(_OLD)
    repair_install(project, check=False)
    assert hook.is_symlink()
    assert elsewhere.read_text() != _OLD


@pytest.mark.parametrize("linked", [False, True])
def test_a_failed_copy_leaves_the_old_script(project: Path, tmp_path: Path, linked: bool) -> None:
    hook = _deployed(project)[0]
    if linked:
        hook.rename(tmp_path / "shared-hook")
        hook.symlink_to(tmp_path / "shared-hook")
    _bash(
        "replace_file.sh",
        f"if replace_file_with '{hook}' false; then exit 1; fi",
    )
    assert hook.read_text() == _OLD
    assert [entry.name for entry in hook.parent.iterdir() if entry.name.startswith(".")] == []


def test_a_project_path_with_a_space_is_one_path(tmp_path: Path) -> None:
    project = tmp_path / "my project"
    daemon = project / ".claude" / "hooks-daemon"
    (daemon / ".claude" / "hooks").mkdir(parents=True)
    (daemon / ".claude" / "commands").mkdir()
    (daemon / ".claude" / "commands" / "one.md").write_text("one\n")
    for name in _HOOKS:
        shutil.copy(_REPO_ROOT / ".claude" / "hooks" / name, daemon / ".claude" / "hooks" / name)
    for name in ("init.sh", "provision.sh"):
        shutil.copy(_REPO_ROOT / name, daemon / name)
    subprocess.run(["git", "init", "-q", str(project)], check=True)

    _bash("hooks_deploy.sh", f"deploy_all_hooks '{project}' '{daemon}' normal ''")
    for name in _HOOKS:
        (project / ".claude" / "hooks" / name).chmod(0o644)
    _bash("hooks_deploy.sh", f"set_hook_permissions '{project}'")
    _bash("slash_commands.sh", f"deploy_slash_commands '{project}' '{daemon}' normal")

    assert all(os.access(script, os.X_OK) for script in _deployed(project)[:-1])
    assert (project / ".claude" / "commands" / "one.md").read_text() == "one\n"
