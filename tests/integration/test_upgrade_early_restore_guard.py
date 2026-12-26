"""The early-exit restore never resets anything but the daemon's own clean clone.

Layer 2's EXIT trap puts the daemon dir back on the installed version after a
failure before anything was deployed (issue #483). ``git -C "$DAEMON_DIR"``
answers for the PARENT repository when the daemon dir is not its own repo
root (self-install, a plain directory inside the project), so an unguarded
reset there moves the developer's branch and discards uncommitted work.

These tests cut the real trap, ``_restore_target`` and ``abort_before_deploy``
out of ``scripts/upgrade_version.sh``, source the real libraries, and run them
against real git repositories:

* the guard refuses a daemon dir inside the project's repository, the
  project's own repository, and a clone with uncommitted changes, and still
  resets a clean clone (the positive control);
* the restore stays off on a successful exit, once ``UPGRADE_STARTED`` was set
  (also after a later step clears it again), from the venv build on, after
  ``abort_before_deploy``'s own restore, and when the installed ref is unknown.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Final

from tests.load_scaling import scaled_seconds

_LAYER2: Final[Path] = Path(__file__).resolve().parents[2] / "scripts" / "upgrade_version.sh"
_GIT: Final[str] = shutil.which("git") or "/usr/bin/git"
_BASH: Final[str] = shutil.which("bash") or "/bin/bash"
_TIMEOUT_SECONDS: Final[int] = 60
_INSTALLED: Final[str] = "v1.0.0"
_TARGET: Final[str] = "v1.1.0"
_TRACKED: Final[str] = "tracked.txt"
_EDIT: Final[str] = "uncommitted edit\n"
_REFUSED: Final[str] = "NOT RESTORING THE DAEMON DIR"
_GIT_ENV: Final[dict[str, str]] = {
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_SYSTEM": "/dev/null",
    "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
}

_LIBS_START: Final[str] = 'source "$INSTALL_LIB_DIR/env_sanitise.sh"'
_LIBS_END: Final[str] = 'source "$SCRIPT_DIR/lib/python_discovery.sh"'
_FUNCS_START: Final[str] = "_installed_release_from_docs() {"
_FUNCS_END: Final[str] = "# stop_unattended_for_a_human()"
_TRAP_START: Final[str] = "_write_unattended_halt() {"
_TRAP_END: Final[str] = "trap cleanup_on_failure EXIT"
_STARTED_START: Final[str] = "# Mark upgrade as started"
_STARTED_END: Final[str] = "# Step 4: Stop daemon"
_FAST_START: Final[str] = "    run_pre_deploy_phase\n"
_FAST_END: Final[str] = "    _resolve_build_python\n"


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        [_GIT, "-c", "user.name=t", "-c", "user.email=t@x.invalid", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        env=_GIT_ENV,
        timeout=scaled_seconds(_TIMEOUT_SECONDS),
    ).stdout.strip()


def _tagged_repo(repo: Path) -> None:
    """``repo`` with a tracked file, tags v1.0.0 and v1.1.0, sitting on v1.1.0."""
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q", "-b", "main")
    (repo / _TRACKED).write_text("installed\n", encoding="utf-8")
    _git(repo, "add", _TRACKED)
    _git(repo, "commit", "-q", "-m", "installed")
    _git(repo, "tag", _INSTALLED)
    (repo / _TRACKED).write_text("target\n", encoding="utf-8")
    _git(repo, "commit", "-q", "-am", "target")
    _git(repo, "tag", _TARGET)


def _clone_on_target(root: Path) -> tuple[Path, Path]:
    """A project (no repository) whose daemon dir is a clone sitting on the target."""
    source = root / "origin"
    _tagged_repo(source)
    project = root / "project"
    (project / ".claude").mkdir(parents=True)
    daemon = project / ".claude" / "hooks-daemon"
    _git(root, "clone", "-q", str(source), str(daemon))
    _git(daemon, "checkout", "-q", _TARGET)
    return project, daemon


def _project_repo_with_plain_daemon_dir(root: Path) -> tuple[Path, Path]:
    """The hazard: the daemon dir is a plain directory inside the project's repo."""
    project = root / "project"
    _tagged_repo(project)
    daemon = project / ".claude" / "hooks-daemon"
    daemon.mkdir(parents=True)
    return project, daemon


def _head(repo: Path) -> str:
    return _git(repo, "rev-parse", "HEAD")


def _commit(repo: Path, ref: str) -> str:
    return _git(repo, "rev-parse", f"{ref}^{{commit}}")


def _slice(text: str, start: str, end: str) -> str:
    begin = text.index(start)
    return text[begin : text.index(end, begin)]


def _run(
    project: Path,
    daemon: Path,
    body: str,
    *,
    armed: bool = True,
    installed: str = "1.0.0",
) -> subprocess.CompletedProcess[str]:
    """Source the real libraries, functions and trap, then run ``body``."""
    text = _LAYER2.read_text(encoding="utf-8")
    harness = (
        "set -euo pipefail\n"
        f'SCRIPT_DIR="{_LAYER2.parent}"\nINSTALL_LIB_DIR="$SCRIPT_DIR/install"\n'
        f"{_slice(text, _LIBS_START, _LIBS_END)}{_LIBS_END}\n"
        f'PROJECT_ROOT="{project}"\nDAEMON_DIR="{daemon}"\nTARGET_VERSION={_TARGET}\n'
        f'INSTALLED_VERSION="{installed}"\nHANDOFF_PREVIOUS_REF=""\nUPGRADE_CALLER=direct\n'
        'VENV_PYTHON=""\nVENV_PATH=""\nUNATTENDED=false\nOLD_DEFAULT_CONFIG=""\n'
        'SNAPSHOT_ID=""\nROLLBACK_REF=""\nUPGRADE_STARTED=false\n'
        'PREVIOUS_TRACKED_REF=""\nPREVIOUS_TRACKED_SHA=""\nPREVIOUS_RECORDED_RELEASE=""\n'
        f"RESTORE_CHECKOUT_ON_EARLY_EXIT={'true' if armed else 'false'}\n"
        f"{_slice(text, _FUNCS_START, _FUNCS_END)}\n"
        f"{_slice(text, _TRAP_START, _TRAP_END)}{_TRAP_END}\n"
        f"{body}\n"
    )
    return subprocess.run(
        [_BASH, "-c", harness],
        cwd=project,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
        env={"PATH": _GIT_ENV["PATH"], "HOME": str(project.parent), "NO_COLOR": "1"},
        timeout=scaled_seconds(_TIMEOUT_SECONDS),
    )


class TestTheGuardRefusesAnythingButTheDaemonsOwnCleanClone:
    def test_a_clean_clone_on_the_target_is_restored(self, tmp_path: Path) -> None:
        """Positive control: without it every refusal below could be a dead restore."""
        project, daemon = _clone_on_target(tmp_path)
        result = _run(project, daemon, "exit 1")
        assert result.returncode == 1, result.stdout
        assert _head(daemon) == _commit(daemon, _INSTALLED), result.stdout

    def test_a_plain_daemon_dir_inside_the_project_repository_is_not_reset(
        self, tmp_path: Path
    ) -> None:
        project, daemon = _project_repo_with_plain_daemon_dir(tmp_path)
        (project / _TRACKED).write_text(_EDIT, encoding="utf-8")
        result = _run(project, daemon, "exit 1")
        assert _REFUSED in result.stdout, result.stdout
        assert "not the root of its own repository" in result.stdout, result.stdout
        assert _head(project) == _commit(project, _TARGET)
        assert (project / _TRACKED).read_text(encoding="utf-8") == _EDIT

    def test_the_projects_own_repository_is_not_reset(self, tmp_path: Path) -> None:
        """Self-install: the daemon dir IS the project checkout."""
        project = tmp_path / "project"
        _tagged_repo(project)
        (project / _TRACKED).write_text(_EDIT, encoding="utf-8")
        result = _run(project, project, "exit 1")
        assert _REFUSED in result.stdout, result.stdout
        assert "the project's own repository" in result.stdout, result.stdout
        assert _head(project) == _commit(project, _TARGET)
        assert (project / _TRACKED).read_text(encoding="utf-8") == _EDIT

    def test_a_clone_with_uncommitted_changes_is_not_reset(self, tmp_path: Path) -> None:
        project, daemon = _clone_on_target(tmp_path)
        (daemon / _TRACKED).write_text(_EDIT, encoding="utf-8")
        result = _run(project, daemon, "exit 1")
        assert _REFUSED in result.stdout, result.stdout
        assert "uncommitted changes" in result.stdout, result.stdout
        assert _head(daemon) == _commit(daemon, _TARGET)
        assert (daemon / _TRACKED).read_text(encoding="utf-8") == _EDIT


class TestTheRestoreStaysOff:
    def test_on_a_successful_exit(self, tmp_path: Path) -> None:
        project, daemon = _clone_on_target(tmp_path)
        result = _run(project, daemon, "exit 0")
        assert result.returncode == 0, result.stdout
        assert _head(daemon) == _commit(daemon, _TARGET), result.stdout

    def test_when_the_flag_was_never_armed(self, tmp_path: Path) -> None:
        project, daemon = _clone_on_target(tmp_path)
        result = _run(project, daemon, "exit 1", armed=False)
        assert _head(daemon) == _commit(daemon, _TARGET), result.stdout

    def test_once_upgrade_started_was_set_even_if_a_later_step_clears_it(
        self, tmp_path: Path
    ) -> None:
        """The real Step 3 block runs; an attended Step 15 then clears UPGRADE_STARTED."""
        project, daemon = _clone_on_target(tmp_path)
        started = _slice(_LAYER2.read_text(encoding="utf-8"), _STARTED_START, _STARTED_END)
        result = _run(project, daemon, f"{started}\nUPGRADE_STARTED=false\nexit 1")
        assert result.returncode == 1, result.stdout
        assert _head(daemon) == _commit(daemon, _TARGET), result.stdout

    def test_from_the_venv_build_on_the_idempotent_path(self, tmp_path: Path) -> None:
        """The real fast-path lines between the gate and the venv build run first."""
        project, daemon = _clone_on_target(tmp_path)
        fast = _slice(_LAYER2.read_text(encoding="utf-8"), _FAST_START, _FAST_END)
        checks = "run_pre_deploy_phase() { :; }\nstop_if_the_pin_would_stay_behind() { :; }\n"
        result = _run(project, daemon, f"{checks}{fast}\nexit 1")
        assert result.returncode == 1, result.stdout
        assert _head(daemon) == _commit(daemon, _TARGET), result.stdout

    def test_after_abort_before_deploy_restored_on_its_own(self, tmp_path: Path) -> None:
        project, daemon = _clone_on_target(tmp_path)
        result = _run(project, daemon, 'abort_before_deploy 3 "stopped by the gate"')
        assert result.returncode == 3, result.stdout
        assert _head(daemon) == _commit(daemon, _INSTALLED), result.stdout
        assert "Daemon dir restored to the installed version" in result.stdout, result.stdout
        assert "The daemon dir is on the installed version" not in result.stdout, (
            "the trap repeated abort_before_deploy's restore:\n" + result.stdout
        )

    def test_when_the_installed_ref_is_unknown(self, tmp_path: Path) -> None:
        project, daemon = _clone_on_target(tmp_path)
        result = _run(project, daemon, "exit 1", installed="")
        assert _head(daemon) == _commit(daemon, _TARGET), result.stdout
        assert "cannot be told" in result.stdout, result.stdout
