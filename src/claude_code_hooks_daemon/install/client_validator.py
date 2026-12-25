"""Client project installation safety validator.

CRITICAL: When install.py or upgrade.sh runs WITHOUT --self-install flag,
we are 100% CERTAIN it's a CLIENT PROJECT installation, NOT self-install mode.

This module provides comprehensive safety checks to prevent configuration
confusion that could cause handler_status.py and other tools to malfunction.
"""

import json
import logging
import os
import subprocess  # nosec B404 - subprocess used for daemon verification only (trusted venv python)
from dataclasses import dataclass
from pathlib import Path

from claude_code_hooks_daemon.constants import Timeout
from claude_code_hooks_daemon.constants.paths import DaemonPath
from claude_code_hooks_daemon.daemon.install_layout import is_self_install_mode
from claude_code_hooks_daemon.daemon.paths import (
    read_pid_file_text,
    resolve_existing_venv_python,
    socket_path_paired_with,
)
from claude_code_hooks_daemon.daemon.server import remove_dead_socket, remove_stale_pid_file
from claude_code_hooks_daemon.install import bin_wrapper
from claude_code_hooks_daemon.utils.hook_registration import (
    detect_duplicate_hooks,
    detect_legacy_hook_commands,
    detect_local_hooks_misplacement,
    validate_hook_commands,
    validate_settings_hooks,
)
from claude_code_hooks_daemon.utils.permission_surface import read_omit_permission_surface
from claude_code_hooks_daemon.utils.safe_signal import (
    DaemonStop,
    RefusedSignalTarget,
    stop_verified_daemon,
)

logger = logging.getLogger(__name__)

# Warning surfaced when the installer cannot terminate a still-running daemon
# because it lacks permission to signal that process. Without this, the
# installer would proceed over a live daemon with no visible signal.
_DAEMON_STOP_PERMISSION_WARNING = (
    "Could not stop daemon PID {pid}: insufficient permission; stop it manually before installing"
)

# A PID file naming a process that is not provably this project's daemon.
_DAEMON_STOP_REFUSED_WARNING = (
    "Did not signal the process named by {pid_file}: {reason}. If a daemon for this "
    "project is running, stop it manually before installing"
)

_DAEMON_STOP_OUTCOME = {
    DaemonStop.TERMINATED: "Gracefully stopped daemon (PID {pid}) before installation",
    DaemonStop.KILLED: "Forcefully stopped daemon (PID {pid}) before installation",
    DaemonStop.SURVIVED: (
        "Daemon PID {pid} survived SIGTERM and SIGKILL; stop it manually before installing"
    ),
}


class ClientValidationError(Exception):
    """Raised when client installation validation fails."""

    pass


@dataclass
class ValidationResult:
    """Result of validation check.

    Attributes:
        passed: True if validation passed
        errors: List of error messages (empty if passed)
        warnings: List of warning messages (non-fatal)
    """

    passed: bool
    errors: list[str]
    warnings: list[str]


class ClientInstallValidator:
    """Safety validator for client project installations.

    Ensures that client projects (non-self-install) have correct configuration
    and paths, preventing confusion with self-install mode.
    """

    @staticmethod
    def validate_pre_install(project_root: Path) -> ValidationResult:
        """Run all pre-installation safety checks.

        CERTAINTY: This runs during install.py WITHOUT --self-install,
        so we KNOW this is a client project, not the daemon repo itself.

        Args:
            project_root: Project root directory where daemon will be installed

        Returns:
            ValidationResult with any errors or warnings
        """
        errors: list[str] = []
        warnings: list[str] = []

        # Check 1: Verify we're not accidentally in the daemon repo
        result = ClientInstallValidator._check_not_daemon_repo(project_root)
        errors.extend(result.errors)
        warnings.extend(result.warnings)

        # Check 2: Validate existing config doesn't have self_install_mode
        result = ClientInstallValidator._check_existing_config(project_root)
        errors.extend(result.errors)
        warnings.extend(result.warnings)

        # Check 3: Check for running daemon and offer to stop it
        result = ClientInstallValidator._check_running_daemon(project_root)
        errors.extend(result.errors)
        warnings.extend(result.warnings)

        # Check 4: Validate expected directory structure
        result = ClientInstallValidator._check_directory_structure(project_root)
        errors.extend(result.errors)
        warnings.extend(result.warnings)

        return ValidationResult(
            passed=len(errors) == 0,
            errors=errors,
            warnings=warnings,
        )

    @staticmethod
    def validate_post_install(
        project_root: Path, venv_python: Path | None = None
    ) -> ValidationResult:
        """Run all post-installation verification checks.

        Ensures the installation completed correctly and config is sane.

        Args:
            project_root: Project root directory
            venv_python: Optional explicit path to venv's bin/python,
                forwarded to :meth:`validate_daemon_can_start`.

        Returns:
            ValidationResult with any errors or warnings
        """
        errors: list[str] = []
        warnings: list[str] = []

        # Check 1: Config exists and is valid
        result = ClientInstallValidator._verify_config_valid(project_root)
        errors.extend(result.errors)
        warnings.extend(result.warnings)

        # Check 2: Daemon directory exists with expected structure
        result = ClientInstallValidator._verify_daemon_directory(project_root)
        errors.extend(result.errors)
        warnings.extend(result.warnings)

        # Check 3: Config does NOT have self_install_mode: true
        result = ClientInstallValidator._verify_no_self_install_mode(project_root)
        errors.extend(result.errors)
        warnings.extend(result.warnings)

        # Check 4: Verify hook registrations in settings.json
        result = ClientInstallValidator._verify_hook_registrations(project_root)
        errors.extend(result.errors)
        warnings.extend(result.warnings)

        # Check 5: Verify daemon can actually start (catches missing dependencies)
        result = ClientInstallValidator.validate_daemon_can_start(
            project_root, venv_python=venv_python
        )
        errors.extend(result.errors)
        warnings.extend(result.warnings)

        # Check 6: The echd-capture helper pipe_blocker's guidance names landed
        result = ClientInstallValidator._verify_echd_capture_deployed(project_root)
        errors.extend(result.errors)
        warnings.extend(result.warnings)

        return ValidationResult(
            passed=len(errors) == 0,
            errors=errors,
            warnings=warnings,
        )

    @staticmethod
    def _verify_echd_capture_deployed(project_root: Path) -> ValidationResult:
        """Warn when the deployed ``echd-capture`` helper is missing or not executable.

        Plan 00362 Task 1.3: the helper is the command ``pipe_blocker`` names
        instead of ``| tail``. A warning, not an error — the guidance degrades
        to the redirect recipe when the helper does not resolve, so the
        install still works; but an operator should know the preferred path
        is absent.

        The path is composed from the same constants ``deploy_echd_capture``
        writes to, and read when the check RUNS. Spelling it out in string
        literals meant a rename would move the deployment and leave this
        check watching the old name — reporting a clean install for a file
        nobody writes any more (Plan 00364 Task 2.2).
        """
        warnings: list[str] = []
        helper = (
            project_root
            / DaemonPath.CLAUDE_DIR
            / DaemonPath.HOOKS_DAEMON_DIR
            / bin_wrapper.BIN_DIR_NAME
            / bin_wrapper.ECHD_CAPTURE_NAME
        )
        if not helper.is_file():
            warnings.append(
                f"echd-capture helper not deployed: {helper}\n"
                f"pipe_blocker guidance will offer the redirect-to-file recipe only."
            )
        elif not os.access(helper, os.X_OK):
            warnings.append(
                f"echd-capture helper is not executable: {helper}\n"
                f"Re-run the installer, or chmod 755 the file."
            )
        return ValidationResult(passed=True, errors=[], warnings=warnings)

    @staticmethod
    def _check_not_daemon_repo(project_root: Path) -> ValidationResult:
        """Verify we're not installing into the daemon repository itself.

        Args:
            project_root: Project root to check

        Returns:
            ValidationResult
        """
        errors: list[str] = []
        warnings: list[str] = []

        # Check for daemon source at project root (sign of daemon repo)
        if is_self_install_mode(project_root):
            # This looks like the daemon repo - should use --self-install
            errors.append(
                f"Installation target appears to be the daemon repository itself.\n"
                f"Found daemon source at the project root: {project_root}\n"
                f"To install on the daemon repo for development, use: python3 install.py --self-install"
            )

        return ValidationResult(passed=len(errors) == 0, errors=errors, warnings=warnings)

    @staticmethod
    def _check_existing_config(project_root: Path) -> ValidationResult:
        """Check existing config for self_install_mode flag.

        Args:
            project_root: Project root to check

        Returns:
            ValidationResult
        """
        errors: list[str] = []
        warnings: list[str] = []

        config_path = project_root / ".claude" / "hooks-daemon.yaml"
        if not config_path.exists():
            # No existing config - this is fine for fresh install
            return ValidationResult(passed=True, errors=[], warnings=[])

        try:
            import yaml

            with config_path.open() as f:
                config = yaml.safe_load(f)

            if not isinstance(config, dict):
                warnings.append(f"Existing config at {config_path} is not a valid YAML dictionary")
                return ValidationResult(passed=True, errors=[], warnings=warnings)

            daemon_config = config.get("daemon", {})
            if not isinstance(daemon_config, dict):
                return ValidationResult(passed=True, errors=[], warnings=warnings)

            if daemon_config.get("self_install_mode", False):
                errors.append(
                    f"CRITICAL: Existing config has self_install_mode: true\n"
                    f"Config: {config_path}\n"
                    f"This is a CLIENT PROJECT installation (no --self-install flag).\n"
                    f"The config must NOT have self_install_mode: true.\n"
                    f"\n"
                    f"Action required:\n"
                    f"1. Remove 'self_install_mode: true' from config, OR\n"
                    f"2. If this IS the daemon repo, run: python3 install.py --self-install"
                )

        except Exception as e:
            warnings.append(f"Failed to read existing config at {config_path}: {e}")

        return ValidationResult(passed=len(errors) == 0, errors=errors, warnings=warnings)

    @staticmethod
    def _check_running_daemon(project_root: Path) -> ValidationResult:
        """Check for running daemon and stop it if found.

        Args:
            project_root: Project root to check

        Returns:
            ValidationResult
        """
        warnings: list[str] = []

        # Look for PID file in expected location
        daemon_dir = project_root / ".claude" / "hooks-daemon"
        if not daemon_dir.exists():
            # No daemon directory yet - nothing to check
            return ValidationResult(passed=True, errors=[], warnings=[])

        untracked_dir = daemon_dir / "untracked"
        if not untracked_dir.exists():
            return ValidationResult(passed=True, errors=[], warnings=[])

        # Check for any PID files (may have hostname suffix)
        pid_files = list(untracked_dir.glob("daemon*.pid"))
        if not pid_files:
            return ValidationResult(passed=True, errors=[], warnings=[])

        # A PID file survives a container restart, and a restarted container
        # reuses small pids, so the pid in it can name any process — Claude
        # Code included (Plan 00466 N59). Only a pid proven to be THIS
        # project's daemon, and started before its file was written (review
        # 10, R10-3), is signalled.
        for pid_file in pid_files:
            try:
                with pid_file.open(encoding="utf-8") as opened:
                    written_at = os.fstat(opened.fileno()).st_mtime
                    seen = opened.read().rstrip("\n")
                pid = int(seen.strip())
            except (ValueError, OSError) as unreadable:
                warnings.append(f"Ignored unreadable PID file {pid_file}: {unreadable}")
                continue

            try:
                outcome = stop_verified_daemon(
                    pid,
                    project_root=project_root,
                    grace_seconds=Timeout.PROCESS_KILL_WAIT,
                    recorded_at=written_at,
                )
            except RefusedSignalTarget as refused:
                warnings.append(
                    _DAEMON_STOP_REFUSED_WARNING.format(pid_file=pid_file, reason=refused)
                )
                continue
            except PermissionError:
                # The daemon survived because we lack permission to signal it.
                # Surface this so the user knows the install is proceeding over
                # a still-running daemon.
                warnings.append(_DAEMON_STOP_PERMISSION_WARNING.format(pid=pid))
                continue

            if outcome is DaemonStop.ALREADY_GONE:
                # Under the start lock, and only while it still names a pid
                # that is gone: a start may have written its own (N205).
                if not remove_stale_pid_file(
                    pid_file, socket_path_paired_with(project_root, pid_file), seen
                ):
                    warnings.append(f"Left PID file {pid_file}: not provably stale")
            else:
                warnings.append(_DAEMON_STOP_OUTCOME[outcome].format(pid=pid))

        return ValidationResult(passed=True, errors=[], warnings=warnings)

    @staticmethod
    def _check_directory_structure(project_root: Path) -> ValidationResult:
        """Check that directory structure is correct for client install.

        Args:
            project_root: Project root to check

        Returns:
            ValidationResult
        """
        errors: list[str] = []
        warnings: list[str] = []

        claude_dir = project_root / ".claude"
        if not claude_dir.exists():
            # Will be created during install - this is fine
            return ValidationResult(passed=True, errors=[], warnings=[])

        # If .claude exists, verify it's not blocking installation
        if claude_dir.is_file():
            errors.append(f"{claude_dir} exists as a file, not a directory. Cannot install.")

        return ValidationResult(passed=len(errors) == 0, errors=errors, warnings=warnings)

    @staticmethod
    def _verify_config_valid(project_root: Path) -> ValidationResult:
        """Verify config file exists and is valid YAML.

        Args:
            project_root: Project root to check

        Returns:
            ValidationResult
        """
        errors: list[str] = []
        warnings: list[str] = []

        config_path = project_root / ".claude" / "hooks-daemon.yaml"
        if not config_path.exists():
            errors.append(f"Config file not created: {config_path}")
            return ValidationResult(passed=False, errors=errors, warnings=warnings)

        try:
            import yaml

            with config_path.open() as f:
                config = yaml.safe_load(f)

            if not isinstance(config, dict):
                errors.append(f"Config file is not a valid YAML dictionary: {config_path}")
                return ValidationResult(passed=False, errors=errors, warnings=warnings)

            # Basic structure checks
            if "version" not in config:
                warnings.append("Config missing 'version' field")

            if "daemon" not in config:
                errors.append("Config missing required 'daemon' section")

            if "handlers" not in config:
                warnings.append("Config missing 'handlers' section")

        except Exception as e:
            errors.append(f"Failed to parse config file {config_path}: {e}")

        return ValidationResult(passed=len(errors) == 0, errors=errors, warnings=warnings)

    @staticmethod
    def _verify_daemon_directory(project_root: Path) -> ValidationResult:
        """Verify daemon directory structure is correct.

        Args:
            project_root: Project root to check

        Returns:
            ValidationResult
        """
        errors: list[str] = []
        warnings: list[str] = []

        daemon_dir = project_root / ".claude" / "hooks-daemon"
        if not daemon_dir.exists():
            errors.append(
                f"Daemon directory not found: {daemon_dir}\n"
                f"Installation may have failed. Expected structure:\n"
                f"  {project_root}/.claude/hooks-daemon/src/\n"
                f"  {project_root}/.claude/hooks-daemon/untracked/"
            )
            return ValidationResult(passed=False, errors=errors, warnings=warnings)

        # Check for source directory
        src_dir = daemon_dir / "src"
        if not src_dir.exists():
            warnings.append(
                f"Daemon source directory not found: {src_dir}\n"
                f"This may indicate an incomplete installation."
            )

        return ValidationResult(passed=len(errors) == 0, errors=errors, warnings=warnings)

    @staticmethod
    def _verify_no_self_install_mode(project_root: Path) -> ValidationResult:
        """CRITICAL: Verify config does NOT have self_install_mode: true.

        This is the key check that prevents the handler_status.py confusion.

        Args:
            project_root: Project root to check

        Returns:
            ValidationResult
        """
        errors: list[str] = []
        warnings: list[str] = []

        config_path = project_root / ".claude" / "hooks-daemon.yaml"
        if not config_path.exists():
            # Already caught by _verify_config_valid
            return ValidationResult(passed=True, errors=[], warnings=[])

        try:
            import yaml

            with config_path.open() as f:
                config = yaml.safe_load(f)

            if not isinstance(config, dict):
                # Already caught by _verify_config_valid
                return ValidationResult(passed=True, errors=[], warnings=[])

            daemon_config = config.get("daemon", {})
            if not isinstance(daemon_config, dict):
                return ValidationResult(passed=True, errors=[], warnings=warnings)

            if daemon_config.get("self_install_mode", False):
                errors.append(
                    f"CRITICAL: Config has self_install_mode: true after installation!\n"
                    f"Config: {config_path}\n"
                    f"\n"
                    f"This is a CLIENT PROJECT installation. The config must NOT have\n"
                    f"self_install_mode: true, as this will cause path confusion.\n"
                    f"\n"
                    f"Expected daemon paths for client installation:\n"
                    f"  Daemon root: {project_root}/.claude/hooks-daemon/\n"
                    f"  Source:      {project_root}/.claude/hooks-daemon/src/\n"
                    f"  Venv:        {project_root}/.claude/hooks-daemon/untracked/venv-{{fingerprint}}/\n"
                    f"  Runtime:     {project_root}/.claude/hooks-daemon/untracked/*.sock\n"
                    f"\n"
                    f"Installation appears to have added self_install_mode incorrectly.\n"
                    f"Please file a bug report."
                )

        except Exception as e:
            warnings.append(f"Failed to verify config at {config_path}: {e}")

        return ValidationResult(passed=len(errors) == 0, errors=errors, warnings=warnings)

    @staticmethod
    def _verify_hook_registrations(project_root: Path) -> ValidationResult:
        """Verify hook registrations in settings.json are correct.

        Checks that all expected hook events are registered and that there
        are no duplicate registrations across settings.json and settings.local.json.

        Args:
            project_root: Project root to check

        Returns:
            ValidationResult with any issues as warnings (non-fatal)
        """
        warnings: list[str] = []

        claude_dir = project_root / ".claude"
        settings_path = claude_dir / "settings.json"

        if not settings_path.exists():
            # No settings.json yet — will be created during install
            return ValidationResult(passed=True, errors=[], warnings=[])

        try:
            with settings_path.open() as f:
                settings = json.load(f)
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            warnings.append(f"Failed to read {settings_path}: {exc}")
            return ValidationResult(passed=True, errors=[], warnings=warnings)

        if not isinstance(settings, dict):
            return ValidationResult(passed=True, errors=[], warnings=[])

        # Read local settings (optional)
        local_settings: dict[str, object] = {}
        local_path = claude_dir / "settings.local.json"
        if local_path.exists():
            try:
                with local_path.open() as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    local_settings = data
            except (OSError, json.JSONDecodeError, ValueError) as exc:
                warnings.append(f"Failed to read {local_path}: {exc}")

        # Run validations using shared utilities
        warnings.extend(
            validate_settings_hooks(
                settings, omit_permission_surface=read_omit_permission_surface(settings_path)
            )
        )
        warnings.extend(detect_duplicate_hooks(settings, local_settings))
        warnings.extend(detect_local_hooks_misplacement(local_settings))
        warnings.extend(validate_hook_commands(settings))
        warnings.extend(detect_legacy_hook_commands(settings))
        warnings.extend(detect_legacy_hook_commands(local_settings))

        return ValidationResult(passed=True, errors=[], warnings=warnings)

    @staticmethod
    def validate_daemon_can_start(
        project_root: Path, venv_python: Path | None = None
    ) -> ValidationResult:
        """Verify daemon can start with the installed configuration.

        Args:
            project_root: Project root to check
            venv_python: Optional explicit path to venv's bin/python. If not
                supplied, the fingerprint-keyed layout is resolved via
                ``resolve_existing_venv_python`` (with scan-fallback and legacy
                fallback for pre-v3.7.0 installs).

        Returns:
            ValidationResult
        """
        errors: list[str] = []
        warnings: list[str] = []

        # Resolve venv python using the shared SSOT precedence:
        # env override -> fingerprint-match -> scan any venv-* -> legacy venv/
        daemon_dir = project_root / ".claude" / "hooks-daemon"
        if venv_python is None:
            venv_python = resolve_existing_venv_python(daemon_dir)

        if not venv_python.exists():
            errors.append(
                f"Python interpreter not found at: {venv_python}\n"
                f"Virtual environment may not be installed correctly."
            )
            return ValidationResult(passed=False, errors=errors, warnings=warnings)

        # Try to import the daemon package
        try:
            # SECURITY: Using venv python (trusted) with hardcoded import check (no user input)
            result = subprocess.run(  # nosec B603 - venv python is trusted, no shell, no user input
                [str(venv_python), "-c", "import claude_code_hooks_daemon; print('OK')"],
                capture_output=True,
                text=True,
                timeout=Timeout.INSTALL_IMPORT_CHECK,
                check=False,
            )

            if result.returncode != 0:
                errors.append(
                    f"Failed to import claude_code_hooks_daemon:\n"
                    f"stdout: {result.stdout}\n"
                    f"stderr: {result.stderr}\n"
                    f"\n"
                    f"The daemon package may not be installed correctly in the venv."
                )

        except subprocess.TimeoutExpired:
            errors.append(
                f"Import verification timed out after {Timeout.INSTALL_IMPORT_CHECK} seconds"
            )
        except Exception as e:
            errors.append(f"Failed to verify daemon can import: {e}")

        return ValidationResult(passed=len(errors) == 0, errors=errors, warnings=warnings)

    @staticmethod
    def cleanup_stale_runtime_files(project_root: Path) -> ValidationResult:
        """Clean up stale socket and PID files before upgrade.

        Args:
            project_root: Project root to clean

        Returns:
            ValidationResult with warnings about cleaned files
        """
        warnings: list[str] = []

        daemon_dir = project_root / ".claude" / "hooks-daemon"
        if not daemon_dir.exists():
            return ValidationResult(passed=True, errors=[], warnings=[])

        untracked_dir = daemon_dir / "untracked"
        if not untracked_dir.exists():
            return ValidationResult(passed=True, errors=[], warnings=[])

        # Each goes only under the start lock a daemon start holds while it
        # writes its pid and binds its socket, and only while dead: a socket
        # that is not DEFINITIVELY dead, and a pid that is live (another
        # user's included), are left (Plan 00466 N205).
        for socket_file in untracked_dir.glob("daemon*.sock"):
            if remove_dead_socket(socket_file):
                warnings.append(f"Removed stale socket file: {socket_file.name}")
            else:
                warnings.append(f"Left socket file {socket_file.name}: not provably dead")

        for pid_file in untracked_dir.glob("daemon*.pid"):
            read = read_pid_file_text(pid_file)
            if read.unreadable is not None:
                warnings.append(f"Left unreadable PID file {pid_file.name}: {read.unreadable}")
                continue
            if read.text is None:
                continue
            seen = read.text.rstrip("\n")
            if remove_stale_pid_file(
                pid_file, socket_path_paired_with(project_root, pid_file), seen
            ):
                warnings.append(f"Removed stale PID file: {pid_file.name}")
            else:
                warnings.append(f"Left PID file {pid_file.name}: its process may be running")

        return ValidationResult(passed=True, errors=[], warnings=warnings)
