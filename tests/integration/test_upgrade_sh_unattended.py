"""``upgrade.sh --unattended`` and the upgrade lock, end to end (Plan 00625 Phases 3 and 5).

The real Layer 1 script runs against a scratch client project whose daemon
clone tracks a scratch origin with tagged fake releases. The fake Layer 2
(``scripts/upgrade_version.sh`` in each release) exits with the code the test
chooses and records the flags it was given. Nothing here touches a real
checkout.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import pytest

from claude_code_hooks_daemon.install.auto_upgrade import AttemptStatus, read_attempt_record

_REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[2]
_UPGRADE_SH: Final[Path] = _REPO_ROOT / "scripts" / "upgrade.sh"
_ROLLBACK_SH: Final[Path] = _REPO_ROOT / "scripts" / "install" / "rollback.sh"
_BASH: Final[str] = shutil.which("bash") or "/bin/bash"
_TIMEOUT_SECONDS: Final[int] = 120
#: The shipped Layer 1 refuses --unattended until Phase 9 wires the signature
#: check. The refusals behind that gate are tested on a copy with only this
#: line flipped, so no runtime switch exists for a caller to reach.
_GATE_OFF_LINE: Final[str] = "readonly _UNATTENDED_SIGNATURE_GATE_WIRED=0"
_GATE_ON_LINE: Final[str] = "readonly _UNATTENDED_SIGNATURE_GATE_WIRED=1"


def _wired_layer1(tmp_path: Path) -> Path:
    """A copy of Layer 1 as it will be once Phase 9 is wired, beside the real lib/."""
    text = _UPGRADE_SH.read_text(encoding="utf-8")
    assert text.splitlines().count(_GATE_OFF_LINE) == 1
    scripts = tmp_path / "wired-layer1" / "scripts"
    scripts.mkdir(parents=True)
    (scripts / "lib").symlink_to(_UPGRADE_SH.parent / "lib")
    wired = scripts / "upgrade.sh"
    wired.write_text(text.replace(_GATE_OFF_LINE, _GATE_ON_LINE), encoding="utf-8")
    return wired


_LAYER2_WITH_SUPPORT: Final[str] = """#!/bin/bash
readonly LAYER2_SUPPORTS_UNATTENDED=1
printf '%s\\n' "$UPGRADE_FLAGS" > "$FAKE_L2_FLAGS_OUT"
if [ -n "${FAKE_L2_STARTED:-}" ]; then
    echo "$$" > "$FAKE_L2_STARTED"
    sleep "${FAKE_L2_SLEEP:-0}"
    echo done > "$FAKE_L2_STARTED.done"
fi
exit "${FAKE_L2_EXIT:-0}"
"""
_LAYER2_WITHOUT_SUPPORT: Final[str] = """#!/bin/bash
printf '%s\\n' "$UPGRADE_FLAGS" > "$FAKE_L2_FLAGS_OUT"
exit "${FAKE_L2_EXIT:-0}"
"""

#: tag -> (does its Layer 2 carry the unattended support line)
_RELEASES: Final[dict[str, bool]] = {
    "1.0.0": False,
    "1.1.0": True,
    "1.2.0": False,
    "2.0.0": True,
}


def _git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@x.invalid", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull},
    )
    return result.stdout.strip()


@dataclass
class Fixture:
    project: Path
    daemon: Path
    flags_out: Path
    wired_layer1: Path

    def head(self) -> str:
        return _git(self.daemon, "rev-parse", "HEAD")

    def run(
        self,
        *args: str,
        layer2_exit: int = 0,
        extra_env: dict[str, str] | None = None,
        shipped: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        """Run Layer 1: the wired copy by default, the shipped script with ``shipped``."""
        env = {
            **os.environ,
            "FAKE_L2_EXIT": str(layer2_exit),
            "FAKE_L2_FLAGS_OUT": str(self.flags_out),
            "HOOKS_DAEMON_PYTHON": sys.executable,
            **(extra_env or {}),
        }
        layer1 = _UPGRADE_SH if shipped else self.wired_layer1
        return subprocess.run(
            [_BASH, str(layer1), "--project-root", str(self.project), *args],
            capture_output=True,
            text=True,
            check=False,
            timeout=_TIMEOUT_SECONDS,
            env=env,
        )

    def lock_file(self) -> Path:
        return self.project / ".git" / "hooks-daemon-upgrade.lock"

    def record(self, version: str) -> Path:
        return self.daemon / "untracked" / "auto-upgrade" / f"v{version}.state"


def _build(tmp_path: Path, *, installed: str = "1.0.0") -> Fixture:
    origin_work = tmp_path / "origin-work"
    origin_work.mkdir()
    _git(origin_work, "init", "-q", "-b", "main")
    # The real daemon repo ignores untracked/, where attempt records live.
    (origin_work / ".gitignore").write_text("untracked/\n", encoding="utf-8")
    for version, supported in _RELEASES.items():
        (origin_work / "scripts").mkdir(exist_ok=True)
        (origin_work / "pyproject.toml").write_text(
            f'[project]\nname = "x"\nversion = "{version}"\nrequires-python = ">=3.11"\n',
            encoding="utf-8",
        )
        layer2 = origin_work / "scripts" / "upgrade_version.sh"
        layer2.write_text(
            _LAYER2_WITH_SUPPORT if supported else _LAYER2_WITHOUT_SUPPORT, encoding="utf-8"
        )
        _git(origin_work, "add", "-A")
        _git(origin_work, "commit", "-q", "-m", f"release {version}")
        _git(origin_work, "tag", f"v{version}")
    origin = tmp_path / "origin.git"
    _git(tmp_path, "clone", "-q", "--bare", str(origin_work), str(origin))

    project = tmp_path / "project"
    project.mkdir()
    _git(project, "init", "-q", "-b", "main")
    (project / ".gitignore").write_text(".claude/hooks-daemon/\nuntracked/\n", encoding="utf-8")
    _git(project, "add", ".gitignore")
    _git(project, "commit", "-q", "-m", "project")
    daemon = project / ".claude" / "hooks-daemon"
    daemon.parent.mkdir(parents=True)
    _git(tmp_path, "clone", "-q", str(origin), str(daemon))
    _git(daemon, "checkout", "-q", f"v{installed}")
    return Fixture(
        project=project,
        daemon=daemon,
        flags_out=tmp_path / "flags-seen.txt",
        wired_layer1=_wired_layer1(tmp_path),
    )


def _write_record(fixture: Fixture, version: str) -> Path:
    path = fixture.record(version)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"status=failed\ntarget={version}\nfrom=1.0.0\ndetail=earlier attempt\n", encoding="utf-8"
    )
    return path


class TestLockHeldByAnotherUpgrade:
    def _hold(self, fixture: Fixture) -> None:
        proc = subprocess.run(
            [
                _BASH,
                "-c",
                "echo $$; cat /proc/sys/kernel/random/boot_id; readlink /proc/self/ns/pid",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        # The holder is this test process: alive, same boot, same namespace.
        pid = os.getpid()
        start = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8").rsplit(") ", 1)[1].split()[19]
        boot, ns = proc.stdout.splitlines()[1:3]
        fixture.lock_file().write_text(
            f"token=held\nhost=other-host\nboot_id={boot}\npidns={ns}\npid={pid}\n"
            f"pid_start={start}\nstarted={int(time.time())}\npurpose=provision-sync\n",
            encoding="utf-8",
        )

    @pytest.mark.parametrize("flags", [[], ["--unattended"]])
    def test_a_held_lock_exits_75_and_changes_nothing(
        self, tmp_path: Path, flags: list[str]
    ) -> None:
        fixture = _build(tmp_path)
        self._hold(fixture)
        head = fixture.head()

        result = fixture.run(*flags, "v1.1.0")

        assert result.returncode == 75, result.stdout + result.stderr
        assert "other-host" in result.stderr and "provision-sync" in result.stderr
        assert fixture.head() == head
        assert not fixture.flags_out.exists()
        assert "token=held" in fixture.lock_file().read_text(encoding="utf-8")

    def test_lock_wait_polls_then_gives_up(self, tmp_path: Path) -> None:
        fixture = _build(tmp_path)
        self._hold(fixture)

        started = time.monotonic()
        result = fixture.run("--lock-wait=2", "v1.1.0")

        assert result.returncode == 75
        assert time.monotonic() - started >= 1.5

    def test_lock_wait_proceeds_when_the_holder_releases(self, tmp_path: Path) -> None:
        fixture = _build(tmp_path)
        self._hold(fixture)
        lock = fixture.lock_file()
        releaser = subprocess.Popen([_BASH, "-c", f'sleep 2; rm -f "{lock}"'])

        result = fixture.run("--lock-wait", "30", "v1.1.0")
        releaser.wait(timeout=_TIMEOUT_SECONDS)

        assert result.returncode == 0, result.stdout + result.stderr
        assert fixture.head() == _git(fixture.daemon, "rev-parse", "v1.1.0^{commit}")


class TestASignalledLayer1KeepsTheLockForLayer2:
    """Adversarial review F2, end to end: SIGTERM to Layer 1 released the lock
    while Layer 2 was still writing the daemon clone."""

    def test_sigterm_mid_layer_2_holds_the_lock_until_layer_2_ends(self, tmp_path: Path) -> None:
        fixture = _build(tmp_path)
        started = tmp_path / "l2.pid"
        env = {
            **os.environ,
            "FAKE_L2_EXIT": "0",
            "FAKE_L2_FLAGS_OUT": str(fixture.flags_out),
            "FAKE_L2_STARTED": str(started),
            "FAKE_L2_SLEEP": "4",
            "HOOKS_DAEMON_PYTHON": sys.executable,
        }
        layer1 = subprocess.Popen(
            [_BASH, str(_UPGRADE_SH), "--project-root", str(fixture.project), "v1.1.0"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        deadline = time.monotonic() + 60
        while not started.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert started.exists(), "Layer 2 never started"

        layer1.terminate()
        time.sleep(1.0)
        lock_while_writing = fixture.lock_file().exists()
        layer1.communicate(timeout=_TIMEOUT_SECONDS)

        assert lock_while_writing, "the lock was released while Layer 2 was still running"
        assert Path(f"{started}.done").exists(), "Layer 2 was cut short"
        assert not fixture.lock_file().exists(), "released once Layer 2 has finished"


class TestUnattendedIsInertUntilPhase9:
    """Review round 3 Minor 1: the shipped Layer 1 refuses --unattended by every
    route (by hand, from cron, with no config at all) until the release
    signature check is wired; an attended run is unaffected."""

    def test_the_shipped_gate_is_off(self) -> None:
        lines = _UPGRADE_SH.read_text(encoding="utf-8").splitlines()
        assert lines.count(_GATE_OFF_LINE) == 1
        assert _GATE_ON_LINE not in lines

    def test_unattended_with_no_config_is_refused_and_nothing_changes(self, tmp_path: Path) -> None:
        fixture = _build(tmp_path)
        assert not (fixture.project / ".claude" / "hooks-daemon.yaml").exists()
        head = fixture.head()

        result = fixture.run("--unattended", "v1.1.0", shipped=True)

        assert result.returncode == 5, result.stdout + result.stderr
        assert "NEEDS-HUMAN" in result.stderr
        assert "Phase 9" in result.stderr and "signature" in result.stderr
        assert fixture.head() == head
        assert not fixture.flags_out.exists(), "Layer 2 never ran"
        assert not fixture.record("1.1.0").exists()
        assert not fixture.lock_file().exists()

    def test_the_gate_comes_before_every_other_unattended_check(self, tmp_path: Path) -> None:
        fixture = _build(tmp_path)

        result = fixture.run("--unattended", "--release", shipped=True)

        assert result.returncode == 5, result.stdout + result.stderr
        assert "Phase 9" in result.stderr

    def test_an_attended_run_of_the_shipped_script_is_unaffected(self, tmp_path: Path) -> None:
        fixture = _build(tmp_path)

        result = fixture.run("v1.1.0", shipped=True)

        assert result.returncode == 0, result.stdout + result.stderr
        assert "Phase 9" not in result.stdout + result.stderr
        assert fixture.head() == _git(fixture.daemon, "rev-parse", "v1.1.0^{commit}")
        assert "--unattended" not in fixture.flags_out.read_text(encoding="utf-8")


class TestAttendedRun:
    """Attended runs use the shipped script: the Phase 9 gate never touches them."""

    def test_it_upgrades_and_releases_the_lock(self, tmp_path: Path) -> None:
        fixture = _build(tmp_path)

        result = fixture.run("v1.1.0", shipped=True)

        assert result.returncode == 0, result.stdout + result.stderr
        assert "--unattended" not in fixture.flags_out.read_text(encoding="utf-8")
        assert not fixture.lock_file().exists()
        assert not Path(f"{fixture.lock_file()}.beat").exists()

    def test_it_releases_the_lock_when_layer_2_fails(self, tmp_path: Path) -> None:
        fixture = _build(tmp_path)

        result = fixture.run("v1.1.0", layer2_exit=1, shipped=True)

        assert result.returncode == 1
        assert not fixture.lock_file().exists()
        assert not fixture.record("1.1.0").exists(), "an attended run leaves no attempt record"

    def test_a_success_clears_the_records_of_the_versions_it_reached(self, tmp_path: Path) -> None:
        fixture = _build(tmp_path)
        reached = _write_record(fixture, "1.0.5")
        later = _write_record(fixture, "3.0.0")

        result = fixture.run("v1.1.0", shipped=True)

        assert result.returncode == 0, result.stdout + result.stderr
        assert not reached.exists()
        assert later.exists()


class TestUnattendedSuccess:
    def test_the_flag_reaches_layer_2_and_old_records_are_cleared(self, tmp_path: Path) -> None:
        fixture = _build(tmp_path)
        reached = _write_record(fixture, "1.0.5")
        later = _write_record(fixture, "3.0.0")

        result = fixture.run("--unattended", "v1.1.0")

        assert result.returncode == 0, result.stdout + result.stderr
        assert "--unattended" in fixture.flags_out.read_text(encoding="utf-8")
        assert not reached.exists()
        assert later.exists()
        assert not fixture.lock_file().exists()

    def test_unrelated_uncommitted_work_in_the_project_does_not_block(self, tmp_path: Path) -> None:
        """Ruling item 5: the upgrade never stages this file, so it proceeds."""
        fixture = _build(tmp_path)
        (fixture.project / "work-in-progress.txt").write_text("x", encoding="utf-8")
        (fixture.project / ".claude" / "notes.md").write_text("x", encoding="utf-8")

        result = fixture.run("--unattended", "v1.1.0")

        assert result.returncode == 0, result.stdout + result.stderr
        assert (fixture.project / "work-in-progress.txt").read_text(encoding="utf-8") == "x"


class TestUnattendedRefusals:
    """Exit 5: needs a human. The clone is untouched and Layer 2 never runs."""

    def _assert_refused(
        self, fixture: Fixture, result: subprocess.CompletedProcess[str], head: str
    ) -> None:
        assert result.returncode == 5, result.stdout + result.stderr
        assert "NEEDS-HUMAN" in result.stderr
        assert fixture.head() == head
        assert not fixture.flags_out.exists()
        assert not fixture.lock_file().exists(), "a refusal still releases the lock"

    def test_a_release_in_flight(self, tmp_path: Path) -> None:
        fixture = _build(tmp_path)
        (fixture.project / "untracked").mkdir()
        (fixture.project / "untracked" / "release-state.json").write_text("{}", encoding="utf-8")
        head = fixture.head()

        self._assert_refused(fixture, fixture.run("--unattended", "v1.1.0"), head)

    @pytest.mark.parametrize(
        "daemon_path",
        [
            ".claude/settings.json",
            ".claude/hooks-daemon.yaml",
            ".claude/hooks/x.sh",
            ".claude/skills/hooks-daemon/SKILL.md",
        ],
    )
    def test_uncommitted_changes_in_a_path_the_upgrade_rewrites(
        self, tmp_path: Path, daemon_path: str
    ) -> None:
        """Ruling item 5: only the paths the upgrade itself stages refuse."""
        fixture = _build(tmp_path)
        target = fixture.project / daemon_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("x", encoding="utf-8")
        head = fixture.head()

        result = fixture.run("--unattended", "v1.1.0")

        self._assert_refused(fixture, result, head)
        assert daemon_path in result.stderr

    def test_uncommitted_changes_in_the_daemon_clone(self, tmp_path: Path) -> None:
        """Review M11: the clone itself is ignored by the project, so its own
        status is read."""
        fixture = _build(tmp_path)
        (fixture.daemon / "local-edit.txt").write_text("x", encoding="utf-8")
        head = fixture.head()

        result = fixture.run("--unattended", "v1.1.0")

        self._assert_refused(fixture, result, head)
        assert "daemon clone" in result.stderr

    def test_a_major_version_bump(self, tmp_path: Path) -> None:
        fixture = _build(tmp_path)
        head = fixture.head()

        result = fixture.run("--unattended", "v2.0.0")

        self._assert_refused(fixture, result, head)
        assert "MAJOR" in result.stderr

    def test_a_version_with_an_earlier_attempt_record(self, tmp_path: Path) -> None:
        fixture = _build(tmp_path)
        _write_record(fixture, "1.1.0")
        head = fixture.head()

        self._assert_refused(fixture, fixture.run("--unattended", "v1.1.0"), head)

    def test_a_target_whose_layer_2_lacks_the_unattended_support_line(self, tmp_path: Path) -> None:
        fixture = _build(tmp_path)
        head = fixture.head()

        result = fixture.run("--unattended", "v1.2.0")

        self._assert_refused(fixture, result, head)
        assert "predates --unattended" in result.stderr


class TestUnattendedArgumentRefusals:
    """Exit 1: a combination an unattended run never makes."""

    def test_release(self, tmp_path: Path) -> None:
        fixture = _build(tmp_path)

        result = fixture.run("--unattended", "--release")

        assert result.returncode == 1, result.stdout + result.stderr
        assert not fixture.flags_out.exists()

    def test_uv(self, tmp_path: Path) -> None:
        fixture = _build(tmp_path)

        result = fixture.run("--unattended", "--uv", sys.executable, "v1.1.0")

        assert result.returncode == 1, result.stdout + result.stderr
        assert not fixture.flags_out.exists()

    def test_a_branch_install(self, tmp_path: Path) -> None:
        fixture = _build(tmp_path)

        result = fixture.run(
            "--unattended",
            extra_env={
                "HOOKS_DAEMON_UNSAFE_TRACK_REF": "main",
                "HOOKS_DAEMON_UNSAFE_TRACK_REF_BECAUSE": "testing",
            },
        )

        assert result.returncode == 1, result.stdout + result.stderr
        assert not fixture.flags_out.exists()

    def test_an_explicit_downgrade(self, tmp_path: Path) -> None:
        fixture = _build(tmp_path, installed="1.1.0")
        head = fixture.head()

        result = fixture.run("--unattended", "v1.0.0")

        assert result.returncode == 1, result.stdout + result.stderr
        assert fixture.head() == head
        assert not fixture.flags_out.exists()

    def test_the_installed_version_itself(self, tmp_path: Path) -> None:
        """Review minor 4 (R1.3): only a strictly newer release is installed unattended."""
        fixture = _build(tmp_path, installed="1.1.0")
        head = fixture.head()

        result = fixture.run("--unattended", "v1.1.0")

        assert result.returncode == 1, result.stdout + result.stderr
        assert "strictly newer" in result.stderr
        assert fixture.head() == head
        assert not fixture.flags_out.exists()


class TestUnattendedReviewRefusals:
    """Review minors 3 and 4 and blocker 3: refusals that need a person (exit 5)."""

    def _assert_needs_human(
        self, fixture: Fixture, result: subprocess.CompletedProcess[str], head: str
    ) -> None:
        assert result.returncode == 5, result.stdout + result.stderr
        assert "NEEDS-HUMAN" in result.stderr
        assert fixture.head() == head
        assert not fixture.flags_out.exists()

    def test_self_install_is_refused_before_anything_runs(self, tmp_path: Path) -> None:
        fixture = _build(tmp_path)
        config = fixture.project / ".claude" / "hooks-daemon.yaml"
        config.write_text("daemon:\n  self_install_mode: true\n", encoding="utf-8")
        _git(fixture.project, "add", ".claude/hooks-daemon.yaml")
        _git(fixture.project, "commit", "-q", "-m", "self-install config")
        project_head = _git(fixture.project, "rev-parse", "HEAD")

        result = fixture.run("--unattended", "v1.1.0")

        self._assert_needs_human(fixture, result, fixture.head())
        assert "self-install" in result.stderr
        assert _git(fixture.project, "rev-parse", "HEAD") == project_head

    @pytest.mark.parametrize("has_daemon_dir", [True, False])
    def test_a_person_is_refused_a_self_install_upgrade_too(
        self, tmp_path: Path, has_daemon_dir: bool
    ) -> None:
        """GitHub #1098: refused before the checkout of the tag, and before a clone."""
        fixture = _build(tmp_path)
        config = fixture.project / ".claude" / "hooks-daemon.yaml"
        config.write_text("daemon:\n  self_install_mode: true\n", encoding="utf-8")
        daemon_dir = fixture.project / ".claude" / "hooks-daemon"
        if not has_daemon_dir:
            daemon_dir.rename(tmp_path / "set-aside")
        _git(fixture.project, "switch", "-q", "-c", "work")

        result = fixture.run("v1.1.0")

        assert result.returncode == 1, result.stdout + result.stderr
        assert "Nothing was changed" in result.stderr
        assert "git pull --ff-only" in result.stderr
        assert _git(fixture.project, "branch", "--show-current") == "work"
        assert daemon_dir.exists() is has_daemon_dir
        assert not fixture.flags_out.exists()

    def test_the_major_baseline_is_the_clone_not_the_tracked_stamp(self, tmp_path: Path) -> None:
        # A stamp claiming v2.0.0 over a v1.0.0 clone must not turn 1.x -> 2.0 into "minor".
        fixture = _build(tmp_path)
        stamp = fixture.project / ".claude" / "HOOKS-DAEMON.md"
        stamp.write_text("Generated on 2026-11-30 (v2.0.0)\n", encoding="utf-8")
        _git(fixture.project, "add", "-f", ".claude/HOOKS-DAEMON.md")
        _git(fixture.project, "commit", "-q", "-m", "stamp")
        head = fixture.head()

        result = fixture.run("--unattended", "v2.0.0")

        self._assert_needs_human(fixture, result, head)
        assert "MAJOR" in result.stderr

    def test_a_halt_file_refuses_every_version(self, tmp_path: Path) -> None:
        fixture = _build(tmp_path)
        halt = fixture.daemon / "untracked" / "auto-upgrade" / "halted"
        halt.parent.mkdir(parents=True)
        halt.write_text("reason=rollback failed\n", encoding="utf-8")
        head = fixture.head()

        result = fixture.run("--unattended", "v1.1.0")

        self._assert_needs_human(fixture, result, head)
        assert "halted" in result.stderr

    @pytest.mark.parametrize("shape", ["dangling", "loop"])
    def test_a_halt_symlink_that_resolves_to_nothing_still_halts(
        self, tmp_path: Path, shape: str
    ) -> None:
        """Review round 3 Minor 3: ``[ -e ]`` follows the link, so these failed open."""
        fixture = _build(tmp_path)
        halt = fixture.daemon / "untracked" / "auto-upgrade" / "halted"
        halt.parent.mkdir(parents=True)
        if shape == "dangling":
            halt.symlink_to(tmp_path / "nowhere")
        else:
            other = halt.parent / "other"
            other.symlink_to(halt)
            halt.symlink_to(other)
        head = fixture.head()

        result = fixture.run("--unattended", "v1.1.0")

        self._assert_needs_human(fixture, result, head)
        assert "halted" in result.stderr

    @pytest.mark.parametrize("shape", ["file", "dangling"])
    def test_an_attempt_dir_that_is_not_a_directory_refuses(
        self, tmp_path: Path, shape: str
    ) -> None:
        """No halt file or attempt record could be written there, so nothing runs."""
        fixture = _build(tmp_path)
        attempt_dir = fixture.daemon / "untracked" / "auto-upgrade"
        attempt_dir.parent.mkdir(parents=True)
        if shape == "file":
            attempt_dir.write_text("x", encoding="utf-8")
        else:
            attempt_dir.symlink_to(tmp_path / "nowhere")
        head = fixture.head()

        result = fixture.run("--unattended", "v1.1.0")

        self._assert_needs_human(fixture, result, head)
        assert "not a directory" in result.stderr

    def test_a_dangling_attempt_record_symlink_refuses_that_version(self, tmp_path: Path) -> None:
        fixture = _build(tmp_path)
        record = fixture.record("1.1.0")
        record.parent.mkdir(parents=True)
        record.symlink_to(tmp_path / "nowhere")
        head = fixture.head()

        result = fixture.run("--unattended", "v1.1.0")

        self._assert_needs_human(fixture, result, head)
        assert "ended badly" in result.stderr


class TestTheAttemptRecord:
    """What Layer 2's exit leaves behind, read back by the Python reader."""

    def test_exit_5_records_needs_human(self, tmp_path: Path) -> None:
        fixture = _build(tmp_path)

        result = fixture.run("--unattended", "v1.1.0", layer2_exit=5)

        assert result.returncode == 5
        record = read_attempt_record(fixture.daemon / "untracked", "1.1.0")
        assert record is not None
        assert record.status is AttemptStatus.NEEDS_HUMAN
        assert record.target == "1.1.0" and record.from_version == "1.0.0"
        assert record.detail
        assert not fixture.lock_file().exists()

    def test_exit_1_records_failed_and_the_version_is_then_refused(self, tmp_path: Path) -> None:
        fixture = _build(tmp_path)

        first = fixture.run("--unattended", "v1.1.0", layer2_exit=1)
        again = fixture.run("--unattended", "v1.1.0")

        assert first.returncode == 1
        record = read_attempt_record(fixture.daemon / "untracked", "1.1.0")
        assert record is not None and record.status is AttemptStatus.FAILED
        assert again.returncode == 5, "the same version is never retried unattended"

    @pytest.mark.parametrize("exit_code", [3, 75])
    def test_the_reading_stop_and_a_held_lock_leave_no_record(
        self, tmp_path: Path, exit_code: int
    ) -> None:
        fixture = _build(tmp_path)

        result = fixture.run("--unattended", "v1.1.0", layer2_exit=exit_code)

        assert result.returncode == exit_code
        assert not fixture.record("1.1.0").exists()

    def test_a_record_leaves_no_temporary_file_behind(self, tmp_path: Path) -> None:
        fixture = _build(tmp_path)

        fixture.run("--unattended", "v1.1.0", layer2_exit=1)

        assert [p.name for p in fixture.record("1.1.0").parent.iterdir()] == ["v1.1.0.state"]


class TestTheRecordSurvivesLayer2sRestore:
    """The record sits under the clone's untracked/, outside everything a restore touches."""

    def test_restore_only_checks_out_a_ref_and_copies_back_known_files(self) -> None:
        text = _ROLLBACK_SH.read_text(encoding="utf-8")
        start = text.index("restore_state_snapshot() {")
        end = text.index("\n}\n", start)
        body = text[start:end]

        assert "auto-upgrade" not in body
        assert "git clean" not in body
        assert " rm " not in body and "rm -" not in body

    def test_the_only_recursive_removal_stays_inside_the_snapshot_directory(self) -> None:
        lines = [
            line
            for line in _ROLLBACK_SH.read_text(encoding="utf-8").splitlines()
            if "rm -rf" in line and not line.lstrip().startswith("#")
        ]

        assert lines == ['            rm -rf "$snapshot_dir"'] or all(
            "$snapshot_dir" in line for line in lines
        )
