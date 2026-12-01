"""Unattended, a failed Step 15 or Step 16 rolls back instead of keeping the new code.

Attended, a daemon that does not start (Step 15) or fails post-upgrade
validation (Step 16) is left on the new code for a human to fix, so
``UPGRADE_STARTED`` is cleared and the EXIT trap does nothing. Unattended
(``--unattended``, Plan 00625 DESIGN section 7) nobody is there, so the trap must
restore the snapshot and restart the previous daemon.

The real Step 15 / Step 16 blocks and the real ``cleanup_on_failure`` are cut out
of ``scripts/upgrade_version.sh`` and run against stubbed library functions that
record what was called, so the wiring under test is the script's own.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Final

import pytest

_LAYER2: Final[Path] = Path(__file__).resolve().parents[2] / "scripts" / "upgrade_version.sh"
# No PYTHONPATH and no HOOKS_DAEMON_* variables reach the fake install.
_PATH: Final[str] = os.environ.get("PATH", "/usr/bin:/bin")
#: Upper bound for every child here (a venv build is the slowest).
_TIMEOUT_SECONDS: Final[int] = 300
_STEP_15: Final[str] = 'log_step "15"'
_STEP_15_END: Final[str] = "# The install has succeeded"
_STEP_16: Final[str] = 'log_step "16"'
_STEP_16_END: Final[str] = "# Step 16.5"
_STEP_16_5: Final[str] = 'log_step "16.5"'
_STEP_16_5_END: Final[str] = "# Step 16.6"
_HALT_START: Final[str] = "_write_unattended_halt() {"
_TRAP_END: Final[str] = "trap cleanup_on_failure EXIT"

_STUBS: Final[str] = """
print_info() { echo "INFO: $*"; }
print_warning() { echo "WARN: $*"; }
print_error() { echo "ERROR: $*"; }
print_success() { echo "OK: $*"; }
log_step() { echo "STEP $1"; }
_record_tracking() { echo "RECORDED_TRACKING"; }
cleanup_old_default_config() { :; }
get_snapshot_dir() { echo /nowhere; }
restore_state_snapshot() { echo "RESTORED_SNAPSHOT $3"; }
venv_python_usable() { return 0; }
restore_install_tracking() { echo "RESTORED_TRACKING"; }
restart_daemon_quick() { echo "RESTARTED_PREVIOUS_DAEMON on $1"; }
resolve_existing_venv_python() { echo /old-venv/bin/python; }
eager_cleanup_stale_venvs() { echo "EAGER_CLEANUP"; }
"""


def _slice(text: str, start: str, end: str) -> str:
    begin = text.index(start)
    return text[begin : text.index(end, begin)]


def _run(step: str, *, unattended: bool, fail_step: str) -> subprocess.CompletedProcess[str]:
    text = _LAYER2.read_text(encoding="utf-8")
    if step == "15":
        block = _slice(text, _STEP_15, _STEP_15_END)
    elif step == "16":
        block = _slice(text, _STEP_16, _STEP_16_END)
    else:
        # /v/bin/python does not exist, so the project-handler load check fails.
        block = _slice(text, _STEP_16_5, _STEP_16_5_END)
    trap = _slice(text, _HALT_START, _TRAP_END) + _TRAP_END
    start_ok = "true" if fail_step != "15" else "false"
    checks_ok = "true" if fail_step != "16" else "false"
    harness = (
        "set -euo pipefail\n"
        f"{_STUBS}"
        f"restart_daemon_verified() {{ {start_ok}; }}\n"
        f"run_post_install_checks() {{ {checks_ok}; }}\n"
        f'UNATTENDED={"true" if unattended else "false"}\n'
        "UPGRADE_STARTED=true\n"
        'SNAPSHOT_ID="snap-1"\nROLLBACK_REF=""\nCONFIG_BACKUP=""\nTARGET_CONFIG=/x\n'
        "DAEMON_DIR=/d\nPROJECT_ROOT=/p\nVENV_PYTHON=/v/bin/python\nVENV_PATH=/v\n"
        'OLD_DEFAULT_CONFIG=""\nPREVIOUS_TRACKED_REF=""\nPREVIOUS_TRACKED_SHA=""\n'
        'PREVIOUS_RECORDED_RELEASE=""\n'
        f"{trap}\n"
        f"{block}\n"
        'echo "REACHED_END"\n'
    )
    return subprocess.run(
        ["bash", "-c", harness],
        capture_output=True,
        text=True,
        check=False,
        timeout=_TIMEOUT_SECONDS,
    )


@pytest.mark.parametrize("step", ["15", "16", "16.5"])
def test_unattended_failure_rolls_back_and_restarts_the_previous_daemon(step: str) -> None:
    result = _run(step, unattended=True, fail_step=step)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "RESTORED_SNAPSHOT snap-1" in result.stdout
    assert "RESTARTED_PREVIOUS_DAEMON" in result.stdout
    assert "REACHED_END" not in result.stdout


def test_the_rollback_restarts_on_the_venv_of_the_restored_code() -> None:
    """Review blocker 3: not on the target's venv that Step 7 switched to."""
    result = _run("15", unattended=True, fail_step="15")
    assert "RESTARTED_PREVIOUS_DAEMON on /old-venv/bin/python" in result.stdout


def test_a_successful_rollback_writes_no_halt_file() -> None:
    result = _run("16", unattended=True, fail_step="16")
    assert "halted" not in result.stdout + result.stderr


def test_attended_project_handler_failure_only_warns() -> None:
    """Attended, Step 16.5 keeps the upgrade and warns, as before."""
    result = _run("16.5", unattended=False, fail_step="16.5")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "REACHED_END" in result.stdout
    assert "RESTORED_SNAPSHOT" not in result.stdout


@pytest.mark.parametrize("step", ["15", "16"])
def test_attended_failure_keeps_the_new_code_and_does_not_roll_back(step: str) -> None:
    result = _run(step, unattended=False, fail_step=step)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "RESTORED_SNAPSHOT" not in result.stdout
    assert "RESTARTED_PREVIOUS_DAEMON" not in result.stdout


def test_unattended_step_15_failure_does_not_record_the_new_install() -> None:
    result = _run("15", unattended=True, fail_step="15")
    assert "RECORDED_TRACKING" not in result.stdout


def test_attended_step_15_failure_records_the_new_install() -> None:
    result = _run("15", unattended=False, fail_step="15")
    assert "RECORDED_TRACKING" in result.stdout


def test_unattended_defers_the_stale_venv_cleanup_until_validation_passed() -> None:
    """The previous daemon's venv must still exist when Step 16 rolls back."""
    text = _LAYER2.read_text(encoding="utf-8")
    step_15 = text.index(_STEP_15)
    step_16 = text.index(_STEP_16)
    # Step 16.5 can roll back an unattended run too, so the cleanup waits for it.
    step_16_end = text.index(_STEP_16_5_END)
    cleanup_calls = [
        at
        for at in range(step_15, step_16_end)
        if text.startswith("eager_cleanup_stale_venvs ", at)
    ]
    assert len(cleanup_calls) == 2, "one for attended runs, one for unattended"
    attended, unattended = cleanup_calls
    assert attended < step_16 < unattended
    assert 'UNATTENDED" != true' in text[attended - 80 : attended]
    assert 'UNATTENDED" = true' in text[unattended - 80 : unattended]
    validation_failure = text.index("exit 1", text.index("run_post_install_checks", step_16))
    assert validation_failure < unattended, "cleanup runs only after validation passed"


_LIBS_START: Final[str] = 'source "$INSTALL_LIB_DIR/env_sanitise.sh"'
_LIBS_END: Final[str] = 'source "$SCRIPT_DIR/lib/python_discovery.sh"'


#: A stand-in for the daemon CLI: records its arguments and exits 0, so the
#: previous daemon's restart succeeds and only the rollback itself can fail.
_STUB_CLI: Final[str] = """import os, sys
with open(os.path.join(os.getcwd(), "stub-cli-calls.txt"), "a", encoding="utf-8") as calls:
    calls.write(" ".join(sys.argv[1:]) + "\\n")
"""

_REASON_SNAPSHOT: Final[str] = "reason=the snapshot no-such-snapshot could not be restored"
_REASON_GIT: Final[str] = "reason=git could not check out the previous ref no-such-ref"
_REASON_NEITHER: Final[str] = (
    "reason=there was neither a snapshot nor a previous ref to roll back to"
)
_REASON_NO_VENV: Final[str] = "reason=no usable venv to restart the previous daemon"
_REASON_RESTART: Final[str] = "reason=the previous daemon did not restart"


class _RollbackTree:
    """Review blocker 3 (R6t.3, V27) on a fake install tree with the real libraries.

    The daemon clone is a real git repository with a real state snapshot and a
    real venv (``python -m venv``). Without a daemon package in that venv the
    previous daemon's restart really fails, as it does when the restored code
    cannot run; with ``restart_ok`` a stub CLI makes it succeed, so each rollback
    route's own reason is what the halt file has to name (review round 3 Minor 2).
    """

    def _tree(self, tmp_path: Path, *, restart_ok: bool) -> tuple[Path, Path, Path]:
        project = tmp_path / "project"
        daemon = project / ".claude" / "hooks-daemon"
        daemon.mkdir(parents=True)
        env = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null", "PATH": _PATH}
        for args in (
            ["init", "-q", "-b", "main"],
            [
                "-c",
                "user.name=t",
                "-c",
                "user.email=t@x.invalid",
                "commit",
                "-q",
                "--allow-empty",
                "-m",
                "v1",
            ],
            ["tag", "v1.0.0"],
        ):
            subprocess.run(
                ["git", "-C", str(daemon), *args], check=True, env=env, timeout=_TIMEOUT_SECONDS
            )
        venv = daemon / "untracked" / "venv-fake"
        subprocess.run(
            [sys.executable, "-m", "venv", "--without-pip", str(venv)],
            check=True,
            timeout=_TIMEOUT_SECONDS,
        )
        if restart_ok:
            site = venv / "lib" / f"python{sys.version_info[0]}.{sys.version_info[1]}"
            package = site / "site-packages" / "claude_code_hooks_daemon"
            (package / "daemon").mkdir(parents=True)
            (package / "__init__.py").write_text("", encoding="utf-8")
            (package / "daemon" / "__init__.py").write_text("", encoding="utf-8")
            (package / "daemon" / "cli.py").write_text(_STUB_CLI, encoding="utf-8")
        return project, daemon, venv / "bin" / "python"

    def _run(
        self,
        tmp_path: Path,
        *,
        unattended: bool,
        snapshot: str = "bad",
        rollback_ref: str = "v1.0.0",
        restart_ok: bool = False,
        venv_usable: bool = True,
    ) -> tuple[subprocess.CompletedProcess[str], Path]:
        """``snapshot``: ``ok`` (a real one), ``bad`` (an id that does not exist), ``none``."""
        project, daemon, python = self._tree(tmp_path, restart_ok=restart_ok)
        if not venv_usable:
            # Gone outright: the rollback re-resolves the clone's venv, so a
            # merely wrong VENV_PYTHON would be repaired.
            shutil.rmtree(python.parent.parent)
        text = _LAYER2.read_text(encoding="utf-8")
        libs = _slice(text, _LIBS_START, _LIBS_END) + _LIBS_END
        trap = _slice(text, _HALT_START, _TRAP_END) + _TRAP_END
        snapshot_line = {
            "ok": 'SNAPSHOT_ID="$(create_state_snapshot "$PROJECT_ROOT" "$DAEMON_DIR" normal)"\n',
            "bad": 'SNAPSHOT_ID="no-such-snapshot"\n',
            "none": 'SNAPSHOT_ID=""\n',
        }[snapshot]
        harness = (
            "set -euo pipefail\n"
            f'SCRIPT_DIR="{_LAYER2.parent}"\nINSTALL_LIB_DIR="$SCRIPT_DIR/install"\n'
            f"{libs}\n"
            f'PROJECT_ROOT="{project}"\nDAEMON_DIR="{daemon}"\n'
            f'VENV_PYTHON="{python}"\nVENV_PATH="{python.parent.parent}"\n'
            f'UNATTENDED={"true" if unattended else "false"}\nTARGET_VERSION=v1.1.0\n'
            f'ROLLBACK_REF="{rollback_ref}"\nOLD_DEFAULT_CONFIG=""\nPREVIOUS_TRACKED_REF=""\n'
            'PREVIOUS_TRACKED_SHA=""\nPREVIOUS_RECORDED_RELEASE=""\n'
            f"{snapshot_line}"
            "UPGRADE_STARTED=true\n"
            f"{trap}\n"
            "exit 1\n"
        )
        result = subprocess.run(
            ["bash", "-c", harness],
            capture_output=True,
            text=True,
            check=False,
            timeout=_TIMEOUT_SECONDS,
            cwd=project,
            env={"PATH": _PATH, "HOME": str(tmp_path)},
        )
        return result, daemon / "untracked" / "auto-upgrade" / "halted"

    @staticmethod
    def _reason(halt: Path, result: subprocess.CompletedProcess[str]) -> str:
        assert halt.is_file(), result.stdout + result.stderr
        return next(
            line
            for line in halt.read_text(encoding="utf-8").splitlines()
            if line.startswith("reason=")
        )

    @staticmethod
    def _restarted(tmp_path: Path) -> bool:
        calls = tmp_path / "project" / "stub-cli-calls.txt"
        return calls.is_file() and "restart" in calls.read_text(encoding="utf-8").split()


class TestARealFailedRollbackHalts(_RollbackTree):
    """With no daemon package in the venv, the previous daemon's restart fails."""

    def test_a_failed_restart_of_the_previous_daemon_halts(self, tmp_path: Path) -> None:
        result, halt = self._run(tmp_path, unattended=True, snapshot="ok")
        assert result.returncode == 1, result.stdout + result.stderr
        assert "Rolled back to pre-upgrade state" in result.stdout + result.stderr
        assert self._reason(halt, result).startswith(_REASON_RESTART)

    def test_a_failed_snapshot_restore_halts(self, tmp_path: Path) -> None:
        """The reason line, not the ``snapshot=`` line every halt file carries."""
        result, halt = self._run(tmp_path, unattended=True, snapshot="bad")
        assert result.returncode == 1, result.stdout + result.stderr
        assert self._reason(halt, result) == _REASON_SNAPSHOT

    def test_an_attended_failed_rollback_writes_no_halt_file(self, tmp_path: Path) -> None:
        result, halt = self._run(tmp_path, unattended=False, snapshot="bad")
        assert result.returncode == 1, result.stdout + result.stderr
        assert not halt.exists()


class TestEachRollbackRouteHaltsOnItsOwn(_RollbackTree):
    """The previous daemon's restart SUCCEEDS here, so a halt file can only come
    from the rollback route itself (review round 3 Minor 2)."""

    def test_a_clean_rollback_with_a_working_restart_writes_no_halt_file(
        self, tmp_path: Path
    ) -> None:
        result, halt = self._run(tmp_path, unattended=True, snapshot="ok", restart_ok=True)
        assert result.returncode == 1, result.stdout + result.stderr
        assert self._restarted(tmp_path), result.stdout + result.stderr
        assert not halt.exists(), halt.read_text(encoding="utf-8")

    def test_a_git_fallback_that_works_writes_no_halt_file(self, tmp_path: Path) -> None:
        result, halt = self._run(tmp_path, unattended=True, snapshot="none", restart_ok=True)
        assert result.returncode == 1, result.stdout + result.stderr
        assert "Rolled back git to: v1.0.0" in result.stdout + result.stderr
        assert not halt.exists(), halt.read_text(encoding="utf-8")

    def test_a_failed_snapshot_restore(self, tmp_path: Path) -> None:
        result, halt = self._run(tmp_path, unattended=True, snapshot="bad", restart_ok=True)
        assert self._restarted(tmp_path), result.stdout + result.stderr
        assert self._reason(halt, result) == _REASON_SNAPSHOT

    def test_a_failed_git_fallback(self, tmp_path: Path) -> None:
        result, halt = self._run(
            tmp_path, unattended=True, snapshot="none", rollback_ref="no-such-ref", restart_ok=True
        )
        assert self._restarted(tmp_path), result.stdout + result.stderr
        assert self._reason(halt, result) == _REASON_GIT

    def test_neither_a_snapshot_nor_a_ref(self, tmp_path: Path) -> None:
        result, halt = self._run(
            tmp_path, unattended=True, snapshot="none", rollback_ref="", restart_ok=True
        )
        assert self._restarted(tmp_path), result.stdout + result.stderr
        assert self._reason(halt, result) == _REASON_NEITHER

    def test_no_usable_venv_after_a_clean_rollback(self, tmp_path: Path) -> None:
        result, halt = self._run(
            tmp_path, unattended=True, snapshot="ok", restart_ok=True, venv_usable=False
        )
        assert not self._restarted(tmp_path)
        assert self._reason(halt, result).startswith(_REASON_NO_VENV)

    @pytest.mark.parametrize(
        ("snapshot", "rollback_ref"), [("bad", "v1.0.0"), ("none", "no-such-ref"), ("none", "")]
    )
    def test_attended_writes_no_halt_file_on_any_route(
        self, tmp_path: Path, snapshot: str, rollback_ref: str
    ) -> None:
        result, halt = self._run(
            tmp_path,
            unattended=False,
            snapshot=snapshot,
            rollback_ref=rollback_ref,
            restart_ok=True,
        )
        assert result.returncode == 1, result.stdout + result.stderr
        assert not halt.exists()


def test_second_pass_carries_the_unattended_flag() -> None:
    text = _LAYER2.read_text(encoding="utf-8")
    exec_line = next(line for line in text.splitlines() if line.lstrip().startswith("exec bash"))
    assert "_second_pass_flags" in exec_line
