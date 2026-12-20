"""Integration tests: ``scripts/install/relay_provision.sh`` (Plan 00529 Task 2).

The install and upgrade scripts provision the relay binary through
``provision_relay_binary`` and end with ``exit_on_relay_step_failure``, which
repeats any failure banner (so a missing relay cannot scroll away under the
steps that follow) and exits 4 when the relay step failed, as provision.sh does
(GitHub #977). It also records the failure in the status file Layer 1 names, and
Layer 1 (``scripts/upgrade.sh``) takes only such a marked exit 4 as an upgrade
that happened: v3.68.0 and v3.69.0 exit 4 when their gate stops for approval. These tests source the library on its own, drive it with a stub
interpreter (exit codes 0, 3 and an unexpected one) and with the real CLI, and
pin the call sites in the scripts.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.constants import Timeout
from claude_code_hooks_daemon.install.relay_deploy import RELAY_STALE_EXIT_CODE

_REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[2]
_RELAY_PROVISION_SH: Final[Path] = _REPO_ROOT / "scripts" / "install" / "relay_provision.sh"
_INSTALL_SH: Final[Path] = _REPO_ROOT / "scripts" / "install_version.sh"
_UPGRADE_SH: Final[Path] = _REPO_ROOT / "scripts" / "upgrade_version.sh"

_BANNER_HEAD: Final[str] = "WARNING: RELAY BINARY NOT PROVISIONED"
_REGEN_MARKER: Final[str] = "STUB-FORWARDER-GENERATOR-RAN"


def _stub_python(
    tmp_path: Path,
    *,
    provision_exit: int,
    provision_output: str,
    provision_stderr: str = "",
    check_exit: int | None = None,
) -> Path:
    """A fake venv python: answers the relay CLI and the forwarder generator.

    ``check_exit`` is the answer to ``--check`` (default: the provision exit).
    """
    check = provision_exit if check_exit is None else check_exit
    stub = tmp_path / "stub-python"
    stub.write_text(textwrap.dedent(f"""\
            #!/bin/bash
            case "$*" in
                *claude_code_hooks_daemon.install.relay_deploy*--check*)
                    exit {check}
                    ;;
                *claude_code_hooks_daemon.install.relay_deploy*)
                    printf '%s\\n' "{provision_output}"
                    if [ -n "{provision_stderr}" ]; then
                        printf '%s\\n' "{provision_stderr}" >&2
                    fi
                    exit {provision_exit}
                    ;;
                *claude_code_hooks_daemon.install.forwarder_generator*)
                    echo "{_REGEN_MARKER}"
                    exit 0
                    ;;
            esac
            echo "unexpected stub call: $*" >&2
            exit 99
            """))
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
    return stub


def _run(
    venv_python: Path, project_root: Path, daemon_dir: Path
) -> subprocess.CompletedProcess[str]:
    script = f"""
set -euo pipefail
source "{_RELAY_PROVISION_SH}"
provision_relay_binary "{venv_python}" "{daemon_dir}" "{project_root}" "v9.9.9"
echo "STEP-RETURNED failed=$RELAY_PROVISION_FAILED"
echo "---- later steps ----"
report_relay_provision_failure
echo "END"
"""
    bash = shutil.which("bash") or "/bin/bash"
    return subprocess.run(
        [bash, "-c", script],
        capture_output=True,
        text=True,
        timeout=Timeout.REQUEST_DEFAULT,
        env={**os.environ, "NO_COLOR": "1"},
    )


def _dirs(tmp_path: Path) -> tuple[Path, Path]:
    project_root = tmp_path / "project"
    (project_root / ".claude" / "hooks").mkdir(parents=True)
    daemon_dir = project_root / ".claude" / "hooks-daemon"
    daemon_dir.mkdir()
    return project_root, daemon_dir


class TestProvisioned:
    def test_success_prints_once_and_report_is_silent(self, tmp_path: Path) -> None:
        project_root, daemon_dir = _dirs(tmp_path)
        stub = _stub_python(tmp_path, provision_exit=0, provision_output="Relay binary deployed")

        result = _run(stub, project_root, daemon_dir)

        assert result.returncode == 0, result.stderr
        assert "STEP-RETURNED failed=0" in result.stdout
        assert result.stdout.count("Relay binary deployed") == 1
        assert _BANNER_HEAD not in result.stdout
        after = result.stdout.split("---- later steps ----", 1)[1]
        assert after.strip() == "END"

    def test_forwarders_are_regenerated_after_provisioning(self, tmp_path: Path) -> None:
        project_root, daemon_dir = _dirs(tmp_path)
        stub = _stub_python(tmp_path, provision_exit=0, provision_output="Relay binary deployed")

        result = _run(stub, project_root, daemon_dir)

        assert result.returncode == 0, result.stderr
        assert result.stdout.index("Relay binary deployed") < result.stdout.index(_REGEN_MARKER)


class TestNotProvisioned:
    def test_exit_3_prints_banner_at_step_and_again_at_report(self, tmp_path: Path) -> None:
        project_root, daemon_dir = _dirs(tmp_path)
        stub = _stub_python(tmp_path, provision_exit=3, provision_output=_BANNER_HEAD)

        result = _run(stub, project_root, daemon_dir)

        assert result.returncode == 0, result.stderr
        assert "STEP-RETURNED failed=1" in result.stdout
        before, after = result.stdout.split("---- later steps ----", 1)
        assert _BANNER_HEAD in before
        assert _BANNER_HEAD in after
        assert after.index(_BANNER_HEAD) < after.index("END")

    def test_forwarders_are_still_regenerated_when_provisioning_fails(self, tmp_path: Path) -> None:
        project_root, daemon_dir = _dirs(tmp_path)
        stub = _stub_python(tmp_path, provision_exit=3, provision_output=_BANNER_HEAD)

        result = _run(stub, project_root, daemon_dir)

        assert _REGEN_MARKER in result.stdout

    def test_unexpected_exit_code_is_a_loud_failure_naming_the_code(self, tmp_path: Path) -> None:
        project_root, daemon_dir = _dirs(tmp_path)
        stub = _stub_python(tmp_path, provision_exit=1, provision_output="Traceback: boom")

        result = _run(stub, project_root, daemon_dir)

        assert result.returncode == 0, result.stderr
        assert "STEP-RETURNED failed=1" in result.stdout
        after = result.stdout.split("---- later steps ----", 1)[1]
        assert "exit 1" in after
        assert "Traceback: boom" in after

    def test_the_steps_stderr_is_carried_into_the_banner(self, tmp_path: Path) -> None:
        project_root, daemon_dir = _dirs(tmp_path)
        stub = _stub_python(
            tmp_path, provision_exit=1, provision_output="", provision_stderr="stderr says: boom"
        )

        result = _run(stub, project_root, daemon_dir)

        after = result.stdout.split("---- later steps ----", 1)[1]
        assert "stderr says: boom" in result.stdout.split("---- later steps ----", 1)[0]
        assert "stderr says: boom" in after
        assert "printed nothing" not in result.stdout

    def test_a_step_that_prints_nothing_says_so_and_names_the_command_to_rerun(
        self, tmp_path: Path
    ) -> None:
        project_root, daemon_dir = _dirs(tmp_path)
        stub = _stub_python(tmp_path, provision_exit=1, provision_output="")

        result = _run(stub, project_root, daemon_dir)

        assert "STEP-RETURNED failed=1" in result.stdout
        before, after = result.stdout.split("---- later steps ----", 1)
        for part in (before, after):
            assert "printed nothing" in part
            assert "claude_code_hooks_daemon.install.relay_deploy" in part
            assert f"--daemon-dir {daemon_dir}" in part
            assert f"--project-root {project_root}" in part
            assert "--version-tag v9.9.9" in part

    def test_the_rerun_command_survives_paths_with_spaces(self, tmp_path: Path) -> None:
        project_root = tmp_path / "my project"
        (project_root / ".claude" / "hooks").mkdir(parents=True)
        daemon_dir = project_root / ".claude" / "hooks daemon"
        daemon_dir.mkdir()
        stub = _stub_python(tmp_path, provision_exit=1, provision_output="")

        result = _run(stub, project_root, daemon_dir)

        line = next(
            ln for ln in result.stdout.splitlines() if ln.startswith("Rerun it to see more")
        )
        words = shlex.split(line.split(": ", 1)[1])
        assert words[0] == str(stub)
        assert words[words.index("--daemon-dir") + 1] == str(daemon_dir)
        assert words[words.index("--project-root") + 1] == str(project_root)
        assert words[words.index("--version-tag") + 1] == "v9.9.9"

    def test_the_banner_names_the_step(self, tmp_path: Path) -> None:
        project_root, daemon_dir = _dirs(tmp_path)
        stub = _stub_python(tmp_path, provision_exit=1, provision_output="")

        result = _run(stub, project_root, daemon_dir)

        assert "relay binary provisioning step" in result.stdout


class TestOlderBinaryStillServes:
    """A failed step over a working binary must not claim hooks run on the bash transport."""

    def test_a_step_failure_over_a_working_binary_names_provision(self, tmp_path: Path) -> None:
        project_root, daemon_dir = _dirs(tmp_path)
        stub = _stub_python(tmp_path, provision_exit=1, provision_output="boom", check_exit=0)

        result = _run(stub, project_root, daemon_dir)

        assert "STEP-RETURNED failed=1" in result.stdout
        assert "RELAY BINARY NOT UPDATED" in result.stdout
        assert "bash .claude/provision.sh" in result.stdout
        assert "NOT PROVISIONED" not in result.stdout
        assert "transport on" not in result.stdout

    def test_a_step_failure_with_no_working_binary_names_transport_on(self, tmp_path: Path) -> None:
        project_root, daemon_dir = _dirs(tmp_path)
        stub = _stub_python(tmp_path, provision_exit=1, provision_output="boom", check_exit=3)

        result = _run(stub, project_root, daemon_dir)

        assert "NOT PROVISIONED" in result.stdout
        assert "transport on" in result.stdout

    def test_the_cli_banner_over_a_working_binary_is_not_called_not_provisioned(
        self, tmp_path: Path
    ) -> None:
        project_root, daemon_dir = _dirs(tmp_path)
        stub = _stub_python(
            tmp_path, provision_exit=3, provision_output="CLI BANNER TEXT", check_exit=0
        )

        result = _run(stub, project_root, daemon_dir)

        assert "STEP-RETURNED failed=1" in result.stdout
        assert "CLI BANNER TEXT" in result.stdout
        # print_warning writes to stderr
        assert "NOT updated; the older one still serves" in result.stderr
        assert "NOT provisioned" not in result.stdout + result.stderr


class TestRealCli:
    """The library against the real ``relay_deploy`` CLI (no network, no build)."""

    @staticmethod
    def _config(project_root: Path, transport: str) -> None:
        body = "version: '2.0'\ndaemon:\n  transport:\n" + textwrap.indent(transport, "    ")
        (project_root / ".claude" / "hooks-daemon.yaml").write_text(body)

    def test_disabled_relay_does_nothing_and_reports_nothing(self, tmp_path: Path) -> None:
        project_root, daemon_dir = _dirs(tmp_path)
        self._config(project_root, "relay_enabled: false\n")

        result = _run(Path(sys.executable), project_root, daemon_dir)

        assert result.returncode == 0, result.stderr
        assert "Relay disabled" in result.stdout
        assert "STEP-RETURNED failed=0" in result.stdout
        assert _BANNER_HEAD not in result.stdout

    def test_enabled_relay_with_no_source_and_no_binary_banners_twice(self, tmp_path: Path) -> None:
        project_root, daemon_dir = _dirs(tmp_path)
        self._config(project_root, "relay_enabled: true\n")

        result = _run(Path(sys.executable), project_root, daemon_dir)

        assert result.returncode == 0, result.stderr
        assert result.stdout.count(_BANNER_HEAD) == 2
        assert "transport on" in result.stdout.split("---- later steps ----", 1)[1]

    def test_a_rerun_check_reads_the_real_version_marker(self, tmp_path: Path) -> None:
        """The marker the deploy writes decides the real ``--check`` answer: no fake exit code."""
        project_root, daemon_dir = _dirs(tmp_path)
        binary = tmp_path / "hooks-relay"
        binary.write_bytes(b"\x7fELF" + b"\x00" * 60)
        binary.chmod(0o755)
        self._config(
            project_root, f"relay_enabled: true\nrelay_source: download\nrelay_binary: {binary}\n"
        )

        def check() -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "claude_code_hooks_daemon.install.relay_deploy",
                    "--check",
                    "--daemon-dir",
                    str(daemon_dir),
                    "--project-root",
                    str(project_root),
                    "--version-tag",
                    "v9.9.9",
                ],
                capture_output=True,
                text=True,
                timeout=Timeout.REQUEST_DEFAULT,
            )

        unmarked = check()
        (tmp_path / "hooks-relay.version").write_text("v9.9.8\n")
        older = check()
        (tmp_path / "hooks-relay.version").write_text("v9.9.9\n")
        current = check()

        assert unmarked.returncode == RELAY_STALE_EXIT_CODE, unmarked.stdout + unmarked.stderr
        assert older.returncode == RELAY_STALE_EXIT_CODE, older.stdout + older.stderr
        assert "v9.9.8" in older.stdout
        assert current.returncode == 0, current.stdout + current.stderr


#: provision.sh's RELAY_STEP_FAILED_EXIT_CODE: the run did its work, the relay step did not.
_RELAY_STEP_FAILED_EXIT: Final[int] = 4
_FINISH: Final[str] = "exit_on_relay_step_failure"
_STATUS_VARIABLE: Final[str] = "HOOKS_DAEMON_RELAY_STATUS_FILE"


def _finish(
    venv_python: Path, project_root: Path, daemon_dir: Path, *, status: Path | None = None
) -> subprocess.CompletedProcess[str]:
    """Provision, then end the run as install and upgrade end theirs (GitHub #977).

    ``status``: the relay status file Layer 1 names to Layer 2; unset when None.
    """
    env = {key: value for key, value in os.environ.items() if key != _STATUS_VARIABLE}
    if status is not None:
        env[_STATUS_VARIABLE] = str(status)
    script = f"""
set -euo pipefail
source "{_RELAY_PROVISION_SH}"
provision_relay_binary "{venv_python}" "{daemon_dir}" "{project_root}" "v9.9.9"
echo "---- later steps ----"
{_FINISH}
echo "AFTER-FINISH"
"""
    bash = shutil.which("bash") or "/bin/bash"
    return subprocess.run(
        [bash, "-c", script],
        capture_output=True,
        text=True,
        timeout=Timeout.REQUEST_DEFAULT,
        env={**env, "NO_COLOR": "1"},
    )


class TestTheRunEndsNonZeroWhenTheRelayStepFailed:
    """Install and upgrade exit 4 on a failed relay step, as provision does (GitHub #977)."""

    def test_a_provisioned_relay_ends_the_run_with_exit_0(self, tmp_path: Path) -> None:
        project_root, daemon_dir = _dirs(tmp_path)
        stub = _stub_python(tmp_path, provision_exit=0, provision_output="Relay binary deployed")

        result = _finish(stub, project_root, daemon_dir)

        assert result.returncode == 0, result.stdout + result.stderr
        assert "AFTER-FINISH" in result.stdout, "a provisioned relay lets the run end itself"

    def test_a_relay_not_provisioned_ends_the_run_with_exit_4_after_the_banner(
        self, tmp_path: Path
    ) -> None:
        project_root, daemon_dir = _dirs(tmp_path)
        stub = _stub_python(tmp_path, provision_exit=3, provision_output=_BANNER_HEAD)

        result = _finish(stub, project_root, daemon_dir)

        assert result.returncode == _RELAY_STEP_FAILED_EXIT, result.stdout + result.stderr
        after = result.stdout.split("---- later steps ----", 1)[1]
        assert _BANNER_HEAD in after, "the banner is still repeated at the end"
        assert "AFTER-FINISH" not in result.stdout

    def test_a_relay_step_that_crashed_ends_the_run_with_exit_4(self, tmp_path: Path) -> None:
        project_root, daemon_dir = _dirs(tmp_path)
        stub = _stub_python(tmp_path, provision_exit=7, provision_output="boom")

        result = _finish(stub, project_root, daemon_dir)

        assert result.returncode == _RELAY_STEP_FAILED_EXIT, result.stdout + result.stderr

    def test_the_end_of_the_run_says_why_it_exits_non_zero(self, tmp_path: Path) -> None:
        project_root, daemon_dir = _dirs(tmp_path)
        stub = _stub_python(tmp_path, provision_exit=3, provision_output=_BANNER_HEAD)

        result = _finish(stub, project_root, daemon_dir)

        after = result.stdout.split("---- later steps ----", 1)[1]
        assert f"exits {_RELAY_STEP_FAILED_EXIT}" in after

    def test_a_failed_step_is_recorded_in_the_status_file_layer_1_names(
        self, tmp_path: Path
    ) -> None:
        project_root, daemon_dir = _dirs(tmp_path)
        stub = _stub_python(tmp_path, provision_exit=3, provision_output=_BANNER_HEAD)
        status = tmp_path / "relay-status"

        _finish(stub, project_root, daemon_dir, status=status)

        mark = _assigned(_RELAY_PROVISION_SH, "RELAY_STEP_FAILED_MARK")
        assert status.read_text(encoding="utf-8").strip() == mark

    def test_a_provisioned_relay_records_nothing(self, tmp_path: Path) -> None:
        project_root, daemon_dir = _dirs(tmp_path)
        stub = _stub_python(tmp_path, provision_exit=0, provision_output="Relay binary deployed")
        status = tmp_path / "relay-status"

        _finish(stub, project_root, daemon_dir, status=status)

        assert not status.exists()


class TestCallSites:
    def test_no_inline_relay_heredoc_remains(self) -> None:
        for script in (_INSTALL_SH, _UPGRADE_SH):
            assert "deploy_relay_if_configured" not in script.read_text(encoding="utf-8"), script

    def test_install_sources_and_calls_the_library(self) -> None:
        body = _INSTALL_SH.read_text(encoding="utf-8")
        assert 'source "$INSTALL_LIB_DIR/relay_provision.sh"' in body
        assert len(re.findall(r"^\s*provision_relay_binary ", body, re.MULTILINE)) == 1

    def test_upgrade_sources_and_calls_the_library_on_both_paths(self) -> None:
        body = _UPGRADE_SH.read_text(encoding="utf-8")
        assert 'source "$INSTALL_LIB_DIR/relay_provision.sh"' in body
        assert len(re.findall(r"^\s*provision_relay_binary ", body, re.MULTILINE)) == 2

    def test_install_checks_the_relay_step_just_before_its_final_exit(self) -> None:
        code = _code_lines(_INSTALL_SH)
        assert code[-2:] == [_FINISH, "exit 0"]

    def test_upgrade_checks_the_relay_step_at_the_end_of_both_paths(self) -> None:
        code = _code_lines(_UPGRADE_SH)
        assert code[-1] == _FINISH, "the main path ends the script with it (no trailing exit 0)"
        assert code.count(_FINISH) == 2, "the idempotent fast path and the main path"
        early = code.index(_FINISH)
        assert code[early + 1] == "exit 0", "the fast path's own exit follows it"

    def test_neither_script_calls_the_report_on_its_own_any_more(self) -> None:
        for script in (_INSTALL_SH, _UPGRADE_SH):
            assert "report_relay_provision_failure" not in _code_lines(script), script


def _code_lines(script: Path) -> list[str]:
    lines = script.read_text(encoding="utf-8").splitlines()
    return [line.strip() for line in lines if line.strip() and not line.strip().startswith("#")]


_LAYER1_SH: Final[Path] = _REPO_ROOT / "scripts" / "upgrade.sh"
_PROVISION_SH: Final[Path] = _REPO_ROOT / "provision.sh"
_LAYER2_BLOCK: Final = re.compile(r"^LAYER2_EXIT=0\n(?P<body>.*?^_clear_attempt_records\n)", re.M | re.S)


def _assigned(script: Path, name: str) -> str:
    """The value a script assigns to ``name`` at the start of a line (``readonly`` allowed)."""
    found = re.search(
        rf"^(?:readonly )?{name}=(?P<value>\S+)$", script.read_text(encoding="utf-8"), re.M
    )
    assert found, f"{name} in {script.name}"
    return found.group("value").strip("\"'")


def _layer1_after_layer2(
    layer2_exit: int, tmp_path: Path, *, marked: bool
) -> subprocess.CompletedProcess[str]:
    """Run Layer 1's real Layer 2 hand-off block with Layer 2 ending ``layer2_exit``.

    ``marked``: Layer 2 recorded a failed relay binary step in the status file, as
    ``exit_on_relay_step_failure`` does; an older release's Layer 2 never writes it.
    """
    match = _LAYER2_BLOCK.search(_LAYER1_SH.read_text(encoding="utf-8"))
    assert match, "the Layer 2 hand-off block in scripts/upgrade.sh"
    status = tmp_path / "relay-status"
    mark = _assigned(_RELAY_PROVISION_SH, "RELAY_STEP_FAILED_MARK")
    writes = f"printf '%s\\n' {mark} > {status}; " if marked else ""
    script = f"""
set -euo pipefail
_UNATTENDED=true
_LOCK_HELD_EXIT=75
_NEEDS_HUMAN_EXIT=5
_RELAY_STEP_FAILED_EXIT={_assigned(_LAYER1_SH, "_RELAY_STEP_FAILED_EXIT")}
_RELAY_STEP_FAILED_MARK={_assigned(_LAYER1_SH, "_RELAY_STEP_FAILED_MARK")}
{_STATUS_VARIABLE}={status}
UV_OVERRIDE=""
PROJECT_ROOT=p DAEMON_DIR=d TARGET_VERSION=v LAYER2_SCRIPT=l
_LAYER2_LAUNCH=(bash)
_upgrade_lock_run_writer() {{ {writes}return {layer2_exit}; }}
_write_attempt_record() {{ echo "RECORD $1"; }}
_upgrade_lock_release() {{ echo "LOCK-RELEASED"; }}
_clear_attempt_records() {{ echo "RECORDS-CLEARED"; }}
LAYER2_EXIT=0
{match.group("body")}
echo "CONTINUED final=${{_LAYER1_FINAL_EXIT:-unset}}"
"""
    bash = shutil.which("bash") or "/bin/bash"
    return subprocess.run(
        [bash, "-c", script], capture_output=True, text=True, timeout=Timeout.REQUEST_DEFAULT
    )


class TestLayer1TakesARelayOnlyFailureAsAnUpgrade:
    """An exit 4 Layer 2 marks as a failed relay step is an upgrade that happened."""

    def test_a_marked_exit_4_records_no_failed_attempt_and_carries_on(
        self, tmp_path: Path
    ) -> None:
        result = _layer1_after_layer2(_RELAY_STEP_FAILED_EXIT, tmp_path, marked=True)

        assert "RECORD failed" not in result.stdout, result.stdout + result.stderr
        assert "RECORDS-CLEARED" in result.stdout
        assert f"CONTINUED final={_RELAY_STEP_FAILED_EXIT}" in result.stdout

    def test_an_unmarked_exit_4_is_an_older_releases_stop(self, tmp_path: Path) -> None:
        """v3.68.0 and v3.69.0 exit 4 when the gate stops for approval, nothing deployed."""
        result = _layer1_after_layer2(_RELAY_STEP_FAILED_EXIT, tmp_path, marked=False)

        assert result.returncode == _RELAY_STEP_FAILED_EXIT
        assert "RECORD failed" in result.stdout
        assert "CONTINUED" not in result.stdout

    def test_a_mark_does_not_turn_another_failure_into_success(self, tmp_path: Path) -> None:
        result = _layer1_after_layer2(1, tmp_path, marked=True)

        assert result.returncode == 1
        assert "CONTINUED" not in result.stdout

    def test_a_real_failure_is_still_recorded_and_ends_layer_1(self, tmp_path: Path) -> None:
        result = _layer1_after_layer2(1, tmp_path, marked=False)

        assert result.returncode == 1
        assert "RECORD failed" in result.stdout
        assert "CONTINUED" not in result.stdout

    def test_success_carries_on_with_exit_0(self, tmp_path: Path) -> None:
        result = _layer1_after_layer2(0, tmp_path, marked=False)

        assert "CONTINUED final=0" in result.stdout, result.stdout + result.stderr

    def test_layer_1_ends_with_the_exit_it_carried(self) -> None:
        code = _code_lines(_LAYER1_SH)
        assert code[-1] == 'exit "$_LAYER1_FINAL_EXIT"'

    def test_layer_2_is_told_where_the_status_file_is_through_env_i(self) -> None:
        body = _LAYER1_SH.read_text(encoding="utf-8")
        assert f'"{_STATUS_VARIABLE}=${_STATUS_VARIABLE}"' in body, "on the env -i allowlist"
        assert f"export {_STATUS_VARIABLE}" in body, "for a Layer 2 launched without env -i"


class TestTheExitCodeAndMarkAgreeAcrossScripts:
    def test_the_relay_step_failed_code_is_the_same_everywhere(self) -> None:
        codes = {
            _assigned(_RELAY_PROVISION_SH, "RELAY_STEP_FAILED_EXIT_CODE"),
            _assigned(_LAYER1_SH, "_RELAY_STEP_FAILED_EXIT"),
            _assigned(_PROVISION_SH, "RELAY_STEP_FAILED_EXIT_CODE"),
        }
        assert codes == {str(_RELAY_STEP_FAILED_EXIT)}

    def test_the_mark_layer_2_writes_is_the_one_layer_1_reads(self) -> None:
        assert _assigned(_RELAY_PROVISION_SH, "RELAY_STEP_FAILED_MARK") == _assigned(
            _LAYER1_SH, "_RELAY_STEP_FAILED_MARK"
        )
