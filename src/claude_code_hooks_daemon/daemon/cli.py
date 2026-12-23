"""CLI commands for daemon lifecycle management.

Provides:
- start: Start daemon in background (daemonise)
- stop: Send SIGTERM to daemon PID
- status: Check if daemon is running
- restart: Stop and start daemon
- logs: Query in-memory logs from running daemon
- health: Check daemon health status
- ping: Exit 0 only if the daemon answers a request
- handlers: List registered handlers
- config: Show loaded configuration
- init-config: Generate configuration template
- generate-playbook: Generate acceptance test playbook from handler definitions
- acceptance-fixture: Perform one acceptance test's declared setup or cleanup
- generate-docs: Generate .claude/HOOKS-DAEMON.md from live config and handler metadata
- regenerate-docs: Force-regenerate HOOKS-DAEMON.md AND the CLAUDE.md <hooksdaemon> block
- repair: Repair broken venv (runs uv sync)
- config-diff: Compare user config against default
- config-merge: Merge user customizations onto new default
- config-validate (alias validate-config): Validate config against Pydantic schema
- init-project-handlers: Scaffold project-handlers directory structure
- validate-project-handlers: Validate project handler files
- test-project-handlers: Run project handler tests
- bug-report: Generate comprehensive bug report with diagnostics
- format-markdown: Format markdown files via mdformat + mdformat-gfm
"""

import argparse
import asyncio
import datetime
import difflib
import fcntl
import functools
import importlib.util
import json
import logging
import math
import os
import platform
import shlex
import shutil
import socket
import subprocess  # nosec B404 - subprocess used for daemon management (systemctl) only
import sys
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Final, Literal, ParamSpec, TextIO, cast

logger = logging.getLogger(__name__)

import psutil
from pydantic import ValidationError as PydanticValidationError

from claude_code_hooks_daemon.config.loader import ConfigLoader
from claude_code_hooks_daemon.config.models import (
    BranchesConfig,
    Config,
    TransportConfig,
    handler_options,
)
from claude_code_hooks_daemon.config.release_call import read_release_call
from claude_code_hooks_daemon.constants import DaemonPath, HandlerID, Timeout
from claude_code_hooks_daemon.constants.branch_guard import REASONS_ARGUMENT, VOTE_REQUEST_LINE
from claude_code_hooks_daemon.constants.dbf import DefectClass, DefenceBeforeFix
from claude_code_hooks_daemon.constants.modes import DaemonMode, SessionModeIPC
from claude_code_hooks_daemon.constants.permissions import FileMode
from claude_code_hooks_daemon.core.event import EventType
from claude_code_hooks_daemon.core.handler_bases import StatusLineSegmentHandler
from claude_code_hooks_daemon.core.project_context import GitContextError, ProjectContext
from claude_code_hooks_daemon.core.release_authorise import (
    ReleaseAuthoriseError,
    WithdrawLine,
    authorise,
    consume_authorisation,
    invoke_line,
    main_checkout_root,
    withdraw,
)
from claude_code_hooks_daemon.core.scratch_apply import (
    SCRATCH_SWEEP_DEFAULT_MAX_INODES,
    SCRATCH_SWEEP_DEFAULT_SECONDS,
)
from claude_code_hooks_daemon.core.scratch_apply import (
    ScratchSources as _ScratchSources,
)
from claude_code_hooks_daemon.core.scratch_apply import (
    project_config as _project_config,
)
from claude_code_hooks_daemon.core.scratch_apply import (
    scratch_relative_root as _scratch_relative_root,
)
from claude_code_hooks_daemon.core.scratch_apply import (
    scratch_store_status as _scratch_store_status,
)
from claude_code_hooks_daemon.core.segment_explanation import SegmentExplanation
from claude_code_hooks_daemon.daemon import paths as daemon_paths
from claude_code_hooks_daemon.daemon.arrival_path import forwarder_share_line
from claude_code_hooks_daemon.daemon.enforcement import (
    enforce_single_daemon,
    live_discovered_daemon,
)

# The daemon's untracked directory for the current install mode: the ONE rule,
# not a copy of it (self-install keeps it at ``{project}/untracked/``, a client
# install at ``{project}/.claude/hooks-daemon/untracked/``).
from claude_code_hooks_daemon.daemon.install_layout import (
    get_untracked_dir as _daemon_untracked_dir,
)
from claude_code_hooks_daemon.daemon.install_layout import is_client_daemon_dir
from claude_code_hooks_daemon.daemon.metadata import (
    DaemonVenvMetadata,
    compute_project_lock_hash,
    record_tracking,
    write_daemon_metadata,
)
from claude_code_hooks_daemon.daemon.paths import (
    VENV_KEEP,
    VENV_STALE,
    VENV_UNPROVEN,
    VenvEvidence,
    classify_untracked_venvs,
    cleanup_pid_file,
    cleanup_socket,
    cleanup_stale_daemon_files,
    cleanup_stale_session_dirs,
    current_venv_dir,
    find_uv,
    fingerprint_major_minor,
    gather_venv_evidence,
    get_pid_path,
    get_socket_path,
    live_venv_realpaths,
    parse_pid_text,
    peer_runtime_sets_not_proven_dead,
    processes_using_venvs,
    project_path_slug,
    python_venv_fingerprint,
    read_pid_file,
    read_pid_file_text,
    read_pid_record,
    read_socket_discovery_file,
    resolve_existing_venv_python_with_diagnostics,
    resolve_hostname,
    sweep_dead_runtime_sets,
    unproven_report_lines,
    venv_cfg_major_minor,
    venv_interpreter_usable,
    venv_lock_drift,
    venv_lock_drift_lines,
    write_cleanup_status,
)
from claude_code_hooks_daemon.daemon.permission_audit import (
    audit_untracked_permissions,
    tighten_permissions,
)
from claude_code_hooks_daemon.daemon.process_memory import memory_status_line
from claude_code_hooks_daemon.daemon.process_verification import (
    CALLER_ROOT_ENV_VAR,
    DAEMON_CLI_MODULE,
    PROJECT_ROOT_ENV_VAR,
    add_global_arguments,
    daemon_process_project_root,
    is_this_users_process,
    root_names_project,
)
from claude_code_hooks_daemon.daemon.rss_ceiling import rss_ceiling_status_lines
from claude_code_hooks_daemon.daemon.server import (
    DaemonAlreadyRunningError,
    DaemonIdentity,
    LaunchLock,
    NoDaemonIdentity,
    StartLockTimeout,
    StartUnderWay,
    _socket_liveness_sync,
    _SocketLiveness,
    daemon_socket_identity,
    hold_start_lock,
    launch_lock_path,
    start_under_way,
)
from claude_code_hooks_daemon.daemon.validation import (
    check_for_nested_installation,
    is_hooks_daemon_repo,
    is_inside_daemon_directory,
)
from claude_code_hooks_daemon.daemon.venv_lock import (
    VenvLockTimeout,
    build_log_path,
    daemon_down_stop_lines,
    last_build_lines,
    venv_lock,
    write_build_result,
)
from claude_code_hooks_daemon.daemon.work_queue_cli import add_work_queue_parser
from claude_code_hooks_daemon.docs_qa.comment_finder import DEFAULT_MIN_BLOCK_LINES
from claude_code_hooks_daemon.install.forwarder_generator import REPAIR_INSTALL_VERB
from claude_code_hooks_daemon.install.install_stamp import read_install_stamp
from claude_code_hooks_daemon.install.relay_deploy import (
    missing_configured_relay_binary,
    relay_binary_defect,
    relay_binary_missing_warning,
)
from claude_code_hooks_daemon.install.relay_repair import relay_repair_status_lines
from claude_code_hooks_daemon.qa.full_qa_lock import host_lock_path as qa_host_lock_path
from claude_code_hooks_daemon.utils import git_sync
from claude_code_hooks_daemon.utils.claude_config import claude_config_dir, is_in_claude_config_dir
from claude_code_hooks_daemon.utils.claude_plugins import resolve_enabled_plugins
from claude_code_hooks_daemon.utils.cli_command import (
    daemon_cli_command,
    daemon_cli_command_for_docs,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import (
    WorktreeRecord,
    git_visible_ancestor_dirs,
    git_visible_paths,
    parse_worktree_porcelain,
    project_path_is_protected,
    run_git,
)
from claude_code_hooks_daemon.utils.hook_registration import (
    detect_duplicate_hooks,
    detect_legacy_hook_commands,
    detect_local_hooks_misplacement,
    reconcile_settings_hooks,
    validate_hook_commands,
    validate_settings_hooks,
)
from claude_code_hooks_daemon.utils.markdown_format import format_markdown_document
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to, path_relative_to
from claude_code_hooks_daemon.utils.permission_surface import (
    SwitchSetting,
    daemon_permission_surface,
    read_omit_permission_surface,
    read_permission_surface_setting,
)
from claude_code_hooks_daemon.utils.plugin_hooks import ACKNOWLEDGED_PLUGINS_OPTION, health_lines
from claude_code_hooks_daemon.utils.relay_host import relay_fix_subcommand
from claude_code_hooks_daemon.utils.safe_signal import (
    DaemonStop,
    RefusedSignalTarget,
    stop_verified_daemon,
)
from claude_code_hooks_daemon.utils.secret_redaction import (
    SecretWordListUnreadableError,
    get_active_secret_terms,
)
from claude_code_hooks_daemon.utils.session_action_items import (
    SessionActionItem,
    collect_session_action_items,
)
from claude_code_hooks_daemon.utils.settings_repair import repair_settings_registrations

from .init_config import generate_config

if TYPE_CHECKING:
    from claude_code_hooks_daemon.core.branch_approved_delete import ReadLine
    from claude_code_hooks_daemon.core.branch_cleanup import WorktreeBlockersFn
    from claude_code_hooks_daemon.core.branch_reject import (
        Digest,
        IssuedRequest,
        RejectRoute,
        RejectStore,
    )
    from claude_code_hooks_daemon.core.branch_reject_remote import RemoteRemoval
    from claude_code_hooks_daemon.core.release_slate import (
        CiRunState,
        PlanSummary,
        SlateReport,
    )
    from claude_code_hooks_daemon.core.whole_worktree_reap import OpenFilesFn
    from claude_code_hooks_daemon.core.worktree_reaping import ProcessCwdsFn, RunGit, WorktreeAgeFn
    from claude_code_hooks_daemon.daemon.branch_safety import BranchClassification, DeletionReport
    from claude_code_hooks_daemon.daemon.controller import DaemonController
    from claude_code_hooks_daemon.daemon.docs_generator import CollectedHandler, DocsGenerator
    from claude_code_hooks_daemon.daemon.playbook_generator import PlaybookGenerator
    from claude_code_hooks_daemon.daemon.project_handler_health import (
        ProjectHandlerHealthState,
    )
    from claude_code_hooks_daemon.daemon.tracemalloc_profile import TracemallocProfiler
    from claude_code_hooks_daemon.rule_explain.checks import CheckEntry
    from claude_code_hooks_daemon.utils.teamchat_seat import SeatContextResolver

# Test-runner module ``test-project-handlers`` shells out to. It is a dev-only
# extra (see pyproject ``[project.optional-dependencies].dev``), so it is
# deliberately absent from client installs and its presence must be probed
# before use rather than assumed.
_PYTEST_MODULE = "pytest"

# The dotted module path ``pyproject.toml``'s ``addopts`` force-loads as a
# pytest plugin (through ``-p claude_code_hooks_daemon_full_qa_gate_loader``,
# which registers it under this exact name). Named here so
# ``cmd_test_project_handlers`` can block it for its one invocation -- see the
# comment at that call site.
_FULL_QA_GATE_PLUGIN = "claude_code_hooks_daemon.qa.full_qa_gate"

# Milliseconds in one second. ``Timeout.BASH_DEFAULT`` is expressed in
# milliseconds (see constants/timeout.py), but ``subprocess.run(timeout=...)``
# expects SECONDS. Named here so the conversion is not a magic ``/ 1000``.
_MILLISECONDS_PER_SECOND = 1000

# ``uv sync`` timeout for ``cmd_repair``, in SECONDS — derived from the shared
# millisecond BASH default so there is a single source of truth for the value
# while honouring subprocess.run's seconds unit.
_UV_SYNC_TIMEOUT_SECONDS = Timeout.BASH_DEFAULT // _MILLISECONDS_PER_SECOND

# Post-repair import-verification timeout for ``cmd_repair``, in SECONDS. The
# import is a cheap sanity check, but a deadlocked C-extension or NFS stall
# could make it hang forever — bound it so ``repair`` always terminates.
_VERIFY_IMPORT_TIMEOUT_SECONDS = Timeout.BASH_DEFAULT // _MILLISECONDS_PER_SECOND


def get_project_path(
    override_path: Path | None = None, *, require_valid_config: bool = True
) -> Path:
    """Detect project path from current working directory.

    Walks up directory tree to find .claude directory and validates installation
    based on self_install_mode configuration.

    Args:
        override_path: Optional path to use instead of auto-detection
        require_valid_config: False only for a command that needs nothing but
            the project root (``stop``, ``status``): a config that does not
            validate is then reported as a warning instead of ending the run.
            See :func:`_validate_installation`.

    Returns:
        Path to project root directory

    Raises:
        SystemExit if .claude directory not found or installation invalid
    """
    if override_path:
        override_path = override_path.resolve()
        if not (override_path / ".claude").is_dir():
            print(f"ERROR: No .claude directory at: {override_path}", file=sys.stderr)
            sys.exit(1)
        return _validate_installation(override_path, require_valid_config=require_valid_config)

    current = Path.cwd()

    while current != current.parent:
        claude_dir = current / ".claude"
        if claude_dir.is_dir():
            # Skip if this candidate is inside a .claude/hooks-daemon/ directory tree.
            # The daemon repo's own .claude/ (from self-install dogfooding) must not
            # be mistaken for the real project's .claude/ directory.
            if is_inside_daemon_directory(current):
                current = current.parent
                continue
            # A directory carrying its own config IS the project, so the search
            # stops here whether or not that config is valid. Walking on past a
            # broken one ran the daemon on an ENCLOSING repository's config and
            # reported that file's unrelated errors (Plan 00466 N24 review 2 P2).
            if (claude_dir / DaemonPath.CONFIG_FILE).is_file():
                return _validate_installation(current, require_valid_config=require_valid_config)
            # Validate installation based on config
            try:
                return _validate_installation(current, require_valid_config=require_valid_config)
            except SystemExit as exit_signal:
                log_and_continue(
                    logger,
                    exit_signal,
                    reason=f"an invalid installation at {current} is not the project, so the search moves to the parent directory; the final could-not-find error is raised if none validates",
                    level=logging.DEBUG,
                )
        current = current.parent

    print(
        "ERROR: Could not find .claude directory with valid hooks daemon installation\n"
        "You must run this command from the project root or any subdirectory.\n"
        f"Current directory: {Path.cwd()}",
        file=sys.stderr,
    )
    sys.exit(1)


def apply_global_project_root(args: argparse.Namespace) -> argparse.Namespace:
    """Let a pre-subcommand ``--project-root`` survive the subparser (Plan 00374).

    ``bin/hooks-daemon`` anchors every invocation by passing ``--project-root``
    BEFORE the subcommand, and refuses to run at all rather than let the CLI
    fall back to the working directory — "that would target whichever project
    you happen to be standing in". Twenty-five subparsers declare their own
    ``--project-root``, and argparse writes a subparser's defaults into the
    namespace whether or not the flag was supplied, so that ``None`` silently
    overwrote the anchor and the fallback happened anyway.

    Splitting the dest is what makes the two layers distinguishable at all: a
    subcommand-supplied value is now the only thing that can be sitting in
    ``project_root``, so "did the caller override the anchor?" has an answer.
    A subcommand value therefore still wins, which is the override the
    wrapper's own comment promises; the anchor is used only when nothing
    closer was named.
    """
    anchor = getattr(args, "global_project_root", None)
    if anchor is not None and getattr(args, "project_root", None) is None:
        args.project_root = anchor
    return args


def resolve_tree_root(args: argparse.Namespace) -> Path | None:
    """Resolve a project root for a command that needs a TREE, not an install.

    :func:`get_project_path` additionally insists on a git remote and a loadable
    config, and terminates the process when either is absent. That is right for
    a command that talks to a daemon, and wrong for one that only reads a
    directory: an operator who named a root explicitly has already answered the
    question that validation exists to ask.

    Args:
        args: Parsed CLI arguments, optionally carrying ``project_root``.

    Returns:
        The resolved root, or ``None`` when an explicit override is not a
        directory — the caller turns that into its own operational exit code,
        because the error message belongs with the command's contract.
    """
    override = getattr(args, "project_root", None)
    if override is None:
        return get_project_path(None)

    project_root = Path(override)
    if not project_root.is_dir():
        print(f"ERROR: Project root does not exist: {project_root}", file=sys.stderr)
        return None
    return project_root


_FIX_THE_CONFIG = "Fix the configuration file and try again."


def _validate_installation(project_root: Path, *, require_valid_config: bool = True) -> Path:
    """Validate hooks daemon installation at project root.

    Checks:
    1. No nested installation detected
    2. Not the hooks-daemon repo without self_install_mode
    3. .claude/hooks-daemon/ directory exists unless in self_install_mode

    A config that cannot be loaded and validated ends the run, unless
    ``require_valid_config`` is False. That is for ``stop`` and ``status``,
    which need only the project root: a newer release's config holds keys an
    older daemon's models forbid, and an older daemon that could not be
    stopped for that reason made every switch to the newer release fail.
    The failure is then printed as a WARNING and ``self_install_mode`` is
    read from the unvalidated YAML, when the YAML was read at all. When it
    was not (unparseable, or a git failure came first) the mode is unknown,
    and neither mode-dependent refusal below is made.

    Args:
        project_root: Path to project root with .claude directory
        require_valid_config: End the run on a config that does not validate.

    Returns:
        project_root if valid

    Raises:
        SystemExit: If installation is invalid
    """
    # Check for nested installation
    nested_error = check_for_nested_installation(project_root)
    if nested_error:
        print(f"ERROR: {nested_error}", file=sys.stderr)
        sys.exit(1)

    claude_dir = project_root / ".claude"
    config_file = claude_dir / "hooks-daemon.yaml"

    # Load config to check self_install_mode
    # FAIL FAST: Invalid config must be surfaced immediately
    # None: unknown, only ever for a command that needs nothing but the root.
    self_install: bool | None = False
    config_dict: dict[str, Any] | None = None
    if config_file.exists():
        try:
            # Initialize ProjectContext BEFORE config validation
            # (Config validation instantiates handlers which may use ProjectContext)
            if not ProjectContext._initialized:
                ProjectContext.initialize(config_file)

            config_dict = ConfigLoader.load(config_file)
            config = Config.model_validate(config_dict)
            self_install = config.daemon.self_install_mode
            _warn_on_refused_release_call(project_root, config_dict)
        except PydanticValidationError as e:
            # Format Pydantic errors with user-friendly messages
            from claude_code_hooks_daemon.config.validation_ux import format_validation_error

            friendly_msg = format_validation_error(e, config_dict)
            _report_config_failure(
                f"Invalid configuration in {config_file}:\n\n{friendly_msg}",
                _FIX_THE_CONFIG,
                require_valid_config=require_valid_config,
            )
            self_install = _unvalidated_self_install_mode(config_dict)
        except GitContextError as e:
            # A git failure is not a configuration error: no edit of the config fixes it.
            _report_config_failure(
                f"Git failure for project at {project_root}:\n\n{e}",
                "Check that the repository is readable by this git "
                "(run `git -C <project> status`) and that the installed git version "
                "supports the repository's format.",
                require_valid_config=require_valid_config,
            )
            self_install = _unvalidated_self_install_mode(config_dict)
        except Exception as e:
            _report_config_failure(
                f"Invalid configuration in {config_file}:\n\n{e}",
                _FIX_THE_CONFIG,
                require_valid_config=require_valid_config,
            )
            self_install = _unvalidated_self_install_mode(config_dict)

    if self_install is None:
        return project_root

    # Check if this is the hooks-daemon repo without self_install_mode
    if (project_root / ".git").exists() and is_hooks_daemon_repo(project_root):
        if not self_install:
            print(
                "ERROR: This is the hooks-daemon repository.\n"
                "To run the daemon for development, add to .claude/hooks-daemon.yaml:\n"
                "  daemon:\n"
                "    self_install_mode: true",
                file=sys.stderr,
            )
            sys.exit(1)

    # In normal install mode, verify hooks-daemon directory exists
    if not self_install:
        hooks_daemon_dir = claude_dir / "hooks-daemon"
        if not hooks_daemon_dir.is_dir():
            print(
                f"ERROR: hooks-daemon not installed at: {project_root}\n"
                f"Expected directory: {hooks_daemon_dir}\n"
                f"Hint: Run 'python3 install.py' or set 'self_install_mode: true' in config",
                file=sys.stderr,
            )
            sys.exit(1)

    return project_root


def _warn_on_refused_release_call(project_root: Path, config_dict: dict[str, Any]) -> None:
    """Print a WARNING when the release-call block is refused (Plan 00643).

    Never ends the run: a refused block keeps only the release route off, and
    every other command (``start`` above all) must still work.
    """
    _block, problem = read_release_call(project_root, config_dict)
    if problem is not None:
        print(
            f"WARNING: {problem}\nThe coordinator release route stays off until this is fixed.",
            file=sys.stderr,
        )


def _report_config_failure(problem: str, remedy: str, *, require_valid_config: bool) -> None:
    """Print why the config did not load: an ERROR that ends the run, or a WARNING.

    The WARNING is for a command that needs only the project root, which then
    goes on without the configuration.
    """
    if require_valid_config:
        # FAIL FAST: Config validation errors must abort with clear message
        print(f"ERROR: {problem}\n\n{remedy}", file=sys.stderr)
        sys.exit(1)
    print(
        f"WARNING: {problem}\n\n{remedy}\n"
        "This command needs only the project root, so it goes on without the configuration.",
        file=sys.stderr,
    )


def _unvalidated_self_install_mode(config_dict: dict[str, Any] | None) -> bool | None:
    """``daemon.self_install_mode`` from YAML that did not validate.

    False when the YAML was read and does not set it; None when no YAML was read.
    """
    if not isinstance(config_dict, dict):
        return None
    daemon = config_dict.get("daemon")
    return isinstance(daemon, dict) and daemon.get("self_install_mode") is True


def send_daemon_request(
    socket_path: Path,
    request: dict[str, Any],
    timeout: int = 5,
) -> dict[str, Any] | None:
    """Send a request to the daemon and get response.

    Args:
        socket_path: Path to Unix socket
        request: Request dictionary to send
        timeout: Timeout in seconds

    Returns:
        Response dictionary or None if failed
    """
    try:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        sock.connect(str(socket_path))

        # Send request
        request_json = json.dumps(request) + "\n"
        sock.sendall(request_json.encode("utf-8"))
        sock.shutdown(socket.SHUT_WR)

        # Read response
        response = b""
        while True:
            chunk = sock.recv(4096)
            if not chunk:
                break
            response += chunk

        sock.close()
        return cast("dict[str, Any]", json.loads(response.decode("utf-8")))

    except Exception as exc:
        log_and_continue(
            logger,
            exc,
            reason=(
                "Failed to communicate with daemon; the documented contract of "
                "send_daemon_request is None on any transport failure, and every caller "
                "reports a missing response itself"
            ),
            level=logging.ERROR,
        )
        return None


def _resolve_pid_path(args: argparse.Namespace, project_path: Path) -> Path:
    """Resolve PID file path with CLI flag override support.

    Precedence: CLI flag > auto-discovery (env vars honored by get_pid_path).

    Args:
        args: Parsed command-line arguments
        project_path: Project root directory

    Returns:
        Resolved PID file path
    """
    if hasattr(args, "pid_file") and args.pid_file is not None:
        return daemon_paths.fit_pid_path(project_path, args.pid_file)
    return get_pid_path(project_path)


def _resolve_socket_path(args: argparse.Namespace, project_path: Path) -> Path:
    """Resolve socket path with CLI flag override support.

    Precedence: CLI flag > auto-discovery (env vars honored by get_socket_path).

    Args:
        args: Parsed command-line arguments
        project_path: Project root directory

    Returns:
        Resolved socket path
    """
    if hasattr(args, "socket") and args.socket is not None:
        return daemon_paths.fit_socket_path(project_path, args.socket)
    return get_socket_path(project_path)


# Plan 00187: split-brain drift warning. A stale, git-tracked
# ``.claude/hooks-daemon.env`` can pin a non-canonical socket name as an AF_UNIX
# length-limit workaround. ``init.sh`` sources that env and binds/looks-up that
# name; the management CLI, invoked without the env, computes the deterministic
# hash name and would report NOT RUNNING even though a daemon is live. This
# message is emitted when the CLI adopts the daemon's own discovery-file socket
# because it differs from the computed one.
_SPLIT_BRAIN_WARNING_TEMPLATE = (
    "WARNING: daemon socket mismatch (split-brain).\n"
    "  A live daemon is serving on:  {discovered}\n"
    "  but this CLI computes:        {computed}\n"
    "  Reporting on the live daemon (discovered via the socket-path file the\n"
    "  daemon publishes at startup). This usually means a stale\n"
    "  CLAUDE_HOOKS_SOCKET_PATH override in .claude/hooks-daemon.env pins a\n"
    "  non-canonical socket name. Update that override to the computed path\n"
    "  above (or remove it) so the hook forwarders and the management CLI agree."
)


def _resolve_effective_daemon(
    args: argparse.Namespace, project_path: Path
) -> tuple[Path, Path, str | None]:
    """Resolve the socket/PID paths of the daemon that is ACTUALLY running.

    Mirrors ``init.sh``'s discovery-file fallback (both consult the same
    ``daemon{suffix}.socket-path`` file the daemon publishes at startup) so the
    Python management CLI agrees with the hook forwarders when a stale
    ``hooks-daemon.env`` override pins a non-canonical socket name (Plan 00187).

    Resolution order:

    1. An explicit ``--socket`` flag or a set ``CLAUDE_HOOKS_SOCKET_PATH`` env is
       honoured verbatim — never second-guessed (mirrors ``init.sh``'s guard).
    2. Otherwise, if the computed PID path already names a live daemon, use the
       computed paths.
    3. Otherwise, consult the socket discovery file. If it names a DIFFERENT
       socket whose sibling PID file is a live daemon, adopt that socket/PID and
       return a split-brain drift warning. A stale (dead-daemon) or same-path
       discovery file is ignored.

    Returns:
        ``(socket_path, pid_path, drift_warning)`` — ``drift_warning`` is None
        unless a split-brain was detected and the discovered daemon adopted.
    """
    socket_path = _resolve_socket_path(args, project_path)
    pid_path = _resolve_pid_path(args, project_path)

    # An explicit override (flag or env) pins the target — respect it verbatim.
    # A foreign override ``get_socket_path`` discarded is not an override.
    explicit = (getattr(args, "socket", None) is not None) or bool(
        daemon_paths.usable_env_override("CLAUDE_HOOKS_SOCKET_PATH")
    )
    if explicit:
        return socket_path, pid_path, None

    # Computed path already has a live daemon — nothing to reconcile.
    if read_pid_file(str(pid_path), verify_daemon=True) is not None:
        return socket_path, pid_path, None

    discovered_socket = read_socket_discovery_file(project_path)
    if discovered_socket is None or discovered_socket == socket_path:
        return socket_path, pid_path, None

    # The daemon publishes only its socket path; its PID file is the sibling.
    discovered_pid = discovered_socket.with_suffix(".pid")
    if read_pid_file(str(discovered_pid), verify_daemon=True) is None:
        # Stale discovery file (its daemon is dead) — do not adopt.
        return socket_path, pid_path, None

    warning = _SPLIT_BRAIN_WARNING_TEMPLATE.format(
        discovered=discovered_socket, computed=socket_path
    )
    return discovered_socket, discovered_pid, warning


def _reap_stale_runtime_files(project_path: Path, config: Config) -> None:
    """Age-out stale daemon + per-session runtime files (Plan 00181 Task 4.1).

    Runs on EVERY start attempt — including the Plan 00127 reuse path, which
    returns before the fork — so orphaned files are reaped even when a healthy
    incumbent is reused. Age-based and scoped to THIS project's untracked dir: a
    live incumbent's freshly-touched files are never removed and other projects
    are untouched. Never touches the socket (that stays on the fork path only).
    """
    stale_days = config.daemon.stale_file_days
    # Stale daemon runtime files from dead containers (age-based, not hostname-based).
    stale_daemon = cleanup_stale_daemon_files(project_path, max_age_days=stale_days)
    # Per-session runtime subdirs (thread-registry/, context-sidecar/,
    # payload-capture/) whose writers never delete their own dead-session files.
    stale_sessions = cleanup_stale_session_dirs(
        project_path,
        max_age_days=stale_days,
        ledger_max_age_days=config.daemon.spend_ledger_retention_days,
    )
    stale_total = stale_daemon + stale_sessions
    write_cleanup_status(project_path, stale_total)
    if stale_total > 0:
        _say_before_fork(f"Cleaned up {stale_total} stale file(s) older than {stale_days} days")

    # Plan 00517 Task 4.3: other hosts' dead per-host runtime sets (a container
    # restart leaves its predecessor's behind). A set goes only when every socket
    # in it refuses a connection and its pid is not a live daemon, so a host
    # sharing this checkout is never touched. Fail-open, like the venv cleanup.
    try:
        dead_files = sweep_dead_runtime_sets(project_path)
    except Exception as exc:
        log_and_continue(
            logger,
            exc,
            reason="a dead-runtime-set sweep that fails is retried by the next start, and a start must not depend on it",
            level=logging.ERROR,
        )
    else:
        if dead_files:
            _say_before_fork(f"Removed {len(dead_files)} file(s) of dead per-host runtime sets")

    # Plan 00517 Task 4.1: venvs (~187 MB each, the biggest disk offender) PROVEN
    # stale by the one staleness rule are removed on every start, restart and
    # provision. Fail-open: a cleanup error never stops a start. A venv the code
    # cannot prove stale is never removed here; the SessionStart advisory
    # surfaces it with evidence.
    # Anything the cleanup could not remove is still reported, with the guarded
    # `prune-venvs` command; the report is inside the same fail-open path.
    try:
        for removed_venv in _cleanup_proven_stale_venvs(project_path):
            _say_before_fork(f"Removed stale venv: {removed_venv}")
        venv_advisory = _stale_venv_advisory(project_path)
        if venv_advisory is not None:
            _say_before_fork(venv_advisory)
    except Exception as exc:
        log_and_continue(
            logger,
            exc,
            reason="a venv cleanup or report that fails (an OS error, the build lock held) is retried by the next start, and a start must not depend on it",
            level=logging.ERROR,
        )


def _detach_from_a_closed_reader(stream: TextIO) -> None:
    """Point ``stream`` at /dev/null, its reader having gone, and drop what it held.

    A launcher outlives the hook that ran it while it waits on the launch
    lock, and so its pipe's reader (review 9, DR-5). What it prints then is
    read by nobody; the start it makes must not end on that.
    """
    devnull = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(devnull, stream.fileno())
    finally:
        os.close(devnull)
    stream.flush()


def _say_before_fork(text: str) -> None:
    """Print ``text`` on stdout, which the start does not depend on being read."""
    try:
        print(text)
    except BrokenPipeError:
        _detach_from_a_closed_reader(sys.stdout)


def _flush_before_fork() -> None:
    """Flush stdout and stderr, so neither fork inherits and re-emits their buffers.

    A reader that has gone is detached from, not raised on (review 9,
    DR-5): a retried launcher still starts its daemon.
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except BrokenPipeError:
            _detach_from_a_closed_reader(stream)


def _start_memory_profile(project_path: Path) -> "TracemallocProfiler | None":
    """Start the opt-in tracemalloc profile (Plan 00648); a bad setting is logged, not fatal.

    Returns the running profiler, which the caller finishes at shutdown, or None.
    """
    from claude_code_hooks_daemon.daemon import tracemalloc_profile

    profiler: TracemallocProfiler | None = None
    try:
        profiler = tracemalloc_profile.start_if_enabled(project_path, os.environ)
    except ValueError as exc:
        log_and_continue(
            logger,
            exc,
            reason="the tracemalloc profile is a diagnostic: a mistyped setting is reported loudly and the daemon starts without it",
            level=logging.ERROR,
        )
    return profiler


def cmd_start(args: argparse.Namespace) -> int:
    """Start daemon in background.

    Args:
        args: Command-line arguments

    Returns:
        0 if daemon started successfully, 1 otherwise
    """
    project_path = get_project_path(getattr(args, "project_root", None))
    # Resolved before the fork: the daemon child's stderr is /dev/null, so a
    # path with no safe place to live is reported here, where the hook reads it.
    try:
        socket_path = _resolve_socket_path(args, project_path)
        pid_path = _resolve_pid_path(args, project_path)
    except daemon_paths.UnsafeRuntimeDirError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    # Load config for enforcement check
    config_path = project_path / ".claude" / "hooks-daemon.yaml"
    try:
        config = Config.load(config_path)
    except FileNotFoundError:
        config = Config()  # Use defaults if no config file

    # Plan 00181 Task 4.1: reap stale runtime files BEFORE the reuse gate so the
    # common shared-daemon reuse path (which returns below without forking) still
    # cleans up. Age-based and scoped to this project's untracked dir, so a live
    # incumbent's freshly-touched files are never removed. Never touches the
    # socket (that stays on the fork path only).
    _reap_stale_runtime_files(project_path, config)

    # One start at a time (Plan 00466 lifecycle round 8b, N232): a hook
    # retried while a daemon is still initialising finds no PID file, and its
    # start stopped that daemon (enforcement, in a container) or ran a second
    # one. A start under way is waited on here instead; only one that has
    # ended or died leaves the lock free. The lock is the project's, whatever
    # socket this start uses, as enforcement's targets are (review 9, DR-4).
    lock_path = launch_lock_path(project_path)
    try:
        launch = LaunchLock.take(lock_path, Timeout.DAEMON_START_BUDGET_SEC)
    except StartLockTimeout:
        print(
            f"ERROR: another start of this project's daemon was still under way after "
            f"{Timeout.DAEMON_START_BUDGET_SEC:g}s (it holds {lock_path}); "
            "not launching a second one. 'stop' ends a start that never finishes.",
            file=sys.stderr,
        )
        return 1
    except OSError as exc:
        print(f"ERROR: cannot take the launch lock ({exc}); not starting", file=sys.stderr)
        return 1
    try:
        return _start_under_launch_lock(
            project_path,
            socket_path,
            pid_path,
            config,
            launch,
            logical_root=getattr(args, "caller_logical_root", None),
        )
    finally:
        launch.close()


def _live_daemon_at_discovered_socket(project_path: Path, socket_path: Path) -> int | None:
    """PID of a live daemon of this project serving a socket other than ``socket_path``.

    Uses :func:`enforcement.live_discovered_daemon`, the same predicate
    enforcement spares by. Prints a loud split-brain warning to stderr when
    such a daemon is found: killing a healthy daemon is never right (Plan 00647).
    """
    found = live_discovered_daemon(project_path, socket_path)
    if found is None:
        return None
    discovered_socket, live_pid = found
    print(
        "WARNING: a healthy daemon of this project is already serving on "
        f"{discovered_socket} (PID {live_pid}), but this start computed "
        f"{socket_path}. Reusing it; NOT starting a second daemon and NOT "
        "stopping it. A stale CLAUDE_HOOKS_SOCKET_PATH / CLAUDE_HOOKS_PID_PATH "
        "override (e.g. from .claude/hooks-daemon.env) is the likely cause: "
        "remove it.",
        file=sys.stderr,
    )
    return live_pid


def _start_under_launch_lock(
    project_path: Path,
    socket_path: Path,
    pid_path: Path,
    config: Config,
    launch: LaunchLock,
    *,
    logical_root: str | None,
) -> int:
    """``cmd_start`` once it holds ``launch``, which the daemon it forks inherits.

    ``logical_root`` is the caller's unresolved spelling of ``project_path``,
    by which single-daemon enforcement finds a daemon an older version
    started through a link (review 10, R10-2).

    Returns:
        0 if daemon started successfully, 1 otherwise
    """
    # REUSE gate (Plan 00127, Decision 1): if a LIVE, HEALTHY same-root daemon
    # already owns our socket, reuse it — return 0 and leave the incumbent
    # untouched. This runs FIRST, before enforce_single_daemon, so a healthy
    # shared daemon is never killed. A THREE-STATE probe is used (not a boolean):
    # collapsing INDETERMINATE (timeout against a busy-but-live daemon, or a
    # transient fd-exhaustion OSError in THIS process) to "not live" would make
    # the parent unlink a live incumbent's socket downstream (re-review Finding).
    pid = read_pid_file(str(pid_path))
    liveness = _socket_liveness_sync(Path(socket_path))
    socket_live = liveness is _SocketLiveness.LIVE
    socket_indeterminate = liveness is _SocketLiveness.INDETERMINATE

    # Reuse a healthy incumbent (LIVE) or a healthy-but-busy one (INDETERMINATE
    # with a live PID): in both cases a daemon owns the socket and must not be
    # disturbed. Requires the live PID so a leftover socket inode cannot be
    # mistaken for a healthy incumbent.
    if pid is not None and (socket_live or socket_indeterminate):
        print(f"Daemon already running (PID: {pid})")
        return 0

    # Degenerate contention: a LIVE socket whose owner is not our PID file
    # (foreign listener / no matching alive PID). Do NOT unlink a live socket —
    # fail fast per Decision 1's unhealthy/contended safety net.
    if socket_live:
        print(
            "ERROR: A live daemon owns the socket but is not ours "
            f"(socket: {socket_path}); refusing to steal it",
            file=sys.stderr,
        )
        return 1

    # INDETERMINATE with no live PID: the socket cannot be PROVEN dead (a dead
    # daemon leaves a ConnectionRefused = NOT_LIVE socket, not an indeterminate
    # one), so unlinking it risks stealing a live socket. Fail fast rather than
    # steal; a genuinely stale socket file can be removed manually.
    if socket_indeterminate:
        print(
            "ERROR: socket exists but its liveness is indeterminate and no live "
            f"PID is recorded (socket: {socket_path}); refusing to unlink a "
            "possibly-live socket. Retry, or remove the stale socket file if no "
            "daemon is running.",
            file=sys.stderr,
        )
        return 1

    # Plan 00647: a healthy daemon of this project serving the socket it published
    # (discovery file) is reused even when this start computed a different path
    # (a stale override). Enforcement would otherwise kill it.
    discovered_pid = _live_daemon_at_discovered_socket(project_path, Path(socket_path))
    if discovered_pid is not None:
        return 0

    # No live incumbent on our socket — now enforce single daemon (if enabled).
    # (Runs AFTER the reuse gate so a healthy shared daemon is never killed.)
    enforce_single_daemon(
        config=config,
        pid_path=pid_path,
        project_root=project_path,
        socket_path=Path(socket_path),
        logical_root=logical_root,
    )

    # Stale-socket cleanup is DELIBERATELY NOT done here (Plan 00127, Finding 3).
    # The liveness probe above was taken BEFORE the start lock is held; a peer
    # that binds its socket in the probe->fork window would have its LIVE socket
    # unlinked if we cleaned up here, violating "a LIVE socket is NEVER
    # unlinked". The child daemon re-probes and unlinks the socket ONLY on a
    # DEFINITIVE NOT_LIVE outcome inside the flock-protected critical section
    # (server._reuse_or_clear_socket), which is the single race-safe place to
    # do it. Removing this unconditional parent unlink closes that window.
    #
    # (Stale-file reaping — daemon files + per-session runtime dirs — already ran
    # above via _reap_stale_runtime_files, before the reuse gate, so it covers
    # the reuse path too. Plan 00181 Task 4.1.)

    # Flush BEFORE forking. fork() copies the process's unflushed stdio buffer,
    # so the first child inherits everything printed so far and re-emits it when
    # it exits — every prior line appears TWICE. Only reproduces when stdout is
    # block-buffered (redirected to a file or pipe), so it is invisible at an
    # interactive terminal and corrupts exactly the captured output that tooling
    # parses. `restart` showed "Sent SIGTERM (PID: N) / Daemon stopped" twice
    # with the same pid, reading as two daemons killed.
    _flush_before_fork()

    # Daemonise process (fork and detach from terminal). The daemon reports
    # its progress through this pipe, and holds its write end for its whole
    # life (Plan 00466 N202).
    displaced = pid
    progress_read, progress_write = os.pipe()
    try:
        # First fork
        pid = os.fork()
    except OSError as e:
        os.close(progress_read)
        os.close(progress_write)
        print(f"ERROR: Fork failed: {e}", file=sys.stderr)
        return 1
    if pid > 0:
        # Parent process - wait on the daemon's own progress (startup time
        # is variable on slow hosts: imports + config load + handler init),
        # never on a fixed budget. The launch lock stays with the daemon.
        launch.close()
        os.close(progress_write)
        try:
            started = _await_started_daemon(
                Path(pid_path),
                Path(socket_path),
                project_path,
                displaced,
                _StartProgress(progress_read),
            )
        finally:
            os.close(progress_read)
        if started.pid is not None:
            print(f"Daemon started successfully (PID: {started.pid})")
            print(f"Socket: {socket_path}")
            print("Logs: in-memory (query with 'logs' command)")
            return 0
        print(f"ERROR: Daemon not proven started: {started.failure}", file=sys.stderr)
        return 1

    # First child - decouple from parent environment
    os.close(progress_read)
    os.chdir("/")
    os.setsid()
    # Plan 00239: NOT the textbook umask(0). Clearing the mask is only safe for a
    # daemon that passes an explicit mode to every create, and this one does so at
    # exactly one of 98 sites — so umask(0) shipped a world-writable verdict log,
    # payload-capture/ and PID file. See constants/permissions.py for why the mask
    # is 0o077 rather than the group-preserving 0o007.
    os.umask(FileMode.DAEMON_UMASK)

    # Second fork
    try:
        pid = os.fork()
        if pid > 0:
            # Exit first child
            sys.exit(0)
    except OSError as e:
        print(f"ERROR: Second fork failed: {e}", file=sys.stderr)
        sys.exit(1)

    # Second child - this becomes the daemon process. It names itself to the
    # waiting parent first, and never closes the pipe: its end of file is
    # the parent's news that the daemon has exited.
    reporter = _StartReporter(progress_write)
    reporter.report(f"{os.getpid()}\n".encode())
    launch.name_holder()

    # Redirect stdin to /dev/null
    sys.stdin.close()

    # Redirect stdout AND stderr to /dev/null
    # CRITICAL: Both must be redirected. If stderr is kept open, any caller using
    # $() command substitution with 2>&1 (e.g. start_daemon_safe in daemon_control.sh)
    # will block forever because the pipe stays open as long as the daemon runs.
    # The in-memory log system (MemoryLogHandler) captures all errors — stderr is
    # not needed for a properly daemonized background process.
    devnull_fd = os.open(os.devnull, os.O_WRONLY)
    os.dup2(devnull_fd, sys.stdout.fileno())
    os.dup2(devnull_fd, sys.stderr.fileno())
    os.close(devnull_fd)

    # Now run the daemon server
    from claude_code_hooks_daemon.daemon.server import HooksDaemon

    # Load configuration
    config = Config.find_and_load(project_path)
    reporter.report(_START_STEP)

    # Create and fully initialise the daemon controller. Initialising also
    # regenerates the CLAUDE.md <hooksdaemon> block (via the injector). Shared
    # single source of truth with cmd_regenerate_docs.
    # The CLAUDE.md regeneration, asset syncs and index pre-warm wait until the
    # daemon is serving (Plan 00495 Task 2.5): none changes how a request is judged.
    controller = _build_initialised_controller(
        config, project_path, defer_nonessential_startup=True
    )
    reporter.report(_START_STEP)

    # Get the daemon config with proper paths
    daemon_config = config.daemon

    # Ensure paths are set (use getters if not set)
    # Through the getters even when configured: they fit a configured path to
    # the AF_UNIX limit as every other caller's is (Plan 00628).
    daemon_socket = str(daemon_config.get_socket_path(project_path))
    daemon_config.socket_path = daemon_socket
    daemon_config.pid_file_path = str(daemon_config.get_pid_file_path(project_path))

    # The socket discovery file tells bash hook forwarders (init.sh) where the
    # daemon listens when that differs from the default (the AF_UNIX length
    # fallback). It is SHARED by every start of this project's daemon, so it is
    # written only once THIS process has bound its socket (the `serving`
    # callback), and removed only by the process that wrote it (Plan 00628;
    # Plan 00127 Finding 2). A start whose bind fails, or that loses the reuse
    # race, never touches a live incumbent's file.
    from claude_code_hooks_daemon.daemon.paths import (
        cleanup_socket_discovery_file,
        write_socket_discovery_file,
    )

    published: list[bool] = []

    def _serving() -> None:
        write_socket_discovery_file(project_path, daemon_socket)
        published.append(True)
        launch.release()

    def _release_discovery() -> None:
        # At shutdown START, before the socket path is unlinked: a successor
        # writes the same file (the same socket path under the AF_UNIX
        # fallback) only after it binds, so removing it any later could delete
        # the successor's. A path comparison cannot tell the two apart.
        if published:
            published.clear()
            cleanup_socket_discovery_file(project_path)

    daemon = HooksDaemon(
        daemon_config,
        controller,
        start_lock_waiting=reporter.start_lock_waiting,
        serving=_serving,
        runtime_paths_released=_release_discovery,
        deferred_startup=controller.take_deferred_startup(),
        untracked_dir=_daemon_untracked_dir(project_path),
    )

    memory_profile = _start_memory_profile(project_path)

    try:
        asyncio.run(daemon.start())
    except DaemonAlreadyRunningError as e:
        # A live incumbent won the race. This is a benign REUSE, NOT a crash —
        # the winning daemon already wrote the PID file the parent polls for, so
        # overall start is a clean exit 0 with exactly one daemon.
        print(
            f"Daemon already running on {daemon_config.socket_path}; reusing existing instance: {e}"
        )
        sys.exit(0)
    except Exception as e:
        # A crash, before the bind (nothing published) or after it.
        print(f"ERROR: Daemon crashed: {e}", file=sys.stderr)
        import traceback

        traceback.print_exc()
        sys.exit(1)
    finally:
        if memory_profile is not None:
            memory_profile.finish()
        launch.release()
        # Only a daemon that never reached shutdown (a crash): a shutdown has
        # already released the file at its start, and may since have lost it
        # to a successor.
        _release_discovery()

    sys.exit(0)


def _release_stopped_daemon_files(pid: int, pid_path: Path, socket_path: Path) -> None:
    """Remove a stopped daemon's PID file and socket, but nothing a successor owns.

    A daemon started while this one was stopping (a concurrent hook's
    ``ensure_daemon``) writes its own pid and binds its own socket at the
    same paths (Plan 00466 round 2, S2). The PID file goes only while it
    still holds ``pid``; the socket only on a DEFINITIVE not-live probe.

    Both happen under the start lock a successor holds across its own probe,
    PID write, unlink and bind (round 3, m-B): outside it, a probe landing
    between the successor's unlink and bind finds no socket and then removes
    the one just bound. A lock still held when the wait runs out means a
    start is part-way through these paths, so neither is touched.
    """
    try:
        with hold_start_lock(Path(socket_path), Timeout.FILE_LOCK):
            cleanup_pid_file(str(pid_path), pid)
            if _socket_liveness_sync(Path(socket_path)) is _SocketLiveness.NOT_LIVE:
                cleanup_socket(str(socket_path))
            else:
                logger.info("Socket %s is not provably dead; leaving it", socket_path)
    except StartLockTimeout as exc:
        print(
            f"WARNING: a daemon start holds {exc}; leaving the PID file {pid_path} "
            f"and socket {socket_path} in place",
            file=sys.stderr,
        )
    except OSError as exc:
        # Fail closed (round 4, Sh-C): without the lock, a start may be
        # part-way through these paths, so neither is touched.
        print(
            f"WARNING: cannot open the start lock ({exc}); leaving the PID file "
            f"{pid_path} and socket {socket_path} in place",
            file=sys.stderr,
        )


def _serves_this_project(pid: int, project_root: Path) -> bool:
    """True when ``pid`` is this user's and its command line, or the socket
    it listens on, proves it serves ``project_root``.

    A command line is anyone's to write, so it counts only for a process
    this user owns (round 5, P4-2; round 6, P5-1): another user's process
    naming this project in its arguments proves nothing.
    """
    if not is_this_users_process(pid):
        return False
    proof = daemon_process_project_root(pid)
    return proof.root is not None and root_names_project(proof.root, project_root)


def _socket_answers_for_project(socket_path: Path, project_root: Path) -> DaemonIdentity | None:
    """The identity the daemon on ``socket_path`` answers with, when it
    serves ``project_root``; else None (round 6, Sh-2)."""
    identity = daemon_socket_identity(socket_path)
    if isinstance(identity, NoDaemonIdentity):
        logger.debug("No daemon identity on %s: %s", socket_path, identity.reason)
        return None
    if os.path.realpath(identity.project_root) != os.path.realpath(project_root):
        return None
    return identity


def pid_is_this_projects_daemon(pid: int, socket_path: Path, project_root: Path) -> bool:
    """Liveness for a live pid ``init.sh`` could not prove (Plan 00466 N139-A, Sh-D).

    A live process is not proof of this daemon. It is, for ``init.sh``'s
    ``is_daemon_running``, when the socket answers as this project's daemon,
    or when the pid is proven to serve this project.
    """
    if _socket_answers_for_project(socket_path, project_root) is not None:
        return True
    return _serves_this_project(pid, project_root)


#: What a starting daemon writes to the start pipe as it finishes a step.
_START_STEP: Final = b"."

#: What it writes before it waits on the start lock another start holds;
#: the next step byte ends the wait (review 8, R8-2).
_START_LOCK_WAIT: Final = b"w"

#: Largest read from the start pipe at once.
_START_PIPE_READ_BYTES: Final = 4096


class _StartReporter:
    """The starting daemon's end of the start pipe (Plan 00466 N202)."""

    def __init__(self, write_fd: int) -> None:
        self._fd: int | None = write_fd

    def report(self, message: bytes) -> None:
        """Tell the waiting parent, while there is one, that startup advanced."""
        if self._fd is None:
            return
        try:
            os.write(self._fd, message)
        except BrokenPipeError:
            # The parent stopped waiting, so nobody reads further progress.
            os.close(self._fd)
            self._fd = None

    def start_lock_waiting(self, waiting: bool) -> None:
        """Say the daemon waits on another start's lock, or has it now."""
        self.report(_START_LOCK_WAIT if waiting else _START_STEP)


class _StartProgress:
    """What the daemon ``cmd_start`` launched reports through the start pipe.

    The daemon writes its pid, then a byte as it finishes each startup step,
    and holds the write end for its whole life, so end of file means it has
    exited. A byte, or CPU time it has spent since the last look, is progress:
    under load a single step can outlast any fixed budget. A wait on the start
    lock another start holds spends neither, so the daemon says when it
    begins one (``waiting_on_lock``).
    """

    def __init__(self, read_fd: int) -> None:
        os.set_blocking(read_fd, False)
        self._fd = read_fd
        self._announcement = b""
        self._daemon: psutil.Process | None = None
        self._cpu_seconds = 0.0
        self.exited = False
        self.waiting_on_lock = False

    @property
    def launched_pid(self) -> int | None:
        """The pid the daemon named itself by, once it has."""
        return None if self._daemon is None else self._daemon.pid

    def advanced(self) -> bool:
        """Read everything reported since the last call; True when startup advanced."""
        reported = self._drain()
        return self._spent_cpu() or reported

    def _drain(self) -> bool:
        reported = False
        while not self.exited:
            try:
                chunk = os.read(self._fd, _START_PIPE_READ_BYTES)
            except BlockingIOError:
                break
            if not chunk:
                self.exited = True
                break
            reported = True
            self._note_lock_wait(chunk)
            if self._daemon is None:
                self._take_announcement(chunk)
        return reported

    def _note_lock_wait(self, chunk: bytes) -> None:
        """The last step or lock-wait byte says which the daemon is in.

        Neither byte can occur in the pid announcement, which is digits.
        """
        last = max(chunk.rfind(_START_STEP), chunk.rfind(_START_LOCK_WAIT))
        if last >= 0:
            self.waiting_on_lock = chunk[last : last + 1] == _START_LOCK_WAIT

    def _take_announcement(self, chunk: bytes) -> None:
        """Hold a handle on the pid the daemon named, read only for its CPU time."""
        self._announcement += chunk
        line, newline, _ = self._announcement.partition(b"\n")
        if not newline:
            return
        pid = parse_pid_text(line.decode("ascii", errors="replace"))
        if pid is None:
            logger.warning("The starting daemon named no pid: %r", line)
            return
        try:
            self._daemon = psutil.Process(pid)
        except psutil.NoSuchProcess:
            logger.info("The starting daemon named PID %d, which has already exited", pid)
            self.exited = True

    def _spent_cpu(self) -> bool:
        if self._daemon is None:
            return False
        try:
            times = self._daemon.cpu_times()
        except psutil.NoSuchProcess:
            self.exited = True
            return False
        except psutil.AccessDenied as exc:
            log_and_continue(
                logger,
                exc,
                reason=(
                    "Cannot read the starting daemon's CPU time; no CPU progress is "
                    "reported, which the start wait treats as 'not yet spending CPU'"
                ),
                level=logging.DEBUG,
            )
            return False
        spent = times.user + times.system + times.children_user + times.children_system
        if spent <= self._cpu_seconds:
            return False
        self._cpu_seconds = spent
        return True


@dataclass(frozen=True)
class _StartWait:
    """The proven pid of the daemon ``cmd_start`` launched, or why there is none."""

    pid: int | None
    failure: str | None = None


def _pid_file_state(
    pid_path: Path, daemon_pid: int | None, displaced: int | None, progress: _StartProgress
) -> str:
    """What the PID file showed when the wait ended, for its message.

    ``daemon_pid`` is its pid while that runs. One that does not run was
    still written (review 8, R8-2): a daemon that wrote its PID file and
    crashed created one. A daemon that has exited has no proof pending.
    """
    if daemon_pid is None:
        read = read_pid_file_text(pid_path)
        if read.unreadable is not None:
            return f"the PID file cannot be read ({read.unreadable})"
        recorded = None if read.text is None else parse_pid_text(read.text)
        if recorded is None:
            return "no PID file created"
        return f"the PID file names PID {recorded}, which is not running"
    if daemon_pid == displaced:
        return f"the PID file still names PID {displaced}, from before this start"
    if progress.exited:
        if daemon_pid == progress.launched_pid:
            return f"the PID file names PID {daemon_pid}, the daemon that exited"
        return f"the PID file names PID {daemon_pid}, not the daemon this start launched"
    return f"the PID file names PID {daemon_pid}; the proof that it serves this project is pending"


def _await_started_daemon(
    pid_path: Path,
    socket_path: Path,
    project_path: Path,
    displaced: int | None,
    progress: _StartProgress,
) -> _StartWait:
    """The pid of the daemon ``cmd_start`` launched, once proven.

    A PID file still naming ``displaced``, the live pid it held before the
    fork, proves nothing about this start (round 5): a stale file of a pid
    since reused, or another user's, was reported as the started daemon.
    A new pid counts once the socket answers as it, or it is proven to serve
    this project.

    It waits while the daemon is alive and advancing (N202): it gives up
    when the daemon exits, when it has made no progress for the stall
    window, and in any case at the budget. Both are wall-clock time (round
    6, R5-1): a probe can take its whole timeout, so a tick count is no
    bound. The last probe may overrun them by one probe. A wait on another
    start's lock is no stall: that start is making the progress, and the
    budget still ends the wait (review 8, R8-2).
    """
    started = last_progress = time.monotonic()
    last_read: int | None = None
    while True:
        time.sleep(Timeout.DAEMON_PID_POLL_INTERVAL_SEC)
        advanced = progress.advanced() or progress.waiting_on_lock
        daemon_pid = read_pid_file(str(pid_path))
        if daemon_pid != last_read:
            last_read, advanced = daemon_pid, True
        if daemon_pid is not None and daemon_pid != displaced:
            identity = _socket_answers_for_project(socket_path, project_path)
            if (identity is not None and identity.pid == daemon_pid) or _serves_this_project(
                daemon_pid, project_path
            ):
                return _StartWait(pid=daemon_pid)
        now = time.monotonic()
        if advanced:
            last_progress = now
        if progress.exited:
            state = _pid_file_state(pid_path, daemon_pid, displaced, progress)
            return _StartWait(pid=None, failure=f"the daemon exited while starting ({state})")
        if now - last_progress >= Timeout.DAEMON_START_STALL_SEC:
            state = _pid_file_state(pid_path, daemon_pid, displaced, progress)
            return _StartWait(
                pid=None,
                failure=f"the daemon made no progress for "
                f"{Timeout.DAEMON_START_STALL_SEC:g}s ({state})",
            )
        if now - started >= Timeout.DAEMON_START_BUDGET_SEC:
            state = _pid_file_state(pid_path, daemon_pid, displaced, progress)
            if progress.waiting_on_lock:
                state = f"it is waiting on the start lock another start holds; {state}"
            return _StartWait(
                pid=None,
                failure=f"the daemon was still starting after "
                f"{Timeout.DAEMON_START_BUDGET_SEC:g}s ({state})",
            )


def _starting_process(starting: StartUnderWay) -> int | None:
    """The process to stop for a start under way, printing which; None if none is known.

    The daemon it named, or before that the launcher the kernel's lock
    table shows holding the lock (review 9, DR-5): a launcher that hangs
    before its fork holds every later start off and names nothing.
    """
    if starting.pid is not None:
        print(f"Stopping the daemon still starting (PID {starting.pid})")
        return starting.pid
    if starting.holder is not None:
        print(f"Stopping the start still under way (launcher PID {starting.holder})")
        return starting.holder
    print(
        "ERROR: a start is under way, but it has named no daemon and the process "
        "holding its launch lock cannot be identified; nothing was signalled. Retry.",
        file=sys.stderr,
    )
    return None


def cmd_stop(args: argparse.Namespace) -> int:
    """Stop running daemon.

    Args:
        args: Command-line arguments

    Returns:
        0 if daemon stopped successfully, 1 otherwise
    """
    # Only the root is needed: an older daemon must stop on a newer config.
    project_path = get_project_path(getattr(args, "project_root", None), require_valid_config=False)
    pid_path = _resolve_pid_path(args, project_path)
    socket_path = _resolve_socket_path(args, project_path)

    record = read_pid_record(str(pid_path), verify_daemon=True)
    from_a_start = record is None
    if record is not None:
        pid, recorded_at = record.pid, record.written_at
    else:
        # A daemon still starting has no PID file yet, and holds every later
        # start of this project off (round 8b), so one that never finishes
        # is stopped here. A lock that cannot be read leaves unknown whether
        # one is under way, which is not "not running".
        try:
            starting = start_under_way(launch_lock_path(project_path))
        except OSError as exc:
            print(
                f"ERROR: cannot read the launch lock ({exc}), so a daemon still "
                "starting cannot be seen; nothing was stopped",
                file=sys.stderr,
            )
            return 1
        if starting is None:
            print("Daemon not running")
            return 0
        starting_pid = _starting_process(starting)
        if starting_pid is None:
            return 1
        pid, recorded_at = starting_pid, starting.written_at

    # Plan 00466 N59: verify_daemon proves only that the pid is SOME daemon.
    # stop_verified_daemon proves it serves THIS project root, and the pidfd
    # it pins before that proof (N206) keeps a pid reused at any point after
    # -- including the SIGTERM-to-SIGKILL gap -- from receiving a signal (the
    # TOCTOU Plan 00466 N24 review 3 mi5 raised against a plain pid). Where
    # the kernel makes no pidfds, the proven psutil handle signals instead;
    # its start-time re-check narrows that window but leaves the gap between
    # the re-check and the kill. SIGKILL
    # escalation after the SIGTERM grace is Plan 00466 N40 review 2 MA2 -- a
    # GIL-holding handler cannot even reach Python's signal-handling bytecode
    # check to act on SIGTERM, and SIGKILL cannot be caught, blocked or ignored.
    # The caller's logical root proves a daemon an older init.sh started
    # through a link (round 9b); project_path is always resolved. A process
    # that started after its PID file or the launch lock was written holds a
    # pid reused since, and is refused (review 10, R10-3).
    try:
        outcome = stop_verified_daemon(
            pid,
            project_root=project_path,
            grace_seconds=Timeout.DAEMON_SIGTERM_GRACE,
            kill_grace_seconds=Timeout.DAEMON_SIGKILL_GRACE,
            logical_root=getattr(args, "caller_logical_root", None),
            recorded_at=recorded_at,
        )
    except RefusedSignalTarget as refused:
        print(f"ERROR: Not signalling PID {pid}: {refused}", file=sys.stderr)
        return 1
    except (PermissionError, psutil.AccessDenied):
        print(f"ERROR: Permission denied to signal PID {pid}", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1

    if outcome is DaemonStop.ALREADY_GONE:
        # It exited on its own since read_pid_record saw it, so its PID file
        # and socket may already be a successor's (Plan 00466 N70): both are
        # left. A merely stale PID file never counts as running; init.sh
        # removes it under the start lock, and the next start overwrites it.
        print(f"Daemon (PID {pid}) exited before it could be stopped; leaving its files alone")
        return 0
    if outcome is DaemonStop.SURVIVED:
        print(
            f"WARNING: Daemon still running after SIGKILL " f"({Timeout.DAEMON_SIGKILL_GRACE}s)",
            file=sys.stderr,
        )
        print(f"Try: kill -9 {pid}", file=sys.stderr)
        return 1
    if outcome is DaemonStop.KILLED:
        print(
            f"WARNING: Daemon still running after {Timeout.DAEMON_SIGTERM_GRACE}s; "
            "escalated to SIGKILL",
            file=sys.stderr,
        )

    print("Daemon stopped")
    _release_stopped_daemon_files(pid, pid_path, socket_path)
    if from_a_start and _a_start_is_still_under_way(project_path):
        # The launcher stopped had already forked: its daemon holds the lock.
        print(
            "ERROR: the start is still under way (its daemon has yet to name itself); "
            "retry 'stop'",
            file=sys.stderr,
        )
        return 1
    return 0


def _a_start_is_still_under_way(project_path: Path) -> bool:
    """True unless the launch lock is proven free; one it cannot read counts as held."""
    try:
        return start_under_way(launch_lock_path(project_path)) is not None
    except OSError as exc:
        print(f"WARNING: cannot read the launch lock ({exc})", file=sys.stderr)
        return True


def _query_daemon_health(socket_path: Path, pid: int | None) -> dict[str, Any] | None:
    """Query the live daemon's own ``health`` result.

    Plan 00304: a real-repo canary found `status` reporting RUNNING and
    `check` byte-identical between a degraded and a healthy daemon -- only a
    live hook response revealed degraded mode. Both surfaces now ask the
    daemon directly (the same ``health`` action ``cmd_health`` already uses)
    instead of re-deriving the signal, so they can never drift from what the
    running process actually believes about itself.

    Args:
        socket_path: Path to the daemon's Unix socket.
        pid: The daemon's PID, or None if not running.

    Returns:
        The health result if the daemon answered, else ``None`` (daemon not
        running or unreachable -- callers stay silent rather than report a
        false degraded/healthy verdict).
    """
    if pid is None:
        return None
    request = {"event": "_system", "hook_input": {"action": "health"}}
    response = send_daemon_request(socket_path, request)
    if response is None or "error" in response:
        return None
    result = response.get("result", {})
    return result if isinstance(result, dict) else None


def _print_degraded_config_block(health: dict[str, Any] | None) -> None:
    """Print what the daemon reported as degrading its configuration.

    Only the ``config`` reason disables handlers; the others (stragglers, a
    chain deadline the client timeout beats -- Plan 00466 N40 review 2 mA4)
    leave every guard on, so they must not print the block saying enforcement
    is off. A daemon that names no reasons predates them, and its ``degraded``
    status meant config.

    Args:
        health: Result of `_query_daemon_health`.
    """
    if health is None:
        return
    reasons = health.get("degraded_reasons")
    config_degraded = health.get("status") == "degraded" if reasons is None else "config" in reasons
    if config_degraded:
        print("\n🚨 CONFIGURATION DEGRADED 🚨")
        print("Daemon is running in DEGRADED MODE — invalid configuration disabled enforcement")
        print("for handlers that need config (a config-independent safety net still runs).")
        for error in health.get("config_errors", []):
            print(f"  - {error}")
        print("Fix: correct .claude/hooks-daemon.yaml, then restart the daemon.")
    deadline_problems = health.get("chain_deadline_problems", [])
    if deadline_problems:
        print("\nChain deadline cannot beat the client timeout (every guard is still on):")
        for problem in deadline_problems:
            print(f"  - {problem}")
    socket_skips = health.get("event_socket_skips", [])
    if socket_skips:
        print("\nPer-event sockets not bound (these events use the bash forwarder, not the relay):")
        for skip in socket_skips:
            print(f"  - {skip.get('event')}: {skip.get('reason')}")


def _print_install_stamp_line() -> None:
    """Name a guarded branch install (Plan 00291); silent for a release install.

    The stamp is read from the running interpreter's venv, so this is the
    install ``status`` itself is running from. A release install prints
    nothing, keeping its status output byte-for-byte unchanged.
    """
    stamp = read_install_stamp()
    if stamp is None or not stamp.is_branch_install:
        return
    print(
        f"Install: NON-RELEASE {stamp.raw} (tracking '{stamp.ref}') -- "
        "not a release; reinstall from a release tag before relying on it"
    )


@dataclass(frozen=True)
class _StatusTransport:
    """What ``status`` could learn about ``daemon.transport``.

    ``config`` is None when there is nothing to report on: either no project
    config exists (a legitimate state for a bare ``status`` probe, ``problem``
    None) or the config is invalid (``problem`` carries the reason, which
    ``status`` must print).
    """

    config: TransportConfig | None
    problem: str | None


def _load_status_transport_config(project_path: Path) -> _StatusTransport:
    """Load ``daemon.transport`` for ``status``; an invalid config is reported, never dropped."""
    try:
        return _StatusTransport(Config.find_and_load(project_path).daemon.transport, None)
    except FileNotFoundError as exc:
        log_and_continue(
            logger,
            exc,
            reason=(
                "cmd_status: no project config exists, which is a legitimate state for a "
                "bare `status` probe; there is no transport section to report"
            ),
            level=logging.DEBUG,
        )
        return _StatusTransport(None, None)
    except PydanticValidationError as exc:
        first = exc.errors()[0]
        location = ".".join(str(part) for part in first["loc"])
        return _StatusTransport(None, f"{location}: {first['msg']}")


def _rss_ceiling_status_lines(project_path: Path) -> list[str]:
    """The RSS-ceiling lines for ``status``; an unreadable config is said, never dropped."""
    try:
        ceiling_mib = Config.find_and_load(project_path).daemon.memory.rss_ceiling_mib
    except (FileNotFoundError, PydanticValidationError) as exc:
        log_and_continue(
            logger,
            exc,
            reason=(
                "cmd_status: no readable config means no ceiling to report; the transport "
                "check already names an invalid config loudly"
            ),
            level=logging.DEBUG,
        )
        return ["RSS ceiling: unknown (config unreadable)"]
    return rss_ceiling_status_lines(ceiling_mib, _daemon_untracked_dir(project_path))


def _print_transport_status_warnings(project_path: Path, transport: _StatusTransport) -> None:
    """Print the loud transport WARNING lines: unreadable config, or an unusable relay binary."""
    if transport.problem is not None:
        print(
            f"WARNING: transport config unreadable ({transport.problem}): relay and "
            "listener state unknown. Fix the config, then run "
            f"{daemon_cli_command('config-validate')}"
        )
        return
    if transport.config is None:
        return
    binary = missing_configured_relay_binary(project_path, transport.config)
    if binary is not None:
        fix = daemon_cli_command("transport", relay_fix_subcommand())
        print(f"WARNING: {relay_binary_missing_warning(binary, fix)}")
        from claude_code_hooks_daemon.version import __version__

        defect = relay_binary_defect(binary)
        # None means the binary was repaired between the two checks: no repair to show.
        if defect is not None:
            for line in relay_repair_status_lines(
                binary,
                defect,
                untracked_dir=_daemon_untracked_dir(project_path),
                version=__version__,
            ):
                print(line)


def cmd_status(args: argparse.Namespace) -> int:
    """Check daemon status.

    Args:
        args: Command-line arguments

    Returns:
        0 if daemon is running, 1 otherwise
    """
    # Only the root is needed; an unreadable transport config is reported below.
    project_path = get_project_path(getattr(args, "project_root", None), require_valid_config=False)
    # Plan 00187: reconcile the computed socket/PID with the daemon's own
    # discovery file so a stale hooks-daemon.env override does not make us
    # report NOT RUNNING while hooks fire fine on a differently-named socket.
    socket_path, pid_path, drift_warning = _resolve_effective_daemon(args, project_path)
    if drift_warning is not None:
        print(drift_warning, file=sys.stderr)
    _warn_if_venv_not_built_for_source(project_path)

    # Read PID. verify_daemon guards against a stale PID file (after reboot /
    # PID reuse) whose PID now belongs to an unrelated live process, which
    # would otherwise be falsely reported as a RUNNING daemon.
    pid = read_pid_file(str(pid_path), verify_daemon=True)

    transport = _load_status_transport_config(project_path)
    transport_config = transport.config

    if pid is None:
        print("Daemon: NOT RUNNING")
        print(f"Socket: {socket_path}")
        print(f"PID file: {pid_path}")
        # A recycled daemon is not running until the next hook call: this is
        # when an operator asks what happened.
        for line in _rss_ceiling_status_lines(project_path):
            print(line)
        _print_install_stamp_line()
        for line in last_build_lines(_daemon_untracked_dir(project_path).parent):
            print(line)
        for line in daemon_down_stop_lines(_daemon_untracked_dir(project_path).parent):
            print(line)
        _print_transport_status_warnings(project_path, transport)
        return 1

    # Check socket exists
    socket_exists = socket_path.exists()

    print("Daemon: RUNNING")
    print(f"PID: {pid}")
    print(memory_status_line(pid))
    for line in _rss_ceiling_status_lines(project_path):
        print(line)
    print(f"Socket: {socket_path} ({'exists' if socket_exists else 'MISSING'})")
    print(f"PID file: {pid_path}")
    _print_install_stamp_line()
    for line in daemon_down_stop_lines(_daemon_untracked_dir(project_path).parent):
        print(line)

    # Plan 00290: name active per-event listeners when the transport config
    # needs them. Silent when the transport is disabled (relay_enabled: false,
    # or a host that cannot run the relay) — the legacy status output.
    _print_transport_status_warnings(project_path, transport)
    if transport_config is not None and (
        transport_config.relay_enabled or transport_config.nc_enabled
    ):
        from claude_code_hooks_daemon.constants.events import wired_event_metas
        from claude_code_hooks_daemon.daemon.paths import get_event_socket_dir

        events_dir = get_event_socket_dir(project_path)
        expected_total = len(wired_event_metas())
        if events_dir.is_dir():
            socket_count = len(list(events_dir.glob("*.sock")))
            print(f"Per-event listeners: {socket_count}/{expected_total} active ({events_dir})")
            # Plan 00290 F3 fix (canary run 2): a shortfall used to be
            # invisible in `status` output — the canary saw only 7/31 bound
            # with nothing here to flag it. Surface it explicitly.
            if socket_count < expected_total:
                print(
                    f"  WARNING: {expected_total - socket_count} event socket(s) "
                    "failed to bind — see daemon log for details"
                )
        else:
            print("Per-event listeners: transport enabled but events dir not found")

    # Config-validation degraded mode (Plan 00304). Surfaced for visibility;
    # the exit code stays liveness-based, same rationale as project-handler
    # health below — `health` is the command that returns non-zero on degrade.
    _print_degraded_config_block(_query_daemon_health(socket_path, pid))

    # Project-handler protection signal (Plan 00143). Surfaced for visibility;
    # the exit code stays liveness-based so existing "status == RUNNING" checks
    # keep working — `health` is the command that returns a non-zero on degrade.
    health_state = _read_project_handler_health(project_path)
    if health_state.is_degraded:
        print("\n🚨 PROJECT PROTECTION DEGRADED 🚨")
        for line in _format_project_handler_health_lines(health_state):
            print(line)

    if not socket_exists:
        print("\nWARNING: Daemon running but socket not found", file=sys.stderr)
        return 1

    return 0


def cmd_logs(args: argparse.Namespace) -> int:
    """Query in-memory logs from running daemon.

    Args:
        args: Command-line arguments with optional count, level, follow

    Returns:
        0 if successful, 1 otherwise
    """
    project_path = get_project_path(getattr(args, "project_root", None))
    socket_path = _resolve_socket_path(args, project_path)
    pid_path = _resolve_pid_path(args, project_path)

    # Check if daemon is running
    pid = read_pid_file(str(pid_path))
    if pid is None:
        print("Daemon not running - no logs available", file=sys.stderr)
        return 1

    # Build request
    request: dict[str, Any] = {
        "event": "_system",
        "hook_input": {
            "action": "get_logs",
            "count": args.count,
        },
    }

    if args.level:
        request["hook_input"]["level"] = args.level.upper()

    # Follow mode - poll for new logs
    if args.follow:
        print("Following logs (Ctrl+C to stop)...")
        last_count = 0
        try:
            while True:
                response = send_daemon_request(socket_path, request)
                if response is None:
                    return 1

                if "error" in response:
                    print(f"ERROR: {response['error']}", file=sys.stderr)
                    return 1

                result = response.get("result", {})
                logs = result.get("logs", [])
                current_count = result.get("count", 0)

                # Print new logs
                if current_count > last_count:
                    new_logs = logs[-(current_count - last_count) :]
                    for log_line in new_logs:
                        print(log_line)
                    last_count = current_count

                time.sleep(1)  # Poll interval

        except KeyboardInterrupt:
            print("\nStopped following logs")
            return 0

    # Single query mode
    response = send_daemon_request(socket_path, request)
    if response is None:
        return 1

    if "error" in response:
        print(f"ERROR: {response['error']}", file=sys.stderr)
        return 1

    # Print logs
    result = response.get("result", {})
    logs = result.get("logs", [])
    count = result.get("count", 0)

    if not logs:
        print("No logs in buffer")
        return 0

    print(f"=== Daemon Logs ({count} records) ===\n")
    for log_line in logs:
        print(log_line)

    return 0


def check_hook_registration_warnings(project_path: Path) -> list[str]:
    """Collect hook-registration warnings for `health` output.

    Reads .claude/settings.json and .claude/settings.local.json and returns
    a flat list of warning strings covering:

    - missing hook events in settings.json
    - duplicate entries across settings.json and settings.local.json
    - ANY hook entries in settings.local.json (policy violation)
    - hook commands that don't match the expected daemon wrapper
    - legacy-style commands that bypass the daemon entirely

    Args:
        project_path: Project root containing the .claude directory

    Returns:
        List of warning strings (empty if everything is clean). Unreadable
        or missing files are treated as empty, so they don't break health.
    """
    claude_dir = project_path / ".claude"
    settings_path = claude_dir / "settings.json"
    local_path = claude_dir / "settings.local.json"

    def _read(path: Path) -> dict[str, object]:
        if not path.exists():
            return {}
        try:
            with path.open() as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    settings = _read(settings_path)
    local_settings = _read(local_path)

    # No settings at all → project isn't a hooks-daemon consumer yet.
    if not settings:
        return []

    warnings: list[str] = []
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
    return warnings


def _acknowledged_plugins(project_path: Path) -> list[str]:
    """The plugin ids ``plugin_hooks_advisor`` is told to leave out.

    An unreadable config acknowledges nothing, so every plugin is shown
    without the mark; the reason is logged.
    """
    config_path = project_path / ".claude" / "hooks-daemon.yaml"
    try:
        config = Config.load_or_default(config_path)
    except (ValueError, OSError) as exc:
        log_and_continue(
            logger,
            exc,
            reason=(
                f"health: cannot read {config_path}; an unreadable config acknowledges "
                "nothing, so every plugin is shown without the mark"
            ),
        )
        return []
    options = config.get_handler_config(
        "session_start", HandlerID.PLUGIN_HOOKS_ADVISOR.config_key
    ).options
    value = options.get(ACKNOWLEDGED_PLUGINS_OPTION)
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def cmd_health(args: argparse.Namespace) -> int:
    """Check daemon health status.

    Args:
        args: Command-line arguments

    Returns:
        0 if healthy, 1 otherwise
    """
    project_path = get_project_path(getattr(args, "project_root", None))
    # Plan 00187: reconcile with the daemon's discovery file (see cmd_status)
    # so a stale hooks-daemon.env socket-name override does not mask a live
    # daemon behind a bare NOT RUNNING.
    socket_path, pid_path, drift_warning = _resolve_effective_daemon(args, project_path)
    if drift_warning is not None:
        print(drift_warning, file=sys.stderr)

    # Check if daemon is running
    pid = read_pid_file(str(pid_path))
    if pid is None:
        print("Daemon: NOT RUNNING")
        return 1

    # Request health info
    request = {"event": "_system", "hook_input": {"action": "health"}}
    response = send_daemon_request(socket_path, request)

    if response is None:
        print("Daemon: UNHEALTHY (no response)")
        return 1

    if "error" in response:
        print(f"Daemon: UNHEALTHY ({response['error']})")
        return 1

    result = response.get("result", {})
    status = result.get("status", "unknown")
    stats = result.get("stats", {})
    handlers = result.get("handlers", {})

    print(f"Daemon: {status.upper()}")
    print(f"PID: {pid}")
    print(f"Uptime: {stats.get('uptime_seconds', 0):.1f}s")
    print(f"Requests processed: {stats.get('requests_processed', 0)}")
    print(f"Average latency: {stats.get('avg_processing_time_ms', 0):.2f}ms")
    print(f"Errors: {stats.get('errors', 0)}")
    share_line = forwarder_share_line(result.get("arrival_paths", {}))
    if share_line is not None:
        print(share_line)

    total_handlers = sum(handlers.values())
    print(f"\nHandlers registered: {total_handlers}")
    for event_type, count in handlers.items():
        if count > 0:
            print(f"  {event_type}: {count}")

    # Hook-registration drift (advisory — never changes the exit code).
    hook_warnings = check_hook_registration_warnings(project_path)
    print("\nHook registration:")
    if not hook_warnings:
        print("  OK — all hooks registered correctly in settings.json")
    else:
        print(f"  {len(hook_warnings)} issue(s) found:")
        for warning in hook_warnings:
            print(f"  ⚠️  {warning}")
        print(
            "\n  Fix: consolidate ALL hooks into .claude/settings.json "
            "(settings.local.json must contain ZERO hooks entries). "
            "Port legacy-style scripts to project-level handlers via "
            "`init-project-handlers`."
        )

    # Plan 00468 G1: advisory, never changes the exit code.
    print("\nClaude Code plugin hooks:")
    for line in health_lines(
        resolve_enabled_plugins(project_path), _acknowledged_plugins(project_path)
    ):
        print(line)

    # Project-handler protection signal (Plan 00143). Unlike hook-registration
    # drift, this DOES drive the exit code: a skipped project handler is a
    # silently-disabled protection, so CI / the session-start audit can detect
    # the regression mechanically (non-zero exit).
    health_state = _read_project_handler_health(project_path)
    print("\nProject handlers:")
    for line in _format_project_handler_health_lines(health_state):
        print(line)

    # Built-in handlers whose configured options could not be collected (Plan
    # 00466 N19). Each runs on its defaults, so this drives the exit code too.
    option_failures: dict[str, str] = result.get("option_failures", {})
    print("\nHandler options:")
    if not option_failures:
        print("  OK — every handler received its configured options")
    else:
        print(f"  🚨 DEGRADED — {len(option_failures)} handler(s) running on defaults:")
        for handler_key, reason in option_failures.items():
            print(f"  - {handler_key}: {reason}")
        print("  The daemon log has the traceback. This is a daemon defect; please report it.")

    healthy = status == "healthy" and not health_state.is_degraded and not option_failures
    return 0 if healthy else 1


def cmd_ping(args: argparse.Namespace) -> int:
    """Exit 0 only if the daemon answers a request over its socket.

    Unlike ``status`` (live PID plus socket file) this sends a request, so a
    hung daemon fails it, and unlike ``health`` a degraded daemon that still
    answers passes. The request counts as activity for the idle timer.

    Args:
        args: Command-line arguments

    Returns:
        0 if the daemon answered with a result, 1 otherwise
    """
    project_path = get_project_path(getattr(args, "project_root", None))
    socket_path, pid_path, _drift_warning = _resolve_effective_daemon(args, project_path)

    if read_pid_file(str(pid_path)) is None:
        print("Daemon: NOT RUNNING")
        return 1

    request = {"event": "_system", "hook_input": {"action": "health"}}
    try:
        response = send_daemon_request(socket_path, request)
    except OSError as e:
        print(f"Daemon: NOT ANSWERING ({e})")
        return 1

    if response is None:
        print("Daemon: NOT ANSWERING (no response)")
        return 1
    if "error" in response:
        print(f"Daemon: NOT ANSWERING ({response['error']})")
        return 1

    print("Daemon: ANSWERING")
    return 0


def cmd_check_source_fresh(args: argparse.Namespace) -> int:
    """Verify the running daemon's loaded code and bound config match the working tree.

    A daemon never hot-reloads: every handler module is imported, and the
    config resolved, once at startup (Plans 00371, 00415), so a source or
    config edit afterwards has no effect until it is restarted. This hands
    the running daemon's whole ``_system``/``health`` payload, plus both
    fingerprints computed from disk now, to the one combined verdict, so a
    QA run or a script (``scripts/qa/run_smoke_test.sh``) can fail on a stale
    daemon by name instead of a live-dispatch result silently grading the
    wrong code or config.

    Args:
        args: Command-line arguments.

    Returns:
        0 if the running daemon's code and config both match the working
        tree, 1 if either does not, or if freshness could not be verified at
        all (daemon not running, unreachable, or an error response).
    """
    from claude_code_hooks_daemon.daemon.source_fingerprint import (
        compute_current_project_fingerprints,
        describe_daemon_staleness,
    )

    project_path = get_project_path(getattr(args, "project_root", None))
    socket_path, pid_path, drift_warning = _resolve_effective_daemon(args, project_path)
    if drift_warning is not None:
        print(drift_warning, file=sys.stderr)

    pid = read_pid_file(str(pid_path))
    if pid is None:
        print("Daemon: NOT RUNNING — cannot verify source freshness")
        print(f"Start it with: {daemon_cli_command_for_docs('restart')}")
        return 1

    request = {"event": "_system", "hook_input": {"action": "health"}}
    response = send_daemon_request(socket_path, request)

    health: dict[str, Any] | None = None
    if response is not None and "result" in response:
        health = response["result"]
    elif response is not None and "error" in response:
        print(f"Daemon health query failed: {response['error']}")

    current = compute_current_project_fingerprints(project_path)
    staleness = describe_daemon_staleness(health, current)
    if staleness is not None:
        print(staleness)
        return 1

    print(
        f"Daemon is fresh: loaded code and bound config match the working tree "
        f"(source_fingerprint {current.source[:12]}, config_fingerprint {current.config[:12]})."
    )
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    """Run a verbose environment & configuration audit on demand (Plan 00128).

    SessionStart deliberately stays quiet about healthy state — it only speaks
    when something needs action. This command surfaces the FULL report on
    demand: Claude Code optimal-config settings (max output tokens, bash working
    directory, effort level, etc.), the container runtime, git ``core.fileMode``,
    and hook-registration drift. It reuses the SessionStart handlers' own check
    logic so there is a single source of truth.

    Args:
        args: Command-line arguments.

    Returns:
        0 always — this is an advisory report and never fails the shell.
    """
    from claude_code_hooks_daemon.handlers.session_start.git_filemode_checker import (
        GitFilemodeCheckerHandler,
    )
    from claude_code_hooks_daemon.handlers.session_start.optimal_config_checker import (
        OptimalConfigCheckerHandler,
    )
    from claude_code_hooks_daemon.utils import container_detection

    project_path = get_project_path(getattr(args, "project_root", None))

    print("Hooks Daemon — Environment Check\n")

    # 0. Config-validation degraded mode (Plan 00304): `check` used to be
    # byte-identical between a degraded and a healthy daemon -- a real-repo
    # canary caught that. Query the live daemon the same way `health` does.
    socket_path, pid_path, _drift_warning = _resolve_effective_daemon(args, project_path)
    pid = read_pid_file(str(pid_path))
    _print_degraded_config_block(_query_daemon_health(socket_path, pid))

    # 1. Claude Code optimal configuration (the verbose report SessionStart hides)
    checks = OptimalConfigCheckerHandler()._run_checks(project_path)
    # An `info` check only reports state (e.g. Code Mode, an experimental
    # opt-in): it is never counted as optimal or not.
    scored = [c for c in checks if not c.get("info")]
    passed = [c for c in scored if c["passed"]]
    print(f"Claude Code configuration: {len(passed)}/{len(scored)} optimal")
    for check in checks:
        # A failing check flagged `warn` is an override to remove, not a
        # setting that is missing (e.g. an effort pin, Plan 00466 N47).
        if check.get("info"):
            marker = "INFO"
        elif check["passed"]:
            marker = "OK  "
        elif check.get("warn"):
            marker = "WARN"
        else:
            marker = "MISS"
        print(f"  [{marker}] {check['name']}: {check['current']}")
        if check.get("info"):
            if check["fix"]:
                print(f"         Fix:   {check['fix']}")
        elif not check["passed"]:
            print(f"         Why:   {check['why']}")
            print(f"         Fix:   {check['fix']}")
            print(f"         Where: {check['where']}")
            print(f"         Docs:  {check['docs']}")

    # 2. Container runtime (shown by the status-line icon; spelled out here)
    print("\nContainer runtime:")
    runtime = container_detection.detect_container_runtime()
    if runtime:
        print(f"  In a {runtime} container")
    elif container_detection.in_container():
        print("  In a container (runtime unknown)")
    else:
        print("  Not in a container (desktop/host)")

    # 3. Git core.fileMode
    print("\nGit core.fileMode:")
    filemode = GitFilemodeCheckerHandler()._get_filemode_setting()
    if filemode is None:
        print("  Not in a git repository or unable to check")
    elif filemode == "false":
        print(
            "  false — WARNING: hooks may lose executable permissions. "
            "Fix: git config core.fileMode true"
        )
    else:
        print(f"  {filemode} (OK)")

    # 4. Hook-registration drift
    print("\nHook registration:")
    warnings = check_hook_registration_warnings(project_path)
    if not warnings:
        print("  OK — all hooks registered correctly in settings.json")
    else:
        print(f"  {len(warnings)} issue(s):")
        for warning in warnings:
            print(f"  ⚠️  {warning}")

    # 5. Project-handler protection (Plan 00143): are any project handlers
    # silently skipped by the running daemon?
    print("\nProject handlers:")
    for line in _format_project_handler_health_lines(_read_project_handler_health(project_path)):
        print(line)

    # 6. Downgraded handler enforcement (Plan 00296 T4.1): a handler whose
    # strictness depends on what it finds on disk (llm: scripts, a resolvable
    # linter) can quietly drop to advisory-only with nothing saying so outside
    # its own source. Surface that here instead.
    print("\nHandler enforcement status:")
    enforcement_lines = _collect_enforcement_status_lines(project_path)
    if not enforcement_lines:
        print("  OK — no downgraded enforcement detected")
    else:
        for line in enforcement_lines:
            print(f"  ⚠️  {line}")

    # 7. Secret redaction degrade (Plan 00305 Task 1.3): an absolute or
    # home-relative configured secret-term list path is silently replaced by
    # the default, with only a `logger.warning` as prior evidence. Surface
    # that here instead.
    print("\nSecret redaction:")
    secret_redaction_lines = _collect_secret_redaction_status_lines(project_path)
    if not secret_redaction_lines:
        print("  OK — no degraded secret-term list configuration detected")
    else:
        for line in secret_redaction_lines:
            print(f"  ⚠️  {line}")

    return 0


def cmd_get_mode(args: argparse.Namespace) -> int:
    """Get current daemon mode.

    Args:
        args: Command-line arguments

    Returns:
        0 if successful, 1 otherwise
    """
    project_path = get_project_path(getattr(args, "project_root", None))
    socket_path = _resolve_socket_path(args, project_path)
    pid_path = _resolve_pid_path(args, project_path)

    pid = read_pid_file(str(pid_path))
    if pid is None:
        print("Daemon not running", file=sys.stderr)
        return 1

    request = {"event": "_system", "hook_input": {"action": "get_mode"}}
    response = send_daemon_request(socket_path, request)

    if response is None:
        print("No response from daemon", file=sys.stderr)
        return 1

    if "error" in response:
        print(f"ERROR: {response['error']}", file=sys.stderr)
        return 1

    result = response.get("result", {})
    mode = result.get("mode", "unknown")
    custom_message = result.get("custom_message")

    if getattr(args, "json", False):
        print(json.dumps(result, indent=2))
    else:
        print(f"Mode: {mode}")
        if custom_message:
            print(f"Message: {custom_message}")

    return 0


def cmd_set_mode(args: argparse.Namespace) -> int:
    """Set daemon mode.

    Args:
        args: Command-line arguments

    Returns:
        0 if successful, 1 otherwise
    """
    project_path = get_project_path(getattr(args, "project_root", None))
    socket_path = _resolve_socket_path(args, project_path)
    pid_path = _resolve_pid_path(args, project_path)

    pid = read_pid_file(str(pid_path))
    if pid is None:
        print("Daemon not running", file=sys.stderr)
        return 1

    hook_input: dict[str, Any] = {
        "action": "set_mode",
        "mode": args.mode,
    }
    if getattr(args, "message", None):
        hook_input["custom_message"] = args.message

    request = {"event": "_system", "hook_input": hook_input}
    response = send_daemon_request(socket_path, request)

    if response is None:
        print("No response from daemon", file=sys.stderr)
        return 1

    if "error" in response:
        print(f"ERROR: {response['error']}", file=sys.stderr)
        return 1

    result = response.get("result", {})
    status = result.get("status", "unknown")
    mode = result.get("mode", "unknown")
    custom_message = result.get("custom_message")

    print(f"Mode: {mode} ({status})")
    if custom_message:
        print(f"Message: {custom_message}")

    return 0


def _session_mode_request(args: argparse.Namespace, session_id: str) -> dict[str, Any] | None:
    """The IPC request ``session-mode`` sends, or None when focus was given no task."""
    words: list[str] = list(getattr(args, "words", []) or [])
    if args.verb == "get":
        return {
            "action": SessionModeIPC.ACTION_GET_SESSION_MODES,
            SessionModeIPC.KEY_SESSION_ID: session_id,
        }
    if args.verb == "unblock":
        return {
            "action": SessionModeIPC.ACTION_EXIT_BLOCKED,
            SessionModeIPC.KEY_SESSION_ID: session_id,
        }
    if not words:
        return None
    if len(words) == 1 and words[0].lower() in SessionModeIPC.FOCUS_OFF_ALIASES:
        return {
            "action": SessionModeIPC.ACTION_EXIT_FOCUS,
            SessionModeIPC.KEY_SESSION_ID: session_id,
        }
    return {
        "action": SessionModeIPC.ACTION_ENTER_FOCUS,
        SessionModeIPC.KEY_SESSION_ID: session_id,
        SessionModeIPC.KEY_TASK: " ".join(words),
    }


def _print_session_modes(result: dict[str, Any]) -> None:
    """Human-readable ``session-mode get`` output."""
    modes: list[dict[str, Any]] = result.get(SessionModeIPC.KEY_MODES, [])
    if not modes:
        print("Session modes: no session mode is active")
        return
    print(f"Session modes: {result.get(SessionModeIPC.KEY_BADGE, '')}")
    for mode in modes:
        _print_mode_line(mode, indent="  ")


def _print_mode_line(mode: dict[str, Any], *, indent: str) -> None:
    """One mode as ``<label> (until <time>) -- <detail>``."""
    expires = time.strftime(
        "%Y-%m-%d %H:%M UTC", time.gmtime(float(mode.get(SessionModeIPC.KEY_EXPIRES_AT, 0)))
    )
    detail = mode.get(SessionModeIPC.KEY_DETAIL) or ""
    suffix = f" -- {detail}" if detail else ""
    print(f"{indent}{mode.get(SessionModeIPC.KEY_LABEL)} (until {expires}){suffix}")


def _send_session_mode_ipc(
    args: argparse.Namespace, hook_input: dict[str, Any], *, project_path: Path | None = None
) -> dict[str, Any] | None:
    """Send one session-mode IPC request; its result, or None after printing why not.

    ``project_path`` is the already-resolved project: resolving it validates the
    whole config, so a caller making several requests passes it in.
    """
    if project_path is None:
        project_path = get_project_path(getattr(args, "project_root", None))
    socket_path = _resolve_socket_path(args, project_path)
    if read_pid_file(str(_resolve_pid_path(args, project_path))) is None:
        print("Daemon not running", file=sys.stderr)
        return None
    response = send_daemon_request(socket_path, {"event": "_system", "hook_input": hook_input})
    if response is None:
        print("No response from daemon", file=sys.stderr)
        return None
    if "error" in response:
        print(f"ERROR: {response['error']}", file=sys.stderr)
        return None
    result: dict[str, Any] = response.get("result", {})
    return result


class _OnceOnly(argparse.Action):
    """An argparse action that stores one value and refuses the option given twice, by name.

    A repeated ``--ttl 5m --ttl 24h`` would otherwise keep the last silently, so the entry
    would live by a limit its author may not have meant.
    """

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: str | Sequence[Any] | None,
        option_string: str | None = None,
    ) -> None:
        if getattr(namespace, self.dest, None) is not None:
            parser.error(f"{option_string or self.dest} is given more than once")
        setattr(namespace, self.dest, values)


def _positive_int(text: str) -> int:
    """An argparse type: a whole number of at least 1."""
    try:
        value = int(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"expected a whole number, got {text!r}") from error
    if value < 1:
        raise argparse.ArgumentTypeError(f"expected at least 1, got {value}")
    return value


def _positive_seconds(text: str) -> float:
    """An argparse type: a finite number of seconds above zero.

    Zero makes a watch loop call the daemon back to back, and a negative value
    crashes ``time.sleep`` after the first line (Plan 00618 N-16).
    """
    try:
        value = float(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"expected a number of seconds, got {text!r}") from error
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError(f"expected a finite number above 0, got {text!r}")
    return value


def _print_mode_history(result: dict[str, Any]) -> None:
    """Human-readable ``mode-history`` output.

    Raises:
        TransitionLogError: a transition in the answer is malformed.
    """
    from claude_code_hooks_daemon.core.session_mode_log import ModeTransition

    sessions: dict[str, list[dict[str, Any]]] = result.get(SessionModeIPC.KEY_SESSIONS, {})
    transitions = [
        ModeTransition.from_record(record)
        for record in result.get(SessionModeIPC.KEY_TRANSITIONS, [])
    ]
    if sessions:
        print("Active session modes:")
        for session_id, modes in sessions.items():
            print(f"  {session_id}:")
            for mode in modes:
                _print_mode_line(mode, indent="    ")
    else:
        print("Active session modes: no session mode is active")
    if transitions:
        print(f"Recent transitions (newest last, {len(transitions)} shown):")
        for transition in transitions:
            print(f"  {transition.line()}")
    else:
        print("Recent transitions: no transitions recorded")


def cmd_mode_history(args: argparse.Namespace) -> int:
    """Print the live session modes and the recent mode transitions (Plan 00501 Task 4.3).

    Every session by default, or ``--session``'s alone; ``--limit`` caps the
    transitions. Each transition names its evidence: what triggered it.

    Returns:
        0 on success, 1 when the daemon is down, errs, or answers malformed data.
    """
    from claude_code_hooks_daemon.core.session_mode_log import TransitionLogError

    hook_input: dict[str, Any] = {
        "action": SessionModeIPC.ACTION_GET_MODE_HISTORY,
        SessionModeIPC.KEY_LIMIT: args.limit,
    }
    if args.session:
        hook_input[SessionModeIPC.KEY_SESSION_ID] = args.session
    result = _send_session_mode_ipc(args, hook_input)
    if result is None:
        return 1
    if args.json:
        from claude_code_hooks_daemon.core.state_schemas import KEY_SCHEMA_VERSION, SCHEMA_VERSION

        print(json.dumps({KEY_SCHEMA_VERSION: SCHEMA_VERSION, **result}, indent=2))
        return 0
    try:
        _print_mode_history(result)
    except TransitionLogError as error:
        print(f"ERROR: the daemon returned a malformed transition: {error}", file=sys.stderr)
        return 1
    return 0


def _session_state_fetcher(
    args: argparse.Namespace,
) -> "Callable[[], dict[str, Any] | None]":
    """A function building one session's state document, or None after printing why not.

    The modes come from the daemon (they live in its memory); everything else is
    read straight from the daemon's records, read-only.
    """
    from claude_code_hooks_daemon.core.session_state_document import build_session_state

    project_path = get_project_path(getattr(args, "project_root", None))
    untracked_dir = _daemon_untracked_dir(project_path)

    def fetch() -> dict[str, Any] | None:
        result = _send_session_mode_ipc(
            args,
            {
                "action": SessionModeIPC.ACTION_GET_SESSION_MODES,
                SessionModeIPC.KEY_SESSION_ID: args.session,
            },
            project_path=project_path,
        )
        if result is None:
            return None
        return build_session_state(
            args.session,
            modes=result.get(SessionModeIPC.KEY_MODES, []),
            untracked_dir=untracked_dir,
            now=time.time(),
        )

    return fetch


def cmd_session_state(args: argparse.Namespace) -> int:
    """Print one session's state as a versioned JSON document (Plan 00601).

    ``--watch`` prints one JSON line per change instead, until interrupted. A
    session with no records is not an error: its fields are null.

    Returns:
        0 on success, 1 when the daemon is down or errs.
    """
    from claude_code_hooks_daemon.core.session_state_document import watch_lines

    fetch = _session_state_fetcher(args)
    if args.watch:
        failed = False

        def fetch_or_note() -> dict[str, Any] | None:
            nonlocal failed
            state = fetch()
            failed = state is None
            return state

        try:
            for line in watch_lines(fetch_or_note, interval=args.interval, sleep=time.sleep):
                print(json.dumps(line), flush=True)
        except KeyboardInterrupt:
            return 0
        return 1 if failed else 0
    state = fetch()
    if state is None:
        return 1
    if args.json:
        print(json.dumps(state))
    else:
        edge = state["last_turn_edge"]
        print(f"Session {state['session_id']}: {len(state['modes'])} mode(s)")
        print(f"  last turn edge: {edge['kind'] if edge else 'none recorded'}")
        reset = state["limit_reset"]
        if reset:
            print(f"  rate-limited until epoch {reset['resets_at']} ({reset['window']})")
    return 0


def cmd_session_mode(args: argparse.Namespace) -> int:
    """Show or change THIS session's session modes (Plan 00501 Task 3.3).

    ``get`` (the default) lists the modes; ``focus <task>`` turns focus on and
    ``focus off`` (or ``done``, ``end``, ``disable``) turns it off. ``unblock``
    (Task 6.3) ends a goal-loop block; the declared awaiting-human block is
    refused with the daemon's named error and exit code 1. The session
    is ``--session`` or the ``CLAUDE_CODE_SESSION_ID`` a Bash tool call carries.
    The daemon-wide ``get-mode``/``set-mode`` are separate and unchanged.

    Returns:
        0 on success, 1 on refusal or failure.
    """
    session_id = _mode_session_id(args)
    if session_id is None:
        return 1
    hook_input = _session_mode_request(args, session_id)
    if hook_input is None:
        print("ERROR: focus needs a task: session-mode focus <task>", file=sys.stderr)
        return 1

    result = _send_session_mode_ipc(args, hook_input)
    if result is None:
        return 1
    if args.verb == "get":
        if getattr(args, "json", False):
            print(json.dumps(result, indent=2))
        else:
            _print_session_modes(result)
        return 0
    print(result.get(SessionModeIPC.KEY_LINE, ""))
    return 1 if result.get(SessionModeIPC.KEY_OUTCOME) == "needs-task" else 0


def _mode_session_id(args: argparse.Namespace) -> str | None:
    """``--session`` or the Bash tool call's ``CLAUDE_CODE_SESSION_ID``; None after saying why."""
    session_id = (
        getattr(args, "session", None) or os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    ).strip()
    if session_id:
        return session_id
    print(
        "ERROR: no session. Run this inside the Claude Code session (a Bash tool call "
        "sets CLAUDE_CODE_SESSION_ID) or pass --session <id>.",
        file=sys.stderr,
    )
    return None


def cmd_goals(args: argparse.Namespace) -> int:
    """Turn automated goals off or back on for THIS session (Plan 00501 Task 8.3).

    ``off`` (or ``manual``) enters the ``manual-goals`` session mode, in which no
    automated goal is set or cleared; ``on`` (or ``auto``) ends it. The session
    is ``--session`` or the ``CLAUDE_CODE_SESSION_ID`` a Bash tool call carries.

    Returns:
        0 on success, 1 on failure.
    """
    session_id = _mode_session_id(args)
    if session_id is None:
        return 1
    action = (
        SessionModeIPC.ACTION_ENTER_MANUAL_GOALS
        if args.word in SessionModeIPC.GOALS_MANUAL_WORDS
        else SessionModeIPC.ACTION_EXIT_MANUAL_GOALS
    )
    result = _send_session_mode_ipc(
        args, {"action": action, SessionModeIPC.KEY_SESSION_ID: session_id}
    )
    if result is None:
        return 1
    print(result.get(SessionModeIPC.KEY_LINE, ""))
    return 0


def cmd_handlers(args: argparse.Namespace) -> int:
    """List registered handlers.

    Args:
        args: Command-line arguments

    Returns:
        0 if successful, 1 otherwise
    """
    project_path = get_project_path(getattr(args, "project_root", None))
    socket_path = _resolve_socket_path(args, project_path)
    pid_path = _resolve_pid_path(args, project_path)

    # Check if daemon is running
    pid = read_pid_file(str(pid_path))
    if pid is None:
        print("Daemon not running", file=sys.stderr)
        return 1

    # Request handlers info
    request = {"event": "_system", "hook_input": {"action": "handlers"}}
    response = send_daemon_request(socket_path, request)

    if response is None:
        return 1

    if "error" in response:
        print(f"ERROR: {response['error']}", file=sys.stderr)
        return 1

    result = response.get("result", {})
    handlers = result.get("handlers", {})

    # Machine-readable count for shell consumers (e.g. health-check.sh) so they
    # never have to scrape the human-formatted handler list.
    if getattr(args, "count", False):
        total = sum(len(handler_list) for handler_list in handlers.values())
        print(total)
        return 0

    if args.json:
        print(json.dumps(handlers, indent=2))
        return 0

    print("=== Registered Handlers ===\n")
    for event_type, handler_list in handlers.items():
        if not handler_list:
            continue
        print(f"{event_type}:")
        for handler in handler_list:
            terminal = "T" if handler.get("terminal", True) else "-"
            priority = handler.get("priority", 50)
            name = handler.get("name", "unknown")
            print(f"  [{terminal}] {priority:3d} {name}")
        print()

    return 0


def cmd_config(args: argparse.Namespace) -> int:
    """Show loaded configuration.

    Args:
        args: Command-line arguments

    Returns:
        0 if successful, 1 otherwise
    """
    try:
        project_path = get_project_path(getattr(args, "project_root", None))
    except SystemExit:
        # get_project_path already printed error message
        return 1

    config_path = project_path / ".claude" / "hooks-daemon.yaml"

    if not config_path.exists():
        print(f"No configuration file found at: {config_path}", file=sys.stderr)
        print("Run 'init-config' to create one", file=sys.stderr)
        return 1

    try:
        config = Config.load(config_path)
    except Exception as e:
        print(f"ERROR: Failed to load configuration: {e}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(config.model_dump(exclude_none=True), indent=2))
    else:
        print(f"Configuration file: {config_path}")
        print(f"Version: {config.version}")
        print("\n[Daemon]")
        print(f"  idle_timeout_seconds: {config.daemon.idle_timeout_seconds}")
        print(f"  log_level: {config.daemon.log_level.value}")
        print(f"  log_buffer_size: {config.daemon.log_buffer_size}")
        print(f"  request_timeout_seconds: {config.daemon.request_timeout_seconds}")

        from claude_code_hooks_daemon.config.models import HandlerConfig, HandlersConfig

        print("\n[Handlers]")
        # Derive the event-type list from the model class's own fields (SSoT) so
        # a group like status_line can never be silently dropped from the summary
        # (which previously hid the effective enabled/disabled state of every
        # status-line handler from introspection). Referencing the class rather
        # than ``type(config.handlers)`` keeps this working regardless of how the
        # config was constructed.
        for event_type in HandlersConfig.model_fields:
            handlers = getattr(config.handlers, event_type, {})
            if not isinstance(handlers, dict) or not handlers:
                continue
            print(f"  {event_type}:")
            for name, handler_config in handlers.items():
                # Tag-filter keys (enable_tags / disable_tags) are lists, not
                # HandlerConfig — surface them without the enabled/priority shape.
                if not isinstance(handler_config, HandlerConfig):
                    print(f"    {name}: {handler_config}")
                    continue
                enabled = "enabled" if handler_config.enabled else "disabled"
                priority = (
                    f"priority={handler_config.priority}" if handler_config.priority else "default"
                )
                print(f"    {name}: {enabled}, {priority}")

        if config.plugins.paths or config.plugins.plugins:
            print("\n[Plugins]")
            for path in config.plugins.paths:
                print(f"  path: {path}")
            for plugin in config.plugins.plugins:
                enabled = "enabled" if plugin.enabled else "disabled"
                print(f"  plugin: {plugin.path} ({enabled})")

    return 0


def _get_current_mode(args: argparse.Namespace) -> dict[str, Any] | None:
    """Best-effort query of current daemon mode before restart.

    Returns the mode result dict or None on any failure.
    Uses early returns for each failure point — restart must always proceed.

    Args:
        args: Command-line arguments (for project_root, socket/pid overrides)

    Returns:
        Mode result dict with 'mode' and 'custom_message' keys, or None
    """
    project_path = get_project_path(getattr(args, "project_root", None))
    socket_path = _resolve_socket_path(args, project_path)
    pid_path = _resolve_pid_path(args, project_path)

    pid = read_pid_file(str(pid_path))
    if pid is None:
        return None

    request = {"event": "_system", "hook_input": {"action": "get_mode"}}
    response = send_daemon_request(socket_path, request)

    if response is None or "error" in response:
        return None

    return cast("dict[str, Any]", response.get("result"))


def _print_mode_advisory(pre_mode: dict[str, Any]) -> None:
    """Print mode status advisory after restart.

    Only prints when the pre-restart mode was non-default, since that means
    the mode was lost during restart and the user needs to know.

    Args:
        pre_mode: Mode result dict from _get_current_mode
    """
    mode = pre_mode.get("mode", DaemonMode.DEFAULT.value)
    if mode == DaemonMode.DEFAULT.value:
        return

    custom_message = pre_mode.get("custom_message")

    print(f"\nMode before restart: {mode}", end="")
    if custom_message:
        print(f' (message: "{custom_message}")')
    else:
        print()
    print(f"Mode after restart:  {DaemonMode.DEFAULT.value} (reset to config default)")

    restore_cmd = f"  set-mode {mode}"
    if custom_message:
        restore_cmd += f' -m "{custom_message}"'
    print(f"\nTo restore previous mode:\n{restore_cmd}")


#: The QA runner (`scripts/qa/llm_qa.py`) stamps the lock it holds with these
#: two keys. Duplicated rather than imported: that file is a script, not an
#: importable package, and the daemon must not grow a dependency on the QA
#: harness to print an advisory. `tests/unit/qa/test_llm_qa_host_lock.py` pins
#: that the runner writes them.
_QA_STAMP_PID_KEY: Final[str] = "pid"
_QA_STAMP_CHECKOUT_KEY: Final[str] = "checkout"
#: Reported when a run holds the lock but its pid cannot be read.
_UNNAMED_HOLDER: Final[str] = "unknown"

_QA_LOCK_CANNOT_TELL: Final[str] = (
    "Could not tell whether a QA run is in progress: %s. Restarting without the warning."
)


def _qa_run_lock_holder(project_root: Path) -> str | None:
    """Return the pid recorded in the QA run lock, or None when nothing holds it.

    The lock is the host-wide one in the repository's common git dir, so a run
    in ANOTHER worktree also holds it. A holder that stamped a different
    checkout is not using this checkout's daemon, so it answers None; an
    unstamped holder cannot be excluded and still counts.

    A held lock whose pid cannot be read answers ``"unknown"``. None also
    means "cannot tell", which is logged at WARNING where it happens.

    Held-ness is decided by a NON-BLOCKING ``flock`` attempt, never by the file
    existing — the kernel releases an ``flock`` when its holder exits, so a lock
    FILE on disk says nothing about whether a lock is HELD. The QA runner's own
    refusal message makes the same point, and inverting it here would warn on
    every restart after any QA run had ever happened.
    """
    lock_path: Path | None
    try:
        lock_path = qa_host_lock_path(project_root)
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason=_QA_LOCK_CANNOT_TELL % "its lock location is unknown",
        )
        lock_path = None
    if lock_path is None or not lock_path.is_file():
        return None

    # Every other OSError answers "I cannot tell", which for an ADVISORY means
    # no restart warning. Propagating instead ended `hooks-daemon restart` with
    # a traceback — a stronger refusal than the one the caller's docstring
    # promises never to make, on the daemon's most-used recovery verb (Plan
    # 00407 N10). The window is ordinary rather than exotic: `is_file()` and
    # `os.open` are two calls, so a QA run that finishes between them unlinks
    # the file; a lock owned by another user answers EACCES to the O_RDWR open;
    # and NFS or overlayfs can refuse `flock` outright. "Cannot tell" is logged
    # at WARNING, so it is never mistaken for "no run in progress".
    fd: int | None = None
    try:
        fd = os.open(lock_path, os.O_RDWR)
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason=_QA_LOCK_CANNOT_TELL % "its lock could not be opened",
        )
        fd = None

    if fd is None:
        return None

    try:
        held = _qa_lock_is_held(fd)
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason=_QA_LOCK_CANNOT_TELL % "its lock could not be tested",
        )
        held = False
    finally:
        # Closing the descriptor releases an flock we acquired, so there is no
        # explicit LOCK_UN: one sat outside every handler here and could end
        # `restart` with a traceback (Plan 00408 Task 3.10).
        os.close(fd)
    return _recorded_qa_lock_holder(lock_path, project_root) if held else None


def _qa_lock_is_held(fd: int) -> bool:
    """Probe with a NON-BLOCKING ``flock``; any other ``OSError`` propagates.

    A lock this probe acquires is released when the caller closes ``fd``.
    """
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        # Contention is the ANSWER here, not an error: a run holds the lock.
        return True
    return False


def _recorded_qa_lock_holder(lock_path: Path, project_root: Path) -> str | None:
    """The pid a HELD lock records, or ``"unknown"`` when it cannot be read.

    Only called once contention has proved the lock is held, so an unreadable
    pid still answers "held": an unnamed holder keeps the restart warning,
    where "nothing holds it" would drop it for a run that is in progress. The
    one exception is a holder that names a DIFFERENT checkout.
    """
    try:
        recorded = lock_path.read_text(encoding="utf-8")
    except OSError as exc:
        logger.warning("QA run lock is held but its pid is unreadable (%s)", exc)
        return _UNNAMED_HOLDER
    fields = dict(line.split("=", 1) for line in recorded.splitlines() if "=" in line)
    checkout = fields.get(_QA_STAMP_CHECKOUT_KEY)
    if checkout is not None and Path(checkout).resolve() != project_root.resolve():
        return None
    return fields.get(_QA_STAMP_PID_KEY, "").strip() or _UNNAMED_HOLDER


def _warn_if_qa_run_in_progress(args: argparse.Namespace) -> None:
    """Warn — never refuse — when a restart would land mid-QA (Plan 00400 N5).

    This project's suite exercises the daemon it runs under, so restarting
    pulls the socket and pid file out from under the integration tests that use
    them. They surface as ``errored`` rather than ``failed``, which reads as
    infrastructure flakiness rather than as a consequence of the restart.

    It matters because ``daemon_restart_verifier`` recommends a restart on every
    commit: two individually-correct instructions combine into a broken QA
    result with nothing connecting them. Advisory only — an operator may need to
    restart regardless, and a refusal here would be a new way to get stuck.
    """
    project_root = getattr(args, "project_root", None)
    if project_root is None:
        return
    holder = _qa_run_lock_holder(Path(project_root))
    if holder is None:
        return
    print(
        f"WARNING: a QA run is in progress (lock held by pid {holder}). Restarting now "
        "removes the socket and pid file that its integration tests use, which shows up "
        "as 'errored' tests rather than failures. Restarting anyway.",
        file=sys.stderr,
    )


def cmd_restart(args: argparse.Namespace) -> int:
    """Restart daemon (stop + start).

    Queries the current mode before stopping so it can print an advisory
    if a non-default mode was active (since mode resets on restart).

    Args:
        args: Command-line arguments

    Returns:
        0 if daemon restarted successfully, 1 otherwise
    """
    _warn_if_qa_run_in_progress(args)

    # Query current mode before stopping (best-effort, ignore failures)
    pre_mode = _get_current_mode(args)

    # Stop daemon. If stop fails the old daemon may still be alive; starting
    # then would hit cmd_start's REUSE gate ("Daemon already running", exit 0)
    # and restart would FALSELY report success while the OLD code keeps
    # running. Fail fast: abort with the stop return code and never start.
    stop_rc = cmd_stop(args)
    if stop_rc != 0:
        print(
            "ERROR: failed to stop the running daemon; aborting restart so a "
            "stale daemon is not left running undetected",
            file=sys.stderr,
        )
        return stop_rc

    # Start daemon
    time.sleep(0.5)  # Brief delay between stop and start
    result = cmd_start(args)

    # After successful start, print mode advisory if non-default mode was lost
    if result == 0 and pre_mode is not None:
        _print_mode_advisory(pre_mode)
    if result == 0:
        _warn_if_venv_not_built_for_source(get_project_path(getattr(args, "project_root", None)))

    return result


def _warn_if_venv_not_built_for_source(project_root: Path) -> None:
    """Warn on stderr when this CLI's venv is not proven built for the source (N469).

    ``start`` forks this process, so the daemon runs from the same venv:
    ``sys.prefix``. Building one here could not move the daemon onto it, and
    when the fingerprint-keyed venv IS this one a rebuild would replace the
    interpreter this process is running, so the fix is named instead.
    """
    reason = venv_lock_drift(_daemon_untracked_dir(project_root).parent, Path(sys.prefix))
    if reason is None:
        return
    for line in venv_lock_drift_lines(reason, daemon_cli_command("repair")):
        print(line, file=sys.stderr)


def cmd_repair(args: argparse.Namespace) -> int:
    """Repair venv by running uv sync.

    Fixes broken venvs caused by environment switching (container/host),
    Python version changes, or stale editable install .pth files.

    Args:
        args: Command-line arguments

    Returns:
        0 if repair succeeded, 1 otherwise
    """
    project_root = get_project_path(getattr(args, "project_root", None))

    print("Repairing venv...")

    # Stop daemon first if running
    pid_path = _resolve_pid_path(args, project_root)
    pid = read_pid_file(str(pid_path))
    if pid is not None:
        print("Stopping running daemon first...")
        cmd_stop(args)
        time.sleep(0.5)

    # Plan 00099: target the current Python-environment's fingerprint-keyed
    # venv so concurrent environments (container vs host, different Pythons)
    # each repair their own venv without clobbering the other.
    #
    # Plan 00456: everything is keyed on the DAEMON dir, exactly as bash
    # ensure_venv and the resolver key it. In a client install that is
    # {project}/.claude/hooks-daemon, and keying on the project root instead
    # took a different lock, named a venv the resolver's slug check refuses,
    # and ran uv sync against the client's own project.
    daemon_dir = _daemon_untracked_dir(project_root).parent
    venv_path = daemon_dir / "untracked" / f"venv-{python_venv_fingerprint(daemon_dir)}"
    env = os.environ.copy()
    env["UV_PROJECT_ENVIRONMENT"] = str(venv_path)

    # Plan 00100 Task 4.3: the sync runs under the same build lock as bash
    # ensure_venv, so a daemon starting alongside this repair waits for it
    # and reuses the result instead of rebuilding into the same directory.
    log = build_log_path(daemon_dir, _fingerprint_of(venv_path))
    try:
        with venv_lock(daemon_dir, on_wait=print, holder="repair", log=log):
            rc = _repair_venv_locked(daemon_dir, venv_path, env)
        if rc == 0:
            _repair_pre_push_hook(project_root)
        return rc
    except VenvLockTimeout as exc:
        print(f"ERROR: {exc}")
        return 1
    except FileNotFoundError as exc:
        # NOT "install uv": only the spawn itself can mean a missing
        # toolchain, and that is caught at the spawn (_repair_venv_locked).
        # Reaching here means some OTHER path is missing -- the venv lock
        # races by construction -- and naming uv would send the reader to fix
        # something that is not broken.
        print(f"ERROR: venv repair could not run: {exc}")
        return 1
    except subprocess.TimeoutExpired as exc:
        # The same handler covers both bounded subprocesses (uv sync and the
        # import verification). Name the timed-out command rather than always
        # blaming uv sync.
        timed_out = exc.cmd if isinstance(exc.cmd, str) else " ".join(map(str, exc.cmd))
        print(f"ERROR: command timed out after {exc.timeout} seconds: {timed_out}")
        return 1


def _fingerprint_of(venv_path: Path) -> str:
    """The fingerprint a ``venv-<fingerprint>`` directory is named by."""
    return venv_path.name.removeprefix(_VENV_DIR_PREFIX + "-")


def _repair_pre_push_hook(project_root: Path) -> None:
    """Reinstall the default-branch landing hook (Plan 00655) and say what happened.

    A hook that cannot be written is reported, not fatal: the venv repair the
    caller asked for has already succeeded, and the hook fails open anyway.
    """
    from claude_code_hooks_daemon import pre_push_guard

    try:
        print(f"pre-push hook: {pre_push_guard.install_pre_push_hook(project_root)}")
    except OSError as exc:
        print(f"WARNING: pre-push hook could not be installed: {exc}")


def _repair_venv_locked(daemon_dir: Path, venv_path: Path, env: dict[str, str]) -> int:
    """The mutating half of ``cmd_repair``; the caller holds the venv build lock.

    Records how the repair ended (Plan 00555 Task 2.7) in the last-result
    record every build path writes, and starts the fingerprint's build log the
    bash drivers also write.
    """
    fingerprint = _fingerprint_of(venv_path)
    log = build_log_path(daemon_dir, fingerprint)
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(f"venv repair started in {daemon_dir}\n")
    try:
        rc = _sync_and_verify_venv(daemon_dir, venv_path, env, log)
    except Exception:
        write_build_result(daemon_dir, fingerprint, "failed", 1, log)
        raise
    write_build_result(daemon_dir, fingerprint, "succeeded" if rc == 0 else "failed", rc, log)
    return rc


def _sync_and_verify_venv(daemon_dir: Path, venv_path: Path, env: dict[str, str], log: Path) -> int:
    """``uv sync`` into ``venv_path`` and verify it imports; uv's failure text goes to ``log``."""
    # The uv the bash build and the gate use, ~/.local/bin included (Plan
    # 00456 review B2): a bare "uv" misses it wherever PATH does.
    uv = find_uv()
    if uv is None:
        print(
            "ERROR: 'uv' not found on PATH or in ~/.local/bin. "
            "Install with: curl -LsSf https://astral.sh/uv/install.sh | sh"
        )
        return 1
    # Plan 00555 Task 3.1: ``dev`` is an optional-dependencies extra, which a
    # bare sync omits. A self-install is where the daemon is developed, so it
    # gets the extra; a client install must not (run_semgrep_check.sh relies on
    # that). Same layout rule as bash create_venv_at_path.
    sync_argv = [uv, "sync"] if is_client_daemon_dir(daemon_dir) else [uv, "sync", "--extra", "dev"]
    try:
        result = subprocess.run(  # nosec B603 - uv resolved by find_uv, no user input
            sync_argv,
            cwd=str(daemon_dir),
            env=env,
            capture_output=True,
            text=True,
            timeout=_UV_SYNC_TIMEOUT_SECONDS,
        )
    except FileNotFoundError:
        # Scoped to the SPAWN: this is the only place a FileNotFoundError
        # means the uv binary is absent rather than some path the repair
        # touched on the way here.
        print(
            "ERROR: 'uv' not found. Install with: curl -LsSf https://astral.sh/uv/install.sh | sh"
        )
        return 1
    if result.returncode != 0:
        print(f"ERROR: uv sync failed (exit {result.returncode})")
        if result.stderr:
            print(result.stderr)
            with log.open("a") as handle:
                handle.write(result.stderr)
        return 1

    # Plan 00555: the venv is keyed on a fingerprint whose py{MM} tag names the
    # interpreter that computed it. A sync that built the venv with another
    # minor (uv honours .python-version / requires-python, not our tag) would
    # leave a venv whose directory name lies about its interpreter, and the
    # drift would reappear on the next system upgrade unnoticed.
    expected = fingerprint_major_minor(venv_path.name.removeprefix(_VENV_DIR_PREFIX + "-"))
    built = venv_cfg_major_minor(venv_path)
    if expected is not None and built is not None and built != expected:
        print(
            f"ERROR: uv sync built {venv_path} with Python {built[0]}.{built[1]}, but its "
            f"fingerprint names Python {expected[0]}.{expected[1]}; refusing to call it repaired"
        )
        return 1

    print("Venv repaired successfully.")

    # Verify the repair worked
    venv_python = venv_path / "bin" / "python"
    if venv_python.is_file() and not venv_interpreter_usable(venv_python):
        print(f"ERROR: venv repaired but its interpreter is unusable: {venv_python}")
        return 1
    try:
        verify = subprocess.run(  # nosec B603 - venv python with hardcoded import check
            [str(venv_python), "-c", "import claude_code_hooks_daemon; print('OK')"],
            capture_output=True,
            text=True,
            timeout=_VERIFY_IMPORT_TIMEOUT_SECONDS,
        )
    except FileNotFoundError:
        # A sync that reported success but left no interpreter behind. The
        # missing file is the VENV's python, never uv, so say which.
        print(f"ERROR: venv repaired but its interpreter is missing: {venv_python}")
        return 1
    if verify.returncode == 0:
        print("Verification: import claude_code_hooks_daemon OK")
        _record_repaired_venv_lock(daemon_dir, venv_path)
        return _judge_repaired_venv_is_resolved(daemon_dir, venv_path)
    print("WARNING: Venv repaired but import check failed:")
    print(verify.stderr)
    return 1


def _judge_repaired_venv_is_resolved(daemon_dir: Path, venv_path: Path) -> int:
    """Return 0 only when the resolver now names the venv this repair just built.

    Plan 00555 Task 2.1: the repair targets the running interpreter's
    fingerprint, while the resolver is metadata-first and can prefer another
    usable venv. A repair that leaves the resolver on that other venv has not
    repaired what hooks will run, so it is reported as failed rather than done.
    """
    resolved, _steps = resolve_existing_venv_python_with_diagnostics(daemon_dir)
    if resolved is not None and resolved.parent.parent.resolve() == venv_path.resolve():
        return 0
    named = "no venv" if resolved is None else str(resolved.parent.parent)
    print(
        f"ERROR: venv repaired at {venv_path}, but the resolver selects {named} for this "
        "path, so hooks will not run from the repaired venv"
    )
    return 1


def _record_repaired_venv_lock(daemon_dir: Path, venv_path: Path) -> None:
    """Record the lock a repaired venv was synced for, as bash ``ensure_venv`` does.

    Plan 00474 N469: without it the resolver cannot rank the repaired venv
    first, and the stale-venv advisory that names ``repair`` cannot see that it
    ran. The venv works either way, so a failure is a warning, not a failed repair.
    """
    from claude_code_hooks_daemon.version import __version__

    fingerprint = venv_path.name.removeprefix(_VENV_DIR_PREFIX + "-")
    error = _write_venv_metadata(venv_path, fingerprint, f"v{__version__}", daemon_dir)
    if error is not None:
        print(f"WARNING: venv repaired, but its lock metadata was not written: {error}")


# Plan 00099: venv directories that the fingerprint-keyed scheme recognises.
# Any untracked/ subdirectory named "venv" or matching "venv-<fingerprint>/"
# is considered a candidate for listing and pruning.
_VENV_DIR_PREFIX = "venv"
_VENV_STAMP_FILENAME = ".daemon-version"
_LEGACY_VENV_DIR_NAME = "venv"


def _read_venv_stamp(venv_dir: Path) -> str:
    stamp = venv_dir / _VENV_STAMP_FILENAME
    if stamp.is_file():
        try:
            return stamp.read_text().strip()
        except OSError:
            return ""
    return ""


def _directory_size_bytes(path: Path) -> int:
    total = 0
    for entry in path.rglob("*"):
        try:
            if entry.is_file() and not entry.is_symlink():
                total += entry.stat().st_size
        except OSError as exc:
            print(
                f"warning: could not stat {entry} while sizing {path}: {exc}",
                file=sys.stderr,
            )
    return total


def _human_bytes(size: int) -> str:
    units = ["B", "KB", "MB", "GB"]
    value = float(size)
    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"


def _read_project_handler_health(
    project_path: Path,
) -> "ProjectHandlerHealthState":
    """Read the daemon's persisted project-handler load-failure state (Plan 00143).

    Resolves the state file deterministically from the project root (no
    ProjectContext singleton dependency), so ``status`` / ``health`` / ``check``
    can surface a degraded-protection signal whenever the running daemon skipped
    a project handler at startup.
    """
    from claude_code_hooks_daemon.daemon.project_handler_health import (
        read_load_failures_at,
    )

    return read_load_failures_at(_daemon_untracked_dir(project_path))


def _load_project_handlers(config: "Config", project_path: Path) -> list[Any]:
    """Discover this project's own handler instances for a generator.

    Shared by ``generate-docs`` and ``generate-playbook``. It is factored out
    because those two had drifted: ``generate-docs`` loaded project handlers and
    ``generate-playbook`` did not, so every project-handler acceptance test was
    silently absent from the release gate while the generator's branch for them
    sat there fully tested and never reached. Two copies of five lines is how
    that happened, so there is now one copy.

    Returns an empty list when project handlers are disabled or the configured
    directory does not exist — neither is an error, and a generator with nothing
    to add must still render the rest of the document.
    """
    return [handler for _event_type, handler in _discover_project_handlers(config, project_path)]


def _discover_project_handlers(config: "Config", project_path: Path) -> list[tuple[Any, Any]]:
    """This project's handlers as ``(EventType, handler)`` pairs; empty when none."""
    if not config.project_handlers.enabled:
        return []

    from claude_code_hooks_daemon.handlers.project_loader import ProjectHandlerLoader
    from claude_code_hooks_daemon.utils.repo_relative_path import expand_repo_root_token

    handlers_path = Path(expand_repo_root_token(config.project_handlers.path, project_path))
    if not handlers_path.is_absolute():
        handlers_path = project_path / handlers_path
    if not handlers_path.exists():
        return []

    return list(ProjectHandlerLoader.discover_handlers(handlers_path))


def _collect_enforcement_status_lines(project_path: Path) -> list[str]:
    """Surface downgraded handler enforcement at `check` time (Plan 00296 T4.1).

    Some handlers decide their strictness from what they find on disk (an
    `llm:` script in `package.json`, a resolvable linter binary) — when that
    probe comes up empty, enforcement quietly drops to advisory-only with
    nothing saying so outside the handler's own source. `Handler.get_
    enforcement_status()` lets a handler declare that posture; this collects
    it from the built-in handlers known to have one, evaluated at the
    repository root and every `projects:`-declared root.

    Deliberately narrow rather than iterating every registered handler: most
    handlers have no such probe (the base default is `[]`), and instantiating
    the full handler set here — bypassing the registry, config filtering and
    daemon lifecycle — would be the wrong tool for a `handlers`-wide sweep.
    This targets the handlers known to degrade silently: the three whose
    posture comes from disk, plus ``subagent_full_qa_blocker``, which is inert
    when enabled with no declared patterns (Plan 00463). Another is added the
    same way.

    Best-effort: config-load failure here must not break `check`, which is
    also used to diagnose a broken config — so any error falls back to
    single-project (repository root only).

    Returns:
        Advisory lines, or an empty list when every probed handler is nominal
        at every evaluated root.
    """
    from claude_code_hooks_daemon.constants import EventID, HandlerID
    from claude_code_hooks_daemon.constants.config import ConfigKey
    from claude_code_hooks_daemon.core.workspace import ProjectRegistry
    from claude_code_hooks_daemon.handlers.post_tool_use.lint_on_edit import LintOnEditHandler
    from claude_code_hooks_daemon.handlers.post_tool_use.validate_eslint_on_write import (
        ValidateEslintOnWriteHandler,
    )
    from claude_code_hooks_daemon.handlers.pre_tool_use.npm_command import NpmCommandHandler
    from claude_code_hooks_daemon.handlers.pre_tool_use.subagent_full_qa_blocker import (
        SubagentFullQaBlockerHandler,
    )
    from claude_code_hooks_daemon.handlers.registry import (
        apply_handler_config,
        apply_handler_options,
    )

    config_file = project_path / ".claude" / "hooks-daemon.yaml"
    registry: ProjectRegistry
    config: Config | None = None
    full_qa_settings: dict[str, Any] = {}
    try:
        config_dict = ConfigLoader.load(config_file) if config_file.exists() else {}
        config = Config.model_validate(config_dict)
        registry = ProjectRegistry.from_config(config, project_path)
        full_qa_settings = (
            _build_handler_config_mapping(config)
            .get(EventID.PRE_TOOL_USE.config_key, {})
            .get(HandlerID.SUBAGENT_FULL_QA_BLOCKER.config_key, {})
        )
    except (PydanticValidationError, OSError, ValueError):
        registry = ProjectRegistry.single_project(project_path)

    roots = [registry.project_root, *(project.root for project in registry.projects)]

    # Construction alone probes project state (npm_command,
    # validate_eslint_on_write) this function never reads -- their posture is
    # decided per-root below via get_enforcement_status(), not from that
    # constructor default. A daemon-driven `check` may run with no live
    # ProjectContext (that singleton is initialised at daemon startup, and
    # this CLI command talks to config files directly), so both handlers are
    # given `project_path` explicitly instead of relying on that singleton.
    probes: list[tuple[str, Any]] = [
        ("pre_tool_use", NpmCommandHandler(project_root=project_path)),
        ("post_tool_use", LintOnEditHandler()),
        ("post_tool_use", ValidateEslintOnWriteHandler(workspace_root=project_path)),
    ]
    handlers = [handler for _, handler in probes]
    for event_key, handler in probes:
        handler._project_registry = registry
        # Probed with its configured options, as the registry would run it
        # (Plan 00466 N15): built bare, lint_on_edit probed every language.
        if config is not None:
            event_block = getattr(config.handlers, event_key)
            apply_handler_options(handler, handler_options(event_block.get(handler.config_key)))
            handler._project_languages = config.daemon.languages

    # Asked only when ENABLED: off is its shipped default (Plan 00463), not a
    # degraded state. Its posture comes from its declaration (patterns AND
    # scope), not from disk, so it is configured by the registry's own injector.
    if full_qa_settings.get(ConfigKey.ENABLED):
        full_qa = SubagentFullQaBlockerHandler()
        apply_handler_config(full_qa, full_qa_settings, handler_options(full_qa_settings))
        handlers.append(full_qa)

    statuses: list[str] = []
    seen: set[str] = set()
    for handler in handlers:
        for root in roots:
            for status in handler.get_enforcement_status(root):
                if status not in seen:
                    seen.add(status)
                    statuses.append(status)
    return statuses


def _collect_secret_redaction_status_lines(project_path: Path) -> list[str]:
    """Surface a degraded configured secret-term list path at `check` time (Plan 00305 Task 1.3).

    The redaction module silently replaces an absolute or home-relative
    configured word-list path with its built-in default (correct per the
    zero-absolute-paths ruling, Plan 00303) -- but the only prior evidence
    was a `logger.warning`, and secret-term blocking then stops enforcing
    with nothing a human is likely to see. This reads the same config option
    the redaction module reads at runtime and reports the same degrade
    through its own describe-degradation helper.

    Iterates the same `ProjectRegistry` roots as
    `_collect_enforcement_status_lines` (Plan 00306 Task 2.1): a
    `projects:`-declared sub-root can carry its OWN
    `.claude/hooks-daemon.yaml` with its own `secret_word_list_path`, and
    reading only the primary root's config left that degrade silently
    unreported -- `check` printed OK while a sub-project's secret-term
    blocking was inert.

    Best-effort: config-load failure at any single root here must not break
    `check`, which is also used to diagnose a broken config -- a failing
    root reports nothing rather than raising, and other roots are still
    checked.

    Returns:
        Advisory lines (order-preserving, de-duplicated), or an empty list
        when nothing is configured or every configured value is
        unproblematic at every evaluated root.
    """
    from claude_code_hooks_daemon.core.workspace import ProjectRegistry
    from claude_code_hooks_daemon.utils import secret_redaction

    config_file = project_path / ".claude" / "hooks-daemon.yaml"
    registry: ProjectRegistry
    try:
        config_dict = ConfigLoader.load(config_file) if config_file.exists() else {}
        config = Config.model_validate(config_dict)
        registry = ProjectRegistry.from_config(config, project_path)
    except (PydanticValidationError, OSError, ValueError):
        registry = ProjectRegistry.single_project(project_path)

    roots = [registry.project_root, *(project.root for project in registry.projects)]

    messages: list[str] = []
    seen: set[str] = set()
    for root in roots:
        root_config_file = root / ".claude" / "hooks-daemon.yaml"
        try:
            root_config_dict = (
                ConfigLoader.load(root_config_file) if root_config_file.exists() else {}
            )
            root_config = Config.model_validate(root_config_dict)
        except (PydanticValidationError, OSError, ValueError):
            continue

        options = handler_options(root_config.handlers.pre_tool_use.get("sensitive_content"))
        configured = options.get("secret_word_list_path")
        degradation = secret_redaction.describe_word_list_path_degradation(configured)
        if degradation is None:
            continue
        message = f"{root}: {degradation}"
        if message not in seen:
            seen.add(message)
            messages.append(message)
    return messages


def _format_project_handler_health_lines(
    state: "ProjectHandlerHealthState",
) -> list[str]:
    """Format the project-handler health section shared by status/health/check.

    Returns a loud degraded block when handlers failed to load, or a single
    OK line when clean. Single source of truth so all three commands agree.
    """
    if not state.is_degraded:
        return ["  OK — all project handlers loaded"]

    lines = [
        f"  DEGRADED — {state.failed_count} project handler(s) FAILED to load "
        "and are NOT protecting this session:",
    ]
    for failure in state.failures:
        lines.append(f"    ⚠️  {failure.event_dir}/{failure.filename} ({failure.reason})")
    lines.append(
        "  Fix the handler(s), then restart the daemon — the signal clears only "
        "after a restart reloads them. Diagnose with: "
        f"{daemon_cli_command('validate-project-handlers')}"
    )
    return lines


def _live_venv_realpaths(project_root: Path) -> frozenset[Path]:
    """Return the real directories of the venvs that are live right now.

    The rule lives in ``paths.live_venv_realpaths`` (Plan 00517 Tasks 3.0, 3.1),
    shared with the stdlib-only ``list-stale-venvs`` script. It is keyed on the
    DAEMON dir, the directory the resolver and bash ``ensure_venv`` key venvs
    on, which differs from ``project_root`` in a client install.
    """
    return live_venv_realpaths(_daemon_untracked_dir(project_root).parent)


def _current_venv_fingerprint(project_root: Path) -> str:
    """Return the fingerprint of the venv the resolver selects, as ``list-venvs`` shows it.

    Asks ``paths.current_venv_dir`` (the one resolver, keyed on the DAEMON dir)
    and never hashes a fingerprint from ``project_root``, so the name is that of
    a real venv in both install modes.
    """
    daemon_dir = _daemon_untracked_dir(project_root).parent
    return current_venv_dir(daemon_dir).name.removeprefix(_VENV_DIR_PREFIX + "-")


def _enumerate_venvs(project_root: Path, include_size: bool = True) -> list[dict[str, Any]]:
    """Return metadata dicts for every venv directory under the daemon's untracked/.

    Detects both fingerprint-keyed ``venv-<fp>/`` and legacy ``venv/`` paths.
    Each entry: fingerprint, path, real_path, is_symlink, stamped_version,
    size_bytes, is_current, is_legacy, verdict (``stale`` / ``unproven`` /
    ``keep``, from ``paths.classify_venv``, the one staleness rule) and
    verdict_reason.

    ``include_size=False`` skips the (potentially expensive, ~187 MB) recursive
    directory walk and reports ``size_bytes=0`` — used on the hot daemon-start
    path where only cheap name/stamp fields are needed to SELECT reclaimable
    venvs before sizing just those (Plan 00181 Task 4.2).

    Plan 00184: a venv directory name may be a SYMLINK to another venv
    directory under the same ``untracked/`` (e.g. left behind by a
    fingerprint-scheme migration). Entries whose realpath coincides are
    DEDUPED to a single entry (preferring the real, non-symlink directory) so
    the same bytes are never counted twice. ``is_current`` is the UNION of the
    fingerprint-match predicate and "this is the venv the bootstrap resolver
    (``resolve_existing_venv_python``) actually selects" — the latter is the
    one the running daemon and hook forwarders truly use, and must never be
    silently unprotected merely because its directory name's fingerprint
    doesn't match the current interpreter's fingerprint.
    """
    untracked = _daemon_untracked_dir(project_root)
    if not untracked.is_dir():
        return []

    # Keyed on the daemon dir, like the resolver and bash ``ensure_venv``.
    current_fp = python_venv_fingerprint(untracked.parent)
    live_realpaths = _live_venv_realpaths(project_root)
    verdicts = {str(v.path): v for v in classify_untracked_venvs(untracked.parent)}
    raw_entries: list[dict[str, Any]] = []

    for child in sorted(untracked.iterdir()):
        if not child.is_dir():
            continue
        name = child.name
        if name == _LEGACY_VENV_DIR_NAME:
            fingerprint = ""
            is_legacy = True
        elif name.startswith(_VENV_DIR_PREFIX + "-"):
            fingerprint = name[len(_VENV_DIR_PREFIX) + 1 :]
            is_legacy = False
        else:
            continue

        # pyvenv.cfg is the file that defines a venv; an interpreter file proves nothing.
        if not (child / "pyvenv.cfg").is_file():
            continue

        real_path = child.resolve()
        is_symlink = child.is_symlink()
        verdict = verdicts.get(str(child))
        is_current = ((not is_legacy) and (fingerprint == current_fp)) or (
            real_path in live_realpaths
        )

        raw_entries.append(
            {
                "fingerprint": fingerprint,
                "path": str(child),
                "real_path": str(real_path),
                "is_symlink": is_symlink,
                "stamped_version": _read_venv_stamp(child),
                "size_bytes": _directory_size_bytes(child) if include_size else 0,
                "is_current": is_current,
                "is_legacy": is_legacy,
                "verdict": verdict.verdict if verdict else VENV_KEEP,
                "verdict_reason": verdict.reason if verdict else "",
            }
        )

    # Dedupe entries that resolve to the same real directory (symlink + its
    # target both scanned as separate names). Prefer the entry whose own name
    # is NOT a symlink (the real directory); ties broken by iteration order
    # (already sorted by name), so the choice is deterministic.
    deduped: dict[str, dict[str, Any]] = {}
    for entry in raw_entries:
        real_path_key = entry["real_path"]
        existing = deduped.get(real_path_key)
        if existing is None:
            deduped[real_path_key] = entry
            continue
        if existing["is_symlink"] and not entry["is_symlink"]:
            deduped[real_path_key] = entry
        # else: keep the existing (already non-symlink, or first-seen tie)

    return list(deduped.values())


def _entries_with_verdict(entries: list[dict[str, Any]], verdict: str) -> list[dict[str, Any]]:
    """Select the venvs the one staleness rule (``paths.classify_venv``) gave ``verdict``.

    Never the current venv (the fingerprint match or the live venv), and never a
    symlink venv name: its target is either the deduped real entry or a foreign
    path outside this accounting (Plan 00184).
    """
    return [
        entry
        for entry in entries
        if entry["verdict"] == verdict and not entry["is_current"] and not entry["is_symlink"]
    ]


def _stale_venv_entries(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Venvs proven stale: the only ones any automatic or bulk cleanup may remove."""
    return _entries_with_verdict(entries, VENV_STALE)


def _unproven_venv_entries(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Venvs the code cannot prove stale: surfaced with evidence, never bulk-removed."""
    return _entries_with_verdict(entries, VENV_UNPROVEN)


# How long the start-time venv cleanup waits for the venv build lock. A build
# holding it means a venv is in flux, so the cleanup skips this start and the
# next one retries; it must never delay a start.
_VENV_CLEANUP_LOCK_SECONDS = 5.0


def _cleanup_proven_stale_venvs(project_root: Path) -> list[Path]:
    """Remove every venv proven stale; return the paths removed (Plan 00517 Task 4.1).

    Runs from daemon start, which restart and provision both go through. Only
    the one staleness rule's ``stale`` verdict is removed, never an UNPROVEN
    venv, the live venv or the current fingerprint's. A stale venv a process is
    still using (a peer started before the lock changed) is left for a later
    start. Removal holds the venv build lock, so it cannot race
    ``ensure_venv``; the common nothing-to-remove case takes no lock and walks
    no directory.
    """
    entries = _enumerate_venvs(project_root, include_size=False)
    if not _stale_venv_entries(entries):
        return []
    # /proc here cannot see a process in a peer container sharing this checkout
    # through a bind mount, so while any other host's runtime set is not PROVEN
    # dead the removal is manual only (`prune-venvs --stale --force`).
    peers = peer_runtime_sets_not_proven_dead(project_root)
    if peers:
        logger.info("Kept stale venvs: host(s) %s may share this checkout", ", ".join(peers))
        return []
    daemon_dir = _daemon_untracked_dir(project_root).parent
    removed: list[Path] = []
    with venv_lock(daemon_dir, _VENV_CLEANUP_LOCK_SECONDS, holder="cleanup"):
        stale = _stale_venv_entries(_enumerate_venvs(project_root, include_size=False))
        scan = processes_using_venvs([Path(entry["path"]) for entry in stale])
        if scan.unreadable:
            logger.info("Kept stale venvs: %d process(es) could not be read", scan.unreadable)
            return []
        in_use = scan.users
        for entry in stale:
            venv = Path(entry["path"])
            if in_use[venv]:
                logger.info("Kept stale venv %s: process %d uses it", venv, in_use[venv][0].pid)
                continue
            try:
                shutil.rmtree(venv)
            except OSError as exc:
                log_and_continue(
                    logger,
                    exc,
                    reason=f"a stale venv {venv} that cannot be removed is retried by the next start",
                )
                continue
            logger.info("Removed stale venv: %s (%s)", venv, entry["verdict_reason"])
            removed.append(venv)
    return removed


def _stale_venv_advisory(project_root: Path) -> str | None:
    """Build a daemon-start advisory about proven-stale venvs still on disk.

    Rebuilt on the single staleness rule (Plan 00517 Task 4.2). The start-time
    cleanup removes proven-stale venvs first; whatever is still here is reported
    with the guarded ``prune-venvs`` command. Sizing is lazy: the cheap
    ``include_size=False`` enumeration SELECTS candidates first, then only the
    stale venvs are walked for their size, so the common "nothing to reclaim"
    case does zero disk walks on the hot start path.

    Returns the advisory string, or ``None`` when there is nothing to reclaim.
    """
    entries = _enumerate_venvs(project_root, include_size=False)
    stale = _stale_venv_entries(entries)
    if not stale:
        return None

    total_bytes = sum(_directory_size_bytes(Path(entry["path"])) for entry in stale)
    count = len(stale)
    plural = "s" if count != 1 else ""
    return (
        f"💿 {count} stale venv{plural} ({_human_bytes(total_bytes)}) can be "
        f"reclaimed. Run `prune-venvs --stale --force` to remove them."
    )


# Known accumulating writers under the daemon untracked dir (Plan 00181). Each
# entry is (display_name, path-relative-to-untracked, is_dir). These are the
# paths the retention work in this plan bounds; the disk-usage report sums them
# so the operator can see accumulation and what a prune would reclaim.
_DISK_USAGE_WRITERS: tuple[tuple[str, str, bool], ...] = (
    ("transcripts", "transcripts", True),
    ("thread-registry", "thread-registry", True),
    ("context-sidecar", "context-sidecar", True),
    ("payload-capture", "payload-capture", True),
    ("logs/hooks", "logs/hooks", True),
    ("supervise/decision.log", "supervise/decision.log", False),
    ("hook-errors.log", "hook-errors.log", False),
)
_HOOK_ERROR_BACKUP_GLOB = "hook-errors.log.*"


def _collect_disk_usage(project_root: Path) -> list[dict[str, Any]]:
    """Report per-writer accumulation under the daemon untracked dir.

    Pure reporting (Plan 00181 Task 5.1) — never deletes anything. Each row is
    ``{name, path, size_bytes, reclaimable_bytes}``. Missing paths report size 0
    rather than raising, so the report is robust on a fresh project. Sizes for
    the auto-reaped writers are informational (they are bounded automatically);
    ``reclaimable_bytes`` is populated for the operator-actionable items —
    rotated ``hook-errors.log.*`` backups and stale/legacy venvs.
    """
    untracked = _daemon_untracked_dir(project_root)
    rows: list[dict[str, Any]] = []

    for name, rel, is_dir in _DISK_USAGE_WRITERS:
        target = untracked / rel
        if is_dir:
            size = _directory_size_bytes(target) if target.is_dir() else 0
        else:
            size = target.stat().st_size if target.is_file() else 0
        rows.append({"name": name, "path": str(target), "size_bytes": size, "reclaimable_bytes": 0})

    # Rotated hook-errors.log backups are fully reclaimable (the live log is the
    # only one that matters); they are already count/age-bounded on rotation.
    backups = sorted(untracked.glob(_HOOK_ERROR_BACKUP_GLOB)) if untracked.is_dir() else []
    backup_size = 0
    for backup in backups:
        if backup.is_file():
            backup_size += backup.stat().st_size
    rows.append(
        {
            "name": "hook-errors.log.* backups",
            "path": str(untracked),
            "size_bytes": backup_size,
            "reclaimable_bytes": backup_size,
        }
    )

    # Venvs: total footprint plus what `prune-venvs` would reclaim (stale/legacy,
    # never the current fingerprint). This is the biggest single number.
    entries = _enumerate_venvs(project_root)
    reclaimable = _stale_venv_entries(entries)
    rows.append(
        {
            "name": "venvs",
            "path": str(untracked),
            "size_bytes": sum(entry["size_bytes"] for entry in entries),
            "reclaimable_bytes": sum(entry["size_bytes"] for entry in reclaimable),
        }
    )

    return rows


def cmd_disk_usage(args: argparse.Namespace) -> int:
    """Report daemon untracked/ disk accumulation and reclaimable space.

    Read-only (Plan 00181 Task 5.1): never deletes. ``--json`` emits the raw
    rows; otherwise a human table with per-writer sizes, a reclaimable column,
    and TOTAL / TOTAL-reclaimable footers, pointing at the guarded prune paths.
    """
    project_root = Path(get_project_path(getattr(args, "project_root", None)))
    rows = _collect_disk_usage(project_root)

    if getattr(args, "json", False):
        print(json.dumps(rows, indent=2))
        return 0

    total = sum(row["size_bytes"] for row in rows)
    total_reclaimable = sum(row["reclaimable_bytes"] for row in rows)

    print(f"Daemon untracked/ disk usage — {_daemon_untracked_dir(project_root)}")
    print()
    print(f"{'Writer':<28} {'Size':>12} {'Reclaimable':>14}")
    print("-" * 56)
    for row in rows:
        reclaimable = _human_bytes(row["reclaimable_bytes"]) if row["reclaimable_bytes"] else "-"
        print(f"{row['name']:<28} {_human_bytes(row['size_bytes']):>12} {reclaimable:>14}")
    print("-" * 56)
    print(f"{'TOTAL':<28} {_human_bytes(total):>12} {_human_bytes(total_reclaimable):>14}")
    print()
    print(
        "Auto-reaped writers (transcripts, thread-registry, context-sidecar, "
        "payload-capture, logs) are bounded on daemon start. The supervisor's "
        "decision.log is capped at 4 MiB by the supervisor itself, at write time."
    )
    print(
        "Reclaim proven-stale venvs with `prune-venvs --stale --force`; venvs the "
        "code cannot prove stale are listed by `list-venvs`."
    )
    return 0


def cmd_check_permissions(args: argparse.Namespace) -> int:
    """Report (and optionally fix) group/other-writable daemon artefacts.

    Plan 00239. The daemon formerly daemonised with ``umask(0)``, so everything
    it created landed world-writable. Fixing the umask governs future creates and
    retro-fixes nothing, so an already-deployed daemon keeps its exposed files
    until this is run — which is why the fix needs a batch guard as well as a
    write-time one.

    Exits 1 while findings remain, so it is usable as a CI / upgrade gate.
    ``--fix`` strips group and other bits (owner bits untouched, so directories
    stay traversable).
    """
    project_root = Path(get_project_path(getattr(args, "project_root", None)))
    untracked_dir = _daemon_untracked_dir(project_root)
    # The socket is deliberately 0660 via an explicit post-bind chmod.
    findings = audit_untracked_permissions(untracked_dir, exempt=[get_socket_path(project_root)])

    if not findings:
        print(f"No group/other-writable daemon artefacts under {untracked_dir}")
        return 0

    print(f"Group/other-writable daemon artefacts under {untracked_dir}:")
    print()
    for finding in findings:
        print(f"  {finding.describe()}")
    print()

    if not getattr(args, "fix", False):
        print(f"{len(findings)} finding(s). Re-run with --fix to strip group/other bits.")
        print(
            "These predate the umask fix: a umask governs creates, so existing "
            "files keep the mode they were created with."
        )
        return 1

    changed = tighten_permissions(findings)
    print(f"Tightened {len(changed)} of {len(findings)} artefact(s) to owner-only.")
    remaining = audit_untracked_permissions(untracked_dir, exempt=[get_socket_path(project_root)])
    if remaining:
        print(f"WARNING: {len(remaining)} artefact(s) could not be tightened.")
        return 1
    return 0


def cmd_list_venvs(args: argparse.Namespace) -> int:
    """List all Plan 00099 fingerprint-keyed venvs (plus any legacy venv).

    Args:
        args: Command-line arguments; ``--json`` emits machine-readable output.

    Returns:
        0 on success.
    """
    project_root = Path(get_project_path(getattr(args, "project_root", None)))
    entries = _enumerate_venvs(project_root)
    as_json = getattr(args, "json", False)
    evidence = _unproven_evidence(project_root, entries)

    if as_json:
        by_path = {str(item.path): item.to_dict() for item in evidence}
        for entry in entries:
            if entry["path"] in by_path:
                entry["evidence"] = by_path[entry["path"]]
        print(json.dumps(entries, indent=2))
        return 0

    if not entries:
        print(f"No venvs found under {_daemon_untracked_dir(project_root)}/.")
        return 0

    print(f"Current venv (the one the resolver selects): {_current_venv_fingerprint(project_root)}")
    new_fp = python_venv_fingerprint(_daemon_untracked_dir(project_root).parent)
    if new_fp != _current_venv_fingerprint(project_root):
        print(f"A venv built now would be named: {_VENV_DIR_PREFIX}-{new_fp}")
    print()
    print(f"{'Fingerprint':<20} {'Stamp':<10} {'Size':>10}  {'Marker':<8} Path")
    print("-" * 80)
    unproven_paths = {str(item.path) for item in evidence}
    for entry in entries:
        marker = _venv_marker(entry, unproven_paths)
        fp_display = entry["fingerprint"] or "(legacy)"
        print(
            f"{fp_display:<20} {entry['stamped_version'] or '-':<10} "
            f"{_human_bytes(entry['size_bytes']):>10}  {marker:<8} {entry['path']}"
        )
    _print_unproven_report(evidence)
    return 0


def _venv_marker(entry: dict[str, Any], unproven_paths: set[str]) -> str:
    """The ``list-venvs`` marker column: why this venv is or is not removable."""
    if entry["is_current"]:
        return "← current"
    if entry["path"] in unproven_paths:
        return "UNPROVEN"
    if entry["verdict"] == VENV_STALE and not entry["is_symlink"]:
        return "stale"
    return "legacy" if entry["is_legacy"] else ""


def _unproven_evidence(project_root: Path, entries: list[dict[str, Any]]) -> list[VenvEvidence]:
    """Evidence for each venv the code cannot prove stale (Plan 00517 Task 3.2)."""
    unproven = _unproven_venv_entries(entries)
    if not unproven:
        return []
    daemon_dir = _daemon_untracked_dir(project_root).parent
    return gather_venv_evidence([Path(e["path"]) for e in unproven], project_path_slug(daemon_dir))


def _print_unproven_report(evidence: list[VenvEvidence]) -> None:
    """Print each UNPROVEN venv with its evidence and the exact removal command."""
    lines = unproven_report_lines(
        evidence,
        lambda venv: daemon_cli_command("prune-venvs", "--unproven", str(venv), "--force"),
    )
    if lines:
        print()
        for line in lines:
            print(line)


def _remove_venv_dirs(entries: list[dict[str, Any]]) -> int:
    """Delete each entry's venv directory; return how many removals failed."""
    failures = 0
    for entry in entries:
        try:
            shutil.rmtree(entry["path"])
        except OSError as exc:
            print(f"ERROR removing {entry['path']}: {exc}", file=sys.stderr)
            failures += 1
    return failures


def _prune_one_unproven(project_root: Path, requested: str, dry_run: bool) -> int:
    """Remove the ONE named UNPROVEN venv once nothing shows it is in use.

    Plan 00517 Task 3.3. Only a venv ``_enumerate_venvs`` lists can be removed,
    so an arbitrary path is never deleted. Refused, with the reason: a path that
    is no venv here, a symlink name, the current or live venv (the one the
    running daemon or the resolver uses), a venv the rule does not class
    UNPROVEN (a proven-stale one goes through ``--stale``), and one with a live
    process using it.
    """
    entries = _enumerate_venvs(project_root)
    target = Path(requested)
    if target.is_symlink():
        print(f"ERROR: {requested} is a symlink; name the venv it points to.", file=sys.stderr)
        return 1
    entry = next(
        (e for e in entries if e["path"] == str(target) or e["real_path"] == str(target.resolve())),
        None,
    )
    if entry is None:
        print(
            f"ERROR: {requested} is not a venv under {_daemon_untracked_dir(project_root)}/; "
            "`list-venvs` shows the venvs and which are UNPROVEN.",
            file=sys.stderr,
        )
        return 1
    if entry["is_symlink"]:
        print(f"ERROR: {entry['path']} is a symlink; name its target instead.", file=sys.stderr)
        return 1
    if entry["is_current"]:
        print(
            f"ERROR: refusing {entry['path']}: it is the current or live venv "
            "(the running daemon or the resolver uses it).",
            file=sys.stderr,
        )
        return 1
    if entry["verdict"] != VENV_UNPROVEN:
        print(
            f"ERROR: {entry['path']} is not UNPROVEN ({entry['verdict']}: "
            f"{entry['verdict_reason']}). Proven-stale venvs go through `prune-venvs --stale`.",
            file=sys.stderr,
        )
        return 1

    (evidence,) = _unproven_evidence(project_root, [entry])
    if evidence.processes:
        pids = ", ".join(str(proc.pid) for proc in evidence.processes)
        print(
            f"ERROR: refusing {entry['path']}: process(es) {pids} use it. Stop them first.",
            file=sys.stderr,
        )
        return 1

    for line in evidence.describe():
        print(line)
    if dry_run:
        print("(dry-run) No changes made.")
        return 0
    if _remove_venv_dirs([entry]):
        return 1
    print(f"Removed UNPROVEN venv {entry['path']}.")
    return 0


def cmd_prune_venvs(args: argparse.Namespace) -> int:
    """Delete proven-stale Plan 00099 venvs, or one named UNPROVEN venv.

    Selection flags (at least one required):
      --legacy                 remove untracked/venv/ (pre-v3.7.0 layout)
      --stale                  remove every venv the one staleness rule proves
                               stale (``paths.classify_venv``)
      --unproven <path>        remove that ONE venv the rule cannot prove stale,
                               once no process uses it (use on its own)

    Safety flags:
      --dry-run   print the removal plan without touching the filesystem
      --force     required for actual deletion (plus at least one selection flag)

    Plan 00517 Task 3.1: "stale" has ONE definition, shared with the upgrade
    cleanup (``scripts/install/venv.sh`` ``eager_cleanup_stale_venvs``), the
    daemon-start cleanup and ``disk-usage``: the legacy bare ``venv/``, or a
    venv with this view's slug (or none) whose readable ``lock_hash`` differs
    from the current source's. The venv the running daemon or the resolver
    uses, and the current fingerprint's venv, are NEVER selected. A venv with
    missing or unreadable metadata, or another view's slug, is UNPROVEN: it is
    never selected by ``--legacy`` / ``--stale``, and ``list-venvs`` and the
    dry run show it with evidence (Task 3.2).

    ``--all-except-current`` is removed: it called any venv stale whose
    interpreter fingerprint differed from the current one, a test the daemon
    no longer uses to decide staleness.
    """
    project_root = Path(get_project_path(getattr(args, "project_root", None)))

    select_legacy = getattr(args, "legacy", False)
    select_stale = getattr(args, "stale", False)
    unproven = getattr(args, "unproven", None)
    dry_run = getattr(args, "dry_run", False)
    force = getattr(args, "force", False)

    if getattr(args, "all_except_current", False):
        print(
            "ERROR: --all-except-current was removed (Plan 00517): it judged a venv stale by "
            "interpreter fingerprint, which is not the staleness rule. Use --stale for venvs "
            "proven stale; `list-venvs` shows any venv the code cannot prove stale.",
            file=sys.stderr,
        )
        return 1

    if unproven and (select_legacy or select_stale):
        print("ERROR: --unproven removes one named venv; pass it on its own.", file=sys.stderr)
        return 1

    if not (select_legacy or select_stale or unproven):
        print("ERROR: pass at least one of --legacy, --stale, --unproven <path>", file=sys.stderr)
        return 1

    if not force and not dry_run:
        print(
            "ERROR: destructive operation — pass --dry-run to preview or --force to proceed",
            file=sys.stderr,
        )
        return 1

    if unproven:
        return _prune_one_unproven(project_root, unproven, dry_run)

    current_fp = _current_venv_fingerprint(project_root)
    entries = _enumerate_venvs(project_root)
    to_remove = [
        entry for entry in _stale_venv_entries(entries) if select_stale or entry["is_legacy"]
    ]
    evidence = _unproven_evidence(project_root, entries)

    in_use = processes_using_venvs([Path(entry["path"]) for entry in to_remove]).users
    for entry in [e for e in to_remove if in_use[Path(e["path"])]]:
        pids = ", ".join(str(proc.pid) for proc in in_use[Path(entry["path"])])
        print(f"Skipping {entry['path']}: process(es) {pids} use it.", file=sys.stderr)
    to_remove = [e for e in to_remove if not in_use[Path(e["path"])]]

    if not to_remove:
        print("Nothing to prune. Current venv:", current_fp)
        _print_unproven_report(evidence)
        return 0

    print(f"{'(dry-run) ' if dry_run else ''}Pruning {len(to_remove)} venv(s):")
    for entry in to_remove:
        label = entry["fingerprint"] or "(legacy)"
        print(f"  - {label:<20} {_human_bytes(entry['size_bytes']):>10}  {entry['path']}")

    if dry_run:
        print("(dry-run) No changes made.")
        _print_unproven_report(evidence)
        return 0

    if _remove_venv_dirs(to_remove):
        return 1
    print(f"Removed {len(to_remove)} venv(s). Current venv preserved: {current_fp}")
    _print_unproven_report(evidence)
    return 0


def cmd_write_venv_metadata(args: argparse.Namespace) -> int:
    """Write ``.daemon-metadata.json`` inside a freshly-provisioned venv.

    Plan 00100 Task 3.3: bash ``ensure_venv`` shells out to this after
    ``uv sync`` so the schema lives in one place (the Pydantic model in
    ``paths.py``) and bash never reimplements it. The metadata gives the
    daemon's startup resolver an authoritative ``python_path`` and a
    ``lock_hash`` to compare against the current project state.
    """
    project_root = Path(args.project_root) if args.project_root else Path.cwd()
    error = _write_venv_metadata(
        Path(args.venv_path), args.fingerprint, args.daemon_version, project_root
    )
    if error is not None:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0


def _write_venv_metadata(
    venv_path: Path, fingerprint: str, daemon_version: str, project_root: Path
) -> str | None:
    """Write ``venv_path``'s ``.daemon-metadata.json``; return why not, or ``None``."""
    if not venv_path.is_dir():
        return f"venv path does not exist: {venv_path}"
    python_binary = venv_path / "bin" / "python"
    if not venv_interpreter_usable(python_binary):
        return (
            f"bin/python inside venv is missing or unusable (cannot run, or runs another "
            f"Python major.minor than pyvenv.cfg records): {venv_path}"
        )

    try:
        lock_hash = compute_project_lock_hash(project_root)
    except FileNotFoundError as exc:
        return f"cannot compute lock hash: {exc}"

    written_at = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    try:
        meta = DaemonVenvMetadata(
            python_path=str(python_binary),
            fingerprint=fingerprint,
            lock_hash=lock_hash,
            daemon_version=daemon_version,
            written_at=written_at,
        )
    except PydanticValidationError as exc:
        return f"metadata failed schema validation: {exc}"

    try:
        write_daemon_metadata(venv_path, meta)
    except OSError as exc:
        return f"failed to write metadata: {exc}"

    return None


def cmd_record_venv_tracking(args: argparse.Namespace) -> int:
    """Record (or clear) the ref a venv's branch install tracks (Plan 00594 Task 5.1).

    Bash ``upgrade_version.sh`` shells out to this after ``ensure_venv`` so the
    schema stays in the Python model. No ``--tracked-ref`` clears the fields.
    """
    try:
        record_tracking(
            Path(args.venv_path),
            tracked_ref=args.tracked_ref,
            tracked_sha=args.tracked_sha,
            last_release_tag=args.last_release_tag,
        )
    except (FileNotFoundError, ValueError, OSError) as exc:
        print(f"ERROR: cannot record tracking metadata: {exc}", file=sys.stderr)
        return 1
    return 0


def cmd_init_config(args: argparse.Namespace) -> int:
    """Generate configuration template.

    Args:
        args: Command-line arguments with mode (minimal/full)

    Returns:
        0 if config generated successfully, 1 otherwise
    """
    try:
        project_path = get_project_path(getattr(args, "project_root", None))
    except SystemExit:
        # If validation fails but --force is set, we'll overwrite the bad config anyway
        # Otherwise, get_project_path already printed error message
        if not args.force:
            return 1
        # With --force, continue with project_root from args
        project_path = args.project_root
        if project_path is None:
            # Try to find .claude directory
            current = Path.cwd()
            while current != current.parent:
                if (current / ".claude").exists():
                    project_path = current
                    break
                current = current.parent
            if project_path is None:
                return 1

    config_path = project_path / ".claude" / "hooks-daemon.yaml"

    # Determine mode
    mode: Literal["minimal", "full"] = "minimal" if args.minimal else "full"

    # --stdout: print the template for review and write nothing. Reviewing the
    # available handlers is the common case on an EXISTING install, so this
    # deliberately runs BEFORE the exists/--force check — printing cannot
    # destroy anything, and requiring --force to read something would push the
    # reader toward a destructive flag for a read-only task.
    if getattr(args, "stdout", False):
        print(generate_config(mode=mode))
        return 0

    # Check if config already exists
    if config_path.exists() and not args.force:
        print(f"ERROR: Configuration file already exists: {config_path}", file=sys.stderr)
        print("Use --force to overwrite, or --stdout to review without writing", file=sys.stderr)
        return 1

    # Generate config
    config_yaml = generate_config(mode=mode)

    # Create .claude directory if needed
    config_path.parent.mkdir(parents=True, exist_ok=True)

    # Write config
    try:
        config_path.write_text(config_yaml)
        print(f"Generated {mode} configuration: {config_path}")
        print("\nNext steps:")
        print("1. Edit the configuration to enable desired handlers")
        print(f"2. Start the daemon: {daemon_cli_command('start')}")
        return 0
    except Exception as e:
        print(f"ERROR: Failed to write configuration: {e}", file=sys.stderr)
        return 1


def cmd_generate_playbook(args: argparse.Namespace) -> int:
    """Generate acceptance test playbook from handler definitions.

    Args:
        args: Command-line arguments with format, filter options, and include_disabled flag

    Returns:
        0 if playbook generated successfully, 1 otherwise
    """
    try:
        # Get project path
        project_path = get_project_path(getattr(args, "project_root", None))
    except SystemExit:
        # get_project_path already printed error message
        return 1

    config_path = project_path / ".claude" / "hooks-daemon.yaml"

    if not config_path.exists():
        print(f"No configuration file found at: {config_path}", file=sys.stderr)
        print("Run 'init-config' to create one", file=sys.stderr)
        return 1

    try:
        generator = _build_playbook_generator(Config.load(config_path), project_path)

        # Get command-line arguments
        include_disabled = getattr(args, "include_disabled", False)
        output_format = getattr(args, "format", "markdown")
        filter_type = getattr(args, "filter_type", None)
        filter_handler = getattr(args, "filter_handler", None)

        # Generate playbook in requested format
        if output_format == "json":
            tests = generator.generate_json(
                include_disabled=include_disabled,
                filter_type=filter_type,
                filter_handler=filter_handler,
            )
            print(json.dumps(tests, indent=2))
        else:
            # Markdown format (default)
            markdown = generator.generate_markdown(include_disabled=include_disabled)
            print(markdown)

        return 0

    except Exception as e:
        # Log the full traceback so the failure is diagnosable — the bare
        # exception string alone (e.g. a NoneType-vs-int TypeError from a
        # config that omits a handler priority) names nothing (Plan 00282).
        logger.exception("Failed to generate playbook")
        print(f"ERROR: Failed to generate playbook: {e}", file=sys.stderr)
        return 1


def _build_playbook_generator(config: Config, project_path: Path) -> "PlaybookGenerator":
    """The generator behind ``generate-playbook``, shared with ``acceptance-fixture``.

    One construction, so the block ``acceptance-fixture`` performs is the block the
    playbook a release runs shows, with the same numbering and the same sources.
    """
    from claude_code_hooks_daemon.daemon.cli_acceptance_tests import get_cli_acceptance_tests
    from claude_code_hooks_daemon.daemon.playbook_generator import PlaybookGenerator
    from claude_code_hooks_daemon.handlers.registry import HandlerRegistry
    from claude_code_hooks_daemon.plugins.loader import PluginLoader

    registry = HandlerRegistry()
    registry.discover()
    return PlaybookGenerator(
        config=config.handlers.model_dump(),
        registry=registry,
        plugins=PluginLoader.load_from_plugins_config(config.plugins, project_path),
        project_handlers=_load_project_handlers(config, project_path),
        cli_acceptance_tests=get_cli_acceptance_tests(),
        pseudo_events=config.pseudo_events or None,
    )


def cmd_acceptance_fixture(args: argparse.Namespace) -> int:
    """Perform one acceptance test's declared setup or cleanup (GitHub #1000).

    The sanctioned route for a guard fixture the guard refuses through Bash. The
    command line names only a phase and a test; what is written comes from the
    playbook block, through ``acceptance_fixture.run_fixture``'s checks.

    Returns:
        0 when every action ran, 1 when the fixture was refused or failed.
    """
    from claude_code_hooks_daemon.daemon.acceptance_fixture import (
        FixtureRefusedError,
        find_block,
        run_fixture,
    )

    try:
        project_path = get_project_path(getattr(args, "project_root", None))
    except SystemExit:
        return 1
    config_path = project_path / ".claude" / "hooks-daemon.yaml"
    if not config_path.exists():
        print(f"No configuration file found at: {config_path}", file=sys.stderr)
        return 1
    generator = _build_playbook_generator(Config.load(config_path), project_path)
    blocks = generator.generate_json(include_disabled=getattr(args, "include_disabled", False))
    try:
        block = find_block(blocks, args.test)
        done = run_fixture(block, args.phase, project_path)
    except FixtureRefusedError as exc:
        print(f"acceptance-fixture: refused: {exc}", file=sys.stderr)
        return 1
    print(f"acceptance-fixture: {args.phase} of {block.get('title')!r}:")
    for path in done:
        print(f"  {path}")
    return 0


def _build_docs_generator(
    config: Config,
    project_path: Path,
    project_handlers: list[tuple[Any, Any]] | None = None,
) -> "DocsGenerator":
    """Build a ``DocsGenerator`` over the loaded config and every handler source.

    Shared by ``generate-docs`` and ``defences`` so both list the same handlers.

    Args:
        config: The loaded project configuration.
        project_path: The project root.
        project_handlers: This project's ``(EventType, handler)`` pairs when the
            caller has already discovered them; discovered here when ``None``.
    """
    from claude_code_hooks_daemon.daemon.docs_generator import DocsGenerator
    from claude_code_hooks_daemon.handlers.registry import HandlerRegistry
    from claude_code_hooks_daemon.plugins.loader import PluginLoader

    registry = HandlerRegistry()
    registry.discover()

    if project_handlers is None:
        # Shared with generate-playbook — see the helper.
        handler_instances = _load_project_handlers(config, project_path)
    else:
        handler_instances = [handler for _event_type, handler in project_handlers]

    return DocsGenerator(
        config=config.handlers.model_dump(),
        registry=registry,
        plugins=PluginLoader.load_from_plugins_config(config.plugins, project_path),
        project_handlers=handler_instances,
        pseudo_events=config.pseudo_events or None,
    )


def _with_project_handler_keys(
    active: "list[CollectedHandler]", project_handlers: list[tuple[Any, Any]]
) -> "list[CollectedHandler]":
    """Re-key project handlers by their real event and config key.

    The docs generator names a project handler by its class and, when it cannot
    place it, files it under ``project``. Neither is something ``probe --only``
    takes, so each project handler's entry is rewritten with the event and config
    key the loader (the one ``probe --only`` checks against) gives it.
    """
    rekeyed = {
        type(handler).__name__: (event_type.name.lower(), handler.config_key)
        for event_type, handler in project_handlers
    }
    result: list[CollectedHandler] = []
    for info in active:
        class_name, key, _event, priority, behavior, description, enabled = info
        if key == class_name and class_name in rekeyed:
            event_key, config_key = rekeyed[class_name]
            result.append(
                (class_name, config_key, event_key, priority, behavior, description, enabled)
            )
        else:
            result.append(info)
    return result


def cmd_defences(args: argparse.Namespace) -> int:
    """List every active defence: rule ID, handler, docs route and entry point.

    Built from the loaded config through the same generator ``generate-docs``
    uses and the same rule index ``explain-rule`` reads (Plan 00484 Task 3.2).
    A project that carries ``scripts/qa/qa-rules.json`` also gets the batch-check
    rows it declares, marked ``kind: batch-check``.

    Args:
        args: Parsed CLI arguments with ``as_json`` (``--json``) and ``project_root``.

    Returns:
        0 on success, 1 when the project or its config cannot be loaded, or when
        its QA rule registry is unusable (the handler rows are still listed).
    """
    from claude_code_hooks_daemon.rule_explain.defences import (
        QA_RULES_RELATIVE_PATH,
        collect_active_defences,
        collect_batch_defences,
    )
    from claude_code_hooks_daemon.rule_explain.lookup import discover_handler_rules

    try:
        project_path = get_project_path(getattr(args, "project_root", None))
    except SystemExit:
        return 1

    config_path = project_path / ".claude" / "hooks-daemon.yaml"
    if not config_path.exists():
        print(f"No configuration file found at: {config_path}", file=sys.stderr)
        return 1

    config = Config.load(config_path)
    _init_project_context_for_cli(args)
    project_handlers = _discover_project_handlers(config, project_path)
    records = collect_active_defences(
        _with_project_handler_keys(
            _build_docs_generator(config, project_path, project_handlers).active_handlers(),
            project_handlers,
        ),
        discover_handler_rules(include_project_handlers=True),
    )
    rules_file = project_path / QA_RULES_RELATIVE_PATH
    registry_usable = True
    if rules_file.is_file():
        active_classes = {
            record.handler: record.defect_class for record in records if record.defect_class
        }
        try:
            document = json.loads(rules_file.read_text(encoding="utf-8"))
            if not isinstance(document, dict):
                raise ValueError(f"top level is {type(document).__name__}, not an object")
            records.extend(collect_batch_defences(document, active_classes))
        except (OSError, ValueError, KeyError) as exc:
            # The handler rows are valid whatever the registry holds, so they are
            # still listed; the exit code stays 1 so a broken registry is not missed.
            print(
                f"defences: {rules_file} is not a usable QA rule registry: {exc!r}", file=sys.stderr
            )
            registry_usable = False

    if getattr(args, "as_json", False):
        print(json.dumps([record.to_dict() for record in records], indent=2))
    else:
        for record in records:
            print(
                f"{record.rule_id or '-'}\t{record.handler}\t{record.event}\t"
                f"{record.priority}\t{record.statement or '-'}\t{record.kind}"
            )
    return 0 if registry_usable else 1


def cmd_generate_docs(args: argparse.Namespace) -> int:
    """Generate .claude/HOOKS-DAEMON.md from live config and handler metadata.

    Args:
        args: Command-line arguments with include_disabled and output options

    Returns:
        0 if docs generated successfully, 1 otherwise
    """
    try:
        # Get project path
        project_path = get_project_path(getattr(args, "project_root", None))
    except SystemExit:
        return 1

    config_path = project_path / ".claude" / "hooks-daemon.yaml"

    if not config_path.exists():
        print(f"No configuration file found at: {config_path}", file=sys.stderr)
        print("Run 'init-config' to create one", file=sys.stderr)
        return 1

    try:
        # Load configuration
        config = Config.load(config_path)

        generator = _build_docs_generator(config, project_path)

        include_disabled = getattr(args, "include_disabled", False)
        markdown = generator.generate_markdown(include_disabled=include_disabled)

        # Determine output path
        output_path = getattr(args, "output", None)
        if output_path:
            output_file = Path(output_path)
        else:
            output_file = project_path / ".claude" / "HOOKS-DAEMON.md"

        output_file.parent.mkdir(parents=True, exist_ok=True)
        output_file.write_text(markdown)
        print(f"Generated: {output_file}")

        return 0

    except Exception as e:
        # Log the full traceback so the failure is diagnosable — the bare
        # exception string alone names neither the handler nor the site
        # (Plan 00282).
        logger.exception("Failed to generate docs")
        print(f"ERROR: Failed to generate docs: {e}", file=sys.stderr)
        return 1


def _build_handler_config_mapping(config: Config) -> dict[str, dict[str, Any]]:
    """Thin re-export of the shared implementation (RV8-m2).

    Moved to ``handlers.registry.build_handler_config_mapping`` so a
    handler-side gate can use it without importing this CLI module (a
    handler importing ``daemon.cli`` runs the layering backwards). Kept here,
    under its original name, so the many existing callers -- CLI commands and
    tests alike, see ``test_cli_handler_config_mapping.py`` (Plan 00362 D2)
    -- do not all need to change their import.
    """
    from claude_code_hooks_daemon.handlers.registry import build_handler_config_mapping

    return build_handler_config_mapping(config)


def _build_initialised_controller(
    config: Config,
    project_path: Path,
    *,
    claude_md_on_request: bool = False,
    defer_nonessential_startup: bool = False,
) -> "DaemonController":
    """Build and fully initialise a DaemonController from a loaded config.

    Single source of truth for the per-event handler_config mapping and the
    ``initialise()`` call shared by daemon startup (``cmd_start``) and one-shot doc
    regeneration (``cmd_regenerate_docs``). Initialising the controller registers
    every active handler AND runs the ClaudeMdInjector, which regenerates the
    project CLAUDE.md ``<hooksdaemon>`` block as a side effect.

    Args:
        config: Loaded daemon configuration.
        project_path: Project root (workspace) the controller serves.
        claude_md_on_request: Write the block even in a linked git worktree.
            Startup leaves it False so a worktree's branch carries only its own
            work; the explicit ``regenerate-docs`` passes True. The daemon never
            commits the block: it is written uncommitted.
        defer_nonessential_startup: Leave the CLAUDE.md regeneration, the asset
            syncs and the index pre-warm for ``controller.take_deferred_startup``.
            Only the serving daemon passes True, so it can bind its socket first.

    Returns:
        The initialised DaemonController.
    """
    from claude_code_hooks_daemon.core.project_layout import ProjectLayout
    from claude_code_hooks_daemon.core.workspace import ProjectRegistry
    from claude_code_hooks_daemon.daemon.controller import DaemonController
    from claude_code_hooks_daemon.daemon.source_fingerprint import compute_config_fingerprint

    controller = DaemonController()
    # Hashed before initialise() touches anything, so it is the config as
    # loaded -- the same model `check-source-fresh` resolves from disk.
    config_fingerprint = compute_config_fingerprint(config)
    handler_config = _build_handler_config_mapping(config)
    controller.initialise(
        handler_config,
        workspace_root=project_path,
        plugins_config=config.plugins,
        project_handlers_config=config.project_handlers,
        project_languages=config.daemon.languages,
        project_exclude_paths=config.daemon.exclude_paths,
        pseudo_events_config=config.pseudo_events or None,
        plan_workflow=config.plan_workflow,
        documentation=config.documentation,
        verdict_log=config.daemon.verdict_log,
        project_layout=ProjectLayout.from_config(config),
        project_registry=ProjectRegistry.from_config(config, project_path),
        claude_md=config.claude_md,
        chain=config.daemon.chain,
        chain_deadline_problems=config.daemon.chain_deadline_problems,
        config_problems=config.config_problems,
        strict_mode=config.daemon.strict_mode,
        claude_md_on_request=claude_md_on_request,
        worktree=config.worktree,
        reference_repos=config.reference_repos,
        branches=config.branches,
        scratch=config.scratch,
        team_seat=config.team_seat,
        config_fingerprint=config_fingerprint,
        loaded_config=config,
        defer_nonessential_startup=defer_nonessential_startup,
    )
    return controller


def claude_md_block_is_stale(config: Config, project_path: Path) -> bool:
    """Whether the CLAUDE.md block needs an agent's attention, with no write side effect.

    The upgrade script asks this after a restart. The controller is built with
    the deferred start-up and the deferred steps (CLAUDE.md injection, asset and
    rules syncs) are dropped, so the answer comes from the registered handlers
    alone. The ``max_block_tokens`` size advice is left out: an up-to-date block
    over budget is not stale (Plan 00644).
    """
    controller = _build_initialised_controller(
        config, project_path, defer_nonessential_startup=True
    )
    controller.take_deferred_startup()
    return bool(controller.claude_md_stale_notices())


def _regenerate_docs_refusal(project_path: Path) -> str | None:
    """Why ``regenerate-docs`` must not write here (a home branch in feature-branch mode,
    a detached HEAD, or no resolvable home branch).

    A project with no config yields ``None``: the generation steps report that
    themselves, with their own message. An unreadable config raises.
    """
    from claude_code_hooks_daemon.core.claude_md_injector import regenerate_refusal

    config_path = project_path / ".claude" / "hooks-daemon.yaml"
    if not config_path.exists():
        return None
    return regenerate_refusal(project_path, Config.load(config_path).branches)


def cmd_regenerate_docs(args: argparse.Namespace) -> int:
    """Force-regenerate both generated-doc artifacts in one shot.

    1. ``.claude/HOOKS-DAEMON.md`` — via the same DocsGenerator path as ``generate-docs``.
    2. The ``<hooksdaemon>`` guidance block in the project ``CLAUDE.md`` — via the same
       ClaudeMdInjector the daemon runs at startup (initialising a controller does this).

    Unlike ``restart``, this regenerates both artifacts without bouncing the running
    daemon — useful for resolving a git merge conflict that left stale or
    conflict-marked generated content.

    Args:
        args: Command-line arguments (include_disabled, output, project_root).

    Returns:
        0 if both artifacts regenerated successfully, 1 otherwise.
    """
    try:
        refusal = _regenerate_docs_refusal(get_project_path(getattr(args, "project_root", None)))
    except SystemExit:
        return 1
    except (OSError, ValueError) as e:
        print(f"ERROR: Failed to read the daemon config: {e}", file=sys.stderr)
        return 1
    if refusal is not None:
        print(f"ERROR: Not regenerating: {refusal}", file=sys.stderr)
        return 1

    # Step 1: HOOKS-DAEMON.md. cmd_generate_docs handles project/config resolution and
    # prints its own status; a missing config returns 1 here and aborts before step 2.
    docs_result = cmd_generate_docs(args)
    if docs_result != 0:
        return docs_result

    # Step 2: the CLAUDE.md <hooksdaemon> block. Building + initialising a controller
    # runs the injector against the live handler set (identical to daemon startup).
    try:
        project_path = get_project_path(getattr(args, "project_root", None))
    except SystemExit:
        return 1

    config_path = project_path / ".claude" / "hooks-daemon.yaml"
    try:
        config = Config.load(config_path)
        # Explicit request: write even in a linked worktree, which daemon startup
        # deliberately leaves alone (see ClaudeMdInjector). Uncommitted.
        _build_initialised_controller(config, project_path, claude_md_on_request=True)
        print(f"Regenerated <hooksdaemon> block in: {project_path / 'CLAUDE.md'}")
        return 0
    except Exception as e:
        print(f"ERROR: Failed to regenerate CLAUDE.md guidance: {e}", file=sys.stderr)
        return 1


def cmd_config_diff(args: argparse.Namespace) -> int:
    """Run config diff operation.

    Args:
        args: Parsed CLI arguments with user_config and default_config paths

    Returns:
        0 on success, 1 on error
    """
    from claude_code_hooks_daemon.install.config_cli import run_config_diff

    try:
        result = run_config_diff(
            user_config_path=Path(args.user_config),
            default_config_path=Path(args.default_config),
        )
        print(json.dumps(result, indent=2))
        return 0
    except (FileNotFoundError, ValueError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1


def cmd_config_merge(args: argparse.Namespace) -> int:
    """Run config merge operation.

    Args:
        args: Parsed CLI arguments with config paths

    Returns:
        0 on success, 1 on error
    """
    from claude_code_hooks_daemon.install.config_cli import run_config_merge

    try:
        result = run_config_merge(
            user_config_path=Path(args.user_config),
            old_default_config_path=Path(args.old_default_config),
            new_default_config_path=Path(args.new_default_config),
        )
        print(json.dumps(result, indent=2))
        return 0
    except (FileNotFoundError, ValueError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1


def _settings_merge_project_config(client_settings: Path) -> Config:
    """The client project's config, for the options of the handlers the merge borrows.

    ``client_settings`` is ``<project>/.claude/settings.json``. A config that
    cannot be read gives the defaults: the merge runs mid-install, and a broken
    config there must not stop the settings file being repaired.
    """
    try:
        return _project_config(client_settings.parent.parent)
    except (OSError, ValueError) as exc:
        log_and_continue(
            logger,
            exc,
            reason="settings-merge reads the project config only for handler options; "
            "it falls back to the defaults rather than fail an install",
        )
        config = Config()
    return config


def cmd_settings_merge(args: argparse.Namespace) -> int:
    """Merge the daemon's settings.json into a client's, preserving theirs.

    Args:
        args: Parsed CLI arguments — client, new_default, and an optional
            old_default baseline (an empty string means the handover captured
            none, which is not an error).

    Returns:
        0 when the file is current or was merged; ``ESCALATION_EXIT_CODE`` when
        nothing was written and a human needs to look. Never 1 for an
        escalation: the calling scripts treat 1 as abort.
    """
    from claude_code_hooks_daemon.handlers.registry import apply_handler_options
    from claude_code_hooks_daemon.handlers.session_start.contract_staleness import (
        ContractStalenessHandler,
    )
    from claude_code_hooks_daemon.install.relay_direct_specs import (
        relay_direct_specs_for_settings,
    )
    from claude_code_hooks_daemon.install.settings_merge import (
        ESCALATION_EXIT_CODE,
        MergeStatus,
        run_settings_merge,
    )
    from claude_code_hooks_daemon.utils.hook_registration import (
        MIN_CLAUDE_CODE_VERSION_FOR_ON_FAILURE,
        on_failure_support,
    )

    old_default = getattr(args, "old_default", None)
    switch = read_permission_surface_setting(Path(args.client))
    # Plan 00650: `onFailure` is written only for a Claude Code KNOWN to honour
    # it. The probe is the one contract_staleness uses (`claude --version`,
    # cached for a day). An unknown version neither adds the field nor strips an
    # existing one. Tests inject `installed_version_reader`, as
    # `docs-qa --footprint` does.
    reader = getattr(args, "installed_version_reader", None)
    if reader is None:
        staleness = ContractStalenessHandler()
        apply_handler_options(
            staleness,
            handler_options(
                _settings_merge_project_config(Path(args.client)).handlers.session_start.get(
                    staleness.config_key
                )
            ),
        )
        reader = staleness.installed_version_reader
    outcome = run_settings_merge(
        Path(args.client),
        Path(args.new_default),
        Path(old_default) if old_default else None,
        omit_permission_surface=switch is SwitchSetting.ON,
        restore_permission_surface=switch is SwitchSetting.OFF,
        on_failure_supported=on_failure_support(reader()),
        relay_direct=relay_direct_specs_for_settings(Path(args.client)),
    )

    if outcome.escalated:
        for message in outcome.messages:
            print(f"WARNING: {message}", file=sys.stderr)
        return ESCALATION_EXIT_CODE

    # A degradation that is not an escalation still has to be said out loud —
    # a merge that quietly stopped applying new defaults looks identical to one
    # that had nothing to apply.
    for note in outcome.messages:
        print(f"WARNING: {note}", file=sys.stderr)

    if outcome.status is MergeStatus.INSTALLED:
        print(f"Installed settings.json at {args.client}")
        return 0

    report = outcome.report
    if outcome.status is MergeStatus.MERGED and report is not None:
        for label, events in (
            ("registered", report.hooks_added),
            ("refreshed", report.hooks_refreshed),
        ):
            if events:
                print(f"settings.json: {label} {', '.join(events)}")
        if report.on_failure_removed:
            print(
                f"settings.json: onFailure removed from {', '.join(report.on_failure_removed)} "
                f"(installed Claude Code is older than {MIN_CLAUDE_CODE_VERSION_FOR_ON_FAILURE}, "
                "so these hooks no longer refuse a call when the forwarder fails)"
            )
        for label, keys in (
            ("upgraded", report.defaults_upgraded),
            ("delivered", report.keys_delivered),
            ("removed (daemon.omit_permission_surface)", report.surface_removed),
        ):
            if keys:
                print(f"settings.json: {label} {', '.join(keys)}")
    return 0


PERMISSION_SURFACE_NOTICE = (
    "These entries lower nothing by themselves. They are the daemon-owned "
    "PermissionRequest hook and permissions.deny rules that "
    "daemon.omit_permission_surface removes from a project. Merge them into the "
    "user-level settings.json of sessions that should keep those protections; "
    "nothing was written."
)


def cmd_permission_surface(args: argparse.Namespace) -> int:
    """Print the daemon-owned permission surface as a settings.json fragment.

    Read-only: writes no file and takes no target path. The JSON goes to stdout
    so it can be pasted as it is; the notice goes to stderr so stdout stays a
    valid settings fragment.

    Args:
        args: Parsed CLI arguments (none are used).

    Returns:
        Always 0.
    """
    del args
    print(PERMISSION_SURFACE_NOTICE, file=sys.stderr)
    print(json.dumps(daemon_permission_surface(), indent=2))
    return 0


# Plan 00359: the exit code IS the contract the release skill consumes. 1 is
# deliberately "could not determine" and never "clean" — a check that cannot be
# made must not read as one that passed. 2 is reserved for the in-flight case so
# the calling script can tell "a human decides" apart from "abort".
RELEASE_SLATE_CLEAN = 0
RELEASE_SLATE_UNDETERMINED = 1
RELEASE_SLATE_IN_FLIGHT = 2
_GH_RUN_LIST_LIMIT = "30"
_GH_QA_WORKFLOW = "qa.yml"
# A cancelled or skipped run says nothing about the sha, so it never decides.
_GH_NON_EVIDENCE_CONCLUSIONS = frozenset({"cancelled", "skipped"})


def _gh_ci_lookup(sha: str) -> "CiRunState | None":
    """CI state for the exact ``sha`` on the current branch, via ``gh``.

    "A recent green run" is not the bar — the run that mattered when this was
    filed was green on a sha three commits behind HEAD. Only a run whose
    ``headSha`` IS the given sha counts; absent means None.
    """
    from claude_code_hooks_daemon.core.release_slate import (
        CiRunState,
        carries_matrix_jobs,
        full_matrix_green,
    )

    branch_result = run_git(Path.cwd(), "rev-parse", "--abbrev-ref", "HEAD")
    if branch_result.returncode != 0:
        raise OSError(f"git rev-parse failed: {branch_result.stderr.strip() or 'no output'}")
    branch = branch_result.stdout.strip()
    listing = _gh_stdout(
        "run",
        "list",
        "--workflow",
        _GH_QA_WORKFLOW,
        "--branch",
        branch,
        "--limit",
        _GH_RUN_LIST_LIMIT,
        "--json",
        "databaseId,headSha,status,conclusion",
    )
    runs = json.loads(listing)
    if not isinstance(runs, list) or not all(isinstance(run, dict) for run in runs):
        raise ValueError("gh run list returned something other than a list of runs")
    # Newest first. The run that decides is the newest COMPLETED run that carries
    # the matrix jobs (a failed one included, so a newer failure is never hidden
    # by an older green). Still-running, cancelled and tier-only runs are passed
    # over; if nothing qualifies, the newest run of the sha stands in, not green.
    fallback: CiRunState | None = None
    for run in runs:
        if run.get("headSha") != sha:
            continue
        run_id = run.get("databaseId")
        if not isinstance(run_id, int):
            raise ValueError(f"gh run list gave run {run!r} no databaseId")
        state = CiRunState(
            sha=sha, status=run.get("status"), conclusion=run.get("conclusion"), run_id=run_id
        )
        if not state.is_completed or state.conclusion in _GH_NON_EVIDENCE_CONCLUSIONS:
            fallback = fallback or state
            continue
        jobs = _gh_run_jobs(run_id)
        if carries_matrix_jobs(jobs):
            return CiRunState(
                sha=sha,
                status=state.status,
                conclusion=state.conclusion,
                full_matrix=full_matrix_green(jobs),
                run_id=run_id,
            )
        fallback = fallback or CiRunState(
            sha=sha,
            status=state.status,
            conclusion=state.conclusion,
            full_matrix=False,
            run_id=run_id,
        )
    return fallback


def _gh_stdout(*args: str) -> str:
    """``gh <args>``'s stdout. A failure or timeout raises, so a release gate cannot read it as green."""
    return subprocess.run(  # nosec B603 B607 - fixed argv, no shell
        ["gh", *args],
        capture_output=True,
        text=True,
        check=True,
        timeout=Timeout.GH_API_QUERY,
    ).stdout


def _gh_run_jobs(run_id: int) -> list[Mapping[str, object]]:
    """The jobs of one CI run. Output that is not ``{"jobs": [...]}`` raises ValueError."""
    payload = json.loads(_gh_stdout("run", "view", str(run_id), "--json", "jobs"))
    jobs = payload.get("jobs") if isinstance(payload, dict) else None
    if not isinstance(jobs, list):
        raise ValueError(f"gh run view {run_id} returned no jobs list")
    return jobs


def _collect_release_slate() -> "SlateReport":
    """Gather the slate for THIS repository, using the configured plan layout."""
    from claude_code_hooks_daemon.config.models import Config
    from claude_code_hooks_daemon.core.release_slate import (
        PENDING_RELEASE_NOTES_DIR,
        collect_slate,
    )
    from claude_code_hooks_daemon.utils.git_repo import run_git

    project_root = Path.cwd()
    config = Config.load_or_default(Config.project_config_path(project_root))
    plan_cfg = config.plan_workflow
    # cancelled_dir is None when cancelled plans share completed_dir; the set
    # collapses that case rather than growing a "None" folder name.
    archive = {plan_cfg.qa.completed_dir, plan_cfg.qa.cancelled_dir or plan_cfg.qa.completed_dir}
    return collect_slate(
        repo_root=project_root,
        plan_root=project_root / plan_cfg.directory,
        archive_dir_names=frozenset(archive),
        run_fn=run_git,
        ci_lookup=_gh_ci_lookup,
        release_notes_root=project_root / PENDING_RELEASE_NOTES_DIR,
    )


def cmd_release_slate_check(
    args: argparse.Namespace,
    *,
    collect: "Callable[[], SlateReport] | None" = None,
    consume: "Callable[[str], None] | None" = None,
) -> int:
    """Report everything in flight before a release begins (Plan 00359).

    With ``--consume teamchat:<event-id>``, a run about to return 0 first uses the
    human's teamchat authorisation up (#646 part B), so only a release that
    passed Stage 0 spends it; a consume that refuses aborts the release.

    Returns ``RELEASE_SLATE_CLEAN`` when nothing needs a decision,
    ``RELEASE_SLATE_IN_FLIGHT`` when something does (``--accept`` turns this
    into CLEAN while still printing the report, so the decision is on record),
    and ``RELEASE_SLATE_UNDETERMINED`` when the check itself could not be made
    — which ``--accept`` deliberately does NOT rescue: acknowledging WIP is not
    acknowledging blindness. That covers both shapes of blindness: collection
    raising, and collection completing with a git read that failed
    (``SlateReport.undetermined_reason``).
    """
    try:
        report = (collect or _collect_release_slate)()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"release-slate-check: could not determine the slate: {exc}", file=sys.stderr)
        return RELEASE_SLATE_UNDETERMINED

    if getattr(args, "json", False):
        print(json.dumps(_slate_as_json(report), indent=2))
    else:
        print(report.render())

    # Checked BEFORE --accept: a report that collected but could not read part
    # of the repository is blindness, not in-flight work, so it takes the same
    # exit as a collection that raised.
    if report.undetermined_reason:
        print(
            f"release-slate-check: could not determine the slate: {report.undetermined_reason}",
            file=sys.stderr,
        )
        return RELEASE_SLATE_UNDETERMINED
    if not report.is_clean and not getattr(args, "accept", False):
        return RELEASE_SLATE_IN_FLIGHT
    if not report.is_clean:
        print("\nIn-flight work ACCEPTED by explicit --accept; proceeding.")
    token = getattr(args, "consume", None)
    if token:
        try:
            (consume or _consume_release_authorisation)(token)
        except ReleaseAuthoriseError as exc:
            print(f"release-slate-check: {exc}", file=sys.stderr)
            return RELEASE_SLATE_UNDETERMINED
        print(f"Teamchat authorisation {token} used: this release has passed Stage 0.")
    return RELEASE_SLATE_CLEAN


def _consume_release_authorisation(token: str) -> None:
    """Use up the teamchat authorisation at the main checkout (#646 part B)."""
    consume_authorisation(main_checkout_root(Path.cwd()), token)


def _slate_as_json(report: "SlateReport") -> dict[str, Any]:
    def plans(items: "tuple[PlanSummary, ...]") -> list[dict[str, Any]]:
        return [{"number": p.number, "title": p.title, "status": p.status_raw} for p in items]

    return {
        "clean": report.is_clean,
        "head_sha": report.head_sha,
        "head_ci": {
            "green": report.head_ci.is_green,
            "status": report.head_ci.status,
            "conclusion": report.head_ci.conclusion,
            "problem": report.head_ci.problem,
        },
        "in_flight_plans": plans(report.in_flight_plans),
        "release_gated_plans": plans(report.release_gated_plans),
        "attention_plans": plans(report.attention_plans),
        "branches_ahead": [{"name": b.name, "ahead": b.ahead} for b in report.branches_ahead],
        "worktrees": [str(p) for p in report.worktrees],
        "pending_release_notes": list(report.pending_release_notes),
        "undetermined_reason": report.undetermined_reason,
    }


def cmd_config_validate(args: argparse.Namespace) -> int:
    """Run config validation.

    Args:
        args: Parsed CLI arguments with an optional config_path; when it is
            omitted the project's own `.claude/hooks-daemon.yaml` is validated.

    Returns:
        0 if valid, 1 if invalid or error
    """
    from claude_code_hooks_daemon.install.config_cli import run_config_validate

    if args.config_path is None:
        project_path = get_project_path(getattr(args, "project_root", None))
        config_path = project_path / ".claude" / "hooks-daemon.yaml"
    else:
        config_path = Path(args.config_path)

    try:
        result = run_config_validate(config_path=config_path)
        print(json.dumps(result, indent=2))
        return 0 if result["valid"] else 1
    except (FileNotFoundError, ValueError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1


_REPORT_OFFLOAD_TRUTH_SUBDIR = Path("untracked") / "truth-changes"
_REPORT_OFFLOAD_CONFIG_SUBDIR = Path("untracked") / "config-changes"


def _add_report_offload_arguments(parser: argparse.ArgumentParser, *, default_subdir: Path) -> None:
    """The three offload flags shared by the upgrade-time report commands."""
    parser.add_argument(
        "--report-dir",
        dest="report_dir",
        metavar="PATH",
        default=None,
        help=(
            "Where to write the full report and its chunk files "
            f"(default: <project root>/{default_subdir}/)"
        ),
    )
    parser.add_argument(
        "--full",
        dest="full",
        action="store_true",
        default=False,
        help="Print the whole report inline instead of a file plus bounded summary",
    )
    # SUPPRESS, not None: the bin/hooks-daemon wrapper passes the GLOBAL
    # --project-root before the subcommand, and a subparser default would
    # overwrite that value in the namespace with None.
    parser.add_argument(
        "--project-root",
        dest="project_root",
        type=Path,
        metavar="PATH",
        default=argparse.SUPPRESS,
        help="Project root whose untracked/ receives the report (default: the global "
        "--project-root, else auto-detect)",
    )


def _resolve_report_dir(args: argparse.Namespace, subdir: Path) -> Path | None:
    """Where an upgrade-time report command offloads its full text (Plan 00329).

    ``--full`` keeps everything inline (None); ``--report-dir`` wins when given;
    otherwise the project's ``untracked/<subdir>``, which the installer
    git-ignores in a client. Absolute, so the printed paths are usable from any
    working directory.
    """
    if getattr(args, "full", False):
        return None
    explicit = getattr(args, "report_dir", None)
    if explicit:
        return Path(explicit).resolve()
    project_path = _find_project_tree_root(getattr(args, "project_root", None))
    if project_path is None:
        # No project root means no untracked/ to write into; the report is
        # still worth printing, so degrade to the inline form rather than
        # failing the command.
        print(
            "WARNING: no project root found for the report file; printing the full "
            "report inline instead (pass --project-root or --report-dir).",
            file=sys.stderr,
        )
        return None
    return (project_path / subdir).resolve()


def _find_project_tree_root(override: Path | None) -> Path | None:
    """The nearest directory holding ``.claude/``, or None when there is none.

    A report directory needs a TREE, not a validated install, so this does not
    go through :func:`get_project_path`, which terminates the process when the
    install fails validation.
    """
    if override is not None:
        return Path(override).resolve()
    for candidate in (Path.cwd(), *Path.cwd().parents):
        if (candidate / ".claude").is_dir():
            return candidate
    return None


def _warn_report_offload_failed(command: str, error: OSError) -> None:
    """The offload directory could not be written: say so, then print inline.

    Losing the report would be worse than an oversized one, and a silent
    fallback would leave the reader believing a file exists.
    """
    print(
        f"WARNING: {command}: could not write the report file ({error}); "
        "printing the full report inline instead.",
        file=sys.stderr,
    )


def cmd_check_config_migrations(args: argparse.Namespace) -> int:
    """Run config migration advisory between two daemon versions.

    Compares manifests between --from and --to versions against the user's
    config file, reporting renamed keys still in use and new options available.
    By default the full advisory is written to a file and stdout carries a
    bounded summary (Plan 00329); ``--full`` prints everything inline.

    Args:
        args: Parsed CLI arguments with from_version, to_version, config,
              format, and optional manifests_dir, report_dir, full

    Returns:
        0 if no warnings or suggestions, 1 if warnings/suggestions present,
        2 on error
    """
    from claude_code_hooks_daemon.install.config_cli import (
        list_known_versions,
        run_check_config_migrations,
    )

    from_version: str = args.from_version
    to_version: str = args.to_version
    output_format: str = args.format

    # Resolve config path
    if args.config:
        config_path = Path(args.config)
    else:
        project_path = get_project_path(getattr(args, "project_root", None))
        config_path = project_path / ".claude" / "hooks-daemon.yaml"

    # Resolve optional manifests dir override
    manifests_dir: Path | None = (
        Path(args.manifests_dir) if getattr(args, "manifests_dir", None) else None
    )
    report_dir = _resolve_report_dir(args, _REPORT_OFFLOAD_CONFIG_SUBDIR)

    # Plan 00291: an explicit flag forces the UNRELEASED staging manifests in;
    # left unset, the loader includes them exactly for a branch install.
    include_unreleased: bool | None = True if getattr(args, "include_unreleased", False) else None

    try:
        try:
            result = run_check_config_migrations(
                from_version=from_version,
                to_version=to_version,
                user_config_path=config_path,
                output_format=output_format,
                manifests_dir=manifests_dir,
                include_unreleased=include_unreleased,
                report_dir=report_dir,
            )
        except OSError as offload_error:
            if report_dir is None or isinstance(offload_error, FileNotFoundError):
                raise
            _warn_report_offload_failed("check-config-migrations", offload_error)
            result = run_check_config_migrations(
                from_version=from_version,
                to_version=to_version,
                user_config_path=config_path,
                output_format=output_format,
                manifests_dir=manifests_dir,
                include_unreleased=include_unreleased,
            )
    except FileNotFoundError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    except ValueError as e:
        err_msg = str(e)
        print(f"ERROR: {err_msg}", file=sys.stderr)
        if "from_version" in err_msg or "to_version" in err_msg:
            known = list_known_versions(
                manifests_dir=manifests_dir, include_unreleased=include_unreleased
            )
            if known:
                print(f"Known versions: {', '.join(known)}", file=sys.stderr)
        return 2

    if output_format == "json":
        print(json.dumps(result, indent=2))
    else:
        print(result.get("text", ""))

    has_issues = result["has_warnings"] or result["has_suggestions"]
    return 1 if has_issues else 0


def cmd_check_effective_handlers(args: argparse.Namespace) -> int:
    """List the handlers an upgrade starts or stops running for this config (Plan 00493).

    Args:
        args: Parsed CLI arguments with from_version, to_version, config, format.

    Returns:
        0 if the effective handler set is unchanged, 1 if any handler starts
        or stops, 2 if the check cannot run (no config file, unusable version),
        3 if the config file is not a valid YAML mapping. ``scripts/upgrade.sh``
        reads these codes, and 1 must mean only "handlers change".
    """
    from claude_code_hooks_daemon.install.config_cli import (
        ConfigYamlError,
        run_check_effective_handlers,
    )

    if args.config:
        config_path = Path(args.config)
    else:
        config_path = (
            get_project_path(getattr(args, "project_root", None)) / ".claude" / "hooks-daemon.yaml"
        )

    try:
        result = run_check_effective_handlers(
            from_version=args.from_version,
            to_version=args.to_version,
            config_path=config_path,
            output_format=args.format,
            apply=getattr(args, "apply", False),
        )
    except ConfigYamlError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 3
    except (FileNotFoundError, ValueError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    if args.format == "json":
        print(json.dumps(result, indent=2))
    elif result["has_changes"]:
        print(result["text"])
    return 1 if result["has_changes"] else 0


def cmd_audit_handler_keys(args: argparse.Namespace) -> int:
    """Report handler keys the registry does not know for their event (Plan 00362).

    Not version-gated: a key is stale against the code that is installed, not
    against a release manifest. Reports only — the upgrade merge is what moves
    a relocated key, and this command's ``--migrated-from`` lists what it moved.

    Args:
        args: Parsed CLI arguments with config, format and optional
              migrated_from

    Returns:
        0 if every key is registered for its event, 1 if findings, 2 on error
    """
    from claude_code_hooks_daemon.install.config_cli import run_audit_handler_keys

    output_format: str = args.format
    if args.config:
        config_path = Path(args.config)
    else:
        project_path = get_project_path(getattr(args, "project_root", None))
        config_path = project_path / ".claude" / "hooks-daemon.yaml"
    migrated_from = Path(args.migrated_from) if args.migrated_from else None

    try:
        result = run_audit_handler_keys(config_path=config_path, migrated_from=migrated_from)
    except (FileNotFoundError, ValueError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    if output_format == "json":
        print(json.dumps(result, indent=2))
    else:
        print(result.get("text", ""))

    return 1 if result["has_findings"] else 0


def cmd_check_worktree_seed(args: argparse.Namespace) -> int:
    """Report worktree seed config drift against the project's repository.

    Answers "is my seed config current NOW?", which no version-gated advisory
    can: the daemon's shipped default for seed entries is necessarily empty, so
    suggestions have to come from scanning the project itself.

    Reports only — nothing is written, because the config belongs to the project
    and a PyYAML round-trip would strip its comments.

    Args:
        args: Parsed CLI arguments with config, format, and optional
              project_root

    Returns:
        0 if the config is current, 1 if drift was found, 2 on error
    """
    from claude_code_hooks_daemon.install.config_cli import run_check_worktree_seed

    output_format: str = args.format
    project_path = resolve_tree_root(args)
    if project_path is None:
        return 2

    config_path = (
        Path(args.config) if args.config else project_path / ".claude" / "hooks-daemon.yaml"
    )

    try:
        result = run_check_worktree_seed(
            root=project_path,
            user_config_path=config_path,
            output_format=output_format,
        )
    except (FileNotFoundError, ValueError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    if output_format == "json":
        print(json.dumps(result, indent=2))
    else:
        print(result.get("text", ""))

    return 1 if result["has_drift"] else 0


def cmd_seed_worktree(args: argparse.Namespace) -> int:
    """Apply the project's configured seed list to a worktree made by hand.

    The only argument is the worktree: what is placed, and how, comes from the
    ``worktree_create`` seed list in the project's config, never from the
    command line (Plan 00613). Exit 0 on success (including nothing to place),
    1 when refused.
    """
    from claude_code_hooks_daemon.utils.worktree_seed_apply import (
        SeedApplyRefused,
        seed_existing_worktree,
    )

    project_root = get_project_path(getattr(args, "project_root", None))
    try:
        placed = seed_existing_worktree(Path(args.worktree), project_root=Path(project_root))
    except SeedApplyRefused as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        for dest in exc.placed:
            print(f"placed: {dest}")
        return 1
    if not placed:
        print("Nothing to place: no seed entry is configured, or each is already present.")
    for dest in placed:
        print(f"placed: {dest}")
    return 0


def cmd_check_truth_changes(args: argparse.Namespace) -> int:
    """Show truth-changes (was → now) to reconcile across a version range.

    Loads truth-changes manifests in (from, to] and, by default, writes the
    full reconciliation report plus one file per topic chunk under the
    project's untracked/ and prints a bounded summary naming them (Plan
    00329); ``--full`` prints the whole report inline. Unlike
    check-config-migrations, this takes no user config — truth-changes are
    guidance, not compared against anything.

    Args:
        args: Parsed CLI arguments with from_version, to_version, format,
              and optional truth_changes_dir, report_dir, full, project_root.

    Returns:
        0 if no truth-changes in range, 1 if changes present, 2 on error.
    """
    from claude_code_hooks_daemon.install.truth_changes import (
        list_known_truth_change_versions,
        run_check_truth_changes,
    )

    truth_changes_dir: Path | None = (
        Path(args.truth_changes_dir) if getattr(args, "truth_changes_dir", None) else None
    )
    # Plan 00291: same switch as check-config-migrations.
    include_unreleased: bool | None = True if getattr(args, "include_unreleased", False) else None
    report_dir = _resolve_report_dir(args, _REPORT_OFFLOAD_TRUTH_SUBDIR)

    try:
        try:
            result = run_check_truth_changes(
                from_version=args.from_version,
                to_version=args.to_version,
                output_format=args.format,
                truth_changes_dir=truth_changes_dir,
                include_unreleased=include_unreleased,
                report_dir=report_dir,
            )
        except OSError as offload_error:
            if report_dir is None:
                raise
            _warn_report_offload_failed("check-truth-changes", offload_error)
            result = run_check_truth_changes(
                from_version=args.from_version,
                to_version=args.to_version,
                output_format=args.format,
                truth_changes_dir=truth_changes_dir,
                include_unreleased=include_unreleased,
            )
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        known = list_known_truth_change_versions(
            truth_changes_dir=truth_changes_dir, include_unreleased=include_unreleased
        )
        if known:
            print(f"Known versions: {', '.join(known)}", file=sys.stderr)
        return 2

    if args.format == "json":
        print(json.dumps(result, indent=2))
    else:
        print(result.get("text", ""))

    return 1 if result["has_changes"] else 0


def cmd_check_post_upgrade_tasks(args: argparse.Namespace) -> int:
    """List the post-upgrade tasks of every guide a version range crosses (Plan 00376).

    The command behind the upgrade skill's mandatory post-upgrade-tasks step,
    and the report the upgrade script prints at its end. Versioned tasks come
    from each ``v{A}-to-v{B}/post-upgrade-tasks/`` in (from, to]; the
    UNRELEASED holding area's tasks join exactly for a branch install, or when
    ``--include-unreleased`` forces them in. A task that declares
    ``**Detect**:`` is run against the project tree, and the report says
    whether (and where) it applies.

    Args:
        args: Parsed CLI arguments with from_version, to_version, format, and
              optional upgrades_dir, include_unreleased and project_root.

    Returns:
        0 if no tasks, 1 if tasks to carry out, 2 on error.
    """
    from claude_code_hooks_daemon.install.upgrade_tasks import TaskKind, run_check_upgrade_tasks

    upgrades_dir: Path | None = (
        Path(args.upgrades_dir) if getattr(args, "upgrades_dir", None) else None
    )
    # Plan 00291: same switch as check-truth-changes.
    include_unreleased: bool | None = True if getattr(args, "include_unreleased", False) else None
    project_root = _find_project_tree_root(getattr(args, "project_root", None))

    try:
        result = run_check_upgrade_tasks(
            TaskKind.POST,
            from_version=args.from_version,
            to_version=args.to_version,
            upgrades_dir=upgrades_dir,
            include_unreleased=include_unreleased,
            project_root=project_root,
            output_format=args.format,
        )
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    if args.format == "json":
        print(json.dumps(result, indent=2))
    else:
        print(result["text"])

    return 1 if result["has_tasks"] else 0


def _resolve_transcript(args: argparse.Namespace) -> Path | None:
    """The transcript to analyse: the one named, else the project's newest.

    Auto-discovery is a convenience, never a guess made silently — the caller
    prints which file was chosen, because analysing the wrong session produces
    a perfectly plausible report about somebody else's work.

    Raises:
        FileNotFoundError: auto-discovery found no project directory; the
            message names the directory looked in (00466 N27).
    """
    named = getattr(args, "transcript", None)
    if named:
        candidate = Path(named)
        return candidate if candidate.is_file() else None

    from claude_code_hooks_daemon.utils.claude_config import claude_project_dir

    project_path = get_project_path(getattr(args, "project_root", None))
    session_dir = claude_project_dir(project_path, must_exist=True)
    try:
        transcripts = sorted(
            session_dir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True
        )
    except OSError:
        return None
    return transcripts[0] if transcripts else None


def _resolve_ttl_config() -> dict[str, Any]:
    """Which TTL each request bucket gets, and whether anyone CHOSE it.

    Reported alongside the gap profile because the two only mean something
    together: a gap that would cross a five-minute TTL is harmless under a
    one-hour one, and sub-agents sit in the five-minute bucket by default even
    on a subscription.
    """
    from claude_code_hooks_daemon.handlers.status_line.settings_reader import (
        read_claude_settings,
    )
    from claude_code_hooks_daemon.utils.prompt_cache_ttl import (
        BUCKET_MAIN,
        BUCKET_SUBAGENT,
        resolve_ttl,
    )

    settings = read_claude_settings()
    env = dict(os.environ)
    return {
        bucket: {
            "ttl": (r := resolve_ttl(bucket, settings, env)).ttl,
            "source": r.source,
            "explicit": r.explicit,
            "ignored": [{"control": c, "value": v} for c, v in r.ignored],
        }
        for bucket in (BUCKET_MAIN, BUCKET_SUBAGENT)
    }


def cmd_cache_gaps(args: argparse.Namespace) -> int:
    """Report the idle-gap profile and cache cost of a session (Plan 00452).

    Answers whether warming this project's cache would PAY, which turns on the
    shape of its idle gaps rather than on any figure a single render can show.

    Returns:
        0 on success, 2 when no transcript could be resolved or read.
    """
    from claude_code_hooks_daemon.daemon.cache_gap_analysis import analyse_transcript

    try:
        transcript = _resolve_transcript(args)
    except FileNotFoundError as e:
        print(f"ERROR: {e}. Pass --transcript PATH explicitly.", file=sys.stderr)
        return 2
    if transcript is None:
        print(
            "ERROR: no transcript found. Pass --transcript PATH explicitly.",
            file=sys.stderr,
        )
        return 2

    try:
        with transcript.open(encoding="utf-8", errors="replace") as handle:
            report = analyse_transcript(handle)
    except OSError as e:
        print(f"ERROR: could not read {transcript}: {e}", file=sys.stderr)
        return 2

    report["transcript"] = str(transcript)
    report["ttl_config"] = _resolve_ttl_config()

    if getattr(args, "format", "text") == "json":
        print(json.dumps(report, indent=2))
        return 0

    _print_cache_gap_report(report)
    return 0


def _resolve_ledger_session(args: argparse.Namespace) -> tuple[str, Path, Path, Path] | int:
    """The session ``spend`` and ``tiers`` report on, or the exit code that says why not.

    The session is the one ``--session`` names, the one whose main transcript
    ``--transcript`` names, or the project's most recent. Returns
    ``(session_id, agents_dir, daemon_untracked_dir, project_path)``, or 2 with
    an error printed when no session transcript or agent directory resolves.
    """
    from claude_code_hooks_daemon.core.project_context import ProjectContext
    from claude_code_hooks_daemon.utils.claude_config import claude_project_dir
    from claude_code_hooks_daemon.utils.transcript_tail import subagents_dir

    project_path = get_project_path(getattr(args, "project_root", None))
    try:
        if getattr(args, "session", None):
            transcript: Path | None = (
                claude_project_dir(project_path, must_exist=True) / f"{args.session}.jsonl"
            )
        else:
            transcript = _resolve_transcript(args)
    except FileNotFoundError as e:
        print(f"ERROR: {e}. Pass --transcript PATH explicitly.", file=sys.stderr)
        return 2
    if transcript is None or not transcript.is_file():
        print("ERROR: no session transcript found. Pass --transcript PATH.", file=sys.stderr)
        return 2

    config_file = project_path / ".claude" / "hooks-daemon.yaml"
    if not ProjectContext._initialized and config_file.exists():
        ProjectContext.initialize(config_file)
    untracked = (
        ProjectContext.daemon_untracked_dir()
        if ProjectContext._initialized
        else project_path / "untracked"
    )

    session_id = transcript.stem
    agents_dir = subagents_dir(str(transcript), session_id)
    if agents_dir is None:
        print(f"ERROR: no agent directory derives from {transcript}.", file=sys.stderr)
        return 2
    return session_id, agents_dir, untracked, project_path


def cmd_tiers(args: argparse.Namespace) -> int:
    """Report which model each subagent of a session ran on, and why (Plan 00472 Task 3.4).

    Returns:
        0 on success, 1 when the session's agent directory cannot be listed,
        2 when no session transcript could be resolved.
    """
    from claude_code_hooks_daemon.daemon.tier_report import (
        collect_tiers,
        render_tiers,
        tiers_as_dict,
    )
    from claude_code_hooks_daemon.utils.spend_ledger import spend_cache

    resolved = _resolve_ledger_session(args)
    if isinstance(resolved, int):
        return resolved
    session_id, agents_dir, untracked, project_path = resolved
    try:
        report = collect_tiers(
            agents_dir,
            session_id=session_id,
            untracked=untracked,
            cache=spend_cache(untracked),
            project_root=project_path,
        )
    except OSError as e:
        print(f"ERROR: cannot list the agent transcripts: {e}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(tiers_as_dict(report), indent=2))
    else:
        print(render_tiers(report, by=args.by), end="")
    return 0


def cmd_spend(args: argparse.Namespace) -> int:
    """Report a session's subagent spend ledger (Plan 00471 Task 2.1).

    The session is the one ``--session`` names, the one whose main transcript
    ``--transcript`` names, or the project's most recent. Its agents are read
    through the shared offset cache, so a repeat run parses only new bytes.

    Returns:
        0 on success, 1 when the session's agent directory cannot be listed,
        2 when no session transcript could be resolved.
    """
    from claude_code_hooks_daemon.daemon.spend_report import (
        collect_session_spend,
        render_report,
        report_as_dict,
    )
    from claude_code_hooks_daemon.utils.spend_ledger import spend_cache, unmeasured_count

    resolved = _resolve_ledger_session(args)
    if isinstance(resolved, int):
        return resolved
    session_id, agents_dir, untracked, _project_path = resolved
    try:
        report = collect_session_spend(
            agents_dir,
            session_id=session_id,
            cache=spend_cache(untracked),
            unmeasured=unmeasured_count(untracked, session_id),
        )
    except OSError as e:
        print(f"ERROR: cannot list the agent transcripts: {e}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(report_as_dict(report), indent=2))
    else:
        print(render_report(report, by=args.by), end="")
    return 0


#: Character width of the tallest bar in the idle-gap histogram.
_HISTOGRAM_WIDTH = 40


def _print_cache_gap_report(report: dict[str, Any]) -> None:
    """Render the cache-gap report for a human reader."""
    gaps = report["gaps"]
    tokens = report["tokens"]
    ratio = report["hit_ratio"]

    print(f"Transcript: {report['transcript']}")
    print(f"Requests:   {report['requests']} main, {report['sidechain_requests']} sub-agent")
    print(f"Hit ratio:  {f'{ratio:.2%}' if ratio is not None else 'n/a (nothing cacheable)'}")
    print(
        f"Tokens:     {tokens['cache_read']:,} read, {tokens['cache_write']:,} written "
        f"({tokens['ttl_5m_write']:,} on 5m, {tokens['ttl_1h_write']:,} on 1h)"
    )
    # NOT "rebuilt the prefix": a cache write happens on nearly every turn as
    # the conversation grows, and is incremental. An INVALIDATION is a
    # different event, and the payload's `misses` is what counts those.
    print(f"Writes:     {report['writing_requests']} requests wrote to the cache (incremental)")
    print()
    print("Idle gaps between requests:")
    widest = max(gaps["histogram"].values(), default=0)
    for label, count in gaps["histogram"].items():
        # Scaled to the tallest bucket. A bar clamped at a fixed ceiling makes
        # 66 and 7,691 look identical, which is the opposite of a histogram.
        bar = "#" * round(count / widest * _HISTOGRAM_WIDTH) if widest else ""
        print(f"  {label:>8}  {bar:<{_HISTOGRAM_WIDTH}} {count}")
    print()
    print(f"  crossing a 5m TTL: {gaps['exceeding_5m']} of {gaps['count']}")
    print(f"  crossing a 1h TTL: {gaps['exceeding_1h']} of {gaps['count']}")
    print(f"  median {gaps['median_seconds']:.0f}s, max {gaps['max_seconds']:.0f}s")
    print()
    _print_ttl_config(report.get("ttl_config") or {})
    print(
        "A project whose gaps cluster BELOW its TTL is already warm and gains "
        "nothing from warming.\nThe gaps that cross it are the ones a warm ping "
        "would have paid for."
    )


def _print_ttl_config(config: dict[str, Any]) -> None:
    """Report the configured TTL per bucket, and flag ignored values.

    Which row matters depends on the histogram above it: a gap that crosses a
    five-minute TTL costs nothing under a one-hour one.
    """
    if not config:
        return

    labels = {"main": "main conversation", "subagent": "sub-agents etc"}
    print("Configured TTL:")
    for bucket, detail in config.items():
        ttl = detail.get("ttl") or "billing-dependent (1h on subscription, else 5m)"
        chosen = "explicit" if detail.get("explicit") else "DEFAULT, nobody chose it"
        print(f"  {labels.get(bucket, bucket):>18}: {ttl}  [{detail.get('source')} — {chosen}]")
        for entry in detail.get("ignored") or []:
            # An invalid value is worse than no value: the project believes it
            # configured a TTL, and Claude Code silently ignored it.
            print(
                f"  {'':>18}  ⚠ {entry['control']}={entry['value']!r} IGNORED "
                "— only '5m' and '1h' are honoured"
            )

    sub = config.get("subagent") or {}
    if not sub.get("explicit"):
        print(
            "\n  Sub-agents get 5m even on a subscription until you set\n"
            "  `subagentPromptCacheTtl` (or CLAUDE_CODE_SUBAGENT_PROMPT_CACHE_TTL).\n"
            "  That is the half a short agent never amortises."
        )
    print()


def cmd_harvest_background(args: argparse.Namespace) -> int:
    """Surface runaway background processes (Plan 00142, Layer B) — never kills.

    Samples ``ps``, applies resource budgets (CPU ceiling for ALL processes so
    reparented orphans are caught; wall-TTL for tracked commands), and
    prints each breach with a ready-to-run ``kill -- -<pgid>`` command for the
    AGENT to act on. The daemon performs no kill (owner steer, Decision 1).

    Returns:
        0 if no runaways, 1 if one or more breaches are surfaced, 2 on error.
    """
    from claude_code_hooks_daemon.core.project_context import ProjectContext
    from claude_code_hooks_daemon.daemon.background_harvester import (
        build_report,
        parse_ps_output,
        read_tracked_commands,
        run_ps,
    )

    _STATE_FILENAME = "background-processes.jsonl"
    if getattr(args, "state_file", None):
        state_file = Path(args.state_file)
    else:
        # Resolve the daemon's untracked dir without requiring a running daemon:
        # initialize ProjectContext from the project config when present (mirrors
        # cmd_start), else fall back to the self-install untracked location.
        project_path = get_project_path(getattr(args, "project_root", None))
        config_file = project_path / ".claude" / "hooks-daemon.yaml"
        if not ProjectContext._initialized and config_file.exists():
            ProjectContext.initialize(config_file)
        if ProjectContext._initialized:
            state_file = ProjectContext.daemon_untracked_dir() / _STATE_FILENAME
        else:
            state_file = project_path / "untracked" / _STATE_FILENAME

    try:
        ps_text = run_ps()
    except (OSError, subprocess.SubprocessError) as e:
        print(f"ERROR: could not run ps: {e}", file=sys.stderr)
        return 2

    records = parse_ps_output(ps_text)
    tracked = read_tracked_commands(state_file)
    # Never flag the harvester's own process group.
    own_pgid = os.getpgrp()

    report = build_report(
        records,
        max_wall_seconds=args.max_wall_seconds,
        max_cpu_percent=args.max_cpu_percent,
        min_cpu_runtime_seconds=args.min_cpu_runtime_seconds,
        tracked_commands=tracked,
        exclude_pgids=(own_pgid,),
    )

    if args.format == "json":
        print(json.dumps(report, indent=2))
    else:
        print(report["text"])

    return 1 if report["has_breaches"] else 0


def cmd_clear_goal(args: argparse.Namespace) -> int:
    """Retract this session's goal on demand (Plan 00321).

    The automatic retraction fires when a retirement empties the goal ledger.
    This is the manual counterpart for the case that leaves stranded: the
    ledger is ALREADY empty while Claude Code's ``/goal`` slot still holds a
    condition, so no retirement remains to trigger anything and the stale goal
    challenges every stop until the session ends.

    Deliberately takes NO plan number. ``inject-goal`` requires an ACTIVE
    plan, which would refuse in exactly the stale-slot case this exists for --
    there is no plan involved in retracting a goal.

    Removes any pending ``<session>.goal-intent`` and writes the
    ``<session>.goal-clear`` trigger the supervisor consumes. Idempotent.

    Returns:
        0 on trigger written, 1 on refusal/failure.
    """
    from claude_code_hooks_daemon.core.project_context import ProjectContext
    from claude_code_hooks_daemon.handlers.post_tool_use.goal_injection import clear_goal_signal

    session_id = os.environ.get("CLAUDE_CODE_SESSION_ID", "").strip()
    if not session_id:
        print(
            "ERROR: CLAUDE_CODE_SESSION_ID is not set. The clear trigger is "
            "session-keyed, so clear-goal must run INSIDE the Claude Code "
            "session whose goal should be retracted (a Bash tool call sets "
            "the variable). Cross-session retargeting is not supported.",
            file=sys.stderr,
        )
        return 1

    if getattr(args, "project_root", None):
        project_path = Path(args.project_root).resolve()
    else:
        project_path = get_project_path(None)
    # Same tolerance as inject-goal: a repeat initialise raises RuntimeError
    # (an earlier step in this process already did it), and a missing/invalid
    # config does not abort -- refusing to retract because the config is
    # unreadable would strand the stale goal this exists to remove. The
    # ValueError is REMEMBERED rather than discarded, so if the write then
    # fails the refusal names the real cause instead of a generic failure.
    context_init_error: str | None = None
    try:
        ProjectContext.initialize(project_path / ".claude" / "hooks-daemon.yaml")
    except RuntimeError as exc:
        log_and_continue(
            logger,
            exc,
            reason="the project context was already initialised in this process, so clear-goal reuses it; nothing is lost",
            level=logging.DEBUG,
        )
    except ValueError as e:
        context_init_error = str(e)
        print(f"WARNING: could not initialise project context: {e}", file=sys.stderr)

    if not clear_goal_signal(session_id):
        if context_init_error is not None:
            print(
                f"ERROR: failed to write the goal-clear trigger: {context_init_error}",
                file=sys.stderr,
            )
        else:
            print("ERROR: failed to write the goal-clear trigger", file=sys.stderr)
        return 1
    print(f"Goal retraction queued for session {session_id}; the supervisor types /goal clear.")
    return 0


def cmd_signal(args: argparse.Namespace) -> int:
    """Write an ``<session>.operator-signal`` file for the ccy supervisor (Plan 00417).

    Host-side tool: warns one or every session of this project that the
    machine is about to reboot/shut down. Mirrors ``inject-goal`` and
    ``--emit-model-switch``, but the channel this writes is reachable from
    OUTSIDE the container, so the payload is a closed ``kind`` plus, for the
    two kinds that need one, a bare positive integer ``--minutes`` — never
    free text. The wording the agent actually sees is composed entirely by
    the supervisor's own ``_render_operator_message`` from fixed templates;
    this command only ever carries a kind and a number (see
    ``claude_code_hooks_daemon.utils.operator_signal`` for the full
    rationale).

    Without ``--all-sessions`` the signal is session-keyed exactly like
    ``inject-goal``, resolved from ``CLAUDE_CODE_SESSION_ID`` (set when run
    from a Claude Code Bash tool). ``--all-sessions`` is for the host-side
    caller this plan is FOR — it need not run inside any session at all — and
    reaches every session of THIS project by writing one signal per live
    ``<session>.json`` context sidecar in the shared, project-scoped
    directory the supervisor already watches, and no session outside it
    (``discover_session_ids``).

    Targeting and writing are delegated to
    ``operator_signal.run_signal_cli`` (Plan 00457), the SAME function the
    venv-free ``signal_standalone.py`` entry point calls, so the two
    invocation surfaces cannot drift apart. This function's own job is
    everything ``run_signal_cli`` cannot do without the full package: resolve
    ``daemon_untracked_dir`` via ``ProjectContext`` (git/config-validated).
    Validation is checked here FIRST too, so a malformed request fails fast
    before that resolution work runs — ``run_signal_cli`` checks it again,
    so the rule has one definition either way.

    Returns:
        0 on every targeted signal written, 1 on refusal/failure.
    """
    from claude_code_hooks_daemon.core.project_context import ProjectContext
    from claude_code_hooks_daemon.utils.operator_signal import (
        run_signal_cli,
        validate_signal_request,
    )

    kind = str(args.kind)
    minutes = getattr(args, "minutes", None)
    error = validate_signal_request(kind, minutes)
    if error is not None:
        print(error, file=sys.stderr)
        return 1

    if getattr(args, "project_root", None):
        project_path = Path(args.project_root).resolve()
    else:
        project_path = get_project_path(None)

    # Same tolerance as inject-goal/clear-goal: a repeat initialise raises
    # RuntimeError (an earlier step in this process already did it); a
    # missing/invalid config is remembered rather than aborting, so a
    # subsequent write failure can name the real cause.
    context_init_error: str | None = None
    try:
        ProjectContext.initialize(project_path / ".claude" / "hooks-daemon.yaml")
    except RuntimeError as exc:
        log_and_continue(
            logger,
            exc,
            reason="the project context was already initialised in this process, so signal reuses it; nothing is lost",
            level=logging.DEBUG,
        )
    except ValueError as e:
        context_init_error = str(e)
        print(f"WARNING: could not initialise project context: {e}", file=sys.stderr)

    try:
        untracked_dir = ProjectContext.daemon_untracked_dir()
    except RuntimeError as e:
        detail = f" ({context_init_error})" if context_init_error is not None else ""
        print(
            f"ERROR: no untracked directory to write the signal into: {e}{detail}", file=sys.stderr
        )
        return 1

    session_id = os.environ.get("CLAUDE_CODE_SESSION_ID", "").strip()
    return run_signal_cli(
        untracked_dir,
        kind=kind,
        minutes=minutes,
        all_sessions=bool(getattr(args, "all_sessions", False)),
        session_id=session_id,
    )


def cmd_approve_plan_close(args: argparse.Namespace) -> int:
    """Record a human's one-shot approval to close a plan (Plan 00367).

    The human's route through ``plan_workflow.close_requires_human_approval``:
    writes ``untracked/plan-close-approvals/NNNNN.approved`` under the daemon's
    untracked directory, which the very next Write/Edit that flips that plan's
    ``**Status**`` to Complete, Cancelled or Superseded consumes. Refuses a
    number that names no ACTIVE plan folder, because an approval for a typo
    would sit there waiting to close the wrong plan.

    Returns:
        0 on marker written, 1 on refusal/failure.
    """
    from claude_code_hooks_daemon.config.models import Config
    from claude_code_hooks_daemon.core.project_context import ProjectContext
    from claude_code_hooks_daemon.plan_qa.close_approval import (
        format_plan_number,
        record_approval,
    )

    raw_number = str(args.plan_number).strip()
    if not raw_number.isdigit():
        print(f"ERROR: '{raw_number}' is not a plan number (e.g. 00042)", file=sys.stderr)
        return 1
    plan_number = int(raw_number)
    padded = format_plan_number(plan_number)

    if getattr(args, "project_root", None):
        project_path = Path(args.project_root).resolve()
    else:
        project_path = get_project_path(None)
    config_file = project_path / ".claude" / "hooks-daemon.yaml"
    config = Config.load_or_default(config_file)
    plan_cfg = config.plan_workflow
    if not plan_cfg.enabled:
        print(
            "ERROR: plan_workflow is disabled in config; there is no plan to approve closing.",
            file=sys.stderr,
        )
        return 1

    plan_root = project_path / plan_cfg.directory
    plan_dir = next(
        (
            candidate
            for candidate in sorted(plan_root.glob(f"{padded}-*"))
            if candidate.is_dir() and (candidate / "PLAN.md").is_file()
        ),
        None,
    )
    if plan_dir is None:
        print(
            f"ERROR: no active plan folder {padded}-* with a PLAN.md under {plan_root} "
            "(an archived plan is already closed).",
            file=sys.stderr,
        )
        return 1

    # Same tolerance as clear-goal: a project the context refuses is reported,
    # and the marker write below then names the real cause when it cannot
    # find an untracked directory. An earlier step in this process may have
    # initialised the context already, in which case it is reused.
    if not ProjectContext.is_initialized():
        try:
            ProjectContext.initialize(config_file)
        except ValueError as e:
            print(f"WARNING: could not initialise project context: {e}", file=sys.stderr)
    try:
        untracked_dir = ProjectContext.daemon_untracked_dir()
    except RuntimeError as e:
        print(f"ERROR: no untracked directory to record the approval in: {e}", file=sys.stderr)
        return 1
    marker = record_approval(untracked_dir, plan_number)
    print(f"Approved closing plan {padded} ({plan_dir.name}); marker: {marker}")
    print("The next Write/Edit that flips its **Status** to a terminal state consumes it.")
    if not plan_cfg.close_requires_human_approval:
        print(
            "NOTE: plan_workflow.close_requires_human_approval is false, so the gate is "
            "off and nothing will consume this marker until the key is turned on."
        )
    return 0


def cmd_approve_merge(args: argparse.Namespace) -> int:
    """Record a human's one-shot approval to merge BRANCH into main (Plan 00367 Phase 4).

    The human's route through ``worktree.merge_to_main_requires_human_approval``:
    writes ``untracked/merge-approvals/<branch>.approved`` under the daemon's
    untracked directory, which the very next ``git merge``/``gh pr merge`` of
    that branch, run in the main checkout while it is on the default branch,
    consumes. Unlike ``approve-plan-close``, no local folder names the branch
    to validate against, so a typo is only caught by the merge it never
    unblocks.

    Returns:
        0 on marker written, 1 on refusal.
    """
    from claude_code_hooks_daemon.config.models import Config
    from claude_code_hooks_daemon.core.project_context import ProjectContext
    from claude_code_hooks_daemon.handlers.pre_tool_use.merge_to_main_approval import (
        APPROVAL_SUBDIR,
    )
    from claude_code_hooks_daemon.utils.one_shot_approval import OneShotApprovalStore

    branch = str(args.branch).strip()
    if not branch:
        print("ERROR: a branch name is required (e.g. worktree-plan-00367)", file=sys.stderr)
        return 1

    if getattr(args, "project_root", None):
        project_path = Path(args.project_root).resolve()
    else:
        project_path = get_project_path(None)
    config_file = project_path / ".claude" / "hooks-daemon.yaml"
    config = Config.load_or_default(config_file)

    # Same tolerance as approve-plan-close: an earlier step in this process
    # may have initialised the context already, in which case it is reused.
    if not ProjectContext.is_initialized():
        try:
            ProjectContext.initialize(config_file)
        except ValueError as e:
            print(f"WARNING: could not initialise project context: {e}", file=sys.stderr)
    try:
        untracked_dir = ProjectContext.daemon_untracked_dir()
    except RuntimeError as e:
        print(f"ERROR: no untracked directory to record the approval in: {e}", file=sys.stderr)
        return 1

    store = OneShotApprovalStore(APPROVAL_SUBDIR)
    marker = store.record(untracked_dir, branch)
    print(f"Approved merging '{branch}' into main; marker: {marker}")
    print(
        "The next git merge/gh pr merge of that branch, run in the main checkout "
        "on its default branch, consumes it."
    )
    if not config.worktree.merge_to_main_requires_human_approval:
        print(
            "NOTE: worktree.merge_to_main_requires_human_approval is false, so the gate is "
            "off and nothing will consume this marker until the key is turned on."
        )
    return 0


class _CronPauseRefusedError(Exception):
    """A ``cron-pause``/``cron-resume`` request that must not proceed."""


def _resolve_cron_pause_target(args: argparse.Namespace) -> tuple[str, str, Path]:
    """Validate a ``cron-pause``/``cron-resume`` request (ledger 00422 N4).

    Returns ``(session_id, job_id, pauses_path)``. The job check is what stops a
    typo from recording a pause that does nothing while the real job keeps being
    demanded.

    Raises:
        _CronPauseRefusedError: No session to scope it to, a job id that names
            no ACTIVE declared job, or no untracked directory to record it in.
    """
    from claude_code_hooks_daemon.config.models import Config
    from claude_code_hooks_daemon.core.project_context import ProjectContext
    from claude_code_hooks_daemon.utils.cron_pause import CRON_PAUSES_FILENAME

    session_id = os.environ.get("CLAUDE_CODE_SESSION_ID", "").strip()
    if not session_id:
        raise _CronPauseRefusedError(
            "CLAUDE_CODE_SESSION_ID is not set. A cron pause belongs to ONE session, so "
            "run this inside that Claude Code session (a Bash tool call sets the variable)."
        )

    if getattr(args, "project_root", None):
        project_path = Path(args.project_root).resolve()
    else:
        project_path = get_project_path(None)
    config_file = project_path / ".claude" / "hooks-daemon.yaml"
    job_id = str(args.job).strip()
    # This runs inside the session, so its own environment IS the session's.
    declared = [
        job.id for job in Config.load_or_default(config_file).persistent_crons.active_jobs()
    ]
    if job_id not in declared:
        listed = ", ".join(declared) if declared else "none"
        raise _CronPauseRefusedError(
            f"'{job_id}' is not an active job under persistent_crons for this host "
            f"(active here: {listed})."
        )

    # Same tolerance as approve-merge: an earlier step in this process may have
    # initialised the context already, in which case it is reused.
    if not ProjectContext.is_initialized():
        try:
            ProjectContext.initialize(config_file)
        except ValueError as e:
            print(f"WARNING: could not initialise project context: {e}", file=sys.stderr)
    try:
        untracked_dir = ProjectContext.daemon_untracked_dir()
    except RuntimeError as e:
        raise _CronPauseRefusedError(f"no untracked directory to record the pause in: {e}") from e
    return session_id, job_id, untracked_dir / CRON_PAUSES_FILENAME


def cmd_cron_pause(args: argparse.Namespace) -> int:
    """Pause one declared persistent cron for THIS session (ledger 00422 N4).

    The spelling for "cancelled for now": the Stop enforcers then accept that
    job as missing, naming it with the reason and the expiry, until the pause
    expires within 24 hours or ``cron-resume`` ends it. ``persistent_crons``
    is untouched, so the next session is asked to create the job again.

    Returns:
        0 on pause recorded, 1 on refusal/failure.
    """
    from claude_code_hooks_daemon.utils.cron_pause import CronPause, format_expiry, record_pause

    reason = " ".join(str(getattr(args, "reason", None) or "").split())
    if not reason:
        print(
            "ERROR: --reason is required -- the stop output shows it to whoever meets "
            "the paused job next.",
            file=sys.stderr,
        )
        return 1
    try:
        session_id, job_id, path = _resolve_cron_pause_target(args)
    except _CronPauseRefusedError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1

    now = time.time()
    pause = CronPause(job_id=job_id, session_id=session_id, reason=reason, recorded_at=now)
    try:
        record_pause(path, pause, now=now)
    except OSError as e:
        print(f"ERROR: pause not recorded ({path}): {e}", file=sys.stderr)
        return 1
    print(f"Paused '{job_id}' for session {session_id}; reason: {reason}")
    print(f"Expires: {format_expiry(pause, now=now)}")
    print(
        "The stop enforcer now accepts it as missing. If it is running, CronDelete it "
        f"from the main session. Undo with: hooks-daemon cron-resume {job_id}"
    )
    return 0


def cmd_cron_resume(args: argparse.Namespace) -> int:
    """End this session's pause of one declared persistent cron (ledger 00422 N4).

    Idempotent: resuming a job that is not paused is not an error.

    Returns:
        0 on pause removed or nothing to remove, 1 on refusal/failure.
    """
    from claude_code_hooks_daemon.utils.cron_pause import remove_pause

    try:
        session_id, job_id, path = _resolve_cron_pause_target(args)
    except _CronPauseRefusedError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    try:
        removed = remove_pause(path, job_id=job_id, session_id=session_id, now=time.time())
    except OSError as e:
        print(f"ERROR: pause not removed ({path}): {e}", file=sys.stderr)
        return 1
    if removed is None:
        print(f"'{job_id}' is not paused for session {session_id}; nothing to resume.")
        return 0
    print(f"Resumed '{job_id}' for session {session_id}.")
    print(
        "The stop enforcer requires it again: run CronCreate (recurring: true) with its "
        "declared schedule and prompt before stopping."
    )
    return 0


def cmd_usage_pause(args: argparse.Namespace) -> int:
    """Show or lift a session's usage pause (Plan 00479).

    ``clear`` is the owner's escape: while a session is paused every prompt is
    held, so the pause cannot be lifted from inside the session when the ceiling
    is still reached. It removes the pause record AND records an override valid
    until the latest reset among the windows over the ceiling (capped at 8 days);
    while it is valid no gate starts a pause for the session. Without the
    override the next prompt would simply pause the session again. Run it in a
    terminal: whether a ``!``-prefixed command passes through the hooks is
    unverified. The session is ``--session`` or ``CLAUDE_CODE_SESSION_ID``.

    Returns:
        0 on success (including "nothing to clear"), 1 on refusal/failure.
    """
    from claude_code_hooks_daemon.core.project_context import ProjectContext
    from claude_code_hooks_daemon.utils.usage_environment import UsageEnvironment
    from claude_code_hooks_daemon.utils.usage_pause import (
        clear_usage_pause,
        read_usage_pause,
        usage_override_active,
        write_usage_override,
    )
    from claude_code_hooks_daemon.utils.usage_pause_gate import (
        RESUME_MARGIN_SECONDS,
        current_breaches,
        resume_time_text,
    )

    session_id = (
        str(getattr(args, "session", None) or "").strip()
        or os.environ.get("CLAUDE_CODE_SESSION_ID", "").strip()
    )
    if not session_id:
        print(
            "ERROR: no session. Pass --session ID, or run this inside the Claude Code "
            "session (CLAUDE_CODE_SESSION_ID is not set).",
            file=sys.stderr,
        )
        return 1

    if getattr(args, "project_root", None):
        project_path = Path(args.project_root).resolve()
    else:
        project_path = get_project_path(None)
    config_file = project_path / ".claude" / "hooks-daemon.yaml"
    if not ProjectContext.is_initialized():
        try:
            ProjectContext.initialize(config_file)
        except ValueError as e:
            print(f"WARNING: could not initialise project context: {e}", file=sys.stderr)
    try:
        untracked_dir = ProjectContext.daemon_untracked_dir()
    except RuntimeError as e:
        print(f"ERROR: no untracked directory to find the pause in: {e}", file=sys.stderr)
        return 1

    now = time.time()
    if args.action == "status":
        pause = read_usage_pause(untracked_dir, session_id, now=now)
        if usage_override_active(untracked_dir, session_id, now=now):
            print(f"An owner override is active for session {session_id}: no pause is started.")
        if pause is None:
            print(f"Session {session_id} is not paused on its usage ceiling.")
            return 0
        print(f"Session {session_id} is PAUSED: {pause.reason}")
        print(f"Resumes at {resume_time_text(pause.resume_at)}.")
        print(f"Override it with: {daemon_cli_command_for_docs('usage-pause', 'clear')}")
        return 0

    # The override runs to the latest reset among the windows over the ceiling: the pause
    # record's own deciding reset, and any window over the ceiling right now.
    record = read_usage_pause(untracked_dir, session_id, now=now)
    resets: list[float] = []
    if record is not None:
        resets.append(record.resume_at - RESUME_MARGIN_SECONDS)
    try:
        resets += [
            float(breach.resets_at)
            for breach in current_breaches({"session_id": session_id}, UsageEnvironment())
        ]
    except (OSError, ValueError, RuntimeError) as e:
        print(f"WARNING: could not read current usage: {e}", file=sys.stderr)
    until = max(resets, default=0.0)
    override_note = ""
    if until > now:
        try:
            until = write_usage_override(untracked_dir, session_id, until=until, now=now)
        except (OSError, ValueError) as e:
            print(
                f"ERROR: override not recorded for session {session_id}, so the pause was "
                f"left in place (clearing alone is undone by the next prompt): {e}",
                file=sys.stderr,
            )
            return 1
        override_note = (
            f"Until {resume_time_text(until)} (the latest reset among the windows over "
            "the ceiling, at most 8 days) no pause will be started for this session, even "
            "if usage is still over the ceiling, unless either window reaches the usage "
            "backstop (95% by default, `usage_backstop` in the config): the override never "
            "holds past it."
        )
    try:
        removed = clear_usage_pause(untracked_dir, session_id)
    except OSError as e:
        print(f"ERROR: pause not cleared for session {session_id}: {e}", file=sys.stderr)
        return 1
    if not removed and not override_note:
        print(f"Session {session_id} is not paused; nothing to clear.")
        return 0
    if removed:
        print(f"Usage pause cleared for session {session_id}.")
    if override_note:
        print(override_note)
    print("The session's crons were replaced by the pause; it may need them re-created.")
    return 0


def cmd_inject_goal(args: argparse.Namespace) -> int:
    """Write a ``<session>.goal-intent`` signal on demand (Plan 00269 Task 2.3).

    Manual fallback / primary debugging tool for supervisor goal injection.
    Writes the SAME signal the ``goal_injection`` PostToolUse handler writes,
    with ``source: cli``. The signal file is session-keyed, so the target
    session id is resolved from ``CLAUDE_CODE_SESSION_ID`` in the environment
    (set when run from a Claude Code Bash tool — the same variable the
    supervisor's own-session scan keys on); the command refuses with a clear
    message when it is unset or the ACTIVE plan folder does not exist
    (``Completed/`` plans are deliberately not matched — a goal for an
    archived plan is always a mistake).

    Returns:
        0 on signal written, 1 on refusal/failure.
    """
    import yaml

    from claude_code_hooks_daemon.core.project_context import ProjectContext
    from claude_code_hooks_daemon.handlers.post_tool_use.goal_injection import (
        _PLAN_NUMBER_RE,
        _SOURCE_CLI,
        extract_plan_title,
        render_goal_line,
        write_goal_signal,
    )

    plan_number = str(args.plan_number).strip()
    if not _PLAN_NUMBER_RE.match(plan_number):
        print(
            f"ERROR: '{plan_number}' is not a 5-digit plan number (e.g. 00269)",
            file=sys.stderr,
        )
        return 1

    session_id = os.environ.get("CLAUDE_CODE_SESSION_ID", "").strip()
    if not session_id:
        print(
            "ERROR: CLAUDE_CODE_SESSION_ID is not set. The goal signal is "
            "session-keyed, so inject-goal must run INSIDE the Claude Code "
            "session it should target (a Bash tool call sets the variable). "
            "Cross-session retargeting is not supported.",
            file=sys.stderr,
        )
        return 1

    if getattr(args, "project_root", None):
        project_path = Path(args.project_root).resolve()
    else:
        project_path = get_project_path(None)

    plan_root = project_path / "CLAUDE" / "Plan"
    plan_dir = next(
        (
            candidate
            for candidate in sorted(plan_root.glob(f"{plan_number}-*"))
            if candidate.is_dir() and (candidate / "PLAN.md").is_file()
        ),
        None,
    )
    if plan_dir is None:
        print(
            f"ERROR: no active plan folder {plan_number}-* with a PLAN.md under "
            f"{plan_root} (archived plans in Completed/ are deliberately not "
            "matched)",
            file=sys.stderr,
        )
        return 1

    try:
        plan_text = (plan_dir / "PLAN.md").read_text(encoding="utf-8")
    except OSError as e:
        print(f"ERROR: could not read {plan_dir / 'PLAN.md'}: {e}", file=sys.stderr)
        return 1

    # Load the handler's configured options (mode/lines) so the CLI renders
    # EXACTLY what the status-flip trigger would render.
    mode = "additive"
    raw_lines: object = None
    config_file = project_path / ".claude" / "hooks-daemon.yaml"
    if config_file.is_file():
        try:
            config_data = yaml.safe_load(config_file.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError) as e:
            print(f"WARNING: could not read {config_file}: {e}", file=sys.stderr)
            config_data = {}
        options = handler_options(
            config_data.get("handlers", {}).get("post_tool_use", {}).get("goal_injection")
            if isinstance(config_data, dict)
            else None
        )
        mode = str(options.get("mode", mode))
        raw_lines = options.get("lines")

    # Initialise the project context UNCONDITIONALLY (no private-state peeking):
    # a repeat initialise raises RuntimeError, which simply means an earlier
    # step in this process already did it. A ValueError (missing/invalid config,
    # not a git repo) is remembered so a subsequent write failure can name the
    # REAL cause instead of pointing at the daemon log.
    context_init_error: str | None = None
    try:
        ProjectContext.initialize(config_file)
    except RuntimeError as exc:
        log_and_continue(
            logger,
            exc,
            reason="the project context was already initialised in this process, so inject-goal reuses it; nothing is lost",
            level=logging.DEBUG,
        )
    except ValueError as e:
        context_init_error = str(e)
        print(f"WARNING: could not initialise project context: {e}", file=sys.stderr)

    joined = render_goal_line(
        plan_number,
        extract_plan_title(plan_text),
        str(path_relative_to(plan_dir, project_path)),
        mode=mode,
        raw_lines=raw_lines,
    )
    if joined is None:
        print("ERROR: goal message could not be rendered (see daemon log)", file=sys.stderr)
        return 1
    written = write_goal_signal(session_id, plan_number, joined, _SOURCE_CLI)
    if written is None:
        detail = (
            f" (project context unavailable: {context_init_error})"
            if context_init_error is not None
            else ""
        )
        print(f"ERROR: goal signal could not be written{detail}", file=sys.stderr)
        return 1
    print(f"Goal-intent signal written: {written}")
    print(f"Rendered goal line: {joined}")
    return 0


def _resolve_registered_handler_names(
    args: argparse.Namespace, project_path: Path
) -> list[str] | None:
    """Best-effort: the full set of currently-registered handler names.

    Only available when the daemon is actually running (queried the same way
    ``cmd_handlers`` does, over the socket) — reconstructing it offline would
    mean duplicating the whole config-load + controller-init path just for a
    report command. Returns ``None`` (not an error) when the daemon is not
    running, so ``aggregate_verdicts`` knows to report "unavailable" rather
    than a misleading empty "never fired" list.
    """
    pid_path = _resolve_pid_path(args, project_path)
    pid = read_pid_file(str(pid_path))
    if pid is None:
        return None

    socket_path = _resolve_socket_path(args, project_path)
    request = {"event": "_system", "hook_input": {"action": "handlers"}}
    response = send_daemon_request(socket_path, request)
    if response is None or "error" in response:
        return None

    handlers = response.get("result", {}).get("handlers", {})
    return _behavioural_handler_names(handlers)


def _behavioural_handler_names(handlers: dict[str, Any]) -> list[str]:
    """Registered handler names, excluding Status-event renderers.

    "Never fired" is a question about handlers that DECIDE. Status handlers
    render a line of text and can only ever return ``allow``, so their verdicts
    are not recorded at all (Plan 00234) — which would otherwise land every one
    of them in this report's never-fired roster and replace one misleading
    signal with another.

    The exclusion is unconditional, and stays correct even when
    ``verdict_log.record_status_events`` is on: never-fired is computed as
    registered-minus-fired, so dropping renderers from the registered side
    simply keeps them out of a roster they were never meaningful in.

    Args:
        handlers: The daemon's handler listing, keyed by event name.

    Returns:
        Handler names from every non-Status event, in listing order.
    """
    from claude_code_hooks_daemon.daemon.controller import PSEUDO_EVENT_HANDLERS_KEY

    names: list[str] = []
    for event_name, handler_list in handlers.items():
        if event_name == EventType.STATUS_LINE.value:
            continue
        # Pseudo-event handlers are excluded for the SAME reason as Status
        # renderers: their verdicts are never recorded, so counting them on
        # the registered side of `registered - fired` guarantees they appear
        # as never-fired forever. `_record_verdicts` runs BEFORE the pseudo
        # dispatch, and the pseudo results merge as HookResult, which carries
        # no per-handler verdict — so no pseudo verdict can reach the log at
        # all. Without this they were reported as dead handlers while firing
        # normally, which is the enumeration-surfaces-disagree class Plan
        # 00237 closed, reappearing in the report rather than the registry.
        if event_name == PSEUDO_EVENT_HANDLERS_KEY:
            continue
        for handler in handler_list:
            name = handler.get("name")
            if name:
                names.append(name)
    return names


def cmd_verdicts(args: argparse.Namespace) -> int:
    """Report on the handler verdict log (Plan 00209 Task 2.5).

    Answers the field report's concrete questions from parsed
    ``verdicts.jsonl`` records: per-handler fire counts, verdict mix,
    override rate, and (when the daemon is running) which registered
    handlers never fired at all.

    ``verdicts.jsonl`` is a bounded ROLLING SAMPLE, not a durable lifetime
    counter (Plan 00206 lesson) — every figure printed describes the
    RETAINED WINDOW only; ``format_report`` states this explicitly so the
    output can never be mistaken for lifetime totals.

    Returns:
        0 always — this is a report, not a pass/fail gate.
    """
    from claude_code_hooks_daemon.core.project_context import ProjectContext
    from claude_code_hooks_daemon.daemon.verdict_log import VERDICT_LOG_FILENAME
    from claude_code_hooks_daemon.daemon.verdict_report import (
        aggregate_verdicts,
        format_report,
        read_verdict_records,
    )

    if getattr(args, "log_file", None):
        log_path = Path(args.log_file)
        project_path = get_project_path(getattr(args, "project_root", None))
    else:
        project_path = get_project_path(getattr(args, "project_root", None))
        config_file = project_path / ".claude" / "hooks-daemon.yaml"
        if not ProjectContext._initialized and config_file.exists():
            ProjectContext.initialize(config_file)
        if ProjectContext._initialized:
            log_path = (
                ProjectContext.daemon_untracked_dir() / "logs" / "hooks" / VERDICT_LOG_FILENAME
            )
        else:
            log_path = project_path / "untracked" / "logs" / "hooks" / VERDICT_LOG_FILENAME

    records = read_verdict_records(log_path)
    all_handlers = _resolve_registered_handler_names(args, project_path)
    aggregate = aggregate_verdicts(
        records,
        all_handlers=all_handlers,
        include_synthetic=bool(getattr(args, "include_synthetic", False)),
    )

    if args.json:
        print(json.dumps(aggregate, indent=2))
    else:
        print(format_report(aggregate))

    return 0


# How many unique paths to print per unproven branch before summarising the
# rest. The point is to make the risk legible, not to dump a whole tree.
_UNPROVEN_PATH_PREVIEW = 10


def _branches_config(repo: Path) -> BranchesConfig:
    """The project's ``branches:`` block, at the model defaults when absent (Plan 00558)."""
    return Config.load_or_default(Config.project_config_path(repo)).branches


_CommandParams = ParamSpec("_CommandParams")


def _one_live_read_run(
    command: Callable[_CommandParams, int],
) -> Callable[_CommandParams, int]:
    """Run ``command`` inside one live-read run, so it asks the remote once however many
    branches or worktrees it judges."""
    from claude_code_hooks_daemon.core.branch_delete_decision import live_read_run

    @functools.wraps(command)
    def run(*args: _CommandParams.args, **kwargs: _CommandParams.kwargs) -> int:
        with live_read_run():
            return command(*args, **kwargs)

    return run


@_one_live_read_run
def cmd_branch_sweep(args: argparse.Namespace) -> int:
    """Report every branch by state, actionable groups first (Plan 00558 Task 2.2).

    A report, not a gate: exit 0 whatever it finds, 1 only when the inventory
    cannot run at all (not a git repository, or git failed on a bulk listing).

    Returns:
        0 on a report, 1 when there is no inventory.
    """
    from claude_code_hooks_daemon.config.models import handler_options
    from claude_code_hooks_daemon.core import (
        branch_cleanup,
        branch_inventory,
        branch_sweep,
        ownership,
    )
    from claude_code_hooks_daemon.core.branch_block import announce_ended_blocks, default_lookups
    from claude_code_hooks_daemon.core.branch_park import announce_ended_parks
    from claude_code_hooks_daemon.core.other_remotes import collect_other_remotes
    from claude_code_hooks_daemon.utils.remote_refs import LazyRemoteRefs

    repo = get_project_path(getattr(args, "project_root", None))
    config = Config.load_or_default(Config.project_config_path(repo))
    branches = config.branches
    budget_ms = getattr(args, "budget_ms", None)
    if budget_ms is not None:
        # This run only: the configured value and the SessionStart handler are untouched.
        branches = branches.model_copy(
            update={"sweep": branches.sweep.model_copy(update={"budget_ms": budget_ms})}
        )
    if (
        args.clean
        or args.dry_run
        or getattr(args, "remote", False)
        or getattr(args, "apply", False)
    ):
        return _branch_sweep_clean(args, repo, branches)
    legacy = handler_options(config.handlers.session_start.get(HandlerID.BRANCH_SWEEP.config_key))
    try:
        # The one remote listing this explicit command may make (issue #166): lazy, so a
        # sweep with nothing CONTAINED NOWHERE never touches the network. Hook paths
        # call `build_inventory` without it.
        inventory = branch_inventory.build_inventory(
            repo, branches, remote_refs=LazyRemoteRefs(repo, branches.remote)
        )
    except branch_inventory.BranchInventoryError as e:
        print(f"ERROR: no branch inventory for {repo}: {e}", file=sys.stderr)
        return 1
    cap = branch_sweep.effective_wip_cap(branches, legacy)
    if not args.json:
        # A park that ended (new work, a vanished branch) is said once, then its record goes.
        for line in announce_ended_parks(
            repo,
            max_age_days=branches.effective_pool_max_age(branch_inventory.Pool.PARKED),
            remote=branches.remote,
        ):
            print(line)
        # A block whose blocker resolved ends here and the park clock resumes (Plan 00637 D10).
        for line in announce_ended_blocks(repo, default_lookups(repo, inventory.default_ref)):
            print(line)
    # A runnable remote delete is printed only for what the remote-delete guard's proof accepts.
    proven = branch_cleanup.proven_remote_only(repo, branches, inventory)
    orphans = branch_sweep.remote_agent_orphans(repo, inventory)
    from claude_code_hooks_daemon.core.ledger_hygiene import (
        hygiene_json,
        hygiene_lines,
        read_ledger_hygiene,
    )

    hygiene = read_ledger_hygiene(repo, branches.remote, default_ref=inventory.default_ref)
    if args.json:
        document = branch_sweep.report_json(
            inventory,
            cap=cap,
            config=branches,
            remote_proven=proven,
            other_remotes=collect_other_remotes(repo, branches, inventory.default_ref),
            orphans=orphans,
        )
        document["ledger_hygiene"] = hygiene_json(hygiene)
        print(json.dumps(document, indent=2))
        return 0
    from claude_code_hooks_daemon.core import branch_handover
    from claude_code_hooks_daemon.utils.git_sync import resolve_remote_default_branch

    held: dict[str, str] = {}
    default_name = resolve_remote_default_branch(branches, repo, remote=branches.remote)
    if default_name:
        try:
            held = branch_handover.held_by_remote_branches(repo, branches, default_name)
        except branch_handover.HandoverReadError as e:
            print(f"WARNING: handed-over stack bottoms not judged: {e}", file=sys.stderr)
    for line in branch_sweep.render_report(
        inventory,
        branches,
        cap=cap,
        show_all=args.all,
        remote_proven=proven,
        ownership_hints=ownership.config_hints_enabled(config.claude_md),
        other_remotes=collect_other_remotes(repo, branches, inventory.default_ref),
        held_by=held,
        open_prs=branch_handover.read_open_pr_state(repo) if held else None,
        orphans=orphans,
    ):
        print(line)
    for hygiene_line in hygiene_lines(hygiene):
        print(hygiene_line)
    notice = branch_sweep.deprecation_line(branches, legacy)
    if notice is not None:
        print(notice)
    return 0


SECONDS_PER_HOUR: Final[float] = float(Timeout.SECONDS_PER_HOUR)


def cmd_scratch_sweep(
    args: argparse.Namespace,
    *,
    scandir: Callable[[str], Any] = os.scandir,
    wall_clock: Callable[[], float] = time.time,
    budget_clock: Callable[[], float] = time.monotonic,
    process_cwds: Callable[[], Mapping[int, Path]] | None = None,
    git_runner: Callable[..., Any] | None = None,
) -> int:
    """``scratch-sweep [--json] [--root PATH] [restore ID | keep ID --reason R]``.

    Without a sub-command it is a dry run: it never creates the scratch root or the
    archive store, writes no cache or state, prints no file content and prints no
    delete command. ``restore`` and ``keep`` act on the archive store, which lives in
    the main checkout only, so each is refused from a linked worktree; every refusal
    comes before the store is opened, because opening creates it. ``--apply`` is gone:
    scratch is deleted by the housekeeping step, never archived. The keyword
    parameters exist for tests.

    Returns:
        0 for a report or a completed action; 1 for a refusal.
    """
    import dataclasses

    from claude_code_hooks_daemon.core import scratch_sweep
    from claude_code_hooks_daemon.core.scratch_hold_store import (
        hold_limits_of,
        hold_status_lines,
        listing_json,
        project_held_share,
    )
    from claude_code_hooks_daemon.core.untracked_roots import (
        loose_restore_root,
        resolve_sweep_root,
    )

    repo = get_project_path(getattr(args, "project_root", None))
    config = Config.load_or_default(Config.project_config_path(repo))
    action: str | None = getattr(args, "scratch_action", None)
    if action == "references":
        return _scratch_references(repo)
    if action in ("held", "restore-held"):
        main = _scratch_checkout(repo, repo)[1]
        if action == "held":
            return _scratch_held(main, config.scratch, as_json=bool(args.held_json))
        return _scratch_restore_held(main, config.scratch, args.hold_id, args.restore_to)
    if action == "purge-archives":
        return _scratch_purge_archives(repo, apply=bool(getattr(args, "purge_apply", False)))
    root = Path(args.root) if args.root is not None else repo / "untracked" / "scratch"
    if not root.is_absolute():
        root = repo / root
    sweep_root = resolve_sweep_root(
        root,
        project_root=repo,
        config=config.scratch,
        reference_roots=tuple(config.reference_repos.roots),
    )
    if action == "restore":
        # Files archived from a merged worktree's untracked/ come back to untracked/ (N851).
        sweep_root = loose_restore_root(root, project_root=repo) or sweep_root
    sources = _ScratchSources(
        repo=repo,
        config=config,
        budget_seconds=args.budget_seconds,
        max_inodes=args.max_inodes,
        scandir=scandir,
        wall_clock=wall_clock,
        budget_clock=budget_clock,
        process_cwds=process_cwds,
        git_runner=git_runner,
        progress=_scratch_progress(),
        walk_cursor=_scratch_walk_cursor(repo),
    )
    if action == "status":
        return _scratch_status(args, sources)
    if action is None:
        from claude_code_hooks_daemon.core.scratch_repos import ScanCache

        # One cache for the report: the main root and every other worktree ask git once.
        cache = ScanCache()
        report = sources.classify(sweep_root, cache)
        others = _scratch_worktree_reports(sources, cache) if args.root is None else []
        held = project_held_share(_scratch_checkout(repo, repo)[1], hold_limits_of(config.scratch))
        if args.json:
            document = scratch_sweep.report_json(report)
            document["worktrees"] = [scratch_sweep.report_json(other) for other in others]
            if held is not None:
                document["held"] = listing_json(held)
            print(json.dumps(document, indent=2))
            return 0
        max_listed = config.scratch.sweep.max_listed
        for line in scratch_sweep.render_table(report, max_listed=max_listed):
            print(line)
        for other in others:
            print(f"\nRegistered worktree scratch root: {other.root}")
            for line in scratch_sweep.render_table(other, max_listed=max_listed):
                print(line)
        if held is not None:
            print()
            for line in hold_status_lines(held):
                print(line)
        return 0
    refusal = _scratch_store_refusal(repo, sweep_root, action=action)
    if refusal:
        print(f"scratch-sweep: refused: {refusal}", file=sys.stderr)
        return 1
    sources = dataclasses.replace(sources, store_checkout=_scratch_checkout(repo, repo)[1])
    if action == "restore":
        return _scratch_restore(args, sources, sweep_root)
    return _scratch_keep(args, sources)


def _scratch_held(main: Path, scratch: Any, *, as_json: bool) -> int:
    """``scratch-sweep held [--json]``: the hold store's share and every held entry.

    Read-only: an absent store is reported and never created. Nothing here deletes.
    """
    from claude_code_hooks_daemon.core.scratch_hold_store import (
        HoldStore,
        hold_limits_of,
        hold_status_lines,
        hold_store_path,
        listing_json,
    )

    path = hold_store_path(main)
    if not path.is_dir() or path.is_symlink():
        print(f"scratch-sweep held: no hold store at {path}")
        return 0
    listing = HoldStore(path, hold_limits_of(scratch)).list()
    if as_json:
        print(json.dumps(listing_json(listing), indent=2))
        return 0
    for line in hold_status_lines(listing):
        print(line)
    for each in listing.records:
        held_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(each.held_at))
        print(
            f"  {each.hold_id}  {each.state}  {each.entry_name}  {each.origin_dir}  "
            f"{each.bytes} bytes  held {held_at}"
        )
    contents = {content.parent.name: content for content in listing.torn_content}
    for hold_id in listing.torn:
        where = contents.get(hold_id)
        detail = f"content {where}; restore with --to PATH" if where else "no content left"
        print(f"  {hold_id}  torn  record unreadable; {detail}")
    return 0


def _scratch_restore_held(main: Path, scratch: Any, hold_id: str, restore_to: str | None) -> int:
    """``scratch-sweep restore-held <id> [--to PATH]``: move a held entry back; never replaces.

    ``--to`` is the full destination path: its parent must exist and its name must be free.
    """
    from claude_code_hooks_daemon.core.scratch_hold_store import (
        HoldRefused,
        HoldStore,
        hold_limits_of,
        hold_store_path,
    )

    path = hold_store_path(main)
    if not path.is_dir() or path.is_symlink():
        print(f"scratch-sweep restore-held: refused: no hold store at {path}", file=sys.stderr)
        return 1
    store = HoldStore(path, hold_limits_of(scratch))
    target = Path(restore_to) if restore_to is not None else None
    try:
        restored = store.restore(
            hold_id,
            to=target.parent if target is not None else None,
            name=target.name if target is not None else None,
        )
    except HoldRefused as exc:
        hint = "; give the full destination with --to PATH" if restore_to is None else ""
        torn = restore_to is None and hold_id in store.list().torn
        print(f"scratch-sweep restore-held: refused: {exc}{hint if torn else ''}", file=sys.stderr)
        return 1
    note = "; its tree changed while held" if restored.changed else ""
    print(f"scratch-sweep restore-held: restored {hold_id} to {restored.path}{note}")
    return 0


def _scratch_references(repo: Path) -> int:
    """``scratch-sweep references``: tracked files that name a concrete scratch entry (read-only).

    Scratch is deleted when due, so each reference points at something that will be gone:
    move the file into the plan folder and link that, or remove the reference.
    """
    from claude_code_hooks_daemon.docs_qa.checks.scratch_reference import concrete_references
    from claude_code_hooks_daemon.utils.git_repo import run_git

    listing = run_git(repo, "ls-files", "-z")
    if listing.returncode != 0:
        print(
            f"scratch-sweep references: git ls-files failed: {listing.stderr.strip()}",
            file=sys.stderr,
        )
        return 1
    found = files = 0
    for rel in sorted(each for each in listing.stdout.split("\0") if each):
        path = repo / rel
        try:
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 2_000_000:
                continue
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            log_and_continue(
                logger,
                exc,
                reason=f"{rel}: unreadable or not text, not scanned",
                level=logging.DEBUG,
            )
            continue
        if "\0" in text:
            continue
        hits = concrete_references(text)
        files += bool(hits)
        found += len(hits)
        for line, reference in hits:
            print(f"{rel}:{line}: {reference}")
    if not found:
        print("scratch-sweep references: no tracked file names a scratch entry")
        return 0
    print(
        f"scratch-sweep references: {found} reference(s) in {files} tracked file(s); move each "
        "file into its plan folder (evidence/ or subagent-reports/) and link that, or remove "
        "the reference"
    )
    return 0


def _scratch_purge_archives(repo: Path, *, apply: bool) -> int:
    """``scratch-sweep purge-archives [--apply]``: empty the archive store (Plan 00657).

    A dry run unless ``apply``. The store lives in the main checkout only. One event
    line with the count and bytes is appended when it deletes.
    """
    from claude_code_hooks_daemon.core.scratch_archive import StoreBusy, StoreRefused
    from claude_code_hooks_daemon.core.scratch_archive_purge import purge_archives
    from claude_code_hooks_daemon.core.scratch_deletion import BYTES_PER_MB, EVENTS_FILE_NAME

    if not (repo / ".git").is_dir():
        print(
            f"scratch-sweep purge-archives: refused: {repo} is not the main checkout: "
            "the archive store lives in the main checkout only",
            file=sys.stderr,
        )
        return 1
    store_path = repo / "untracked" / "scratch-archive"
    try:
        report = purge_archives(
            store_path,
            apply=apply,
            events_path=repo / "untracked" / EVENTS_FILE_NAME,
            now=time.time(),
        )
    except (StoreBusy, StoreRefused, OSError) as exc:
        print(f"scratch-sweep purge-archives: refused: {exc}", file=sys.stderr)
        return 1
    noun = "archive" if report.archives == 1 else "archives"
    size = f"{report.bytes / BYTES_PER_MB:.1f} MB"
    if apply:
        print(f"scratch-sweep purge-archives: deleted {report.archives} {noun} ({size}), permanent")
    else:
        print(
            f"scratch-sweep purge-archives: would delete {report.archives} {noun} ({size}); "
            "dry run, re-run with --apply"
        )
    return 0


def _scratch_walk_cursor(repo: Path) -> Any:
    """This run's walk cursor for ``repo``, in the daemon's untracked directory (issue #617)."""
    from claude_code_hooks_daemon.core.scratch_walk_cursor import CURSOR_FILE_NAME, WalkCursor

    return WalkCursor(_daemon_untracked_dir(repo) / CURSOR_FILE_NAME)


def _scratch_progress() -> Any:
    """Progress lines on stderr, so stdout keeps only the report (issue #617)."""
    from claude_code_hooks_daemon.core.scratch_progress import SweepProgress

    def write(line: str) -> None:
        print(line, file=sys.stderr, flush=True)

    return SweepProgress(write)


def run_scratch_sweep_apply_step(
    repo: Path,
    *,
    scandir: Callable[[str], Any] = os.scandir,
    wall_clock: Callable[[], float] = time.time,
    budget_clock: Callable[[], float] = time.monotonic,
    process_cwds: Callable[[], Mapping[int, Path]] | None = None,
    git_runner: Callable[..., Any] | None = None,
) -> int:
    """The housekeeping step ``scratch-sweep-apply``: the apply core with no terminal question.

    Plan 00627 R13, granted by the owner for this step alone (Plan 00474
    ledger): every removal trails the archive store's hold window, so this
    step acts without confirmation. It runs the same refusal, classification
    and apply core as ``scratch-sweep --apply`` on the project's own
    ``untracked/scratch``, so it acts only on what that core finds due; a
    ``.scratch-keep`` entry, one inside its TTL and one in use (a process's
    working directory, or a recorded background command) are never due. An
    old, quiet session directory whose owner runs elsewhere is not in use.
    The same core's expiry permanently deletes archives past retention.
    Pressure mode is never used: it packs idle entries still inside their TTL,
    which the ruling does not cover, so that widening stays behind the CLI
    verb's human confirmation. The config is read as the daemon reads it
    (``.yaml``, then ``.yml``).
    It fails closed: a store refusal, an unreadable config, or a classification
    that could not read what every entry depends on, removes nothing and says why.
    An entry whose own walk did not finish (the walk deadline, the inode cap, an
    unreadable directory) only defers itself: it is kept this run and listed as
    deferred, and the rest are swept (issue #608). It prints entry names and archive
    ids, never contents. The keyword parameters exist for tests.

    Returns:
        0 when the run completed (whatever it removed); 1 when it refused.
    """
    from claude_code_hooks_daemon.core.scratch_apply import apply_expired_scratch
    from claude_code_hooks_daemon.core.scratch_deletion import BYTES_PER_MB
    from claude_code_hooks_daemon.core.scratch_hold_store import (
        hold_limits_of,
        hold_status_lines,
        project_held_share,
    )
    from claude_code_hooks_daemon.daemon.housekeeping import SCRATCH_SWEEP_APPLY_STEP

    result = apply_expired_scratch(
        repo,
        own_session=os.environ.get("CLAUDE_CODE_SESSION_ID", ""),
        emit=print,
        progress=_scratch_progress(),
        scandir=scandir,
        wall_clock=wall_clock,
        budget_clock=budget_clock,
        process_cwds=process_cwds,
        git_runner=git_runner,
    )
    if result.refusal:
        print(
            f"{SCRATCH_SWEEP_APPLY_STEP}: refused: {result.refusal}; nothing was removed",
            file=sys.stderr,
        )
        return 1
    print(
        f"scratch-sweep-apply: deleted {result.deleted} entries, "
        f"{result.freed_bytes / BYTES_PER_MB:.1f} MB freed "
        "(permanent: scratch is never archived)"
    )
    scratch_config = Config.load_or_default(Config.project_config_path(repo)).scratch
    held = project_held_share(_scratch_checkout(repo, repo)[1], hold_limits_of(scratch_config))
    if held is not None:
        for line in hold_status_lines(held):
            print(f"scratch-sweep-apply: {line}")
    for name in result.empty_sessions:
        print(f"scratch-sweep-apply: removed empty session directory {name}")
    if result.roots:
        print(
            "scratch-sweep-apply: judged "
            + ", ".join(f"{label} ({count} deleted)" for label, count in result.roots)
        )
    for each in result.errors:
        print(f"scratch-sweep-apply: not swept: {each}", file=sys.stderr)
    return 0


def _scratch_worktree_reports(sources: "_ScratchSources", scan_cache: Any = None) -> list[Any]:
    """Dry-run reports for every OTHER registered worktree's scratch root (Task 6.1).

    Only from the main checkout (a linked worktree sweeps its own root). A
    worktree git marks prunable, or with no real ``untracked/scratch``
    directory, is skipped; nothing is created. Each root is resolved and
    classified against its own checkout, never acted on.
    """
    import dataclasses

    from claude_code_hooks_daemon.core.scratch_apply import linked_worktree_scratch_roots

    return [
        dataclasses.replace(sources, repo=checkout).classify(sweep_root, scan_cache)
        for checkout, sweep_root in linked_worktree_scratch_roots(sources.repo, sources.config)
    ]


#: The one running ``scratch-inventory-refresh`` child, if any (single-flight guard).
_inventory_child: "subprocess.Popen[bytes] | None" = None
_inventory_child_lock = threading.Lock()
#: How much of a failed refresh child's stderr reaches the daemon log (characters).
_INVENTORY_CHILD_STDERR_TAIL = 2000


def cmd_scratch_inventory_refresh(args: argparse.Namespace) -> int:
    """``scratch-inventory-refresh``: internal; classify once and write the cached inventory.

    Run as a short-lived child of the daemon (Plan 00648 Task 2.5) so the
    classification's memory goes back to the OS when it exits instead of staying
    in the daemon as allocator high-water.

    Returns:
        0 when the file was written; 1 on failure, leaving the cached file unchanged.
    """
    repo = get_project_path(getattr(args, "project_root", None))
    try:
        _refresh_scratch_inventory(repo)
    except Exception as exc:
        log_and_continue(
            logger,
            exc,
            reason="scratch inventory refresh failed; the cached file is unchanged",
            level=logging.ERROR,
        )
        return 1
    return 0


def start_scratch_inventory_refresh(repo: Path) -> Any:
    """Refresh ``untracked/scratch-inventory.json`` in a detached child process.

    The SessionStart entry point of Plan 00627 Task 5.1: one fresh
    classification of the project's scratch root with the default budget,
    exactly what ``scratch-sweep`` runs, done by ``scratch-inventory-refresh``
    in its own process. Returns the child, or ``None`` when the previous child
    is still running.
    """
    global _inventory_child
    with _inventory_child_lock:
        if _inventory_child is not None and _inventory_child.poll() is None:
            return None
        # -P: the cwd is the project, whose own top-level modules must not shadow ours.
        argv = [
            sys.executable,
            "-P",
            "-m",
            DAEMON_CLI_MODULE,
            "--project-root",
            str(repo),
            "scratch-inventory-refresh",
        ]
        child = subprocess.Popen(  # nosec B603 - fixed argv, no shell
            argv,
            cwd=repo,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        _inventory_child = child
    reaper = threading.Thread(
        target=_reap_inventory_child, args=(child,), name="scratch-inventory-reaper", daemon=True
    )
    try:
        reaper.start()
    except RuntimeError:
        # Nothing would drain the child's stderr or reap it: end it here.
        child.kill()
        child.communicate()
        with _inventory_child_lock:
            _inventory_child = None
        raise
    return child


def _reap_inventory_child(child: "subprocess.Popen[bytes]") -> None:
    """Wait for the refresh child so no zombie outlives it; log its stderr if it failed."""
    _, err = child.communicate()
    if child.returncode:
        logger.error(
            "scratch inventory refresh child exited %d; the cached file is unchanged: %s",
            child.returncode,
            (err or b"").decode("utf-8", errors="replace")[-_INVENTORY_CHILD_STDERR_TAIL:],
        )


def _refresh_scratch_inventory(repo: Path) -> None:
    """Classify the project's scratch root and write the cached inventory file."""
    from claude_code_hooks_daemon.core import scratch_inventory
    from claude_code_hooks_daemon.core.untracked_roots import resolve_sweep_root

    config = Config.load_or_default(Config.project_config_path(repo))
    sweep_root = resolve_sweep_root(
        repo / "untracked" / "scratch",
        project_root=repo,
        config=config.scratch,
        reference_roots=tuple(config.reference_repos.roots),
    )
    sources = _ScratchSources(
        repo=repo,
        config=config,
        budget_seconds=SCRATCH_SWEEP_DEFAULT_SECONDS,
        max_inodes=SCRATCH_SWEEP_DEFAULT_MAX_INODES,
        scandir=os.scandir,
        wall_clock=time.time,
        budget_clock=time.monotonic,
        process_cwds=None,
        git_runner=None,
    )
    scratch_inventory.refresh_inventory(
        repo / "untracked" / scratch_inventory.INVENTORY_FILE,
        lambda: sources.classify(sweep_root),
        now=time.time(),
        caps=config.scratch.caps,
        store=lambda: _scratch_store_status(sources.store_path, sources.retention_hours()),
    )


def _scratch_checkout(repo: Path, cwd: Path) -> tuple[Path, Path]:
    """``(checkout, main checkout)``: cwd's worktree of THIS project, else ``repo``."""
    from claude_code_hooks_daemon.utils.git_repo import GitRepo

    project = GitRepo.resolve_for(repo)
    main = project.main_worktree_root() if project is not None else repo
    found = GitRepo.resolve_for(cwd)
    if found is None or project is None:
        return repo, main
    if found.main_worktree_root().resolve() != main.resolve():
        return repo, main
    return found.root, main


def cmd_scratch_new(
    args: argparse.Namespace,
    *,
    environ: Mapping[str, str] | None = None,
    cwd: Path | None = None,
    now: Callable[[], datetime.datetime] | None = None,
) -> int:
    """``scratch new <name> --ttl <1m|5m|60m|24h>`` (Plan 00665 DESIGN-scratch-ttl.md section 2).

    Makes ``untracked/scratch/ttl-<limit>/<unix time>-<name>`` in the scratch root
    :func:`scratch_root_for` proves (the main checkout's, from any of its worktrees) and
    prints only the absolute path. The limit is required and has no default. When the root
    falls back to this checkout's own, the reason goes to stderr. ``--purpose`` and
    ``--plan`` are accepted and not recorded: nothing about an entry is recorded but its
    name. ``environ`` is kept for the callers' signature; the keyword parameters exist for
    tests.

    Returns:
        0 when the entry was made; 1 for a refusal, said on stderr.
    """
    from claude_code_hooks_daemon.core.scratch_ttl import (
        LIMITS,
        NOT_A_CHECKOUT,
        new_entry,
        scratch_root_for,
    )

    del environ
    limit = getattr(args, "ttl", None)
    if limit is None:
        print(
            f"scratch new: refused: --ttl <limit> is required, one of {', '.join(LIMITS)}",
            file=sys.stderr,
        )
        return 1
    if getattr(args, "purpose", None) is not None or getattr(args, "plan", None) is not None:
        print(
            "scratch new: --purpose/--plan are no longer recorded and will be refused in the "
            "next release",
            file=sys.stderr,
        )
    moment = (now or (lambda: datetime.datetime.now(datetime.UTC)))()
    here = Path.cwd() if cwd is None else cwd
    try:
        root, reason = scratch_root_for(here)
        if reason == NOT_A_CHECKOUT:
            # Run from outside any checkout: the project's scratch, never one under the cwd.
            given = getattr(args, "project_root", None)
            project = Path(given) if given is not None else get_project_path(None)
            root, reason = scratch_root_for(project)
            if reason == NOT_A_CHECKOUT:
                print(
                    f"scratch new: refused: neither the working directory {here} nor the "
                    f"project root {project} is inside a git checkout; nothing was made",
                    file=sys.stderr,
                )
                return 1
        if reason is not None:
            print(f"scratch new: this checkout's own scratch is used: {reason}", file=sys.stderr)
        path = new_entry(root, args.name, limit, now=moment.timestamp())
    except ValueError as exc:
        print(f"scratch new: refused: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"scratch new: refused: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(path)
    return 0


def cmd_scratch_retire(
    args: argparse.Namespace,
    *,
    environ: Mapping[str, str] | None = None,
    cwd: Path | None = None,
    process_cwds: Callable[[], Mapping[int, Path]] | None = None,
    budget_clock: Callable[[], float] | None = None,
) -> int:
    """``scratch retire <entry> [...] | --worktree <path> | --worktree-manifest <file>`` (#858, #596, #1091).

    With entries: removes the named entries of THIS session's own scratch directory, now,
    when the sweep's verdict for each is DISPOSABLE, or when it is UNCERTAIN and all plain
    content (files, links, directories; no repository; one filesystem) that has not changed
    for five minutes (``--now`` waives that); every other entry is refused with its reason.
    The removal is final: nothing is archived (GitHub #1050). With ``--worktree``: disposes of a finished linked worktree's scratch the same
    way (:func:`_scratch_retire_worktree`). One line per entry goes to stdout. The keyword
    parameters exist for tests.

    Returns:
        0 when every entry was (or, with ``--dry-run``, would be) retired; 1 when any was
        refused or the session directory could not be found.
    """
    from claude_code_hooks_daemon.core.scratch_retire import retire_entries
    from claude_code_hooks_daemon.core.scratch_session import (
        SessionError,
        check_session_id,
        find_session_dir,
    )

    worktree = getattr(args, "worktree", None)
    manifest = getattr(args, "worktree_manifest", None)
    if manifest:
        return _scratch_retire_manifest(
            args,
            Path(manifest),
            process_cwds,
            (os.environ if environ is None else environ).get("CLAUDE_CODE_SESSION_ID", "").strip(),
            budget_clock,
        )
    if not args.entries and not worktree:
        print(
            "scratch retire: refused: name entries of this session's scratch, or give "
            "--worktree <path> (with entry names to remove plain content from it)",
            file=sys.stderr,
        )
        return 1
    if worktree:
        return _scratch_retire_worktree(
            args,
            Path(worktree),
            process_cwds,
            (os.environ if environ is None else environ).get("CLAUDE_CODE_SESSION_ID", "").strip(),
        )
    env = os.environ if environ is None else environ
    session_id = env.get("CLAUDE_CODE_SESSION_ID", "").strip()
    repo = get_project_path(getattr(args, "project_root", None))
    here = Path.cwd() if cwd is None else cwd
    try:
        check_session_id(session_id)
        checkout, main = _scratch_checkout(repo, here)
        session_dir = find_session_dir(checkout / "untracked" / "scratch", session_id)
    except (SessionError, ValueError) as exc:
        print(f"scratch retire: refused: {exc}", file=sys.stderr)
        return 1
    if session_dir is None:
        print("scratch retire: refused: no session directory for this session", file=sys.stderr)
        return 1
    result = retire_entries(
        checkout,
        session_dir,
        args.entries,
        dry_run=args.dry_run,
        allow_young=bool(getattr(args, "now", False)),
        store_checkout=main,
        process_cwds=process_cwds,
        cwd=here,
    )
    for line in result.lines:
        print(f"{line.entry}: {line.text}")
    return 1 if result.refused else 0


def _scratch_retire_worktree(
    args: argparse.Namespace,
    worktree: Path,
    process_cwds: Callable[[], Mapping[int, Path]] | None,
    own_session: str,
) -> int:
    """``scratch retire --worktree <path> [entry ...]``: dispose of a finished worktree's scratch (#596).

    Plain content is kept unless named (GitHub #1091): each ``entry`` is the caller's value
    call that it may go. Prints one line per entry (top-level ``session/entry`` names only, never a path inside
    an entry) and, after a real run, the top of what still blocks a plain worktree removal.
    The caller's own session directory in the worktree is kept, as is any live one.
    """
    from claude_code_hooks_daemon.core.scratch_worktree_dispose import dispose_worktree_scratch

    repo = get_project_path(getattr(args, "project_root", None))
    result = dispose_worktree_scratch(
        repo,
        worktree,
        dry_run=args.dry_run,
        process_cwds=process_cwds,
        own_session=own_session or None,
        named=tuple(args.entries),
        allow_young=bool(getattr(args, "now", False)),
    )
    for line in result.lines:
        # A refusal of the worktree itself is an error; a kept entry is a result.
        stream = sys.stderr if line.text.startswith("refused") else sys.stdout
        print(f"{line.entry}: {line.text}", file=stream)
    if result.remaining:
        # Names stop at ``untracked/scratch/ttl-24h/<session>/<entry>``: nothing deeper is printed.
        shown = sorted({"/".join(path.split("/")[:4]) for path in result.remaining})
        print(f"still blocking a plain worktree removal: {', '.join(shown)}")
    return 1 if result.refused else 0


class _ExcludesAction(argparse.Action):
    """Store the value; refuse it when the option named by ``exclusive_with`` was also given.

    A mutually exclusive group cannot hold the bare ``entries`` positional beside
    ``--worktree-manifest`` while ``--worktree`` keeps taking entries, so the pair checks each
    other as each is parsed, whichever comes first.
    """

    def __init__(self, *args: Any, exclusive_with: str, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.exclusive_with = exclusive_with

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: Any,
        option_string: str | None = None,
    ) -> None:
        if values and getattr(namespace, self.exclusive_with, None):
            raise argparse.ArgumentError(self, f"not allowed with {self.exclusive_with}")
        setattr(namespace, self.dest, values)


def _scratch_retire_manifest(
    args: argparse.Namespace,
    manifest: Path,
    process_cwds: Callable[[], Mapping[int, Path]] | None,
    own_session: str,
    budget_clock: Callable[[], float] | None,
) -> int:
    """``scratch retire --worktree-manifest <file>``: the named-entry route for many worktrees (#1091).

    One result table (a row per worktree and entry), then a summary. When the run's time budget
    runs out the rest is written next to the manifest as ``<file>.remaining`` and named.
    """
    import time

    from claude_code_hooks_daemon.core.scratch_worktree_manifest import (
        ManifestError,
        read_manifest,
        run_manifest,
    )

    try:
        lines = read_manifest(manifest)
    except ManifestError as exc:
        print(f"scratch retire: refused: {exc}", file=sys.stderr)
        return 1
    repo = get_project_path(getattr(args, "project_root", None))
    report = run_manifest(
        repo,
        lines,
        dry_run=args.dry_run,
        allow_young=bool(getattr(args, "now", False)),
        own_session=own_session or None,
        process_cwds=process_cwds,
        budget_clock=budget_clock or time.monotonic,
    )
    if not report.rows:
        print(f"scratch retire: refused: manifest {manifest} names no worktree", file=sys.stderr)
        return 1
    verb = "would remove" if args.dry_run else "removed"
    for row in report.rows:
        status = verb if row.removed else "kept"
        print(f"{status}\tline {row.line}\t{row.worktree}\t{row.entry}\t{row.text}")
    done = "would be removed" if args.dry_run else "removed"
    print(
        f"{report.removed} {done}, {report.kept} kept"
        f" ({len(report.unjudged)} worktree line(s) left unjudged by the time budget)"
    )
    if report.unjudged:
        rest = Path(f"{manifest}.remaining")
        try:
            # Exclusive create: an existing .remaining may be the caller's earlier rest.
            with rest.open("x", encoding="utf-8") as handle:
                handle.write("".join(f"{raw}\n" for _, raw in report.unjudged))
        except OSError as exc:
            first = report.unjudged[0][0]
            print(
                f"could not write {rest} ({type(exc).__name__}): re-run the manifest "
                f"from line {first}, then every line from there on is the unjudged rest",
                file=sys.stderr,
            )
        else:
            print(f"re-run the rest: scratch retire --worktree-manifest {rest}")
    return 0 if report.ok else 1


def _scratch_store_refusal(repo: Path, sweep_root: Any, *, action: str | None) -> str:
    """Why ``restore``/``keep`` may not run here; "" when it may.

    Fails closed: a checkout whose ``.git`` is not a directory is a linked
    worktree, and git's own answer must also name this checkout as the main one.
    """
    from claude_code_hooks_daemon.utils.git_repo import GitRepo

    store_rule = "the archive store lives in the main checkout only"
    found = GitRepo.resolve_for(repo)
    if found is None:
        return f"{repo} is not a git repository: {store_rule}"
    main = found.main_worktree_root()
    if not (repo / ".git").is_dir():
        return f"{repo} is not the main checkout (its .git is not a directory): {store_rule}"
    if main.resolve() != repo.resolve():
        return f"{repo} is not the main checkout: {store_rule}"
    if sweep_root.refusal:
        return str(sweep_root.refusal)
    if action == "restore" and sweep_root.apply_refusal:
        return str(sweep_root.apply_refusal)
    path = Path(sweep_root.path)
    if path.is_symlink() or not path.is_dir():
        return f"{path} is not a directory"
    store = repo / "untracked" / "scratch-archive"
    if store.is_symlink() or not store.is_dir():
        return f"there is no archive store at {store}"
    return ""


def _scratch_restore(args: argparse.Namespace, sources: _ScratchSources, sweep_root: Any) -> int:
    """``restore <id>``: put an archived entry back into the (re-validated) sweep root."""
    from claude_code_hooks_daemon.core.scratch_archive import (
        ArchiveStore,
        StoreBusy,
        StoreRefused,
    )
    from claude_code_hooks_daemon.core.scratch_archive_claim import open_dir
    from claude_code_hooks_daemon.core.scratch_archive_pack import PackRefused, find_gnu_tar
    from claude_code_hooks_daemon.core.scratch_archive_restore import (
        RestoredWithLeftovers,
        RestoreRefused,
        restore,
    )

    try:
        tar = find_gnu_tar()
        _resolved, relative = _scratch_relative_root(sources, sweep_root)
        root_fd = open_dir(Path(sweep_root.path))
    except (PackRefused, OSError, ValueError) as exc:
        print(f"scratch-sweep: refused: {exc}", file=sys.stderr)
        return 1
    try:
        with ArchiveStore.open(sources.store_path) as store, store.lock():
            recorded = [
                record.original_path
                for record in store.read_index().records
                if record.archive_id == args.archive_id
            ]
            result = restore(
                store,
                args.archive_id,
                root_fd,
                root_path=relative,
                tar=tar,
                max_inodes=sources.max_inodes,
                entry=args.entry,
            )
    except (RestoreRefused, StoreRefused, StoreBusy, ValueError, OSError) as exc:
        print(f"scratch-sweep: restore refused: {exc}", file=sys.stderr)
        return 1
    finally:
        os.close(root_fd)
    print(
        f"restored {result.archive_id} to {_restored_path(sweep_root.path, relative, recorded, result.name)}"
    )
    if isinstance(result, RestoredWithLeftovers):
        for problem in result.problems:
            print(f"scratch-sweep: after the restore: {problem}", file=sys.stderr)
        return 1
    return 0


def _restored_path(root: Path, relative: str, recorded: list[str], name: str) -> Path:
    """Where ``name`` was restored: under its session directory when its record says so."""
    for original in recorded:
        path = PurePosixPath(original)
        if path.name == name and path.parent.parent == PurePosixPath(relative):
            return Path(root) / path.parent.name / name
    return Path(root) / name


def _scratch_status(args: argparse.Namespace, sources: _ScratchSources) -> int:
    """``status [--json]``: the live archives of the main checkout's store, read-only.

    The store lives in the main checkout only, so a linked worktree reads that
    one. No store is created, no lock is taken and nothing is written.
    """
    from claude_code_hooks_daemon.core.scratch_archive import StoreAbsent, StoreRefused
    from claude_code_hooks_daemon.core.scratch_archive_status import (
        read_status,
        render_status,
    )
    from claude_code_hooks_daemon.utils.git_repo import GitRepo

    found = GitRepo.resolve_for(sources.repo)
    main = found.main_worktree_root() if found is not None else sources.repo
    store = Path(main) / "untracked" / "scratch-archive"
    try:
        status = read_status(store, sources.retention_hours())
    except StoreAbsent:
        print(f"scratch-sweep status: there is no archive store at {store}")
        return 0
    except (StoreRefused, OSError) as exc:
        print(f"scratch-sweep: status refused: {exc}", file=sys.stderr)
        return 1
    if args.status_json:
        document = {
            "store": str(store),
            "torn": status.torn,
            "archives": [
                {
                    "archive_id": row.archive_id,
                    "original_paths": list(row.original_paths),
                    "verdict": row.verdict,
                    "expires": row.expires.isoformat() if row.expires else None,
                    "note": row.note,
                    "keeps": row.keeps,
                    "restore_command": row.restore_command,
                    "checkouts": list(row.checkouts),
                }
                for row in status.archives
            ],
        }
        print(json.dumps(document, indent=2))
        return 0
    for line in render_status(status, now=sources.now(), main=str(Path(main).resolve())):
        print(line)
    return 0


def _scratch_keep(args: argparse.Namespace, sources: _ScratchSources) -> int:
    """``keep <id> --reason R [--hours N]``: a bounded, reasoned pause of an archive's expiry."""
    from claude_code_hooks_daemon.core.scratch_archive import (
        ArchiveStore,
        StoreBusy,
        StoreRefused,
    )
    from claude_code_hooks_daemon.core.scratch_archive_expire import KeepRefused, keep

    max_hours = sources.config.scratch.keep.max_hours
    hours = args.hours if args.hours is not None else float(max_hours)
    now = sources.now()
    try:
        with ArchiveStore.open(sources.store_path) as store, store.lock():
            event = keep(
                store,
                args.archive_id,
                reason=args.reason,
                until=now + datetime.timedelta(hours=hours),
                now=now,
                max_hours=float(max_hours),
                max_keeps=sources.config.scratch.keep.max_keeps,
                retention_hours=sources.retention_hours(),
                entry=args.entry,
            )
    except (KeepRefused, StoreRefused, StoreBusy, ValueError, OSError) as exc:
        print(f"scratch-sweep: keep refused: {exc}", file=sys.stderr)
        return 1
    print(f"kept {args.archive_id}: {event}")
    return 0


def cmd_branch_preflight(args: argparse.Namespace) -> int:
    """``branch-preflight [name]``: every reason creating a branch is refused, with its fix.

    Read-only. Builds the one creation report the creation guard's deny renders, so
    the two cannot disagree (Plan 00594 Task 4.1).

    Returns:
        0 when a branch may be created, ``EXIT_CREATION_REFUSED`` when a pool refuses
        it, 1 when the directory is not a git repository.
    """
    from claude_code_hooks_daemon.core.branch_creation import (
        EXIT_CREATION_REFUSED,
        LABELS_RELATIVE_PATH,
        OpenPoolStatus,
        creation_report,
        creation_report_json,
        read_labels,
        render_creation_report,
    )
    from claude_code_hooks_daemon.core.branch_rescue import rescue_count_line, standing_rescues
    from claude_code_hooks_daemon.core.branch_stacks import (
        active_wip_json,
        active_wip_line,
        ledger_charge,
    )
    from claude_code_hooks_daemon.core.ledger_hygiene import (
        hygiene_json,
        hygiene_lines,
        read_ledger_hygiene,
    )
    from claude_code_hooks_daemon.utils.git_repo import run_git

    repo = get_project_path(getattr(args, "project_root", None))
    if run_git(repo, "rev-parse", "--git-dir").returncode != 0:
        print(f"ERROR: branch-preflight: {repo} is not a git repository", file=sys.stderr)
        return 1
    config = _branches_config(repo)
    report = creation_report(
        repo, config, args.name, labels=read_labels(repo / LABELS_RELATIVE_PATH)
    )
    code = 0 if report.may_create else EXIT_CREATION_REFUSED
    held = ledger_charge(repo, config.remote, (), fetch=True)
    cap = config.effective_wip_cap()
    hygiene = read_ledger_hygiene(repo, config.remote)
    # The count the verdict used (the guard's and the banner's), not the held-open list; None
    # when the report judged nothing (a reset of an existing branch, or git could not be read).
    pool = OpenPoolStatus.of_report(report, config)
    if args.json:
        document = creation_report_json(report)
        document["open_pool"] = None if pool is None else pool.as_json()
        document["active_wip"] = active_wip_json(held, cap)
        document["ledger_hygiene"] = hygiene_json(hygiene)
        document["rescues"] = sorted(standing_rescues(repo, config))
        print(json.dumps(document, indent=2))
        return code
    if pool is not None:
        print(pool.line())
    if held.entries:
        print(active_wip_line(held))
    print(rescue_count_line(repo, config))
    for hygiene_line in hygiene_lines(hygiene):
        print(hygiene_line)
    if report.may_create:
        print("A branch may be created: no pool refuses it.")
    else:
        refusing = ", ".join(str(b.rule_id) for b in report.blockers if b.refuses)
        print(f"A branch may NOT be created now. Blocked by: {refusing}")
    for line in render_creation_report(report):
        print(line)
    return code


def cmd_branch_park(args: argparse.Namespace) -> int:
    """``branch-park <name> --reason ...`` / ``--clear <name>`` (Plan 00558 Task 4.3).

    Returns:
        0 when the park stands (a failed push is reported, with its retry command),
        1 when it could not be written, 2 on a usage error, ``EXIT_PARKED_NOT_PUSHED``
        when the park stands locally but the push was refused or failed.
    """
    from claude_code_hooks_daemon.core.branch_creation import (
        LABELS_RELATIVE_PATH,
        clear_label_park,
        clear_label_stage,
    )
    from claude_code_hooks_daemon.core.branch_park import (
        EXIT_PARKED_NOT_PUSHED,
        BranchParkError,
        BranchParkSameReason,
        park_branch,
        read_park_record,
        remote_holds_tip,
        resolve_push_target,
    )

    if args.clear and args.reason:
        print("ERROR: --clear takes no --reason", file=sys.stderr)
        return 2
    repo = get_project_path(getattr(args, "project_root", None))
    branches = Config.load_or_default(Config.project_config_path(repo)).branches
    cleared_record = read_park_record(repo, args.name) if args.clear else None
    try:
        commit = branches.park.commit if args.commit is None else args.commit
        # A clear pushes by default only when the remote already holds the park it undoes
        # (a pushed trailer commit): an unpushed unpark would leave the remote parked.
        # Any other clear follows branches.park.push, so it never publishes work the
        # agent chose not to push.
        # The remote checked is the one the push goes to (branch.<name>.pushRemote,
        # remote.pushDefault), not branches.remote: a park pushed to a fork is held there.
        push_target = resolve_push_target(repo, args.name, branches.remote)[0]
        default_push = branches.park.push or (
            args.clear
            and push_target is not None
            and remote_holds_tip(repo, args.name, push_target)
        )
        push = default_push if args.push is None else args.push
        result = park_branch(
            repo,
            args.name,
            reason=args.reason,
            remote=branches.remote,
            clear=args.clear,
            commit=commit,
            push=push,
            max_age_days=(
                None if branches.parked.mode == "off" else branches.effective_pool_max_age("parked")
            ),
            superseded_by=getattr(args, "superseded_by", None),
            branches=branches,
        )
    except BranchParkSameReason as e:
        print(f"ERROR: branch-park: {e}", file=sys.stderr)
        return 2
    except BranchParkError as e:
        print(f"ERROR: branch-park: {e}", file=sys.stderr)
        return 1
    if result.finished_by is not None:
        print(
            f"{args.name} is already merged into {result.finished_by}: its park record was "
            "cleared in this clone and no commit was written. Delete the branch with "
            f"`{daemon_cli_command_for_docs('delete-branch', args.name)}`, or let "
            f"`{daemon_cli_command_for_docs('worktree-reap')}` remove it and its worktree."
        )
        return 0
    verb = "Unparked" if args.clear else "Parked"
    print(f"{verb} {args.name} at {result.sha[:12]}.")
    if args.clear:
        clear_label_park(repo / LABELS_RELATIVE_PATH, args.name)
    else:
        clear_label_stage(repo / LABELS_RELATIVE_PATH, args.name)
    if cleared_record is not None:
        print(f"Park record cleared: {args.name} ({cleared_record.reason})")
    if result.note is not None:
        print(
            f"Note: {result.note}. The {'unpark' if args.clear else 'park'} stands in this clone only."
        )
        return 0
    if result.local_only:
        if not args.clear:
            target, why_not = resolve_push_target(repo, args.name, branches.remote)
            later = (
                f"Push later: git push {target} {args.name}"
                if target is not None
                else f"No push command is offered: {why_not}"
            )
            print(
                f"Note: not pushed by choice: this park is recorded in this clone only and "
                f"is invisible to other checkouts. {later}"
            )
        return 0
    if not result.pushed:
        print(
            f"WARNING: {verb.lower()} locally, not pushed: {args.name} stands {verb.lower()} here, "
            f"but git refused or failed the push: {result.push_error}"
        )
        print(f"Retry: {result.retry_command}")
        return EXIT_PARKED_NOT_PUSHED
    return 0


def cmd_branch_block(args: argparse.Namespace) -> int:
    """``branch-block <branch> --on <ref>`` / ``--lift <branch>`` (Plan 00637 Task 4.7, D10).

    Returns:
        0 when the block (or its lifting) stands, 1 when it was refused or could not be
        written, 2 on a usage error.
    """
    from claude_code_hooks_daemon.core import branch_inventory
    from claude_code_hooks_daemon.core.branch_block import (
        BranchBlockError,
        block_branch,
        default_lookups,
        unblock_branch,
    )

    repo = get_project_path(getattr(args, "project_root", None))
    try:
        if args.lift:
            if args.on:
                print("ERROR: --lift takes no --on", file=sys.stderr)
                return 2
            lifted = unblock_branch(repo, args.name)
            print(f"Block lifted: {args.name} (was blocked on {lifted.blocker})")
            return 0
        if not args.on:
            print("ERROR: branch-block needs --on <issue, PR, plan:N or branch>", file=sys.stderr)
            return 2
        branches = Config.load_or_default(Config.project_config_path(repo)).branches
        inventory = branch_inventory.build_inventory(repo, branches)
        record = block_branch(
            repo,
            args.name,
            args.on,
            lookups=default_lookups(repo, inventory.default_ref),
            max_age_days=(
                None if branches.parked.mode == "off" else branches.effective_pool_max_age("parked")
            ),
        )
    except (BranchBlockError, branch_inventory.BranchInventoryError) as e:
        print(f"ERROR: branch-block: {e}", file=sys.stderr)
        return 1
    print(
        f"Blocked {args.name} on {record.blocker}: no park clock runs while it waits, and it "
        "is open work again when the blocker resolves."
    )
    return 0


def cmd_branch_keep(args: argparse.Namespace) -> int:
    """``branch-keep <name> --reason ...``: keep a merged branch on purpose (Plan 00571).

    With ``--lift`` it lifts a keep that no longer has a reason to stand, on a branch
    in any state, so the branch is eligible for ``branch-sweep --clean`` again.

    Returns:
        0 when the keep (or lift) stands (a failed push is reported, with its retry
        command), 1 when it could not be written or, for a keep, the branch is not
        merged, 2 when the branch is already kept with this exact reason (or, for
        ``--lift``, is not kept).
    """
    import time

    from claude_code_hooks_daemon.core import branch_inventory
    from claude_code_hooks_daemon.core.branch_cleanup import CLEAN_STATES
    from claude_code_hooks_daemon.core.branch_creation import (
        LABELS_RELATIVE_PATH,
        clear_label_stale,
    )
    from claude_code_hooks_daemon.core.branch_keep import (
        BranchKeepError,
        BranchKeepNotKept,
        BranchKeepSameReason,
        keep_branch,
        lift_keep,
    )

    repo = get_project_path(getattr(args, "project_root", None))
    branches = Config.load_or_default(Config.project_config_path(repo)).branches
    try:
        inventory = branch_inventory.build_inventory(repo, branches)
    except branch_inventory.BranchInventoryError as e:
        print(f"ERROR: branch-keep: {e}", file=sys.stderr)
        return 1
    record = inventory.records.get(args.name)
    if record is None:
        print(f"ERROR: branch-keep: no branch {args.name}", file=sys.stderr)
        return 1
    lifting = bool(getattr(args, "lift", False))
    if not lifting and record.state not in CLEAN_STATES:
        print(
            f"ERROR: branch-keep: {args.name} is not merged ({record.state.value}); "
            f"park it instead: {daemon_cli_command_for_docs('branch-park')} {args.name} "
            "--reason ...",
            file=sys.stderr,
        )
        return 1
    tips = [tip for tip in (record.local_tip, record.remote_tip) if tip is not None]
    user = run_git(repo, "config", "user.name", timeout=Timeout.GIT_CONTEXT).stdout.strip()
    if lifting:
        try:
            lifted = lift_keep(
                repo,
                tips,
                branch=args.name,
                reason=args.reason or "",
                remote=branches.remote,
                user=user or "unknown",
                now=time.time(),
            )
        except BranchKeepNotKept as e:
            print(f"ERROR: branch-keep: {args.name}: {e}", file=sys.stderr)
            return 2
        except BranchKeepError as e:
            print(f"ERROR: branch-keep: {e}", file=sys.stderr)
            return 1
        print(f"Lifted the keep on {args.name}: {args.reason}")
        if not lifted.pushed:
            print(f"WARNING: the push failed ({lifted.push_error}); the local lift stands.")
            print(f"Retry: {lifted.retry_command}")
        return 0
    try:
        result = keep_branch(
            repo,
            tips,
            branch=args.name,
            reason=args.reason or "",
            remote=branches.remote,
            user=user or "unknown",
            now=time.time(),
        )
    except BranchKeepSameReason as e:
        # Already kept: the guard's snapshot must agree all the same. Only this
        # branch's label: a keep never covers a same-tip sibling (issue #487).
        clear_label_stale(repo / LABELS_RELATIVE_PATH, args.name)
        print(f"ERROR: branch-keep: {e}", file=sys.stderr)
        return 2
    except BranchKeepError as e:
        print(f"ERROR: branch-keep: {e}", file=sys.stderr)
        return 1
    print(f"Kept {args.name}: {args.reason}")
    print(f"The keep follows the name {args.name}: renaming the branch drops it.")
    clear_label_stale(repo / LABELS_RELATIVE_PATH, args.name)
    if not result.pushed:
        print(f"WARNING: the push failed ({result.push_error}); the local keep stands.")
        print(f"Retry: {result.retry_command}")
    return 0


def _branch_sweep_clean(args: argparse.Namespace, repo: Path, branches: BranchesConfig) -> int:
    """``branch-sweep --clean [--remote] [--apply]``: preview, or delete, merged branches.

    ``--clean`` alone is the dry run: it prints the whole plan and deletes nothing.
    ``--apply`` deletes, in batches, printing a restore line per branch.

    Returns:
        0 when the sweep ran, 1 when it could not, 2 on a usage error.
    """
    from claude_code_hooks_daemon.core import branch_cleanup, branch_inventory

    remote = bool(getattr(args, "remote", False))
    apply = bool(getattr(args, "apply", False))
    if not args.clean:
        print("ERROR: --dry-run, --apply and --remote only apply to --clean", file=sys.stderr)
        return 2
    if args.json or args.all:
        print("ERROR: --clean does not take --json or --all", file=sys.stderr)
        return 2
    if apply and args.dry_run:
        print("ERROR: --apply and --dry-run contradict each other", file=sys.stderr)
        return 2
    try:
        report = branch_cleanup.clean_sweep(repo, branches, dry_run=not apply, remote=remote)
    except (branch_inventory.BranchInventoryError, ValueError) as e:
        print(f"ERROR: branch-sweep --clean could not run for {repo}: {e}", file=sys.stderr)
        return 1
    lines = branch_cleanup.render(report)
    for line in lines or ["Nothing to clean: no merged local branch."]:
        print(line)
    return 0


def _delete_reject_route(
    repo: Path, branches: BranchesConfig, default_ref: str, *, fetch: bool = False
) -> "tuple[RejectRoute | None, str]":
    """The no-value route for ``delete-branch``, or None and why it cannot be built.

    The state store lives under the MAIN checkout, so building the route fails on a
    bare repository or one with no main checkout. That failure is not a crash: the
    delete runs without the route, which refuses every ``unproven`` branch exactly as
    it did before the route existed (Plan 00620). ``fetch`` is set only by the verbs
    that issue a vote request (GitHub #908).
    """
    from claude_code_hooks_daemon.core import branch_removal_request

    return branch_removal_request.reject_route(repo, branches, default_ref, fetch=fetch)


def _requester_seat_resolver(repo: Path) -> "SeatContextResolver":
    """The shared seat resolver for the project's ``team_seat`` block (ValueError when invalid)."""
    from claude_code_hooks_daemon.daemon.team_seat_cli import load_team_seat_config
    from claude_code_hooks_daemon.utils.teamchat_seat import shared_resolver

    return shared_resolver(load_team_seat_config(repo))


def _requester_refusal(repo: Path, name: str) -> str | None:
    """Why this seat may not request the removal of ``name`` (Plan 00665 A7); None when it may.

    The seat is read from the session's own teamchat environment. A failure to read the
    ``team_seat`` block is not a seat verdict: the answer is "could not determine the seat".
    """
    from claude_code_hooks_daemon.core import branch_removal_request
    from claude_code_hooks_daemon.utils.teamchat_seat import SessionSignals

    try:
        resolver = _requester_seat_resolver(repo)
    except ValueError as exc:
        return f"{branch_removal_request.SEAT_UNDETERMINED} ({exc})"
    seat = resolver.resolve(SessionSignals.from_environ(os.environ))
    return branch_removal_request.requester_refusal(
        repo,
        name,
        session_id=os.environ.get("CLAUDE_CODE_SESSION_ID", "").strip(),
        seat=seat,
    )


def _delete_protected_names(
    branches: BranchesConfig, protected_ref: str, resolved_default: str
) -> tuple[str, ...]:
    """The names ``delete-branch`` refuses outright, whatever the proof says.

    The patterns of the one delete decision's never-a-candidate rules (the default,
    protected and exempt names), plus the proof ref. Integration lines and ``release/*``
    are not here: they are kept only until merged into the default (:func:`_delete_line_names`).
    """
    from claude_code_hooks_daemon.core.branch_delete_decision import never_candidate_patterns

    return (*never_candidate_patterns(branches, resolved_default), protected_ref)


def _delete_line_names(branches: BranchesConfig) -> list[str]:
    """The globs the delete keeps until the default holds them: integration lines, release/*."""
    from claude_code_hooks_daemon.core.branch_delete_decision import RELEASE_GLOB

    return [*branches.integration_lines, RELEASE_GLOB]


def _print_review_prompts(issued: "Sequence[IssuedRequest]") -> None:
    from claude_code_hooks_daemon.core.branch_reject import agent_type_for

    total = len(issued)
    first = issued[0].request
    print(
        f"Vote {first.vote} on {first.branch} at {first.tip[:12]} admitted: "
        f"{total} agent(s) required."
    )
    print(f"subagent_type: {agent_type_for(first.vote)}")
    print(
        "Dispatch each prompt below to its own fresh agent of that type (not a fork, not "
        "resumed), byte for byte: the text strictly between the BEGIN and END lines, with "
        "no trailing newline. Then run delete-branch once every agent has replied. If vote "
        "2 ends with no verdict or argues keep, run this request again for the next prompt. "
        "Vote 3 is one decider per tip: do not request again while its prompt is "
        "undispatched or its decider is running; a new request is refused until it stops."
    )
    for index, item in enumerate(issued, start=1):
        print(f"----- BEGIN PROMPT {index} of {total} -----")
        print(item.prompt)
        print(f"----- END PROMPT {index} of {total} -----")


def cmd_branch_reject_request(args: argparse.Namespace) -> int:
    """Admit a no-value review of one ``unproven`` branch (Plan 00620, RULINGS.md s3).

    Classifies the branch through ``delete_branches`` (a dry run with no route, so the
    classification is exactly the one ``delete-branch`` makes), stores one request per
    reviewer required and prints the exact prompt each must be dispatched with. It
    takes no free text, deletes nothing and never writes the ledger.

    Returns:
        0 when the requests are stored, 1 when the branch or the route refuses, 2 when
        the default branch cannot be resolved or a fact cannot be read.
    """
    from claude_code_hooks_daemon.core import branch_cleanup, branch_reject
    from claude_code_hooks_daemon.daemon.branch_safety import TIER_UNPROVEN, delete_branches

    repo = get_project_path(getattr(args, "project_root", None))
    branches = _branches_config(repo)
    name: str = args.branch
    seat_refusal = _requester_refusal(repo, name)
    if seat_refusal is not None:
        print(f"REFUSED: {name}: {seat_refusal}", file=sys.stderr)
        return 1
    if getattr(args, "remote_only", False):
        return _branch_reject_request_remote(args, repo, branches, name)
    resolved_default = git_sync.resolve_default_branch(branches, repo)
    if resolved_default is None:
        print("ERROR: cannot determine the default branch; set branches.default", file=sys.stderr)
        return 2
    report = delete_branches(
        repo,
        [name],
        protected_ref=resolved_default,
        protected_names=_delete_protected_names(branches, resolved_default, resolved_default),
        dry_run=True,
        line_names=_delete_line_names(branches),
        line_targets=branch_cleanup.default_targets(repo, branches, resolved_default),
        remote=branches.remote,
        reject_route=None,
        # The vote is the route for a branch worktree-reap keeps as unmerged, so a
        # linked worktree holding it cannot be a reason to refuse the request (as
        # file_removal). A dry run only: a voted delete later detaches a clean, idle
        # linked holder itself, and refuses a dirty or in-use one and the main checkout.
        ignore_worktree=True,
    )
    (classification,) = report.classifications
    if classification.refusal is not None:
        print(f"REFUSED: {name}: {classification.detail}", file=sys.stderr)
        _print_remote_review_hint(repo, branches, name)
        return 1
    if classification.tier != TIER_UNPROVEN:
        print(
            f"REFUSED: {name} is proven ({classification.tier}); nothing needs a review. "
            f"Run: hooks-daemon delete-branch {name}",
            file=sys.stderr,
        )
        _print_remote_review_hint(repo, branches, name)
        return 1
    route, unavailable = _delete_reject_route(repo, branches, resolved_default, fetch=True)
    if route is None:
        print(f"REFUSED: the no-value route is unavailable here: {unavailable}", file=sys.stderr)
        return 1
    try:
        issued = branch_reject.issue_requests(repo, name, route, reasons=args.reasons)
    except branch_reject.RejectRefusedError as exc:
        print(f"REFUSED: {name}: {exc}", file=sys.stderr)
        return 1
    except branch_reject.RejectError as exc:
        print(f"ERROR: {name}: {exc}", file=sys.stderr)
        return 2
    if issued[0].request.tip != classification.tip:
        print(f"ERROR: {name} moved while it was classified; run again", file=sys.stderr)
        return 2
    if args.format == "json":
        payload = {
            "branch": name,
            "tip": classification.tip,
            "reviewer_type": branch_reject.agent_type_for(issued[0].request.vote),
            "vote": issued[0].request.vote,
            "reviewers_required": len(issued),
            "requests": [
                {
                    "nonce": item.request.nonce,
                    "prompt": item.prompt,
                    "prompt_sha256": item.request.prompt_sha256,
                }
                for item in issued
            ],
        }
        print(json.dumps(payload, indent=2))
    else:
        _print_review_prompts(issued)
    return 0


def _print_remote_review_hint(repo: Path, branches: BranchesConfig, name: str) -> None:
    """Name the remote route when ``name`` has a remote copy (ledger N763).

    Advisory text only: the lookup asks whether the tracking ref resolves, and any
    answer other than yes (absent, or git failing) prints nothing. The route itself
    re-checks every fact and fails closed. When the remote's repository cannot be named
    here (an ssh host that cannot be judged, GitHub #909), the remote review cannot run,
    so the route that can (a human's approval) is named instead, with the reason.
    """
    from claude_code_hooks_daemon.core.branch_reject import RejectRefusedError
    from claude_code_hooks_daemon.core.branch_reject_remote import configured_repository
    from claude_code_hooks_daemon.utils.git_repo import run_git

    tracking = f"refs/remotes/{branches.remote}/{name}^{{commit}}"
    if run_git(repo, "rev-parse", "--verify", "--quiet", tracking).returncode != 0:
        return
    notice = (
        f"{branches.remote}/{name} exists. If it is unmerged, its remote copy is reviewed "
        f"with: hooks-daemon branch-reject request {name} --remote-only"
    )
    try:
        configured_repository(repo, branches.remote)
    except RejectRefusedError as exc:
        log_and_continue(
            logger,
            exc,
            reason=(
                "the remote host could not be proven, so the notice names the routes "
                "that need no review instead of the branch-reject one"
            ),
            level=logging.INFO,
        )
        notice = (
            f"{branches.remote}/{name} exists, but its remote copy cannot be reviewed here: "
            f"{exc}. A merged copy is removed with: hooks-daemon delete-branch --remote-only "
            f"{name}. An unmerged one needs a human's approval: hooks-daemon delete-branch "
            f"--remote-only {name} --approval <event id> --approval-team <team>"
        )
    print(notice, file=sys.stderr)


def _branch_reject_request_remote(
    args: argparse.Namespace, repo: Path, branches: BranchesConfig, name: str
) -> int:
    """``branch-reject request <name> --remote-only``: review an unmerged remote branch.

    Any seat may request it, whatever state the branch's pull requests are in
    (Plan 00637 Phase 4, D3).

    Returns:
        0 when the requests are stored, 1 when the branch or the route refuses, 2 when
        the default branch cannot be resolved or a fact cannot be read.
    """
    from claude_code_hooks_daemon.core import branch_reject, branch_reject_remote

    default = git_sync.resolve_remote_default_branch(branches, repo)
    if default is None:
        print(
            f"ERROR: {branches.remote}'s default branch is not known here; run "
            f"`git remote set-head {branches.remote} --auto` or set branches.default",
            file=sys.stderr,
        )
        return 2
    route, unavailable = _delete_reject_route(repo, branches, default, fetch=True)
    if route is None:
        print(f"REFUSED: the no-value route is unavailable here: {unavailable}", file=sys.stderr)
        return 1
    label = f"{branches.remote}/{name}"
    try:
        subject, issued = branch_reject_remote.issue_remote_requests(
            repo,
            branches,
            default,
            name,
            route,
            branch_reject_remote.pr_runner(repo),
            reasons=args.reasons,
        )
    except branch_reject.RejectRefusedError as exc:
        print(f"REFUSED: {label}: {exc}", file=sys.stderr)
        return 1
    except branch_reject.RejectError as exc:
        print(f"ERROR: {label}: {exc}", file=sys.stderr)
        return 2
    if args.format == "json":
        payload = {
            "branch": name,
            "remote": subject.remote,
            "pr_number": subject.pr_number,
            "open_prs": list(subject.open_prs),
            "tip": subject.tip,
            "reviewer_type": branch_reject.agent_type_for(issued[0].request.vote),
            "vote": issued[0].request.vote,
            "reviewers_required": len(issued),
            "requests": [
                {
                    "nonce": item.request.nonce,
                    "prompt": item.prompt,
                    "prompt_sha256": item.request.prompt_sha256,
                }
                for item in issued
            ],
        }
        print(json.dumps(payload, indent=2))
    else:
        if subject.pr_number is None:
            print(
                f"Remote copy {label}: no closed pull request at its tip"
                + (
                    f"; open pull request(s) {', '.join(f'#{n}' for n in subject.open_prs)} "
                    "will be closed with a votes comment if the defender concedes."
                    if subject.open_prs
                    else "."
                )
            )
        else:
            print(f"Remote copy {label}: pull request #{subject.pr_number} closed unmerged.")
        _print_review_prompts(issued)
        print(f"Then run: hooks-daemon delete-branch --remote-only {name}")
    return 0


def _format_epoch(epoch: float | None) -> str:
    if epoch is None:
        return "never"
    return datetime.datetime.fromtimestamp(epoch, tz=datetime.UTC).strftime("%Y-%m-%d %H:%M:%SZ")


def _digest_payload(digest: "Digest", present: Sequence[bool]) -> dict[str, Any]:
    return {
        "removals": [
            {**line.to_dict(), "still_present_at_tip": still}
            for line, still in zip(digest.removals, present, strict=True)
        ],
        "refusals": [refusal.to_dict() for refusal in digest.refusals],
        "keeps": [keep.to_dict() for keep in digest.keeps],
        "removals_in_window": digest.removals_in_window,
        "deferring": digest.deferring,
        "last_marked_at": digest.last_marked_at,
    }


def _digest_text(digest: "Digest", present: Sequence[bool], window_days: int) -> list[str]:
    lines = [f"Branch-reject digest (last marked read: {_format_epoch(digest.last_marked_at)})"]
    if digest.is_empty:
        lines.append("Nothing new since the last mark.")
    for line, still in zip(digest.removals, present, strict=True):
        flag = "  STILL PRESENT at its tip: git never removed it" if still else ""
        label = f"{line.remote}/{line.branch} (remote)" if line.remote else line.branch
        lines.append(
            f"REMOVED {label} at {line.tip[:12]} on {_format_epoch(line.removed_at)}{flag}"
        )
        lines.append(f"  reviewers: {', '.join(line.reviewer_agent_ids)}")
        lines.append(f"  reasons: {line.reasons or '(none recorded)'}")
    for refusal in digest.refusals:
        refused = f"{refusal.remote}/{refusal.branch}" if refusal.remote else refusal.branch
        lines.append(
            f"GIT REFUSED {refused} at {refusal.tip[:12]} on "
            f"{_format_epoch(refusal.refused_at)}: {refusal.detail}"
        )
    for keep in digest.keeps:
        lines.append(f"KEPT {keep.branch} at {keep.tip[:12]}: {'; '.join(keep.reasons)}")
    rate = (
        f"{digest.removals_in_window} counted removal(s) in the last {window_days} day(s) "
        "(the busiest remote scope; removals made over the branch cap and other scopes are "
        "not added in); "
    )
    if digest.deferring:
        rate += "agreed removals are deferred until the window clears"
    else:
        rate += "an agreed removal goes ahead"
    lines.append(rate)
    return lines


def cmd_branch_reject_digest(args: argparse.Namespace) -> int:
    """List removals, git refusals and keeps not yet marked read (Plan 00620 Task 2.3).

    Listing writes nothing. ``--mark-read`` adds exactly the listed entries to the
    watermark, which hides them from later digests and gates nothing: the delete
    route never reads it. A removal whose branch still resolves at its recorded tip is
    flagged, since that is what a crash between the ledger append and git leaves.

    Returns:
        0 on success; 2 when the ledger or digest state cannot be read, a git lookup
        fails, or there is no main checkout to hold the state.
    """
    from claude_code_hooks_daemon.core import branch_reject

    repo = get_project_path(getattr(args, "project_root", None))
    config = _branches_config(repo).reject
    now = time.time()
    try:
        store = branch_reject.RejectStore(branch_reject.main_checkout(repo) / config.state_dir)
        digest = branch_reject.build_digest(
            repo / config.ledger_path, store, now=now, config=config
        )
        present = [branch_reject.branch_still_at_tip(repo, line) for line in digest.removals]
        rendered = (
            json.dumps(_digest_payload(digest, present), indent=2)
            if args.format == "json"
            else "\n".join(_digest_text(digest, present, config.window_days))
        )
        if args.mark_read:
            branch_reject.mark_digest_read(store, digest, now=now)
    except branch_reject.RejectError as exc:
        print(f"ERROR: the branch-reject digest cannot be read: {exc}", file=sys.stderr)
        return 2
    print(rendered)
    return 0


def _kept_branch_store(repo: Path, branches: BranchesConfig) -> "RejectStore":
    from claude_code_hooks_daemon.core import branch_reject

    return branch_reject.RejectStore(branch_reject.main_checkout(repo) / branches.reject.state_dir)


def _kept_branch_default_refs(repo: Path, branches: BranchesConfig) -> tuple[str, ...]:
    """The refs a kept branch's work counts as merged into (none when no default resolves)."""
    from claude_code_hooks_daemon.core.branch_keep import completion_default_refs
    from claude_code_hooks_daemon.utils import git_sync

    return completion_default_refs(
        git_sync.resolve_default_branch(branches, repo) or "", branches.remote
    )


def cmd_branch_reject_cite(args: argparse.Namespace) -> int:
    """File a kept branch's completion work under a plan task or issue (Plan 00637 D7).

    A vote-3 ``complete`` keeps the branch as completion work; until that work is cited
    the creation guard names it as "kept, no completion work".

    Returns:
        0 when cited; 1 when there is no completion record, or the citation is not an
        existing plan or issue (or gh cannot say); 2 when the store cannot be read.
    """
    from claude_code_hooks_daemon.core import branch_reject
    from claude_code_hooks_daemon.core.branch_block import default_lookups
    from claude_code_hooks_daemon.utils import git_sync

    repo = get_project_path(getattr(args, "project_root", None))
    branches = _branches_config(repo)
    remote = branches.remote if args.remote_only else ""
    try:
        cited = branch_reject.cite_kept_branch(
            _kept_branch_store(repo, branches),
            repo,
            args.branch,
            args.work,
            remote=remote,
            default_refs=_kept_branch_default_refs(repo, branches),
            lookups=default_lookups(repo, git_sync.resolve_default_branch(branches, repo)),
        )
    except branch_reject.RejectRefusedError as exc:
        print(f"REFUSED: {args.branch}: {exc}", file=sys.stderr)
        return 1
    except branch_reject.RejectError as exc:
        print(f"ERROR: {args.branch}: {exc}", file=sys.stderr)
        return 2
    print(f"{args.branch}: completion work cited as {cited.citation}")
    return 0


def cmd_branch_reject_extend(args: argparse.Namespace) -> int:
    """Grant a kept branch's one extension: its date restarts today (Plan 00637 D7).

    Returns:
        0 when extended; 1 when there is no record, it was extended already, it is
        overdue or the reason is unusable; 2 when the store cannot be read.
    """
    from claude_code_hooks_daemon.core import branch_reject
    from claude_code_hooks_daemon.core.branch_keep import completion_due

    repo = get_project_path(getattr(args, "project_root", None))
    branches = _branches_config(repo)
    remote = branches.remote if args.remote_only else ""
    days = branch_reject.completion_days(branches)
    try:
        extended = branch_reject.extend_kept_branch(
            _kept_branch_store(repo, branches),
            repo,
            args.branch,
            args.reason,
            remote=remote,
            default_refs=_kept_branch_default_refs(repo, branches),
            now=time.time(),
            days=days,
        )
    except branch_reject.RejectRefusedError as exc:
        print(f"REFUSED: {args.branch}: {exc}", file=sys.stderr)
        return 1
    except branch_reject.RejectError as exc:
        print(f"ERROR: {args.branch}: {exc}", file=sys.stderr)
        return 2
    due = datetime.datetime.fromtimestamp(
        completion_due(extended, max_age_days=days), tz=datetime.UTC
    )
    print(f"{args.branch}: completion keep extended once; due {due:%Y-%m-%d}. No further extension")
    return 0


def cmd_branch_reject_report(args: argparse.Namespace) -> int:
    """The daily-report lines: each remote branch the route retired (Plan 00637 Task 3.1).

    One line per REMOTE removal in the last ``--hours`` that git did not refuse:
    branch, tip, verdict ids, reviewers and reasons, read from the ledger. It writes
    nothing and gates nothing.

    Returns:
        0 on success; 2 when the ledger cannot be read.
    """
    from claude_code_hooks_daemon.core import branch_reject, branch_reject_remote

    repo = get_project_path(getattr(args, "project_root", None))
    config = _branches_config(repo).reject
    hours: int = args.hours
    try:
        lines = branch_reject_remote.remote_retirements(
            repo / config.ledger_path, now=time.time(), hours=hours
        )
    except branch_reject.RejectError as exc:
        print(f"ERROR: the branch-removal ledger cannot be read: {exc}", file=sys.stderr)
        return 2
    if args.format == "json":
        print(json.dumps({"hours": hours, "retired": [line.to_dict() for line in lines]}, indent=2))
        return 0
    if not lines:
        print(f"No remote branch retired in the last {hours} hour(s).")
    for line in lines:
        print(branch_reject_remote.retirement_line(line))
    return 0


@_one_live_read_run
def cmd_delete_branch(args: argparse.Namespace) -> int:
    """Delete local branches only when their safety can be proven (Plan 00206).

    The sanctioned alternative to the force branch delete that
    ``destructive_git`` blocks. It performs strictly MORE verification than that
    flag: blocking preconditions first, then a tiered proof, then an
    deletion of every proven name that prints a restore line per branch. A refused
    name is reported with its reason and left alone; it does not stop the others.

    Returns:
        0 if the requested branches were deleted (or dry-run classified), 1 if
        any branch was refused, 2 on a usage error.
    """
    from claude_code_hooks_daemon.core import branch_cleanup
    from claude_code_hooks_daemon.daemon.branch_safety import (
        TIER_UNPROVEN,
        delete_branches,
    )

    repo = get_project_path(getattr(args, "project_root", None))
    branches = _branches_config(repo)
    # The default is resolved independently of `--protected-ref`: an integration
    # line is proved against the default alone, whatever ref the caller names.
    resolved_default = git_sync.resolve_default_branch(branches, repo)
    if resolved_default is None:
        print(
            "ERROR: cannot determine the default branch (branches.default is 'auto' and "
            "git names none); set branches.default",
            file=sys.stderr,
        )
        return 2
    if getattr(args, "approval", None) is not None:
        if not getattr(args, "remote_only", False):
            print("ERROR: --approval applies only with --remote-only", file=sys.stderr)
            return 2
        return _delete_approved_remote(repo, branches, resolved_default, args)
    if getattr(args, "remote_only", False):
        return _delete_remote_branches(repo, branches, resolved_default, args)
    protected_ref: str = resolved_default
    if args.protected_ref is not None:
        requested = args.protected_ref
        matched = branch_cleanup.validated_proof_target(repo, branches, resolved_default, requested)
        if matched is None:
            print(
                f"ERROR: --protected-ref {requested} is not the default branch or a "
                "declared integration line, so it cannot prove a deletion safe",
                file=sys.stderr,
            )
            return 2
        protected_ref = matched
    # Never-work branches are refused whatever the proof says (DESIGN.md section 1):
    # the protected names, the resolved default and every exempt glob, matched by
    # `branch_safety.matches_any_glob`. An integration line is not among them: it is
    # deletable once `protected_ref` (the default) holds every commit, and refused
    # otherwise. The default is resolved by here (an unresolvable one returned
    # above), so there is always something to prove a line against.
    protected_names = _delete_protected_names(branches, protected_ref, resolved_default)
    line_targets = branch_cleanup.default_targets(repo, branches, resolved_default)
    # The no-value route (Plan 00620) judges rejected work against the DEFAULT only,
    # never the integration line `--protected-ref` may name.
    reject_route, route_unavailable = _delete_reject_route(repo, branches, resolved_default)

    try:
        report = delete_branches(
            repo,
            args.branches,
            protected_ref=protected_ref,
            protected_names=protected_names,
            dry_run=args.dry_run,
            line_names=_delete_line_names(branches),
            line_targets=line_targets,
            remote=branches.remote,
            reject_route=reject_route,
            skip_refused=True,
            until_judged=True,
            progress=lambda line: print(line, file=sys.stderr),
            slice_ceiling=branches.delete.slice_ceiling_seconds,
        )
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    except subprocess.CalledProcessError as e:
        # A git failure the engine could not classify — most importantly an
        # expired budget, which `run_git` reports as returncode 127 and `_git`
        # re-raises as this. Reported as a refusal because that is what it is:
        # nothing was deleted, and this command's entire design is that it
        # refuses when it cannot prove the work is recoverable. Letting the
        # traceback out instead would tell a human nothing and, worse, look like
        # the tool broke rather than declined (Plan 00248 F1).
        print(
            f"ERROR: git failed ({' '.join(str(part) for part in e.cmd)}) "
            f"with exit {e.returncode}; nothing was deleted. "
            f"{e.stderr.strip() if e.stderr else ''}".strip(),
            file=sys.stderr,
        )
        return 2

    for warning in report.warnings:
        print(f"WARNING: {warning}", file=sys.stderr)

    if args.format == "json":
        print(
            json.dumps(
                {
                    "refused": report.refused,
                    "deleted": list(report.deleted),
                    "deleted_held_by": list(report.report_lines),
                    "restore": list(report.restore_commands),
                    "blockers": list(report.blockers),
                    "warnings": list(report.warnings),
                    "classifications": [
                        {
                            "name": c.name,
                            "tier": c.tier,
                            "refusal": c.refusal,
                            "unique_commits": c.unique_commits,
                            "unique_paths": list(c.unique_paths),
                            "content_unique_paths": list(c.content_unique_paths),
                            "detail": c.detail,
                            "held_by": c.held_by or None,
                        }
                        for c in report.classifications
                    ],
                    "reject_route_unavailable": route_unavailable or None,
                },
                indent=2,
            )
        )
        return 1 if report.refused else 0

    for c in report.classifications:
        verdict = c.refusal or c.tier
        print(f"  {c.name}: {verdict} — {c.detail}")
        for line in _unproven_content_lines(c):
            print(line)

    if report.refused:
        # `refused` does NOT imply nothing happened. Plan 00249 made a partial
        # batch a real outcome — git can decline one branch after others are
        # already gone. A hard-coded "nothing was deleted" here would claim that a
        # deleted branch survived (Plan 00253).
        if report.deleted:
            print(
                f"\nPARTIALLY REFUSED — deleted {len(report.deleted)} branch(es): "
                f"{', '.join(report.deleted)}; the blockers below were kept",
                file=sys.stderr,
            )
        else:
            print("\nREFUSED — nothing was deleted.", file=sys.stderr)
        print("Blockers:", file=sys.stderr)
        for blocker in report.blockers:
            print(f"  - {blocker}", file=sys.stderr)
        _print_deleted_lines(report, file=sys.stderr)
        if any(c.tier == TIER_UNPROVEN for c in report.classifications):
            print(
                "\nA branch whose content cannot be proven recoverable is deleted by "
                "this command only through the no-value route: an independent "
                f"reviewer's verdict (`hooks-daemon {VOTE_REQUEST_LINE}`, "
                "stating why it should go). Otherwise finish "
                "the work (merge it) or park it with a reason.",
                file=sys.stderr,
            )
            if route_unavailable:
                print(
                    f"The no-value route is unavailable here: {route_unavailable}",
                    file=sys.stderr,
                )
        return 1

    if args.dry_run:
        print("\nDry run — nothing was deleted.")
        return 0

    _print_deleted_lines(report, file=sys.stdout)
    print(f"Deleted {len(report.deleted)} branch(es).")
    return 0


def _delete_remote_branches(
    repo: Path, branches: BranchesConfig, default: str, args: argparse.Namespace
) -> int:
    """``delete-branch --remote-only``: the leased route to a proven remote delete.

    The proof target is always the default and the declared integration lines, and
    the proof is judged afresh, so ``--protected-ref`` has no meaning here and is a usage
    error. ``--dry-run`` runs that same proof and prints each branch's verdict; nothing is
    pushed. A refused name never stops a proven one from being deleted.

    Returns:
        0 when every named branch was deleted (or would be), 1 when any was refused,
        2 on a usage error.
    """
    from claude_code_hooks_daemon.core import branch_cleanup

    if args.protected_ref is not None:
        print(
            "ERROR: --remote-only judges against the default branch and declared "
            "integration lines only; --protected-ref does not apply",
            file=sys.stderr,
        )
        return 2
    if args.dry_run:
        proof, refused_lines = branch_cleanup.judge_remote_branches(
            repo, branches, default, args.branches
        )
        voted, refused_lines = _dry_run_remote_verdicts(
            repo, branches, default, args.branches, proof.tips, refused_lines
        )
        for line in branch_cleanup.would_delete_lines(branches, proof) + voted:
            print(line)
        for line in refused_lines:
            print(f"Refused {line}", file=sys.stderr)
        print("\nDry run — nothing was deleted.")
        return 1 if refused_lines else 0
    from dataclasses import replace

    from claude_code_hooks_daemon.core.branch_delete_exec import PushRefusal
    from claude_code_hooks_daemon.core.remote_branch_proof import branch_name

    report = branch_cleanup.delete_remote_branches(repo, branches, default, args.branches)
    deleted = set(report.deleted_remote)
    reject_route = _delete_reject_route(repo, branches, default)
    rejected = [
        name
        for name in dict.fromkeys(branch_name(n) for n in args.branches)
        if f"{branches.remote}/{name}" not in deleted
        and _has_remote_verdict(reject_route[0], branches, name)
    ]
    removed, refused = _delete_rejected_remotes(repo, branches, default, rejected, reject_route)
    # A name the route took past the proof reports its own outcome (the delete, or the failed
    # push), so the proof's earlier refusal line for it is dropped.
    prefixes = tuple(f"{branches.remote}/{name}: " for name in removed) + tuple(
        f"{line.partition(': ')[0]}: " for line in refused if isinstance(line, PushRefusal)
    )
    report = replace(report, skipped=tuple(s for s in report.skipped if not s.startswith(prefixes)))
    for line in branch_cleanup.render(report):
        print(line)
    for removal in removed.values():
        carried = (
            "no closed pull request at its tip"
            if removal.pr_number is None
            else f"pull request #{removal.pr_number} closed unmerged"
        )
        print(
            f"Deleted remote branch {removal.remote}/{removal.name} at {removal.tip[:12]} "
            f"(no-value verdict; {carried})"
        )
        print(f"      requester's reasons: {removal.reasons or '(none recorded)'}")
        if removal.closed_prs:
            closed = ", ".join(f"#{n}" for n in removal.closed_prs)
            print(f"      open pull request(s) closed with the votes: {closed}")
        for failure in removal.pr_failures:
            print(f"      WARNING: {failure}; close it by hand")
        _print_restore_lines(
            (
                f"git push {shlex.quote(removal.remote)} "
                f"{removal.tip}:{shlex.quote(f'refs/heads/{removal.name}')}",
            ),
            file=sys.stdout,
        )
    for line in refused:
        print(f"Skipped {line}", file=sys.stderr)
    if any(not isinstance(line, PushRefusal) for line in (*report.skipped, *refused)):
        print(
            "\nA remote branch the proof does not accept is deleted by this command only "
            "through the voted route: no open review comment, and a defender's concession "
            "for exactly that tip (`hooks-daemon "
            "branch-reject request <name> --remote-only --reasons '<why>'`). "
            "Otherwise finish the work (merge it) or park it with a reason.",
            file=sys.stderr,
        )
    if report.skipped or refused:
        return 1
    return 0


def _approval_reader() -> "ReadLine":
    """The bus read for ``--approval``: the session's own teamchat, via ``human_approval_check``'s verifier."""
    from claude_code_hooks_daemon.core import branch_approved_delete
    from claude_code_hooks_daemon.utils.teamchat_seat import SessionSignals

    return branch_approved_delete.bus_reader(SessionSignals.from_environ(os.environ))


def _delete_approved_remote(
    repo: Path, branches: BranchesConfig, default: str, args: argparse.Namespace
) -> int:
    """``delete-branch --remote-only --approval``: one unmerged published branch, on a human's line.

    Exactly one branch, with the approval's team. The tip comes from the thread headline
    the human agreed to (``delete <branch>`` or a closed-list ``yes``), or from a top-level ``approve-delete`` post's
    text; ``--tip`` is optional and must match. The branch is deleted under a lease on that tip; no ref, restore line or
    archive is made.

    Returns:
        0 when the branch was deleted, 1 when the approval was refused, 2 on a usage error.
    """
    from claude_code_hooks_daemon.core import branch_approved_delete
    from claude_code_hooks_daemon.core.remote_branch_proof import branch_name
    from claude_code_hooks_daemon.utils.human_approval import parse_cite

    team, tip = getattr(args, "approval_team", None), getattr(args, "approved_tip", None)
    if len(args.branches) != 1 or team is None or args.protected_ref is not None or args.dry_run:
        print(
            "ERROR: --approval needs exactly one branch and --approval-team; "
            "--protected-ref and --dry-run do not apply",
            file=sys.stderr,
        )
        return 2
    cite = parse_cite(team, args.approval)
    if cite is None:
        print(
            "ERROR: --approval must be a questions-room event id ($ and 43 characters) "
            "and --approval-team a team name",
            file=sys.stderr,
        )
        return 2
    name = branch_name(args.branches[0])
    try:
        removal = branch_approved_delete.delete_approved_unmerged(
            repo,
            branches,
            default,
            name,
            tip=tip,
            cite=cite,
            read_line=_approval_reader(),
            ledger=branch_approved_delete.approval_ledger(
                branch_approved_delete.shared_ledger_directory(repo)
            ),
        )
    except branch_approved_delete.ApprovalRefusedError as exc:
        print(f"Skipped {branches.remote}/{name}: nothing deleted; {exc}", file=sys.stderr)
        return 1
    print(
        f"Deleted remote branch {removal.remote}/{removal.name} at {removal.tip[:12]} "
        "(verified human approval of that exact branch and tip)"
    )
    return 0


def _dry_run_remote_verdicts(
    repo: Path,
    branches: BranchesConfig,
    default: str,
    requested: Sequence[str],
    proven: Mapping[str, str],
    refused_lines: list[str],
) -> tuple[list[str], list[str]]:
    """The dry run's view of the no-value route: ``(would-delete lines, refusal lines)``.

    A name the proof refused but a remote verdict names is judged by every precondition of
    the real delete (:func:`branch_reject_remote.check_rejected_remote`), with nothing
    deleted or recorded. Its proof refusal line is replaced by the route's verdict.
    """
    from claude_code_hooks_daemon.core import branch_reject, branch_reject_remote
    from claude_code_hooks_daemon.core.remote_branch_proof import branch_name

    reject_route = _delete_reject_route(repo, branches, default)
    route, unavailable = reject_route
    names = [
        name
        for name in dict.fromkeys(branch_name(n) for n in requested)
        if name not in proven and _has_remote_verdict(route, branches, name)
    ]
    voted: list[str] = []
    kept = list(refused_lines)
    for name in names:
        label = f"{branches.remote}/{name}"
        kept = [line for line in kept if not line.startswith(f"{label}: ")]
        if route is None:
            kept.append(f"{label}: the no-value route is unavailable here: {unavailable}")
            continue
        try:
            subject, _scoped, _approval = branch_reject_remote.check_rejected_remote(
                repo, branches, default, name, route, branch_reject_remote.pr_runner(repo)
            )
        except (branch_reject.RejectRefusedError, branch_reject.RejectError) as exc:
            kept.append(f"{label}: the no-value route refused: {exc}")
            continue
        voted.append(f"Would delete {label} at {subject.tip[:12]} (no-value verdict)")
    return voted, kept


def _has_remote_verdict(route: "RejectRoute | None", branches: BranchesConfig, name: str) -> bool:
    """Whether any remote-scope verdict names ``name``: only then is the route consulted.

    A damaged store reads as True, so the route runs and refuses with the reason
    rather than the damage being hidden behind the plain refusal.
    """
    from claude_code_hooks_daemon.core import branch_reject

    if route is None:
        return False
    try:
        return bool(route.store.verdicts_named(name, remote=branches.remote))
    except branch_reject.RejectError:
        return True


def _delete_rejected_remotes(
    repo: Path,
    branches: BranchesConfig,
    default: str,
    names: Sequence[str],
    reject_route: "tuple[RejectRoute | None, str]",
) -> "tuple[dict[str, RemoteRemoval], list[str]]":
    """Offer each name to the remote no-value route: ``(removed, refusal lines)``."""
    from claude_code_hooks_daemon.core import branch_reject, branch_reject_remote
    from claude_code_hooks_daemon.core.branch_delete_exec import PushFailureKind, PushRefusal

    removed: dict[str, RemoteRemoval] = {}
    refused: list[str] = []
    route, unavailable = reject_route
    for name in names:
        label = f"{branches.remote}/{name}"
        if route is None:
            refused.append(f"{label}: the no-value route is unavailable here: {unavailable}")
            continue
        try:
            removed[name] = branch_reject_remote.delete_rejected_remote(
                repo,
                branches,
                default,
                name,
                route,
                branch_reject_remote.pr_runner(repo),
            )
        except branch_reject_remote.RejectPushFailedError as exc:
            refused.append(
                PushRefusal(
                    f"{label}: nothing deleted; the delete push failed: {exc}",
                    PushFailureKind.REFUSED,
                )
            )
        except (branch_reject.RejectRefusedError, branch_reject.RejectError) as exc:
            refused.append(f"{label}: nothing deleted; the no-value route refused: {exc}")
    return removed, refused


def _unproven_content_lines(c: "BranchClassification") -> list[str]:
    """The evidence lines under an ``unproven`` verdict: files whose bytes the default lacks.

    Only the CONTENT-unique files are shown, since a merely path-unique file is already
    safe.
    """
    from claude_code_hooks_daemon.daemon.branch_safety import TIER_UNPROVEN

    if c.tier != TIER_UNPROVEN or not c.content_unique_paths:
        return []
    shown = c.content_unique_paths[:_UNPROVEN_PATH_PREVIEW]
    if c.own_remote_copy:
        # The bytes are on the branch's own live remote copy, which is not a holder, so
        # the verdict stays unproven; "only here" would be false.
        lines = [
            f"      not in the default, but also on its own remote copy {c.own_remote_copy}: {path}"
            for path in shown
        ]
    else:
        lines = [f"      content found only here: {path}" for path in shown]
    remaining = len(c.content_unique_paths) - len(shown)
    if remaining > 0:
        lines.append(f"      ... and {remaining} more file(s) with unique content")
    return lines


def _print_deleted_lines(report: "DeletionReport", *, file: TextIO) -> None:
    """One report line per merged delete (branch, tip, holder), then a restore line per other delete."""
    if report.report_lines:
        print("\nDeleted (the content is held by the ref named):", file=file)
        for line in report.report_lines:
            print(f"  {line}", file=file)
    _print_restore_lines(report.restore_commands, file=file)


def _print_restore_lines(commands: Sequence[str], *, file: TextIO) -> None:
    """One exact ``git branch <name> <sha>`` restore line per deleted branch.

    The machine-written record of what the delete removed; the commit stays in
    git's object store until it is collected.
    """
    if commands:
        print("\nRestore (while git still holds the commit):", file=file)
        for command in commands:
            print(f"  {command}", file=file)


def cmd_release_notes(args: argparse.Namespace) -> int:
    """Show daemon release notes by version, range, latest, or list.

    Reads the per-version ``RELEASES/vX.Y.Z.md`` files that ship with every
    install. With no selection flag it shows the installed version's notes.

    Args:
        args: Parsed CLI arguments with optional version, from_version,
              to_version, list_versions, latest, format, and releases_dir.

    Returns:
        0 if notes were found, 1 if the requested notes are absent, 2 on a
        bad version range.
    """
    from claude_code_hooks_daemon.install.release_notes import (
        list_known_release_versions,
        run_release_notes,
    )
    from claude_code_hooks_daemon.version import __version__

    releases_dir: Path | None = (
        Path(args.releases_dir) if getattr(args, "releases_dir", None) else None
    )

    try:
        result = run_release_notes(
            version=getattr(args, "version", None),
            from_version=getattr(args, "from_version", None),
            to_version=getattr(args, "to_version", None),
            list_versions=getattr(args, "list_versions", False),
            latest=getattr(args, "latest", False),
            current_version=__version__,
            output_format=args.format,
            releases_dir=releases_dir,
        )
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        known = list_known_release_versions(releases_dir=releases_dir)
        if known:
            print(f"Known versions: {', '.join(known)}", file=sys.stderr)
        return 2

    if args.format == "json":
        print(json.dumps(result, indent=2))
    else:
        print(result.get("text", ""))

    return 0 if result["found"] else 1


def cmd_init_project_handlers(args: argparse.Namespace) -> int:
    """Scaffold project-handlers directory structure.

    Creates the convention-based directory structure for project-level handlers
    with example handler, tests, and conftest.py fixtures.

    Args:
        args: Command-line arguments with optional force flag

    Returns:
        0 if scaffolding created successfully, 1 otherwise
    """
    try:
        project_path = get_project_path(getattr(args, "project_root", None))
    except SystemExit:
        return 1

    handlers_dir = project_path / ".claude" / "project-handlers"

    # Check if directory already exists
    if handlers_dir.exists() and not getattr(args, "force", False):
        print(
            f"ERROR: Project handlers directory already exists: {handlers_dir}",
            file=sys.stderr,
        )
        print("Use --force to overwrite", file=sys.stderr)
        return 1

    # Create directory structure
    handlers_dir.mkdir(parents=True, exist_ok=True)
    (handlers_dir / "__init__.py").write_text('"""Project-level handlers for hooks daemon."""\n')

    # Create conftest.py with standard fixtures
    conftest_content = '''"""Shared test fixtures for project handlers."""

import sys
from pathlib import Path
from typing import Any

import pytest

# Add each event-type subdirectory to sys.path so co-located tests
# can import handler modules with --import-mode=importlib
_handlers_root = Path(__file__).resolve().parent
for _subdir in _handlers_root.iterdir():
    if _subdir.is_dir() and not _subdir.name.startswith("_"):
        sys.path.insert(0, str(_subdir))


@pytest.fixture
def bash_hook_input():
    """Factory fixture for creating Bash tool hook inputs."""

    def _make(command: str) -> dict[str, Any]:
        return {
            "tool_name": "Bash",
            "tool_input": {"command": command},
        }

    return _make


@pytest.fixture
def write_hook_input():
    """Factory fixture for creating Write tool hook inputs."""

    def _make(file_path: str, content: str = "") -> dict[str, Any]:
        return {
            "tool_name": "Write",
            "tool_input": {"file_path": file_path, "content": content},
        }

    return _make


@pytest.fixture
def edit_hook_input():
    """Factory fixture for creating Edit tool hook inputs."""

    def _make(
        file_path: str, old_string: str = "", new_string: str = ""
    ) -> dict[str, Any]:
        return {
            "tool_name": "Edit",
            "tool_input": {
                "file_path": file_path,
                "old_string": old_string,
                "new_string": new_string,
            },
        }

    return _make
'''
    (handlers_dir / "conftest.py").write_text(conftest_content)

    # Create pre_tool_use subdirectory with example handler
    pre_tool_use_dir = handlers_dir / "pre_tool_use"
    pre_tool_use_dir.mkdir(exist_ok=True)
    (pre_tool_use_dir / "__init__.py").write_text("")

    example_handler_content = '''"""Example project handler - customise or replace this."""

from typing import Any

from claude_code_hooks_daemon.core import AcceptanceTest, GatingResult, TestType
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.hook_result import Decision


class ExampleHandler(PreToolUseHandlerBase):
    """Example advisory handler.

    This handler demonstrates the project handler pattern.
    Replace this with your own handler logic.

    Subclass the base named after YOUR event — every event has one in
    `claude_code_hooks_daemon.core.handler_bases`. This file lives in
    `pre_tool_use/`, so it uses `PreToolUseHandlerBase`, whose `handle()`
    returns a `GatingResult` (allow / deny / ask). `PostToolUseHandlerBase`,
    `StopHandlerBase` and `SubagentStopHandlerBase` return `BlockingResult`
    (allow / deny); every other event returns `AdvisoryResult` (allow only).

    That choice is not cosmetic: an event which cannot express a refusal
    DROPS one silently, so a deny returned from, say, a SessionStart handler
    produces a perfectly valid response with the refusal removed — the handler
    believes it blocked and nothing blocked. Using the event's base makes that
    a type error instead. Subclassing `Handler` directly still works if you
    prefer it.
    """

    def __init__(self) -> None:
        super().__init__(
            handler_id="example-project-handler",
            priority=50,
            terminal=False,
            tags=["project", "example"],
        )

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """Match condition - customise this."""
        tool_input = hook_input.get("tool_input", {})
        command = tool_input.get("command", "") if isinstance(tool_input, dict) else ""
        return "example-trigger" in command

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Handler logic - customise this."""
        return GatingResult(
            decision=Decision.ALLOW,
            context=["EXAMPLE: This is an example project handler context message."],
        )

    def get_claude_md(self) -> str | None:
        """Guidance injected into CLAUDE.md for this handler - customise this.

        Return a markdown section describing what this handler does, so agents
        know how to avoid triggering it. Return None if the handler needs no
        agent-facing guidance (rare - prefer explaining the behaviour).
        """
        return """## example-project-handler - example advisory

Demonstrates the project handler pattern. Replace this guidance with a
description of what YOUR handler blocks or advises, and what to do instead.
"""

    def get_acceptance_tests(self) -> list[AcceptanceTest]:
        """Define acceptance tests for this handler."""
        return [
            AcceptanceTest(
                title="Example handler triggers on keyword",
                command=\'echo "example-trigger test"\',
                description="Verify example handler provides advisory context",
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[r"EXAMPLE"],
                safety_notes="Uses echo - safe to execute",
                test_type=TestType.ADVISORY,
            ),
        ]
'''
    (pre_tool_use_dir / "example_handler.py").write_text(example_handler_content)

    example_test_content = '''"""Tests for example project handler."""

from typing import Any

from claude_code_hooks_daemon.core.hook_result import Decision
from example_handler import ExampleHandler


class TestExampleHandler:
    """Tests for ExampleHandler."""

    def setup_method(self) -> None:
        self.handler = ExampleHandler()

    def test_init(self) -> None:
        assert self.handler.name == "example-project-handler"
        assert self.handler.priority == 50
        assert self.handler.terminal is False

    def test_matches_trigger(self, bash_hook_input: Any) -> None:
        hook_input = bash_hook_input("example-trigger test")
        assert self.handler.matches(hook_input) is True

    def test_no_match_without_trigger(self, bash_hook_input: Any) -> None:
        hook_input = bash_hook_input("git status")
        assert self.handler.matches(hook_input) is False

    def test_handle_returns_advisory(self, bash_hook_input: Any) -> None:
        hook_input = bash_hook_input("example-trigger test")
        result = self.handler.handle(hook_input)
        assert result.decision == Decision.ALLOW
        assert any("EXAMPLE" in ctx for ctx in result.context)

    def test_acceptance_tests_defined(self) -> None:
        tests = self.handler.get_acceptance_tests()
        assert len(tests) >= 1
'''
    (pre_tool_use_dir / "test_example_handler.py").write_text(example_test_content)

    # Update config if project_handlers section is missing
    config_path = project_path / ".claude" / "hooks-daemon.yaml"
    if config_path.exists():
        config_content = config_path.read_text()
        if "project_handlers" not in config_content:
            config_content += (
                "\nproject_handlers:\n  enabled: true\n  path: .claude/project-handlers\n"
            )
            config_path.write_text(config_content)

    print(f"Created project handlers directory: {handlers_dir}")
    print()
    print("Structure:")
    print(f"  {handlers_dir}/")
    print("    __init__.py")
    print("    conftest.py")
    print("    pre_tool_use/")
    print("      __init__.py")
    print("      example_handler.py")
    print("      test_example_handler.py")
    print()
    print("Next steps:")
    print("  1. Edit pre_tool_use/example_handler.py with your handler logic")
    print(
        "  2. Use the hooks-daemon skill to test (Skill tool: skill=hooks-daemon, args=dev-handlers)"
    )
    print(
        "  3. Use the hooks-daemon skill to validate (Skill tool: skill=hooks-daemon, args=dev-handlers)"
    )
    print(
        "  4. Use the hooks-daemon skill to restart (Skill tool: skill=hooks-daemon, args=restart)"
    )

    return 0


def cmd_validate_project_handlers(args: argparse.Namespace) -> int:
    """Validate project handler files.

    Discovers project handlers, attempts to import and instantiate each,
    verifies Handler subclass, checks acceptance tests, and reports conflicts.

    Args:
        args: Command-line arguments

    Returns:
        0 if validation passed, 1 otherwise
    """
    try:
        project_path = get_project_path(getattr(args, "project_root", None))
    except SystemExit:
        return 1

    # Load config to get project_handlers path
    config_path = project_path / ".claude" / "hooks-daemon.yaml"
    try:
        config = Config.load(config_path) if config_path.exists() else Config()
    except Exception as exc:
        # FAIL FAST (Plan 00200 Task 5.5): a bare `except: config = Config()`
        # previously fell back to defaults on ANY config error -- including a
        # malformed hooks-daemon.yaml -- with no indication, so this command
        # could silently validate/test the WRONG project_handlers.path. Still
        # falls back (this diagnostic command must not crash on bad config),
        # but the reason is now visible.
        print(f"⚠️  Could not load {config_path}, using defaults: {exc}", file=sys.stderr)
        config = Config()

    from claude_code_hooks_daemon.utils.repo_relative_path import expand_repo_root_token

    handlers_path = Path(expand_repo_root_token(config.project_handlers.path, project_path))
    if not handlers_path.is_absolute():
        handlers_path = project_path / handlers_path

    if not handlers_path.exists() or not handlers_path.is_dir():
        print(
            f"ERROR: Project handlers directory not found: {handlers_path}",
            file=sys.stderr,
        )
        print("Run 'init-project-handlers' to create it", file=sys.stderr)
        return 1

    # Discover handlers using ProjectHandlerLoader
    from claude_code_hooks_daemon.core.decision_capability import undeliverable_decisions
    from claude_code_hooks_daemon.handlers.project_loader import ProjectHandlerLoader
    from claude_code_hooks_daemon.handlers.registry import EVENT_TYPE_MAPPING

    print(f"Scanning {handlers_path}...")
    print()

    total_handlers = 0
    total_warnings = 0
    total_failures = 0
    handlers_by_event: dict[str, list[str]] = {}

    for dir_name, event_type in EVENT_TYPE_MAPPING.items():
        event_dir = handlers_path / dir_name
        if not event_dir.is_dir():
            continue

        for py_file in sorted(event_dir.glob("*.py")):
            if py_file.name.startswith("_") or py_file.name.startswith("test_"):
                continue

            try:
                handler = ProjectHandlerLoader.load_handler_from_file(py_file)
            except RuntimeError as e:
                print(f"  ERROR: Failed to load {dir_name}/{py_file.name}")
                print(f"    - {e}")
                total_failures += 1
                continue

            total_handlers += 1
            if dir_name not in handlers_by_event:
                handlers_by_event[dir_name] = []
            handlers_by_event[dir_name].append(handler.name)

            print(f"  {dir_name}/{py_file.name} -> {handler.__class__.__name__}")
            print(f"    - Name: {handler.name}")
            print(f"    - Priority: {handler.priority}")
            print(f"    - Terminal: {handler.terminal}")
            print(f"    - Tags: {handler.tags}")

            # Check acceptance tests
            try:
                tests = handler.get_acceptance_tests()
                if not tests:
                    print("    - WARNING: No acceptance tests defined")
                    total_warnings += 1
                else:
                    print(f"    - Acceptance tests: {len(tests)}")
            except Exception as e:
                print(f"    - WARNING: get_acceptance_tests() failed: {e}")
                total_warnings += 1

            # A decision the event cannot deliver is DROPPED on the wire: the
            # handler believes it blocked and nothing blocked. The runtime guard
            # in `to_json` logs it, but only once the handler has shipped and a
            # live event has fired. This is the surface a developer runs WHILE
            # writing the handler, and project handlers are the one population
            # no test in the daemon's own repository can sweep.
            for problem in undeliverable_decisions(type(handler), event_type.value):
                print(f"    - WARNING: {problem}")
                total_warnings += 1

            print("    - Status: OK")
            print()

    if total_handlers == 0:
        print("No project handlers found")
        print(f"Add handler .py files to event-type subdirectories in {handlers_path}")
        return 1 if total_failures > 0 else 0

    # Summary
    print(f"Validation: {total_handlers} handler(s) loaded successfully")
    if total_warnings > 0:
        print(f"Warnings: {total_warnings}")
    if total_failures > 0:
        print(f"Failures: {total_failures} handler(s) failed to load")

    for event_name, handler_names in handlers_by_event.items():
        print(f"  {event_name}: {len(handler_names)} handler(s)")

    return 1 if total_failures > 0 else 0


def cmd_test_project_handlers(args: argparse.Namespace) -> int:
    """Run project handler tests using pytest.

    Runs pytest on the project-handlers directory using --import-mode=importlib
    to allow co-located test files to import handler modules.

    Args:
        args: Command-line arguments with optional verbose flag

    Returns:
        pytest exit code (0 for success, non-zero for failure)
    """
    try:
        project_path = get_project_path(getattr(args, "project_root", None))
    except SystemExit:
        return 1

    # Load config to get project_handlers path
    config_path = project_path / ".claude" / "hooks-daemon.yaml"
    try:
        config = Config.load(config_path) if config_path.exists() else Config()
    except Exception as exc:
        # FAIL FAST (Plan 00200 Task 5.5): a bare `except: config = Config()`
        # previously fell back to defaults on ANY config error -- including a
        # malformed hooks-daemon.yaml -- with no indication, so this command
        # could silently validate/test the WRONG project_handlers.path. Still
        # falls back (this diagnostic command must not crash on bad config),
        # but the reason is now visible.
        print(f"⚠️  Could not load {config_path}, using defaults: {exc}", file=sys.stderr)
        config = Config()

    from claude_code_hooks_daemon.utils.repo_relative_path import expand_repo_root_token

    handlers_path = Path(expand_repo_root_token(config.project_handlers.path, project_path))
    if not handlers_path.is_absolute():
        handlers_path = project_path / handlers_path

    if not handlers_path.exists() or not handlers_path.is_dir():
        print(
            f"ERROR: Project handlers directory not found: {handlers_path}",
            file=sys.stderr,
        )
        print("Run 'init-project-handlers' to create it", file=sys.stderr)
        return 1

    # FAIL FAST: pytest is a dev-only extra, so no client install has it.
    # Without this check the user gets a bare "No module named pytest" naming an
    # opaque fingerprint-keyed venv path, with no hint that the fix is to
    # install it into THAT venv.
    if importlib.util.find_spec(_PYTEST_MODULE) is None:
        print(
            f"ERROR: {_PYTEST_MODULE} is not installed in the daemon virtualenv.",
            file=sys.stderr,
        )
        print(
            f"       {_PYTEST_MODULE} ships as a dev-only extra, so a normal "
            f"install does not include it.",
            file=sys.stderr,
        )
        print("", file=sys.stderr)
        print("Install it into the daemon virtualenv, then re-run:", file=sys.stderr)
        print(f"  {sys.executable} -m pip install {_PYTEST_MODULE}", file=sys.stderr)
        return 1

    # Build pytest command using current Python interpreter
    # CI runs the bare `pytest` entry-point script, which does NOT put the
    # working directory on sys.path (`python -m pytest` does), so the two see
    # different import failures (N260). Run the venv's script when it exists.
    pytest_script = Path(sys.executable).parent / _PYTEST_MODULE
    pytest_launch = [str(pytest_script)] if pytest_script.is_file() else ["-m", _PYTEST_MODULE]
    cmd = [
        sys.executable,
        *pytest_launch,
        str(handlers_path),
        "--import-mode=importlib",
        # `pyproject.toml`'s `addopts` force-loads the daemon's own whole-suite
        # refusal plugin (`full_qa_gate.py`) into every pytest invocation that
        # picks up this config, including this one. That plugin anchors its
        # test-file count on the conftest.py that imported it; project
        # handlers have none, so it falls back to the plugin's OWN directory
        # (which holds zero test files) and refuses the run outright --
        # zero tests collected, not a suite that ran and passed. This suite is
        # a small, self-contained tree the daemon does not track for the
        # whole-suite-lock rule at all, so the plugin is explicitly unloaded
        # for this one invocation rather than for the project's real tests.
        "-p",
        f"no:{_FULL_QA_GATE_PLUGIN}",
    ]

    if getattr(args, "verbose", False):
        cmd.append("-v")

    print(f"Running project handler tests in {handlers_path}...")
    print()

    try:
        result = subprocess.run(  # nosec B603 - pytest with project handler path only
            cmd,
            cwd=str(project_path),
            capture_output=True,
            text=True,
            timeout=Timeout.QA_LONG_TIMEOUT,
        )

        # Print output
        if result.stdout:
            print(result.stdout)
        if result.stderr:
            print(result.stderr, file=sys.stderr)

        return result.returncode

    except subprocess.TimeoutExpired:
        print(
            f"ERROR: Test execution timed out after {Timeout.QA_LONG_TIMEOUT} seconds",
            file=sys.stderr,
        )
        return 1


_MARKDOWN_EXTENSIONS: tuple[str, ...] = (".md", ".markdown")


def _is_nested_git_repo_root(directory: Path) -> bool:
    """Whether ``directory`` is itself a git repository root.

    A normal checkout has a ``.git`` DIRECTORY; a worktree has a ``.git``
    FILE instead (pointing at the main checkout's worktree metadata under
    ``.git/worktrees/``). Either marks ``directory`` as a repository
    boundary the walk must not cross.
    """
    git_marker = directory / ".git"
    return git_marker.is_dir() or git_marker.is_file()


def _enclosing_project_root(start: Path) -> Path:
    """The nearest enclosing directory holding a daemon config, else ``start``.

    ``daemon.exclude_paths`` are declared RELATIVE TO A PROJECT ROOT, so they
    can only be applied against one. Reading the config at the walk root works
    for ``format-markdown .`` and silently applies NO exclusions for
    ``format-markdown <subdir>`` — a filter that quietly matches nothing, which
    is the shape of the defect Plan 00429 exists to fix, reintroduced one level
    down.

    Walking UP is also what makes an arbitrary target correct rather than
    merely tolerated: pointing this command at another project uses THAT
    project's declaration, not the caller's. The sibling docs-qa and plan-qa
    CLIs resolve a project root before loading config for the same reason.
    """
    for directory in (start, *start.parents):
        if (directory / ".claude" / "hooks-daemon.yaml").is_file():
            return directory
    return start


def _iter_markdown_candidates(
    root: Path, exclude_paths: Sequence[str] | None, project_root: Path
) -> Iterator[Path]:
    """Yield markdown files below ``root``, in directory-walk order.

    Three independent filters apply here, and only to this directory WALK —
    a file the caller names directly bypasses all three (see
    ``cmd_format_markdown``'s own gitignore refusal for that case instead):

    - Any directory below ``root`` that is itself a git repository is
      pruned, so nothing inside it is ever visited. The walk root's OWN
      repository is deliberately not checked here — only a NESTED one is a
      boundary, so ``format-markdown .`` on an ordinary project is
      unchanged.
    - ``daemon.exclude_paths`` is honoured per file, the same mechanism the
      docs-qa and plan-qa CLIs already use via ``is_path_excluded``. Patterns
      resolve against ``project_root``, NOT against ``root`` — they are
      declared relative to the project, so a walk root below it must still
      match them (see ``_enclosing_project_root``).
    - Plan 00468 P3 / Plan 00466 N9's class: a path git does not consider
      part of the project (untracked, matched by a ``.gitignore`` rule) is
      excluded too. A nested git repo protects a vendored dependency with
      its OWN checkout (the filter above), but a Claude Code plugin's cache
      or marketplace snapshot under ``.claude/ccy/plugins/`` has no ``.git``
      of its own — nothing else here would ever notice it is not this
      project's content. See :func:`utils.git_repo.git_visible_paths` for
      the single git call this costs and its not-a-repository fallback.
    - A path matching a protected glob (Plan 00412) is excluded
      unconditionally, via :func:`utils.git_repo.project_path_is_protected`
      -- even when ``project_root`` is not a git repository and the filter
      above is inert, so ``format-markdown`` never rewrites (or reports a
      would-reformat finding for) a protected file's content.
    - Claude Code's config dir, when it sits in the project, is pruned
      (Plan 00468 P3): it may be tracked, or the project may not be a git
      repository, so git visibility alone does not keep it out.
    """
    from claude_code_hooks_daemon.utils.path_exclusion import is_path_excluded

    project_root_str = str(project_root)
    config_dir = claude_config_dir()
    git_visible = git_visible_paths(project_root)
    descend_roots = None if git_visible is None else git_visible_ancestor_dirs(git_visible)
    for dirpath, dirnames, filenames in os.walk(root):
        current = Path(dirpath)
        kept_dirnames = []
        for name in sorted(dirnames):
            child = current / name
            if _is_nested_git_repo_root(child):
                continue
            if is_in_claude_config_dir(child, project_root, config_dir=config_dir):
                continue
            if descend_roots is not None and not _rel_is_git_visible(
                child, project_root, descend_roots
            ):
                continue
            kept_dirnames.append(name)
        dirnames[:] = kept_dirnames
        for filename in sorted(filenames):
            candidate = current / filename
            if not candidate.name.lower().endswith(_MARKDOWN_EXTENSIONS):
                continue
            if not candidate.is_file():
                # os.walk lists a dangling symlink among filenames; is_file()
                # follows symlinks and reports False for a broken one, so
                # this skips it rather than handing it to read_text() to fail.
                continue
            if is_path_excluded(str(candidate), exclude_paths, project_root=project_root_str):
                continue
            if is_in_claude_config_dir(candidate, project_root, config_dir=config_dir):
                continue
            if git_visible is not None and not _rel_is_git_visible(
                candidate, project_root, git_visible
            ):
                continue
            try:
                candidate_rel = path_relative_to(candidate, project_root).as_posix()
            except ValueError:
                # Should not occur (see `_rel_is_git_visible`'s docstring):
                # fall back to the candidate's own string form so the
                # protected check below still has something to judge.
                logger.debug(
                    "_iter_markdown_candidates: %s is not under project_root %s; "
                    "using its raw string form for the protected-path check",
                    candidate,
                    project_root,
                )
                candidate_rel = str(candidate)
            if project_path_is_protected(candidate_rel):
                continue
            yield candidate


def _rel_is_git_visible(path: Path, project_root: Path, visible: frozenset[str]) -> bool:
    """Whether ``path``, expressed relative to ``project_root``, is in ``visible``.

    ``visible`` is either :func:`utils.git_repo.git_visible_paths`'s own
    result (file membership) or :func:`utils.git_repo.git_visible_ancestor_dirs`'
    output (directory-descent membership) — both are keyed the same way, by
    the POSIX-relative path from ``project_root``. A ``path`` outside
    ``project_root`` entirely (which should not occur: every caller derives
    both from the same walk) is treated as not visible rather than raising.
    """
    try:
        rel = path_relative_to(path, project_root).as_posix()
    except ValueError:
        return False
    return rel in visible


def _gitignored_message(path: Path) -> str:
    """The refusal text `cmd_format_markdown` prints for a gitignored target."""
    return (
        f"ERROR: {path} is gitignored -- format-markdown will not rewrite content "
        "outside the project (Plan 00468 P3)"
    )


def _is_gitignored(path: Path, project_root: Path) -> bool:
    """Whether ``git`` ignores ``path`` (Plan 00468 P3).

    Used to refuse an EXPLICITLY named target (file or directory) before
    any walk begins — ``_iter_markdown_candidates``'s per-candidate filter
    only ever prunes a walk, and a file or directory the caller names
    directly bypasses every walk filter by design (the same "explicit
    consent" convention ``daemon.exclude_paths`` already follows there).

    ``False`` when ``project_root`` is not a git repository, or
    ``check-ignore`` cannot answer: the outside-a-repo fallback
    :func:`utils.git_repo.git_visible_paths` already documents this same
    choice — nothing is refused when there is no git truth to refuse it by.
    """
    result = run_git(project_root, "check-ignore", "-q", str(path))
    return result.returncode == 0


def _format_single_markdown_file(path: Path, check: bool) -> tuple[bool, bool]:
    """Format a single markdown file via mdformat + mdformat-gfm.

    Args:
        path: Markdown file to format.
        check: If True, do not write changes. Only detect whether the file
            would change.

    Returns:
        Tuple of (changed, error) booleans. ``changed`` is True when the
        file would be (or was) rewritten. ``error`` is True when mdformat
        raised an exception, or the file holds merge-conflict markers.
    """
    try:
        before = path.read_text(encoding="utf-8")
        formatted = format_markdown_document(before)
    except Exception as exc:
        # FAIL SAFE: Surface the failure but do not crash the whole run
        # when processing a directory of many files. A file holding conflict
        # markers lands here too, and is left untouched.
        print(f"ERROR: {path}: {exc}", file=sys.stderr)
        return False, True

    if formatted == before:
        return False, False

    if not check:
        path.write_text(formatted, encoding="utf-8")
    return True, False


def _is_project_journal_file(path: Path, project_root: Path) -> bool:
    """Whether ``path`` is a plan journal file, judged inside the project only.

    A journal entry is append-only and immutable once committed, so a rewrite
    would leave a file its own commit gate refuses (Plan 00594 class 9). When
    ``project_root`` is a real project (it holds a daemon config), only the
    part of the path below it is judged, so a project that itself lives under
    a folder named like a journal directory is still formatted. Without one,
    the whole path is judged.
    """
    from claude_code_hooks_daemon.plan_qa.paths import is_journal_file

    if not (project_root / ".claude" / "hooks-daemon.yaml").is_file():
        return is_journal_file(path)
    root_prefix = f"{project_root.resolve()}{os.sep}"
    resolved = str(path.resolve())
    if not resolved.startswith(root_prefix):
        return is_journal_file(path)
    return is_journal_file(Path(resolved[len(root_prefix) :]))


def cmd_format_markdown(args: argparse.Namespace) -> int:
    """Format markdown files via mdformat + mdformat-gfm.

    Accepts either a single ``.md``/``.markdown`` file or a directory to
    recurse into. ``--check`` runs in check mode and returns non-zero if
    any file would be rewritten (without actually touching the file).

    Args:
        args: Parsed CLI arguments with ``path`` (Path) and ``check`` (bool).

    Returns:
        0 when no changes needed (or all changes applied successfully),
        1 when the path is invalid or any file would change in check mode
        or any file failed to format.
    """
    path: Path = args.path
    check: bool = args.check

    if not path.exists():
        print(f"ERROR: Path does not exist: {path}", file=sys.stderr)
        return 1

    # Plan 00468 P3: an EXPLICITLY named target -- file or directory -- that
    # git ignores is refused outright, before any walk or single-file write.
    # `_iter_markdown_candidates`'s filtering only ever prunes a WALK; a
    # target the caller names directly bypasses every walk filter by design
    # (see that function's own docstring), so this is the one place that
    # question is asked for the target itself. `_enclosing_project_root`
    # expects a DIRECTORY to start climbing from -- `path` is only guaranteed
    # to be one once the `path.is_file()` branch below has ruled the other
    # case out, so a file target climbs from its PARENT instead (mirrors
    # `GitRepo.resolve_for`'s own file-vs-directory normalisation).
    project_root = _enclosing_project_root(path if path.is_dir() else path.parent)
    if _is_gitignored(path, project_root):
        print(_gitignored_message(path), file=sys.stderr)
        return 1

    if path.is_file():
        if not path.name.lower().endswith(_MARKDOWN_EXTENSIONS):
            print(f"ERROR: {path} is not a markdown file", file=sys.stderr)
            return 1
        if _is_project_journal_file(path, project_root):
            print(f"Skipped (plan journal entry, never reformatted): {path}")
            return 0
        changed, errored = _format_single_markdown_file(path, check)
        if errored:
            return 1
        if check and changed:
            print(f"Would reformat: {path}")
            return 1
        if changed:
            print(f"Reformatted: {path}")
        return 0

    # Directory mode: recurse and process every markdown file, skipping any
    # nested git repository below `path`, anything `daemon.exclude_paths`
    # excludes (Plan 00429), and anything git does not consider part of the
    # project (Plan 00468 P3) -- neither filter applies to a file the caller
    # names directly, handled in the branch above.
    from claude_code_hooks_daemon.config.models import Config

    config = Config.load_or_default(Config.project_config_path(project_root))
    exclude_paths = config.daemon.exclude_paths

    any_changed = False
    any_errored = False
    for candidate in _iter_markdown_candidates(path, exclude_paths, project_root):
        if _is_project_journal_file(candidate, project_root):
            continue
        changed, errored = _format_single_markdown_file(candidate, check)
        if errored:
            any_errored = True
            continue
        if changed:
            any_changed = True
            if check:
                print(f"Would reformat: {candidate}")
            else:
                print(f"Reformatted: {candidate}")

    if any_errored:
        return 1
    if check and any_changed:
        return 1
    return 0


def cmd_secret_meta(args: argparse.Namespace) -> int:
    """Report presence and safe metadata for a protected file — NEVER content.

    Plan 00272: the one sanctioned way to inspect a protected file. Emits
    JSON with existence, bucketed size, mtime, permissions (plus a hygiene
    hint when group/world-readable) and a keyed HMAC digest. Exact size and
    plain sha256 appear only when the ``secret_file_guard`` handler's
    ``allow_plain_hash`` config option is true IN THE CONFIG OF THE PROJECT
    THAT CONTAINS THE FILE. A ``--project-root`` elsewhere never grants it:
    that root's config is not the file owner's decision.

    Returns:
        0 always (a missing file is a valid answer: ``exists: false``).
    """
    from claude_code_hooks_daemon.constants import HandlerID
    from claude_code_hooks_daemon.daemon.validation import load_config_safe
    from claude_code_hooks_daemon.utils.secret_meta import KEY_FILE_NAME, protected_file_metadata

    # An explicit --project-root is trusted as-is (same precedent as plan-qa):
    # the helper needs only a config file and an untracked dir, not a full
    # ProjectContext initialisation.
    override = getattr(args, "project_root", None)
    project_root = Path(override) if override else Path(get_project_path(None))
    config = load_config_safe(project_root) or {}
    guard_options = handler_options(
        config.get("handlers", {})
        .get("pre_tool_use", {})
        .get(HandlerID.SECRET_FILE_GUARD.config_key)
    )
    allow_plain_hash = bool(guard_options.get("allow_plain_hash", False))
    # The grant is the decision of the project that OWNS the file. Both sides are
    # resolved so a symlink under a granting root is placed where it points.
    if allow_plain_hash and not path_is_relative_to(
        Path(args.path).resolve(), project_root.resolve()
    ):
        allow_plain_hash = False

    key_path = _daemon_untracked_dir(project_root) / KEY_FILE_NAME
    meta = protected_file_metadata(
        Path(args.path), key_path=key_path, allow_plain_hash=allow_plain_hash
    )
    print(json.dumps(meta, indent=2))
    return 0


def cmd_issue_validity(args: argparse.Namespace) -> int:
    """Check whether a GitHub issue may be worked on; optionally claim it.

    Plan 00490: deterministic code answers the assignee and author questions so
    no agent turn is spent on GitHub lookups. ``--claim`` assigns an unassigned
    issue to the signed-in account (never a blocked or unreadable one);
    ``--list-eligible`` prints the open issues by approved authors.

    Returns:
        0 valid, 1 blocked, 2 fixable and not fixed, 3 unknown, 4 usage/config.
    """
    from claude_code_hooks_daemon.daemon.issue_validity_cli import (
        EXIT_USAGE,
        load_approved_authors,
        run_issue_validity,
    )
    from claude_code_hooks_daemon.utils.github_issue_validity import (
        IssueValidityService,
        make_gh_runner,
    )

    project_root = Path(getattr(args, "project_root", None) or get_project_path(None))
    try:
        approved = load_approved_authors(project_root)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    workable_cache: Path | None = None
    if args.list_eligible or args.park:
        # The Stop gate reads this file instead of calling GitHub (Plan 00470 Phase 7).
        from claude_code_hooks_daemon.daemon.work_queue_cli import untracked_dir_for
        from claude_code_hooks_daemon.utils.workable_issues import WORKABLE_ISSUES_FILENAME

        try:
            workable_cache = untracked_dir_for(project_root) / WORKABLE_ISSUES_FILENAME
        except RuntimeError as exc:
            print(f"warning: no workable-issues cache will be written: {exc}", file=sys.stderr)
    return run_issue_validity(
        number=args.number,
        claim=args.claim,
        as_json=args.json,
        list_eligible=args.list_eligible,
        approved=approved,
        service=IssueValidityService(make_gh_runner(cwd=project_root)),
        stdout=sys.stdout,
        stderr=sys.stderr,
        workable_cache=workable_cache,
        park=args.park,
    )


def cmd_team_seat(args: argparse.Namespace) -> int:
    """Print this session's resolved teamchat roles (Plan 00631); read-only.

    Returns:
        0 resolved or absent, 3 unresolved, 4 configuration error.
    """
    from claude_code_hooks_daemon.daemon.team_seat_cli import main as team_seat_main

    project_root = Path(getattr(args, "project_root", None) or get_project_path(None))
    return team_seat_main(
        project_root=project_root,
        environ=os.environ,
        as_json=args.json,
        stdout=sys.stdout,
        stderr=sys.stderr,
    )


def cmd_project_census(args: argparse.Namespace) -> int:
    """Print the daemon installs under the locally declared roots (Plan 00646); read-only.

    Returns:
        0 complete, 2 bad ``--output``, 3 a project skipped or unreadable, 4 invalid config.
    """
    from claude_code_hooks_daemon.daemon.project_census_cli import main as project_census_main

    project_root = Path(getattr(args, "project_root", None) or get_project_path(None))
    return project_census_main(
        project_root=project_root,
        environ=os.environ,
        as_json=args.json,
        output=args.output,
        stdout=sys.stdout,
        stderr=sys.stderr,
    )


def _loaded_handler_keys(
    args: argparse.Namespace, project_root: Path, event_config_key: str
) -> set[str]:
    """Config keys of the enabled handlers this project loads for one event.

    The set ``defences`` prints ``--only`` commands from: the same generator, so
    bundled, project and plugin handlers all count.

    Raises:
        ProbeInputError: The project has no config to read them from.
    """
    from claude_code_hooks_daemon.daemon.hook_probe import ProbeInputError

    config_path = project_root / ".claude" / "hooks-daemon.yaml"
    if not config_path.exists():
        raise ProbeInputError(f"no configuration at {config_path} to find handlers in")
    config = Config.load(config_path)
    _init_project_context_for_cli(args)
    # The docs generator names a project handler by its class and files it under
    # "project", so project handlers are added by the key the chain matches on.
    keys = {
        info[1]
        for info in _build_docs_generator(config, project_root).active_handlers()
        if info[2] == event_config_key
    }
    keys.update(
        handler.config_key
        for event_type, handler in _discover_project_handlers(config, project_root)
        if event_type.name.lower() == event_config_key
    )
    return keys


def cmd_exceptions(args: argparse.Namespace) -> int:
    """List every exception to a guard with the reason it carries (Plan 00484 G12).

    Reads the project's raw ``.claude/hooks-daemon.yaml`` (a reason is dropped
    when the config loads, so the loaded ``Config`` cannot show it), the
    ``MUST_EXCEED_*_BECAUSE`` hatches in tracked files, and the QA exception
    files. An entry with nowhere to write a reason shows ``(no reason)``.

    Returns:
        0 on success; 1 when the config is missing or unreadable, or the tracked
        files cannot be listed.
    """
    import yaml

    from claude_code_hooks_daemon.config.exceptions_listing import (
        collect_config_exceptions,
        collect_in_file_hatches,
        collect_qa_exception_files,
    )
    from claude_code_hooks_daemon.utils.git_repo import run_git

    # The raw file is read, so a config that fails validation can still be listed
    # (the listing is how an unreasoned exception in it gets found).
    override = getattr(args, "project_root", None)
    project_path = Path(override).resolve() if override else Path(get_project_path(None))
    config_path = project_path / ".claude" / "hooks-daemon.yaml"
    if not config_path.exists():
        print(f"No configuration file found at: {config_path}", file=sys.stderr)
        return 1
    try:
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        print(f"ERROR: cannot read {config_path}: {exc}", file=sys.stderr)
        return 1
    tracked = run_git(project_path, "ls-files", "-z")
    if tracked.returncode != 0:
        print(
            f"ERROR: cannot list tracked files in {project_path}: {tracked.stderr.strip()}",
            file=sys.stderr,
        )
        return 1

    records = [
        *collect_config_exceptions(raw),
        *collect_in_file_hatches(project_path, [Path(p) for p in tracked.stdout.split("\0") if p]),
        *collect_qa_exception_files(project_path),
    ]
    if args.json:
        print(json.dumps([record.as_dict() for record in records], indent=2))
    else:
        for record in records:
            reason = record.reason if record.reason is not None else "(no reason)"
            print(f"{record.source}\t{record.location}\t{record.value}\t{reason}")
    return 0


def cmd_probe(args: argparse.Namespace) -> int:
    """Send one hand-built payload through the project's hook entry point, marked.

    Plan 00466 N12: a probe piped into ``.claude/hooks/<event>`` by hand is
    recorded in ``verdicts.jsonl`` as a real agent's traffic unless it carries
    ``synthetic_source``. This verb sets it (``manual-probe``) unless the
    payload already names its own producer, then prints the verdict. ``--as``
    names the thread the probe stands for (main by default), so MAIN- and
    SUB-scoped handlers judge it too.

    Returns:
        0 when the daemon answered, whatever it decided; 1 when it gave no
        verdict (not reached, event rejected, answer not JSON, timed out);
        2 when the payload or event was wrong and nothing was sent.
    """
    from claude_code_hooks_daemon.daemon.hook_probe import (
        PROBE_TIMEOUT_SECONDS,
        ProbeInputError,
        build_probe_event,
        dispatch_probe,
        entry_point_for,
        probe_session_id,
        render_verdict,
        resolve_probe_event,
    )
    from claude_code_hooks_daemon.daemon.synthetic_traffic import ProbeThread

    override = getattr(args, "project_root", None)
    project_root = Path(override) if override else Path(get_project_path(None))
    try:
        raw = args.json if args.json is not None else Path(args.file).read_text(encoding="utf-8")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ProbeInputError(f"the payload is not valid JSON: {exc}") from exc
        event = resolve_probe_event(args.event)
        asked = getattr(args, "probe_as", None)
        hook_event = build_probe_event(
            payload,
            event=event,
            project_root=project_root,
            session_id=probe_session_id(),
            probe_as=ProbeThread(asked) if asked else None,
            only=getattr(args, "only", None),
            known_handlers=lambda: _loaded_handler_keys(args, project_root, event.config_key),
        )
        entry_point = entry_point_for(project_root, event)
    except (ProbeInputError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    try:
        outcome = dispatch_probe(entry_point, hook_event, project_root=project_root)
    except subprocess.TimeoutExpired:
        print(
            f"ERROR: {entry_point} did not answer within {PROBE_TIMEOUT_SECONDS}s",
            file=sys.stderr,
        )
        return 1
    code, text = render_verdict(
        event=event, entry_point=entry_point, hook_event=hook_event, outcome=outcome
    )
    print(text, file=sys.stdout if code == 0 else sys.stderr)
    return code


def cmd_contract_status(
    args: argparse.Namespace,
    fetch: "Callable[[str], bytes] | None" = None,
) -> int:
    """Compare upstream hooks.md with the vendored contract's recorded hash.

    Plan 00327 Task 3.2: steps 1-2 of ``docs/guides/HOOK-CONTRACT-REFRESH.md``
    (raw fetch + sha256 comparison) as one command. The verdict is the exit
    code; the extraction steps that follow a CHANGED verdict remain manual
    by design.

    Returns:
        0 unchanged, 1 changed, 2 when META.json or the fetch is unusable.
    """
    from claude_code_hooks_daemon.daemon.contract_status import (
        DEFAULT_FETCH,
        DEFAULT_META_PATH,
        EXIT_CHANGED,
        EXIT_ERROR,
        EXIT_UNCHANGED,
        ContractStatusError,
        compare_contract,
        render_status,
    )

    meta_override = getattr(args, "meta", None)
    meta_path = Path(meta_override) if meta_override else DEFAULT_META_PATH
    save_override = getattr(args, "save", None)
    save_to = Path(save_override) if save_override else None
    try:
        status = compare_contract(meta_path, fetch or DEFAULT_FETCH, save_to=save_to)
    except ContractStatusError as exc:
        print(f"contract-status: {exc}", file=sys.stderr)
        return EXIT_ERROR
    print(render_status(status))
    return EXIT_CHANGED if status.changed else EXIT_UNCHANGED


def cmd_record_config_optimisation_run(args: argparse.Namespace) -> int:
    """Record that the config-optimisation review ran (Plan 00308).

    Writes the daemon version + timestamp to the same untracked state
    directory ``version_check`` caches in, so the
    ``config_optimisation_reminder`` SessionStart handler can compare a
    project's next-session installed version against it and remind the
    agent when they drift. The ``hooks-daemon`` skill's ``optimise``
    subcommand calls this at the end of every run (report-only or apply) —
    it is the one thing that step needs
    to do beyond editing the config, and belongs in the CLI rather than a
    bare file write from the skill's bash prelude so the state schema has a
    single source of truth.

    Returns:
        0 always — a failure to persist state degrades to "reminder still
        fires next session", never to an error the skill has to handle.
    """
    from claude_code_hooks_daemon.config_optimisation.state import STATE_FILE_NAME, record_run
    from claude_code_hooks_daemon.version import __version__

    override = getattr(args, "project_root", None)
    project_root = Path(override) if override else Path(get_project_path(None))
    state_path = _daemon_untracked_dir(project_root) / STATE_FILE_NAME
    record_run(state_path, version=__version__)
    print(f"Recorded config-optimisation run at v{__version__} ({state_path})")
    return 0


def cmd_optimise_checklist(args: argparse.Namespace) -> int:
    """Print the registry-derived config-optimisation checklist (Plan 00330).

    The ``optimise`` skill step runs this verb and reads its output instead of
    carrying a handler list of its own: the checklist is a derivation over
    the live registry, each handler's relevance verdict for THIS project, and
    the computed report areas, so it cannot omit a handler because nothing
    lists them.

    Returns:
        0 on a rendered report (a shortfall is a finding, not an error);
        2 when the config cannot be read.
    """
    from claude_code_hooks_daemon.config.loader import ConfigLoader
    from claude_code_hooks_daemon.config.models import TeamSeatConfig
    from claude_code_hooks_daemon.config_optimisation.checklist import (
        build_checklist,
        optional_suggestions,
        render_report,
        report_as_json,
    )
    from claude_code_hooks_daemon.config_optimisation.claudemd_excludes import (
        git_worktree_paths,
        suggest_claudemd_excludes,
    )
    from claude_code_hooks_daemon.core.relevance import RelevanceContext
    from claude_code_hooks_daemon.utils.teamchat_seat import teams_declared

    override = getattr(args, "project_root", None)
    project_root = Path(override) if override else Path(get_project_path(None))
    config_override = getattr(args, "config", None)
    config_path = (
        Path(config_override) if config_override else project_root / ".claude" / "hooks-daemon.yaml"
    )
    if not config_path.is_file():
        print(f"ERROR: config not found at {config_path}", file=sys.stderr)
        return 2

    # Handler constructors may consult ProjectContext (npm_command probes
    # package.json through it), so it must be live before the registry walk.
    if not ProjectContext.is_initialized():
        ProjectContext.initialize(config_path)

    config_dict = ConfigLoader.load(config_path)
    daemon_section = config_dict.get("daemon")
    declared = daemon_section.get("languages") if isinstance(daemon_section, dict) else None
    team_seat_section = config_dict.get("team_seat")
    team_seat = TeamSeatConfig.model_validate(
        team_seat_section if isinstance(team_seat_section, dict) else {}
    )
    context = RelevanceContext.probe(
        project_root,
        declared_languages=declared if isinstance(declared, list) else None,
        teams_declared=teams_declared(team_seat),
    )
    items = build_checklist(config_dict, context)

    if getattr(args, "format", "text") == "json":
        print(json.dumps(report_as_json(items), indent=2))
    else:
        suggestions = optional_suggestions(config_dict) + suggest_claudemd_excludes(
            project_root, git_worktree_paths(project_root)
        )
        print(render_report(items, suggestions), end="")
    return 0


def cmd_transport_probe(args: argparse.Namespace) -> int:
    """Report Plan 00290 transport rung availability (read-only, cheap).

    Resolves the effective relay binary path from the project's
    ``daemon.transport`` config (override or the ``{untracked}/bin/hooks-relay``
    default) and reports whether it is present/executable/digest-verified,
    whether ``nc`` on ``PATH`` is Unix-socket-capable, and whether the
    daemon's per-event socket dir currently exists. See
    ``CLAUDE/Plan/00290-rust-socket-relay-forwarder/DESIGN-socket-relay.md``
    §6.3.

    Returns:
        0 always — this is a report, not a pass/fail gate.
    """
    from claude_code_hooks_daemon.daemon.paths import get_untracked_dir
    from claude_code_hooks_daemon.daemon.validation import load_config_safe
    from claude_code_hooks_daemon.install.transport_probe import (
        probe_transport,
        render_table,
    )

    override = getattr(args, "project_root", None)
    project_root = Path(override) if override else Path(get_project_path(None))
    config = load_config_safe(project_root) or {}
    transport_config = (config.get("daemon", {}) or {}).get("transport", {}) or {}
    override_binary = transport_config.get("relay_binary")
    relay_binary = (
        Path(override_binary)
        if override_binary
        # Plan 00290 F3 fix: NOT get_event_socket_dir(...).parent — that dir
        # can now resolve to an AF_UNIX-overflow fallback root (e.g. under
        # /run/user/{uid}), which is unrelated to where the relay binary
        # actually lives (get_untracked_dir is independent of that decision).
        else get_untracked_dir(project_root) / "bin" / "hooks-relay"
    )

    result = probe_transport(project_root=project_root, relay_binary=relay_binary)
    if getattr(args, "json", False):
        print(json.dumps(result.as_dict()))
    else:
        print(render_table(result))
    return 0


def cmd_transport(args: argparse.Namespace) -> int:
    """``transport on|off|status`` — the safe relay toggle (Plan 00294).

    ``on``/``off`` perform config flip -> forwarder regeneration -> daemon
    restart -> real-context verification as ONE operation, auto-reverting the
    previous state end-to-end when verification fails. ``status`` reports the
    current rung, listener count, relay binary facts and the last toggle's
    verification result.

    Returns:
        0 on a verified toggle, a clean no-op, or a status report; 1 when
        verification failed (even though the auto-revert restored the prior
        state) or a toggle precondition was not met.
    """
    from claude_code_hooks_daemon.install.transport_toggle import (
        TransportToggleError,
        render_status,
        run_toggle,
        status_snapshot,
    )

    override = getattr(args, "project_root", None)
    project_root = Path(override).resolve() if override else Path(get_project_path(None))

    if args.action == "status":
        snapshot = status_snapshot(project_root)
        if getattr(args, "json", False):
            print(json.dumps(snapshot, indent=2))
        else:
            print(render_status(snapshot))
        return 0

    enable = args.action == "on"
    try:
        outcome = run_toggle(project_root, enable=enable)
    except TransportToggleError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if outcome.provisioned_route is not None:
        # A binary written by this toggle is a change whatever else happened
        # (Plan 00474 N525), so it is named before any verdict.
        print(
            f"transport {outcome.action}: relay binary provisioned via "
            f"{outcome.provisioned_route} at {outcome.provisioned_binary}"
        )

    if outcome.verified is False:
        # Failure first: a pre-flip refusal (e.g. relay provisioning) also
        # carries changed=False, and must never read as a clean no-op.
        print(f"transport {outcome.action}: VERIFICATION FAILED", file=sys.stderr)
        for failure in outcome.failures:
            print(f"  - {failure}", file=sys.stderr)
        if outcome.reverted:
            if outcome.revert_verified:
                print(
                    "AUTO-REVERTED to the previous transport state (revert verified)",
                    file=sys.stderr,
                )
            else:
                print(
                    "AUTO-REVERT attempted but its verification FAILED — inspect the "
                    "daemon and forwarders before relying on any hook transport",
                    file=sys.stderr,
                )
        elif outcome.reconciled:
            # changed=False here means the CONFIG did not move, but drifted
            # forwarders WERE regenerated — claiming nothing was touched would
            # send the reader looking in the wrong place (Plan 00383). No
            # revert is offered on purpose: the only state to restore would be
            # the drift this pass repaired.
            print(
                "The config was not changed, but drifted forwarders were regenerated and "
                "left in place — they are NOT reverted, because the only prior state to "
                "restore is the drift itself. Inspect the daemon and the deployed "
                "forwarders before relying on any hook transport",
                file=sys.stderr,
            )
        elif outcome.provisioned_route is not None:
            print(
                "The config and forwarders were not changed; the relay binary provisioned "
                "above is left in place, because it is what the config asks for. Inspect "
                "it and the daemon before relying on the relay transport",
                file=sys.stderr,
            )
        elif not outcome.changed:
            print(
                "No state was changed — the toggle refused before flipping anything",
                file=sys.stderr,
            )
        return 1
    if not outcome.changed:
        state = "enabled" if enable else "disabled"
        if outcome.reconciled:
            # "nothing to do" must never be printed when something WAS done:
            # the config held, but the deployed forwarders disagreed with it
            # and were brought back into line (Plan 00383).
            print(
                f"transport {outcome.action}: relay already {state} in config, but the "
                "deployed forwarders had drifted — regenerated, daemon restarted, verified"
            )
            return 0
        if outcome.provisioned_route is not None:
            print(
                f"transport {outcome.action}: relay already {state} in config and the "
                "forwarders were current — the provisioned relay rung verified"
            )
            return 0
        print(f"transport {outcome.action}: relay already {state} — nothing to do")
        return 0
    print(
        f"transport {outcome.action}: flipped, forwarders regenerated, daemon restarted, verified"
    )
    return 0


def cmd_reconcile_settings(args: argparse.Namespace) -> int:
    """Reconcile a settings.json's hook registrations against the SSoT.

    Adds every MISSING wired hook registration (derived from
    ``wired_event_metas()``) to ``path`` while preserving everything else. A
    missing file is created with the full wired set. This is the single
    SSoT-derived generator/merger shared by the install/upgrade shell scripts
    (replacing the drift-prone hardcoded fallback) and available to users on
    demand. ``--check`` reports drift without writing (exit 1 if incomplete).

    Args:
        args: Parsed CLI arguments with ``path`` (Path) and ``check`` (bool).

    Returns:
        0 when complete / successfully written; 1 in ``--check`` when
        registrations are missing, or on a read/parse/write error.
    """
    path: Path = args.path
    check: bool = args.check

    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            print(f"ERROR: cannot read settings.json at {path}: {exc}", file=sys.stderr)
            return 1
        if not isinstance(loaded, dict):
            print(f"ERROR: settings.json at {path} is not a JSON object", file=sys.stderr)
            return 1
        settings: dict[str, Any] = loaded
    else:
        settings = {}

    from claude_code_hooks_daemon.install.relay_direct_specs import (
        relay_direct_specs_for_settings,
    )

    new_settings, result = reconcile_settings_hooks(
        settings,
        omit_permission_surface=read_omit_permission_surface(path),
        relay_direct=relay_direct_specs_for_settings(path),
    )

    if check:
        if result.changed:
            print(
                f"Would add {len(result.events_added)} missing hook "
                f"registration(s): {', '.join(result.events_added)}"
            )
            return 1
        print("settings.json hook registrations are complete")
        return 0

    if not result.changed:
        print("settings.json hook registrations already complete — no change")
        return 0

    if path.exists():
        # Existing file: deliberately delegate to the fail-safe writer rather
        # than persisting the ``new_settings`` computed above. This re-reads and
        # re-reconciles (an intentional, negligible O(events) second pass) so the
        # one-shot backup + atomic-write + malformed-file guards live in exactly
        # ONE audited place (settings_repair) instead of being duplicated here.
        repair_result = repair_settings_registrations(path)
        if not repair_result.repaired:
            print(f"ERROR: failed to write settings.json at {path}", file=sys.stderr)
            return 1
        added = repair_result.events_added
    else:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(new_settings, indent=2) + "\n", encoding="utf-8")
        except OSError as exc:
            print(f"ERROR: cannot write settings.json at {path}: {exc}", file=sys.stderr)
            return 1
        added = result.events_added

    print(f"Added {len(added)} hook registration(s): {', '.join(added)}")
    return 0


def cmd_repair_install(args: argparse.Namespace) -> int:
    """Restore a broken hooks install from a terminal (Plan 00552).

    Redeploys the hook stubs and ``.claude/init.sh`` from the installed
    daemon's templates, runs ``bash -n`` on each, and checks that
    ``.claude/settings.json`` parses. Needs no Claude session, no running
    daemon and no venv build. ``settings.json`` is rewritten only with
    ``--reconcile-settings`` (Plan 00175), and never while it carries
    conflict markers or is not valid JSON.

    Args:
        args: Parsed CLI arguments with ``project_root`` (Path or None),
            ``check`` (bool) and ``reconcile_settings`` (bool).

    Returns:
        0 when nothing is broken (and, with ``--check``, nothing would change);
        1 otherwise.
    """
    from claude_code_hooks_daemon.install.repair_install import repair_install, settings_path

    project_root = (args.project_root or Path.cwd()).resolve()
    try:
        report = repair_install(project_root, check=args.check)
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    for name in report.redeployed:
        print(f"REDEPLOYED {name}")
    for name in report.would_redeploy:
        print(f"WOULD REDEPLOY {name}")
    for name in report.ok:
        print(f"OK {name}")
    for name in report.broken:
        print(f"BROKEN {name}")
    for note in report.notes:
        print(note)

    if args.reconcile_settings:
        settings = settings_path(project_root)
        if settings.is_file() and ".claude/settings.json" not in report.broken:
            reconcile_rc = cmd_reconcile_settings(
                argparse.Namespace(path=settings, check=args.check)
            )
            if reconcile_rc != 0:
                return 1
        else:
            print("settings.json was not reconciled: fix it first, then run this again")

    if report.clean:
        return 0
    if report.broken:
        print("Something is still broken; see the BROKEN lines above.")
    return 1


def cmd_deploy_plan_workflow(args: argparse.Namespace) -> int:
    """(Re)deploy plan-workflow assets on demand (Plan 00185).

    Wraps the single deploy decision site ``deploy_plan_workflow_if_enabled`` so
    a user who flips ``plan_workflow.enabled: true`` after install, or partially
    hand-scaffolds the plan tree, can seed the daemon-owned assets
    (``mkplan.bash``, ``_TEMPLATE_.md``, ``_JOURNAL_TEMPLATE_.md``,
    ``PlanJournalling.md``) without a full reinstall/upgrade. Idempotent — fills
    gaps only, never overwrites client-owned files.

    Args:
        args: Parsed CLI arguments with ``project_root`` (Path).

    Returns:
        0 on success (including a config-disabled no-op); 1 on failure.
    """
    from claude_code_hooks_daemon.install.plan_workflow import (
        deploy_plan_workflow_if_enabled,
    )

    # Resolved HERE, not as an argparse default: a `default=Path.cwd()` sits in
    # the namespace before apply_global_project_root runs, so it pre-empted the
    # anchor bin/hooks-daemon passes ahead of the subcommand (Plan 00374).
    project_root: Path = args.project_root or Path.cwd()
    config_path = project_root / ".claude" / "hooks-daemon.yaml"

    result = deploy_plan_workflow_if_enabled(project_root, config_path)
    for message in result.messages:
        print(message)
    if not result.success:
        print("ERROR: plan workflow deployment failed", file=sys.stderr)
        return 1
    return 0


def cmd_deploy_core_docs(args: argparse.Namespace) -> int:
    """(Re)deploy the daemon-owned core documents on demand (Plan 00377 N5).

    Core docs ship from ``install/templates/core/*.core.md`` and land at
    ``CLAUDE/core/*.core.md``. Before this verb the only callers of
    :func:`deploy_core_docs_if_enabled` were the install and upgrade shell
    scripts, so editing a template left the deployed copy stale until the next
    upgrade — silently, because nothing compares the two.
    ``deploy-plan-workflow`` does not cover core docs and a restart does not
    either, which is how three deployed artefacts in this repository came to
    carry a sentence their templates no longer had.

    Client-owned overrides are untouched; only daemon-owned files are
    refreshed.

    Args:
        args: Parsed CLI arguments with ``project_root`` (Path or None).

    Returns:
        0 on success (including a config-disabled no-op); 1 on failure.
    """
    from claude_code_hooks_daemon.install.core_docs import deploy_core_docs_if_enabled

    # Resolved HERE, not as an argparse default — see cmd_deploy_plan_workflow
    # and Plan 00374: a `default=Path.cwd()` pre-empts the wrapper's anchor.
    project_root: Path = args.project_root or Path.cwd()
    config_path = project_root / ".claude" / "hooks-daemon.yaml"

    result = deploy_core_docs_if_enabled(project_root, config_path)
    for message in result.messages:
        print(message)
    if not result.success:
        print("ERROR: core docs deployment failed", file=sys.stderr)
        return 1
    return 0


def cmd_agents(args: argparse.Namespace) -> int:
    """Manage daemon-shipped agent assets (Plan 00279).

    Actions:

    - ``list``: every shipped agent with version and gating config key.
    - ``status``: per-agent deployment classification
      (absent | current | outdated | customised) plus whether its gate is on.
    - ``install [name]``: run the config-gated lifecycle sync (all agents), or
      deploy one named agent — refused with guidance if its gate is disabled.
    - ``remove <name>``: remove one deployed agent; refuses a customised file.

    Args:
        args: Parsed CLI arguments with ``project_root``, ``action`` and
            optional ``name``.

    Returns:
        0 on success; 1 on refusal/failure.
    """
    from claude_code_hooks_daemon.config.models import Config
    from claude_code_hooks_daemon.install import agent_assets

    # Same reason as cmd_deploy_plan_workflow: an argparse cwd default would
    # pre-empt the wrapper's anchor (Plan 00374).
    project_root: Path = args.project_root or Path.cwd()
    config_path = project_root / ".claude" / "hooks-daemon.yaml"
    config = Config.load_or_default(config_path)
    action: str = args.action
    name: str | None = args.name

    if name is not None:
        try:
            named_spec = agent_assets.spec_by_name(name)
        except KeyError:
            known = ", ".join(spec.name for spec in agent_assets.SHIPPED_AGENTS)
            print(f"ERROR: unknown agent {name!r}. Shipped agents: {known}", file=sys.stderr)
            return 1
    else:
        named_spec = None

    if action == "list":
        for spec in agent_assets.SHIPPED_AGENTS:
            enabled = "enabled" if spec.is_enabled(config) else "disabled"
            print(f"{spec.name}  v{spec.version}  gated on {spec.gating_config_key} ({enabled})")
        return 0

    if action == "status":
        for spec in agent_assets.SHIPPED_AGENTS:
            state = agent_assets.classify_agent(spec, project_root)
            enabled = "enabled" if spec.is_enabled(config) else "disabled"
            print(f"{spec.name}  v{spec.version}  {state.value}  ({enabled})")
        return 0

    if action == "install":
        if named_spec is not None:
            if not named_spec.is_enabled(config):
                print(
                    f"ERROR: {named_spec.name} is gated on "
                    f"{named_spec.gating_config_key}, which is disabled. Enable "
                    f"it in .claude/hooks-daemon.yaml and retry.",
                    file=sys.stderr,
                )
                return 1
            result = agent_assets.deploy_agent(
                named_spec, project_root, force=getattr(args, "force", False)
            )
            # Warning-family messages are already emitted once via logging
            # (routed to stderr by the CLI); printing them again duplicates.
            if result.action is agent_assets.AgentAction.CUSTOMISED_WARNING:
                return 1
            print(result.message)
            return 0
        report = agent_assets.sync_agents(project_root, config)
        warning_family = (
            agent_assets.AgentAction.CUSTOMISED_WARNING,
            agent_assets.AgentAction.REMOVAL_ADVISED,
        )
        for result in report.results:
            if result.action not in warning_family:
                print(result.message)
        return 0

    # action == "remove" (argparse restricts choices)
    if named_spec is None:
        print("ERROR: 'agents remove' requires an agent name", file=sys.stderr)
        return 1
    result = agent_assets.remove_agent(named_spec, project_root)
    if result.action is agent_assets.AgentAction.REFUSED_CUSTOMISED:
        return 1
    print(result.message)
    return 0


def cmd_reference_repos(args: argparse.Namespace) -> int:
    """Report freshness of every governed reference repo (Plan 00401 Task 5.1).

    The third surface over the same checker the SessionStart sweep and the
    PreToolUse gate use, and the one the other two POINT AT: both print "run
    `hooks-daemon reference-repos`" as the way out of a NOT VERIFIED verdict.
    So this command must REFRESH, not merely look — and must write the cache,
    or following that advice would change nothing and the next read would
    repeat the same instruction.

    Unlike the SessionStart sweep it does not truncate: a report you asked for
    should show everything. It also states how many repos could not be checked,
    because silence about a repo in an answer to a direct question reads as
    "that one is fine".

    Args:
        args: Parsed CLI arguments with ``json_output``, ``show_all`` and an
            optional ``project_root``.

    Returns:
        0 when every checkable repo is current (or the feature is disabled, or
        the project governs none), 1 when any is stale or off its default
        branch, 2 when an explicit ``--project-root`` is not a directory.
    """
    from claude_code_hooks_daemon.config.models import Config
    from claude_code_hooks_daemon.reference_repos.report import (
        remediation_command,
        repo_line,
        report_lines,
    )
    from claude_code_hooks_daemon.reference_repos.sweep import sweep_reference_repos

    resolved_root = resolve_tree_root(args)
    if resolved_root is None:
        return 2
    project_root = resolved_root

    config = Config.load_or_default(Config.project_config_path(project_root))
    settings = config.reference_repos
    if not settings.enabled:
        print("Reference repos: disabled in config (reference_repos.enabled) — nothing to check.")
        return 0

    # Discovery, refresh and the cache write are the SessionStart sweep's
    # pipeline, shared rather than reproduced: the command advertised as the
    # cure for NOT VERIFIED has to record that it ran, and a second copy of that
    # rule is a second place for it to be forgotten.
    outcomes = sweep_reference_repos(project_root, settings)
    states = [outcome.state for outcome in outcomes]

    if args.json_output:
        print(
            json.dumps(
                {
                    "checked": len(states),
                    "needs_attention": sum(1 for state in states if state.needs_attention),
                    "repos": [
                        {
                            "path": str(outcome.state.path),
                            "checkability": str(outcome.state.checkability),
                            "branch": outcome.state.branch,
                            "default_branch": outcome.state.default_branch,
                            "upstream": outcome.state.upstream,
                            "behind": outcome.state.behind,
                            "ahead": outcome.state.ahead,
                            "dirty": outcome.state.dirty,
                            # Without these two a repo whose fetch FAILED reads
                            # as `behind: 0, needs_attention: false` and exits
                            # 0 -- the false all-clear, restored on the one
                            # surface CI actually parses.
                            "fetch_failed": outcome.state.fetch_failed,
                            "verified": outcome.state.verified,
                            "needs_attention": outcome.state.needs_attention,
                            "remediation": remediation_command(outcome.state),
                            # What the refresh DID, which no state can
                            # reconstruct: a repo the daemon just fast-forwarded
                            # and one that was already current are the same
                            # reading afterwards.
                            "fetched": outcome.fetched,
                            "pulled": outcome.pulled,
                            "detail": outcome.detail,
                        }
                        for outcome in outcomes
                    ],
                },
                indent=2,
            )
        )
    else:
        for line in report_lines(states, project_root=project_root) or [
            "Reference repos: this project governs none "
            f"(looked under: {', '.join(settings.roots)})."
        ]:
            print(line)

        if args.show_all and outcomes:
            print("\nAll governed repositories:")
            for outcome in outcomes:
                print(f"  - {repo_line(outcome.state, project_root=project_root)}")
                # The refusal detail, which nothing else prints. "Dirty",
                # "ahead" and "diverged" are one boolean to `safe_to_pull` but
                # three different remedies to a reader, and telling someone with
                # diverged history to commit their changes is advice to nowhere.
                print(f"      {outcome.detail}")

    return 1 if any(state.needs_attention for state in states) else 0


def cmd_release_authorise(args: argparse.Namespace) -> int:
    """Accept a human's teamchat ``/release`` message as a release trigger (Plan 00643).

    Args:
        args: Parsed CLI arguments with ``teamchat`` (event id), ``team``,
            ``json``. There is no project-root override: the replay ledger and
            the team list live at the main checkout, shared by every worktree.

    Returns:
        0 when accepted, or when an owner's ``/release withdraw`` is recorded
        (#768); 1 when refused (including outside a git repository).
    """
    from claude_code_hooks_daemon.config.models import Config

    try:
        project_root = main_checkout_root(Path.cwd())
    except ReleaseAuthoriseError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    config = Config.load_or_default(Config.project_config_path(project_root))
    allowed_teams = tuple(config.release_authorise.teams)
    try:
        accepted = authorise(
            event_id=args.teamchat,
            team=args.team,
            allowed_teams=allowed_teams,
            root=project_root,
            now_ms=int(time.time() * 1000),
            requested_args=getattr(args, "args", None),
        )
    except WithdrawLine:
        return _record_release_withdraw(args, allowed_teams, project_root)
    except ReleaseAuthoriseError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    invoke = invoke_line(accepted.args, accepted.event_id)
    if args.json:
        print(json.dumps({**accepted.as_record(), "invoke": invoke}))
    else:
        print(f"Accepted human release request {accepted.event_id} from {accepted.sender}.")
        print(f"Arguments: {' '.join(accepted.args) or '(none)'}")
        print(f"Run: {invoke}")
    return 0


def _record_release_withdraw(
    args: argparse.Namespace, allowed_teams: tuple[str, ...], project_root: Path
) -> int:
    """Record the owner's ``/release withdraw`` that ``release-authorise`` was handed."""
    try:
        recorded = withdraw(
            event_id=args.teamchat,
            team=args.team,
            allowed_teams=allowed_teams,
            root=project_root,
            now_ms=int(time.time() * 1000),
        )
    except ReleaseAuthoriseError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps({**recorded.as_record(), "withdrawn": True}))
    else:
        print(f"Recorded the /release withdraw {recorded.event_id} from {recorded.sender}.")
        print("Every release approval sent before it is now refused, grants included.")
    return 0


def cmd_find_plan(args: argparse.Namespace) -> int:
    """Find plans by number, folder name or title (ledger 00413 N7).

    The sanctioned answer to "where is the Jobs plan". ``plan_number_helper``
    denies a folder scan of the plan directory because such a scan misses
    everything under ``Completed/`` — correctly, but it left no route to a
    name lookup at all, since its deny message answers with the next plan
    NUMBER instead.

    Args:
        args: Parsed CLI arguments with ``query`` and optional
            ``project_root``.

    Returns:
        0 when at least one plan matched, 1 when none did, 2 on operational
        errors (unresolvable project root).
    """
    from claude_code_hooks_daemon.plan_finder import find_plans
    from claude_code_hooks_daemon.plans_meta import PlansError, find_meta_plans, load_plans_meta

    resolved_root = resolve_tree_root(args)
    if resolved_root is None:
        return 2
    project_root = resolved_root
    # Plan 00649: one config source for storage AND the plan directory, the clone's
    # (its main checkout's), whichever worktree this is.
    try:
        meta = load_plans_meta(project_root)
    except PlansError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    plan_dir_rel = meta.plan_dir_rel
    if not meta.enabled:
        # Tree storage keeps the plan folders on the branch, so the directory is the
        # worktree's own config; the main checkout's decides only the storage mode.
        from claude_code_hooks_daemon.config.models import Config

        own_config = Config.load_or_default(Config.project_config_path(project_root))
        plan_dir_rel = own_config.plan_workflow.directory

    query = " ".join(args.query) if args.query else ""
    matches = find_plans(project_root, plan_dir_rel, query, search_body=bool(args.body))

    # With hybrid storage, new plans live on the meta branch. Search
    # both stores and label each match; tree mode prints exactly what it always did.
    if meta.enabled:
        real_worktree = meta.worktree.resolve()
        matches = [
            match
            for match in matches
            if not path_is_relative_to((project_root / match.path).resolve(), real_worktree)
        ]
        matches = sorted(
            [*matches, *find_meta_plans(meta, query, search_body=bool(args.body))],
            key=lambda match: (match.number, match.path),
        )

    if not matches:
        # Not an error: "no plan covers this" is frequently the answer the
        # caller wanted, and is the whole point of a dedupe check.
        print(f"No plan matches {query!r} in {plan_dir_rel}/ (archives included).")
        return 1

    for match in matches:
        status = match.status or "?"
        label = f"[{match.store}]  " if meta.enabled else ""
        print(f"{match.number:05d}  {status:<12}  {label}{match.path}")
        if match.title:
            print(f"         {match.title}")
    print(f"\n{len(matches)} plan(s) matched, searched {plan_dir_rel}/ including archives.")
    return 0


def _print_plan_qa_checks(json_output: bool) -> int:
    """Print every registered plan QA check with the stages it runs on."""
    from claude_code_hooks_daemon.plan_qa.checks import all_checks

    stages_by_check: dict[str, list[str]] = {}
    for spec in all_checks():
        stages = stages_by_check.setdefault(spec.check_id, [])
        stage = f"{spec.stage.value}:{spec.level.value}"
        if stage not in stages:
            stages.append(stage)

    if json_output:
        print(json.dumps(stages_by_check, indent=2))
        return 0
    width = max(len(check_id) for check_id in stages_by_check)
    for check_id, stages in stages_by_check.items():
        print(f"{check_id:<{width}}  {', '.join(stages)}")
    return 0


_QA_BLOCK_SEVERITY = "block"


def _qa_exit_code(severities: Iterable[str]) -> int:
    """Exit code for a QA run: 1 only when a block-level finding exists.

    Advise-only and clean runs both exit 0, so a script can gate on drift that
    must be fixed without tripping on advice (issue #542). The severity split
    stays visible in the printed report and the ``--json`` payload.
    """
    return 1 if any(severity == _QA_BLOCK_SEVERITY for severity in severities) else 0


def cmd_plan_qa(args: argparse.Namespace) -> int:
    """Run plan QA checks (Plan 00144): sweep, staged gate, or single-file lint.

    Actions (mutually exclusive; default ``--sweep``):

    - ``--sweep``: evaluate the whole plan tree (Stage 3 checks) — CI-able,
      exit 1 only when a block-level finding exists (advise-only exits 0).
    - ``--check-staged``: evaluate the staged tree (Stage 2 commit-gate
      checks) without committing.
    - ``--lint PATH``: run the Stage 1 edit-time checks against one file's
      current on-disk content.
    - ``--list-checks``: print the registered check catalogue and the stages
      each check runs on. It describes the daemon, not the project, so it
      needs no plan tree; documentation points here rather than counting
      checks (Plan 00466 N18).

    Args:
        args: Parsed CLI arguments with ``sweep``, ``check_staged``, ``lint``,
            ``list_checks``, ``json_output`` and optional ``project_root``.

    Returns:
        0 when clean or advise-only (or plan workflow / plan QA disabled
        in config), 1 when any block-level finding is reported, 2 on operational errors (missing
        plan directory or lint target).
    """
    from datetime import date

    from claude_code_hooks_daemon.config.models import Config
    from claude_code_hooks_daemon.plan_qa.context import (
        edit_context,
        staged_context,
        sweep_context,
    )
    from claude_code_hooks_daemon.plan_qa.paths import PlanFileKind, classify
    from claude_code_hooks_daemon.plan_qa.report import CLEAN_SCOPE_TREE, format_cli_report
    from claude_code_hooks_daemon.plan_qa.runner import run_stage
    from claude_code_hooks_daemon.plan_qa.types import Stage

    if getattr(args, "list_checks", False):
        return _print_plan_qa_checks(bool(getattr(args, "json_output", False)))

    # An explicit --project-root is trusted as-is (plan QA needs a plan tree,
    # not a validated daemon installation); otherwise auto-detect as usual.
    resolved_root = resolve_tree_root(args)
    if resolved_root is None:
        return 2
    project_root = resolved_root
    config = Config.load_or_default(Config.project_config_path(project_root))
    plan_cfg = config.plan_workflow
    if not plan_cfg.enabled:
        print("Plan QA: plan workflow is disabled in config — nothing to check.")
        return 0
    if not plan_cfg.qa.enabled:
        print("Plan QA: disabled in config (plan_workflow.qa.enabled: false).")
        return 0

    policy = plan_cfg.qa
    plan_dir_rel = plan_cfg.directory
    # The project-wide exclusion reaches the CLI too (Plan 00362 Task 2.9),
    # for the same reason the docs-qa CLI honours the vendor declaration: a
    # by-hand run must agree with what the handlers skip.
    exclude_paths = config.daemon.exclude_paths

    try:
        if getattr(args, "lint", None) is not None:
            # Resolve BEFORE classifying (Plan 00230). ``classify()`` decides
            # scope with ``is_relative_to(plan_dir)`` against an absolute plan
            # dir, so an unresolved relative path — the form the shipped skill
            # documents — classified as OUTSIDE, every check no-matched, and
            # the run printed a clean bill of health for a file it never read.
            lint_path = Path(args.lint).resolve()
            if not lint_path.is_file():
                print(f"ERROR: Lint target does not exist: {lint_path}", file=sys.stderr)
                return 2
            context = edit_context(
                project_root,
                plan_dir_rel,
                policy,
                file_path=lint_path,
                file_content=lint_path.read_text(),
                file_exists_before=True,
                exclude_paths=exclude_paths,
            )
            # FAIL FAST on a target no check can apply to. Exiting 0 here would
            # certify a file that was never examined, and the exit code is what
            # CI reads.
            classified = classify(lint_path, context)
            if classified.kind is PlanFileKind.OUTSIDE:
                print(
                    f"ERROR: Lint target is not a plan document: {lint_path}\n"
                    f"       Expected a markdown file under {context.plan_dir}.",
                    file=sys.stderr,
                )
                return 2
            clean_scope = f"{classified.rel_path} is clean"
            findings = run_stage(Stage.EDIT, context)
        elif getattr(args, "check_staged", False):
            clean_scope = CLEAN_SCOPE_TREE
            context = staged_context(
                project_root, plan_dir_rel, policy, exclude_paths=exclude_paths
            )
            findings = run_stage(Stage.COMMIT, context)
        else:
            clean_scope = CLEAN_SCOPE_TREE
            context = sweep_context(
                project_root,
                plan_dir_rel,
                policy,
                today=date.today(),
                exclude_paths=exclude_paths,
            )
            findings = run_stage(Stage.SWEEP, context)
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if getattr(args, "json_output", False):
        payload = [
            {
                "check_id": finding.check_id,
                # Plan 00375: "severity" is the one name both verbs use. It was
                # briefly emitted alongside a legacy "level" spelling, but two
                # live names for one concept IS the defect — a reader keys on
                # one and silently drops every finding carrying the other.
                "severity": finding.level.value,
                "message": finding.message,
                "remediation": finding.remediation,
                "path": finding.path,
            }
            for finding in findings
        ]
        print(json.dumps(payload, indent=2))
    else:
        print(format_cli_report(findings, clean_scope))

    return _qa_exit_code(finding.level.value for finding in findings)


def _docs_qa_footprint(args: argparse.Namespace, project_root: Path, config: Config) -> int:
    """Print the instruction-file footprint (Plan 00532 Phase 3).

    Reads the vendored instruction-loading contract, so the counts follow how
    the audited Claude Code version loads files. The installed version comes
    from ``args.installed_version_reader`` when given (tests), else from the
    probe ``contract_staleness`` uses.

    Returns:
        0 on success, 2 when combined with another action or when the
        contract cannot be loaded.
    """
    from claude_code_hooks_daemon.core.workspace import ProjectRegistry
    from claude_code_hooks_daemon.docs_qa.footprint import format_footprint, measure_footprint
    from claude_code_hooks_daemon.docs_qa.instructions_contract import (
        InstructionsContractError,
        default_contract_dir,
        load_contract,
    )
    from claude_code_hooks_daemon.handlers.registry import apply_handler_options
    from claude_code_hooks_daemon.handlers.session_start.contract_staleness import (
        ContractStalenessHandler,
    )

    if (
        getattr(args, "check_staged", False)
        or getattr(args, "lint", None) is not None
        or getattr(args, "sweep", False)
    ):
        print(
            "ERROR: --footprint cannot be combined with --check-staged, --lint or --sweep",
            file=sys.stderr,
        )
        return 2
    try:
        contract = load_contract(default_contract_dir())
    except InstructionsContractError as exc:
        print(f"ERROR: instruction-loading contract unusable: {exc}", file=sys.stderr)
        return 2
    reader = getattr(args, "installed_version_reader", None)
    if reader is None:
        staleness = ContractStalenessHandler()
        apply_handler_options(
            staleness,
            handler_options(config.handlers.session_start.get(staleness.config_key)),
        )
        reader = staleness.installed_version_reader
    installed = reader()
    footprint = measure_footprint(
        project_root=project_root,
        contract=contract,
        installed_version=installed,
        home_dir=Path.home(),
        documentation_enabled=config.documentation.enabled,
        vendor_scopes=ProjectRegistry.from_config(config, project_root).vendor_scopes(),
        exclude_paths=config.daemon.exclude_paths,
        config_dir=claude_config_dir(),
    )
    if getattr(args, "json_output", False):
        print(json.dumps(footprint.to_dict(), indent=2))
    else:
        print(format_footprint(footprint))
    return 0


def cmd_docs_qa(args: argparse.Namespace) -> int:
    """Run docs QA checks (Plan 00284): sweep or single-file lint.

    Actions (mutually exclusive; default ``--sweep``):

    - ``--footprint``: measure which instruction files load at session start
      and which on demand (Plan 00532); reads, never rebuilds the corpus.

    - ``--sweep``: rebuild the doc corpus and evaluate it (SWEEP-stage
      checks) — CI-able, exit 1 only on a block-level finding.
    - ``--lint PATH``: run the EDIT-stage checks against one file's current
      on-disk content.
    - ``--check-staged``: run the STAGED-stage checks against the staged
      tree (Plan 00284 Task 3.1e) — a bare invocation inspects the index;
      no pathspec-scoping support in this CLI (the commit-gate HANDLER
      derives pathspecs from the actual ``git commit`` command line, which
      the CLI has no equivalent of).

    Runs regardless of ``documentation.enabled`` — an explicit CLI
    invocation is consent; ``enabled`` only gates the handlers.

    Args:
        args: Parsed CLI arguments with ``sweep``, ``check_staged``,
            ``lint``, ``json_output`` and optional ``project_root``.

    Returns:
        0 when clean or advise-only, 1 when any block-level finding is
        reported, 2 on operational errors (missing or out-of-scope lint target).
    """
    from claude_code_hooks_daemon.config.models import Config
    from claude_code_hooks_daemon.core.project_layout import ProjectLayout
    from claude_code_hooks_daemon.core.workspace import ProjectRegistry
    from claude_code_hooks_daemon.docs_qa.context import (
        edit_context,
        staged_context,
        sweep_context,
    )
    from claude_code_hooks_daemon.docs_qa.corpus import (
        build_and_save_corpus,
        is_lintable_path,
        load_edit_corpus,
    )
    from claude_code_hooks_daemon.docs_qa.policy import policy_from_config
    from claude_code_hooks_daemon.docs_qa.report import CLEAN_SCOPE_CORPUS, format_cli_report
    from claude_code_hooks_daemon.docs_qa.runner import run_stage
    from claude_code_hooks_daemon.docs_qa.types import CheckStage
    from claude_code_hooks_daemon.plan_links import plan_tree_layout

    resolved_root = resolve_tree_root(args)
    if resolved_root is None:
        return 2
    project_root = resolved_root
    config = Config.load_or_default(Config.project_config_path(project_root))
    if getattr(args, "footprint", False):
        return _docs_qa_footprint(args, project_root, config)
    layout = ProjectLayout.from_config(config)
    # A declared `layout.vendor_dirs` must exclude a tree from the CLI sweep
    # too (Plan 00331) -- the sweep is the surface a human runs by hand, so
    # honouring the declaration only at handler-dispatch time would report
    # findings the edit-time check has already agreed to skip. That argument
    # applies unchanged to a sub-project's declaration (Plan 00332), which is
    # why the scopes come from the registry rather than the root layout.
    # The plan tree's shape travels with the policy for the same reason
    # (Plan 00419 N2): the CLI is the surface a human runs by hand, so a
    # resolver wired only at handler-dispatch time would disagree with the
    # edit-time check about whether the same link is dead.
    policy = policy_from_config(
        config.documentation,
        vendor_scopes=ProjectRegistry.from_config(config, project_root).vendor_scopes(),
        exclude_paths=config.daemon.exclude_paths,
        plan_tree=plan_tree_layout(config.plan_workflow),
    )

    if getattr(args, "check_staged", False):
        clean_scope = CLEAN_SCOPE_CORPUS
        context = staged_context(project_root=project_root, policy=policy)
        findings = run_stage(CheckStage.STAGED, context)
    elif getattr(args, "lint", None) is not None:
        # Resolve BEFORE scope-checking (mirrors the plan-qa Plan 00230
        # lesson): a relative path must classify identically to its
        # absolute form, and an unresolved relative path against an
        # absolute-path scope check would silently read as "outside".
        lint_path = Path(args.lint).resolve()
        if not lint_path.is_file():
            print(f"ERROR: Lint target does not exist: {lint_path}", file=sys.stderr)
            return 2
        lint_rel_path = str(path_relative_to(lint_path, project_root))
        # Same scope union the EDIT-stage handler uses (Plan 00284 Task 3.4):
        # the doc corpus's own scope, OR the generated-docs manifest (which
        # may legitimately name a path outside that scope — the default
        # entry, .claude/HOOKS-DAEMON.md, is exactly this case), OR any
        # module-scoped CLAUDE.md.
        if not is_lintable_path(lint_rel_path, lint_path, project_root, policy):
            print(
                f"ERROR: Lint target is not a documentation file: {lint_path}\n"
                f"       Expected a markdown file under one of the configured "
                f"documentation trees, .claude/rules, .claude/skills, "
                f".claude/agents, the project root, a sub-folder CLAUDE.md, "
                f"or the generated-docs manifest, and not excluded by "
                f"daemon.exclude_paths, gitignored, or inside another "
                f"repository's checkout.",
                file=sys.stderr,
            )
            return 2
        # A cheap CACHE read plus a stat-per-document revalidation (never a
        # build) — the cold-index rule. Powers quote-source-stale's reverse
        # lookup and duplicate-block's cross-document index; every other EDIT
        # check ignores it. Cold (no cache yet) degrades those to silence.
        untracked_dir = _daemon_untracked_dir(project_root)
        index_path = untracked_dir / "docs-qa" / "index.json"
        lint_content = lint_path.read_text()
        corpus = load_edit_corpus(project_root, index_path, lint_path, lint_content)
        context = edit_context(
            project_root=project_root,
            policy=policy,
            file_path=lint_path,
            file_content=lint_content,
            file_exists_before=True,
            # F1 (Plan 00287): an on-disk lint has, by definition, no pending
            # change -- without this, every worse-only check compares the
            # would-be content against EMPTY/zero and reports every existing
            # violation as newly introduced (BLOCK), disagreeing with the
            # EDIT-stage handler, which always has the real "before" content.
            file_content_before=lint_content,
            corpus=corpus,
        )
        clean_scope = f"{path_relative_to(lint_path, project_root)} is clean"
        findings = run_stage(CheckStage.EDIT, context)
    else:
        untracked_dir = _daemon_untracked_dir(project_root)
        index_path = untracked_dir / "docs-qa" / "index.json"
        corpus = build_and_save_corpus(project_root, policy, index_path)
        context = sweep_context(
            project_root=project_root, policy=policy, corpus=corpus, layout=layout
        )
        clean_scope = CLEAN_SCOPE_CORPUS
        findings = run_stage(CheckStage.SWEEP, context)

    if getattr(args, "json_output", False):
        payload = [
            {
                "check_id": finding.check_id,
                "severity": finding.severity.value,
                "message": finding.message,
                "remediation": finding.remediation,
                "path": finding.path,
            }
            for finding in findings
        ]
        print(json.dumps(payload, indent=2))
    else:
        print(format_cli_report(findings, clean_scope))

    return _qa_exit_code(finding.severity.value for finding in findings)


class _ContentGuardUnavailableError(RuntimeError):
    """The sensitive-content scanner for a capture could not be built."""


def _capture_content_guard(args: argparse.Namespace, project_root: Path) -> Any:
    """The scanner a capture or refresh applies: the injected one, else the project's."""
    injected = getattr(args, "content_guard", None)
    return injected or _sensitive_content_guard(project_root)


def _sensitive_content_guard(project_root: Path) -> Any:
    """The project's configured sensitive-content scanner.

    A capture writes to disk from this CLI, so the ``Write``-tool hook that
    normally inspects content never fires. Reusing the handler's own matching
    keeps one definition of "sensitive" rather than a second, weaker copy
    (Plan 00326 Task 2.5).

    The handler gets ``project_root``'s configured options exactly as the
    registry would give them. Built bare it had no public patterns (Plan
    00466 N15). The word list path is resolved to an absolute path here,
    because this CLI need not have initialised the project context the
    handler would otherwise resolve it against.

    Raises:
        _ContentGuardUnavailableError: The handler cannot be built (a config
            that does not parse, an import failure). The capture is refused:
            proceeding would vendor a fetched page, possibly holding a secret
            term, with no scan at all.
    """
    import yaml

    try:
        from claude_code_hooks_daemon.handlers.pre_tool_use.sensitive_content import (
            configured_scanner,
        )

        return configured_scanner(project_root)
    except (ImportError, RuntimeError, OSError, ValueError, yaml.YAMLError) as exc:
        logger.warning("sensitive-content guard unavailable for capture: %s", exc)
        raise _ContentGuardUnavailableError(
            f"the sensitive-content scanner is unavailable ({exc}); nothing was written, "
            "because a page cannot be vendored unscanned. Fix the project config or "
            "environment and retry."
        ) from exc


def _capture_value_swapper(project_root: Path) -> Any:
    """The swapper a capture or refresh applies to a fetched page, or ``None``.

    A page may carry example values (a session id) that match a sensitive-content
    public pattern and are not on the project's fake-values registry. The
    registry is the approved way out (Plan 00492): such a value is swapped for a
    listed fake of the same kind and the swap is recorded in provenance. No
    registry, or one with no kinds, means nothing is swapped and the content
    guard judges the page as written.

    Raises:
        _ContentGuardUnavailableError: The registry exists but cannot be read.
            The capture is refused, because a page cannot be vendored against a
            list that cannot be trusted.
    """
    import re

    from claude_code_hooks_daemon.constants import HandlerID
    from claude_code_hooks_daemon.handlers.pre_tool_use.sensitive_content import (
        compile_public_pattern,
    )
    from claude_code_hooks_daemon.utils.fake_values import (
        FakeValuesError,
        load_fake_values,
        swap_unlisted_fakes,
    )

    try:
        registry = load_fake_values(project_root)
    except FakeValuesError as exc:
        raise _ContentGuardUnavailableError(
            f"the fake-values registry is unreadable ({exc}); nothing was written, "
            "because unlisted fakes cannot be swapped against a list that cannot be read. "
            "Fix the registry and retry."
        ) from exc
    if not registry.kinds:
        return None

    config = Config.load_or_default(Config.project_config_path(project_root))
    options = handler_options(
        config.handlers.pre_tool_use.get(HandlerID.SENSITIVE_CONTENT.config_key)
    )
    patterns: dict[str, list[re.Pattern[str]]] = {}
    for entry in options.get("public_patterns", []):
        if not isinstance(entry, dict):
            raise _ContentGuardUnavailableError(
                f"a sensitive_content public_patterns entry is not a mapping ({entry!r}); "
                "nothing was written, because the page cannot be judged against a config "
                "the guard itself would misread. Fix the entry and retry."
            )
        name = entry.get("name")
        source = entry.get("pattern")
        if name not in registry.kinds or not source:
            continue
        # The guard's own compiler, so the swapper and the guard cannot drift.
        # The guard drops a pattern that does not compile; here that would let
        # the real value into the vendored page, so the capture is refused.
        try:
            compiled = compile_public_pattern(str(source))
        except re.error as exc:
            raise _ContentGuardUnavailableError(
                f"the public pattern for `{name}` does not compile ({exc}); nothing was "
                "written, because a value of that kind cannot be found with a pattern "
                "that cannot be read. Fix the pattern and retry."
            ) from exc
        # Every pattern configured for a kind applies, as in the guard.
        patterns.setdefault(str(name), []).append(compiled)
    return lambda text: swap_unlisted_fakes(text, patterns, registry)


def _remote_docs_tree(project_root: Path) -> Path:
    """Resolve the configured remote-docs tree root for ``project_root``."""
    from claude_code_hooks_daemon.config.models import Config

    config = Config.load_or_default(Config.project_config_path(project_root))
    return project_root / config.documentation.trees.remote


def cmd_remote_docs(args: argparse.Namespace) -> int:
    """Capture, list, check and refresh vendored remote documentation.

    Exit codes: 0 success, 1 a document is stale/unreadable or a capture
    failed, 2 the invocation itself was wrong (no refresh target named).
    """
    resolved_root = resolve_tree_root(args)
    if resolved_root is None:
        return 2
    tree = _remote_docs_tree(resolved_root)
    now = getattr(args, "now", None)
    action = args.remote_docs_action

    if action == "list":
        return _remote_docs_list(tree)
    if action == "check":
        return _remote_docs_check(
            resolved_root, tree, now, _remote_docs_policy(resolved_root).known_sources
        )
    if action == "index":
        _regenerate_remote_docs_index(resolved_root, tree)
        return 0

    # Only the fetching actions resolve a fetcher, so `list`/`check`/`index`
    # never warn about a browser they were never going to use. `refresh`
    # resolves its own, per target, from each document's recorded fidelity.
    if action == "add":
        code = _remote_docs_add(
            args,
            resolved_root,
            tree,
            _resolve_and_announce_fetcher(args),
            now,
            _remote_docs_policy(resolved_root),
        )
    else:
        code = _remote_docs_refresh(args, resolved_root, tree, now)

    # Regenerated on every capture and refresh, never on demand: an index
    # that silently goes stale answers "we don't have that" confidently and
    # wrongly. Rendered from the TREE, so a failed capture cannot make it
    # claim a document that was never written.
    _regenerate_remote_docs_index(resolved_root, tree)
    return code


def _regenerate_remote_docs_index(project_root: Path, tree: Path) -> None:
    """Rewrite the corpus index, reporting rather than masking a failure."""
    from claude_code_hooks_daemon.remote_docs.index import write_index

    try:
        write_index(project_root, tree)
    except OSError as exc:
        print(f"remote-docs: could not write the index: {exc}", file=sys.stderr)


def _remote_docs_policy(project_root: Path) -> Any:
    """The project's ``documentation.remote`` block, or its defaults."""
    from claude_code_hooks_daemon.config.models import Config

    config = Config.load_or_default(Config.project_config_path(project_root))
    return config.documentation.remote


def _resolve_and_announce_fetcher(args: argparse.Namespace, *, verbatim: bool | None = None) -> Any:
    """Resolve a fetcher and print its fallback warning, if it has one."""
    fetcher = _resolve_remote_docs_fetcher(args, verbatim=verbatim)
    if fetcher.warning:
        print(fetcher.warning, file=sys.stderr)
    return fetcher


def _resolve_remote_docs_fetcher(args: argparse.Namespace, *, verbatim: bool | None = None) -> Any:
    """The fetcher for this invocation: injected for tests, resolved otherwise.

    ``agent-browser read`` is preferred because it is documentation-aware --
    it negotiates markdown, retries with ``.md`` and consults ``llms.txt``
    -- where a plain GET stores whatever a server hands an anonymous client.

    ``verbatim`` overrides the command line's ``--verbatim`` flag; ``refresh``
    passes it per target.
    """
    from claude_code_hooks_daemon.remote_docs.fetchers import (
        HTTPS_METHOD,
        ResolvedFetcher,
        resolve_fetcher,
    )
    from claude_code_hooks_daemon.remote_docs.provenance import Fidelity

    injected_fetcher = getattr(args, "fetcher", None)
    if injected_fetcher is not None:
        return injected_fetcher

    injected_fn = getattr(args, "fetch_fn", None)
    if injected_fn is not None:
        return ResolvedFetcher(
            fetch_fn=injected_fn,
            fidelity=Fidelity.VERBATIM,
            method=HTTPS_METHOD,
        )

    if verbatim is None:
        verbatim = bool(getattr(args, "verbatim", False))
    return resolve_fetcher(verbatim=verbatim)


def _remote_docs_add(
    args: argparse.Namespace, project_root: Path, tree: Path, fetcher: Any, now: Any, policy: Any
) -> int:
    from claude_code_hooks_daemon.remote_docs.capture import CaptureError, derive_relative_path
    from claude_code_hooks_daemon.remote_docs.provenance import UNREVIEWED
    from claude_code_hooks_daemon.remote_docs.store import read_document, write_capture

    if not args.url:
        print("remote-docs add: a URL is required", file=sys.stderr)
        return 2

    # The flag is the narrower statement and wins; `known_sources` is the
    # standing default that keeps the licence review once-per-source (D13).
    licence = args.licence or policy.licence_for(args.url) or UNREVIEWED
    stale_after_days = (
        args.stale_after_days
        if args.stale_after_days is not None
        else policy.default_staleness_days
    )
    force = bool(getattr(args, "force", False))

    try:
        content_guard = _capture_content_guard(args, project_root)
        value_swapper = _capture_value_swapper(project_root)
    except _ContentGuardUnavailableError as exc:
        print(f"remote-docs add failed: {exc}", file=sys.stderr)
        return 1

    try:
        # Read BEFORE the write so a replacement can report both hashes --
        # `write_capture` itself only ever knows the NEW one.
        previous_sha256: str | None = None
        if force:
            existing = read_document(tree / derive_relative_path(args.url))
            if existing.provenance is not None:
                previous_sha256 = existing.provenance.source_sha256

        written = write_capture(
            tree,
            args.url,
            fetch_fn=fetcher.fetch_fn,
            fidelity=fetcher.fidelity,
            fetch_method=fetcher.method,
            now=now,
            licence=licence,
            stale_after_days=stale_after_days,
            content_guard=content_guard,
            force=force,
            value_swapper=value_swapper,
        )
    except CaptureError as exc:
        print(f"remote-docs add failed: {exc}", file=sys.stderr)
        return 1
    print(f"captured {args.url} -> {written}")
    swaps = read_document(written).provenance
    if swaps is not None and swaps.value_swaps:
        count = sum(swap.occurrences for swap in swaps.value_swaps)
        print(
            f"  swapped {count} unlisted fake value(s) for listed ones "
            "(recorded as `value_swaps` in the provenance; fidelity is no longer verbatim)"
        )
    if previous_sha256 is not None:
        new_provenance = read_document(written).provenance
        new_sha256 = new_provenance.source_sha256 if new_provenance is not None else "unknown"
        print(f"  --force replaced an existing capture: sha256 {previous_sha256} -> {new_sha256}")
    if licence == UNREVIEWED:
        print(
            f"  licence recorded as `{UNREVIEWED}` — record it once for this source "
            "under documentation.remote.known_sources rather than per file"
        )
    return 0


def _remote_docs_list(tree: Path) -> int:
    from claude_code_hooks_daemon.remote_docs.store import list_documents

    documents = list_documents(tree)
    if not documents:
        print(f"no vendored documents under {tree}")
        return 0
    for document in documents:
        if document.provenance is None:
            print(f"{document.path}: UNREADABLE ({len(document.errors)} problem(s))")
            continue
        provenance = document.provenance
        print(
            f"{document.path}: {provenance.source_url} "
            f"[{provenance.fidelity.value}, licence={provenance.licence}, "
            f"stale_after={provenance.stale_after}]"
        )
    return 0


def _remote_docs_check(
    project_root: Path, tree: Path, now: Any, known_sources: Mapping[str, str] | None = None
) -> int:
    from claude_code_hooks_daemon.remote_docs.index import INDEX_RELATIVE_PATH, render_index
    from claude_code_hooks_daemon.remote_docs.store import (
        check_licence_drift,
        check_staleness,
        list_documents,
    )

    today = now.date() if now is not None else None
    flagged = check_staleness(tree, today=today)
    # Reported beside staleness rather than as its own verb: both answer
    # "does this corpus need attention?", and a second command nobody runs
    # would leave the drift exactly as invisible as it already is.
    drifted = check_licence_drift(tree, known_sources or {})

    # `rm` runs no command, so a deletion never regenerates the index --
    # `render_index` is pure and path-ordered (`test_rewriting_is_idempotent`
    # pins this), so an exact string compare is all a disagreement needs. A
    # project that has never captured anything has neither an index nor a
    # tree, and that agreement must stay quiet: only check once one of the
    # two exists, so "never generated" is judged against "never vendored"
    # rather than against a rendered-but-empty index nobody asked for.
    index_path = project_root / INDEX_RELATIVE_PATH
    index_exists = index_path.exists()
    index_unreadable = False
    if index_exists or list_documents(tree):
        if index_exists:
            try:
                current_index: str | None = index_path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                # Cannot be compared to the rendered index, so treat it the
                # same as any other out-of-date index -- it genuinely cannot
                # be confirmed fresh.
                current_index = None
                index_unreadable = True
        else:
            current_index = None
        index_stale = index_unreadable or current_index != render_index(tree)
    else:
        index_stale = False

    if not flagged and not drifted and not index_stale:
        print("remote-docs: all vendored documents are fresh")
        return 0

    for document in flagged:
        if document.provenance is None:
            print(f"{document.path}: provenance unreadable")
        else:
            print(f"{document.path}: stale since {document.provenance.stale_after}")

    if drifted:
        # `known_sources` applies at capture, so declaring a licence never
        # reaches what is already vendored (ledger 00413 N8). Re-capturing is
        # the only route that re-derives frontmatter, so it is named here --
        # `refresh` compares the source hash and would report `unchanged`.
        # `add` refuses an existing destination outright (Plan 00424), so the
        # remedy needs `--force` to actually replace the vendored file.
        print(
            "\nLicence disagrees with documentation.remote.known_sources "
            "(recorded at capture time, so a later declaration does not reach "
            "an already-vendored file):"
        )
        for drift in drifted:
            print(
                f"{drift.document.path}: recorded `{drift.recorded}`, declared `{drift.expected}`"
            )
        add_force = daemon_cli_command_for_docs("remote-docs", "add", "--force", "<source_url>")
        print(f"  fix: {add_force}  (re-derives frontmatter)")

    if index_unreadable:
        print(f"\n{INDEX_RELATIVE_PATH}: could not be read, so freshness cannot be confirmed")
        print(f"  fix: {daemon_cli_command_for_docs('remote-docs', 'index')}")
    elif index_stale:
        print(f"\n{INDEX_RELATIVE_PATH}: out of date with the vendored tree")
        print(f"  fix: {daemon_cli_command_for_docs('remote-docs', 'index')}")

    # The index is not a document, so it must never inflate this count --
    # a summary line that miscounts it would itself be the same kind of lie
    # about corpus health that this feature exists to catch.
    document_count = len(flagged) + len(drifted)
    parts = []
    if document_count:
        parts.append(f"{document_count} document(s)")
    if index_stale:
        parts.append("the generated index")
    # The index alone is a singular subject; `N document(s)` is plural either
    # way, so only the index-only case takes `needs`.
    verb = "needs" if parts == ["the generated index"] else "need"
    print(f"\nremote-docs: {' and '.join(parts)} {verb} attention")
    return 1


def _remote_docs_refresh(args: argparse.Namespace, project_root: Path, tree: Path, now: Any) -> int:
    """Refresh each target with the fetcher its own recorded fidelity calls for.

    A document stored as ``verbatim`` is re-fetched verbatim; any other
    fidelity gets the default fetcher. An explicit ``--verbatim`` overrides
    that for every target. A document whose provenance cannot be read has no
    recorded fidelity: it falls back to what the command line asks for (the
    default fetcher without ``--verbatim``), and ``refresh_document`` reports
    it UNREADABLE without fetching or writing anything.
    """
    from claude_code_hooks_daemon.remote_docs.provenance import Fidelity
    from claude_code_hooks_daemon.remote_docs.store import (
        RefreshOutcome,
        list_documents,
        read_document,
        refresh_document,
    )

    if args.path is not None:
        targets = [Path(args.path)]
    elif args.all_docs:
        targets = [document.path for document in list_documents(tree)]
    else:
        print("remote-docs refresh: name a PATH or pass --all", file=sys.stderr)
        return 2

    # The same guard `remote-docs add` applies. A refresh writes from a CLI
    # just as a capture does, so it bypasses the same hook.
    try:
        content_guard = _capture_content_guard(args, project_root)
        value_swapper = _capture_value_swapper(project_root)
    except _ContentGuardUnavailableError as exc:
        print(f"remote-docs refresh failed: {exc}", file=sys.stderr)
        return 1

    forced_verbatim = bool(getattr(args, "verbatim", False))
    fetchers: dict[bool, Any] = {}
    failed = 0
    for target in targets:
        provenance = read_document(target).provenance
        verbatim = forced_verbatim or (
            provenance is not None and provenance.fidelity is Fidelity.VERBATIM
        )
        # One resolution (and one fallback warning) per mode, not per document.
        if verbatim not in fetchers:
            fetchers[verbatim] = _resolve_and_announce_fetcher(args, verbatim=verbatim)
        fetcher = fetchers[verbatim]
        causes: list[str] = []
        outcome = refresh_document(
            target,
            fetch_fn=fetcher.fetch_fn,
            fidelity=fetcher.fidelity,
            fetch_method=fetcher.method,
            now=now,
            content_guard=content_guard,
            value_swapper=value_swapper,
            on_failure=causes.append,
        )
        print(f"{target}: {outcome.value}")
        for cause in causes:
            print(f"  {target}: {cause}")
        if outcome is RefreshOutcome.REFUSED:
            print(
                f"  {target}: upstream is now serving content the sensitive-content "
                "scanner rejects. The stored file was left untouched -- look at the "
                "source before refreshing again."
            )
        if outcome in (RefreshOutcome.FAILED, RefreshOutcome.UNREADABLE, RefreshOutcome.REFUSED):
            failed += 1
    return 1 if failed else 0


def cmd_find_comment_blocks(args: argparse.Namespace) -> int:
    """List long comment blocks under the given paths (Plan 00284 Task 3.1g).

    Deterministic finder feeding the ``hooks-daemon-docs-qa`` agent's
    worklist (Decision 7: verbose comments that function as documentation).
    Lists candidates only — never judges content, never blocks anything.

    Args:
        args: Parsed CLI arguments with ``paths`` (files/dirs), ``min_lines``
            and ``json_output``.

    Returns:
        0 when no blocks are found, 1 when findings are reported.
    """
    from claude_code_hooks_daemon.docs_qa.comment_finder import find_long_comment_blocks

    resolved_paths = [Path(p).resolve() for p in args.paths]
    findings = find_long_comment_blocks(resolved_paths, min_lines=args.min_lines)

    if getattr(args, "json_output", False):
        payload = [
            {
                "path": str(finding.path),
                "start_line": finding.start_line,
                "end_line": finding.end_line,
                "line_count": finding.line_count,
                "preview": finding.preview,
            }
            for finding in findings
        ]
        print(json.dumps(payload, indent=2))
    else:
        print(f"{len(findings)} finding(s)")
        for finding in findings:
            print(
                f"  {finding.path}:{finding.start_line}-{finding.end_line} "
                f"({finding.line_count} lines) {finding.preview}"
            )

    return 1 if findings else 0


def cmd_worktree_prune(args: argparse.Namespace) -> int:
    """``git worktree prune`` that spares the records the other side of a shared checkout may own.

    The safe route the ``R-GIT-WORKTREE-PRUNE-OTHER-SIDE`` guard names. Prints each record
    it spared and each it pruned.

    Returns:
        0 when the prune ran, 1 when it did not (the reasons go to stderr).
    """
    from claude_code_hooks_daemon.core.worktree_side import (
        WorktreeSide,
        classify_worktrees,
        prune_sparing_other_side,
    )

    repo_root = Path(getattr(args, "project_root", None) or get_project_path(None))
    try:
        before = {
            item.record.path
            for item in classify_worktrees(repo_root)
            if item.side is WorktreeSide.TRULY_GONE
        }
    except (RuntimeError, OSError) as exc:
        print(
            f"worktree-prune: not pruned: worktree records not classified: {exc}", file=sys.stderr
        )
        return 1
    outcome = prune_sparing_other_side(repo_root, timeout=Timeout.GIT_WORKTREE)
    for problem in outcome.problems:
        print(f"worktree-prune: not pruned: {problem}", file=sys.stderr)
    if not outcome.pruned:
        return 1
    try:
        after = {item.record.path for item in classify_worktrees(repo_root)}
    except (RuntimeError, OSError) as exc:
        print(f"worktree-prune: pruned, but the result could not be listed: {exc}", file=sys.stderr)
        return 1
    pruned = sorted(before - after)
    for path in outcome.spared:
        print(f"spared: {path} (may be live on the other side)")
    for path in pruned:
        print(f"pruned: {path}")
    if not outcome.spared and not pruned:
        print("nothing to prune")
    return 0


def _registered_worktree(git: "RunGit", repo_root: Path, name: str) -> "WorktreeRecord | None":
    """The worktree record git has registered under ``name``, or None.

    ``name`` matches a registered worktree by directory name or by path; a relative
    path is resolved against the repo root, since git lists absolute paths. The main
    checkout is never a match. Used only for a name the reaper's roots did not
    select, so the report can say the worktree exists rather than that it does not.
    """
    listing = git(repo_root, "worktree", "list", "--porcelain")
    if listing.returncode != 0:
        return None
    wanted = name.rstrip("/")
    resolved = Path(os.path.normpath(repo_root / wanted))
    for record in parse_worktree_porcelain(listing.stdout)[1:]:
        if record.path.name == wanted or record.path == resolved:
            return record
    return None


def _outside_roots_message(name: str, record: "WorktreeRecord") -> str:
    """Say a registered worktree exists but lies outside the roots `worktree-reap` covers."""
    from claude_code_hooks_daemon.core.worktree_paths import WORKTREE_DIR_PATTERNS

    roots = ", ".join(WORKTREE_DIR_PATTERNS)
    path = record.path
    message = (
        f"The worktree {name!r} exists at {path} but is outside the roots worktree-reap "
        f"covers ({roots}), so it is not reaped."
    )
    if record.head is None:
        return message + f" Check its work is on a remote before `git worktree remove {path}`."
    return message + (
        f" Its HEAD is {record.head}. Before removing it, check that commit is on a remote "
        f"with `git branch -r --contains {record.head}`: a detached HEAD on no remote branch "
        f"will lose its commits when the worktree is removed. If it is safe, remove it by "
        f"hand with `git worktree remove {path}` (never --force)."
    )


@_one_live_read_run
def cmd_worktree_reap(
    args: argparse.Namespace,
    *,
    run_fn: "RunGit | None" = None,
    age_fn: "WorktreeAgeFn | None" = None,
    process_cwds_fn: "ProcessCwdsFn | None" = None,
    blockers_fn: "WorktreeBlockersFn | None" = None,
    now_fn: "Callable[[], float] | None" = None,
    device_of_fn: "Callable[[Path], int] | None" = None,
    own_worktree_fn: "Callable[[], Path | None] | None" = None,
    before_reread_fn: "Callable[[Path], None] | None" = None,
    open_files_fn: "OpenFilesFn | None" = None,
) -> int:
    """Report stale agent worktrees, and remove them only when asked.

    ``now_fn``, ``device_of_fn`` and ``own_worktree_fn`` are the clock, device and
    own-worktree seams of the whole-worktree reap (``--reap --whole``, Plan 00665
    DESIGN-done-worktree-reap.md sections 1g, 1h and 2); ``before_reread_fn`` is
    called with each worktree after its scratch is moved and before the real re-read,
    a no-op in production, so a test can change the worktree in that window. Without
    ``--whole`` they are not read.

    Plan 00349 Task 2.1 decided report-and-offer over automatic reaping: the
    failure modes are asymmetric (accumulation costs disk and legibility;
    over-eager reaping destroys work that exists nowhere else), and the
    conservative predicate provably cannot clear every worktree, so a sweep
    would leave a residue needing a human anyway.

    **Doing nothing is the default.** Acting needs ``--reap``, so running this
    out of curiosity shows the situation and changes nothing.

    A refused worktree is printed WITH its reason rather than omitted — one
    that silently vanishes from the report looks handled.

    A worktree whose removal would lose a path (``worktree_blockers``: ignored
    content such as scratch, which ``git status`` does not list and a plain
    ``git worktree remove`` deletes) is kept, in the dry run too, unless the
    branch is proven merged and nothing holds the worktree: then ``--reap``
    deletes those leftovers with it (permanent, one event line).
    ``blockers_fn`` is the seam for that check.

    Returns:
        0 when every worktree was reapable (or there are none), 1 when at least
        one needs a human. The refusals are the actionable output.
    """
    from claude_code_hooks_daemon.config.models import ScratchConfig
    from claude_code_hooks_daemon.core import agent_ownership, branch_cleanup
    from claude_code_hooks_daemon.core.merged_worktree_disposal import (
        default_merged_proof,
        dispose_leftovers,
        merged_leftovers_disposable,
        project_scratch_config,
    )
    from claude_code_hooks_daemon.core.worktree_judging import (
        facts_for_state,
        is_other_side,
        unstarted_refusal,
    )
    from claude_code_hooks_daemon.core.worktree_paths import resolve_only_name
    from claude_code_hooks_daemon.core.worktree_reaping import (
        LiveReads,
        PruneOutcome,
        WorktreeState,
        collect_orphaned_branches,
        collect_skipped_merged_branches,
        collect_worktree_states,
        default_process_cwds,
        default_worktree_age,
        landed_proof_fn,
        landed_tip_proof_fn,
        proof_base_ref,
        prune_branch,
        reap_refusal_reason,
        reap_worktree,
    )
    from claude_code_hooks_daemon.core.worktree_verdict import (
        VerdictKind,
        WorktreeVerdict,
        judge_worktree,
        read_proof,
    )

    repo_root = Path(getattr(args, "project_root", None) or get_project_path(None))
    reap_config = _branches_config(repo_root)
    resolved_default = git_sync.resolve_default_branch(reap_config, repo_root)
    base_branch = getattr(args, "base_branch", None) or resolved_default
    if base_branch is None or resolved_default is None:
        print(
            "ERROR: cannot determine the default branch (branches.default is 'auto' and "
            "git names none); set branches.default",
            file=sys.stderr,
        )
        return 2
    # The base is the proof a deletion is measured against, so the caller does not
    # choose it: only the default or a declared integration line may be named.
    if base_branch != resolved_default and (
        branch_cleanup.validated_proof_target(repo_root, reap_config, resolved_default, base_branch)
        is None
    ):
        print(
            f"ERROR: --base-branch {base_branch} is not the default branch or a "
            "declared integration line, so it cannot prove a deletion safe",
            file=sys.stderr,
        )
        return 2
    if getattr(args, "whole", False):
        if not getattr(args, "reap", False):
            print("ERROR: --whole acts only with --reap", file=sys.stderr)
            return 2
        from claude_code_hooks_daemon.core.whole_worktree_reap import (
            DEFAULT_WALK_BUDGET_SECONDS,
            WholeReapSeams,
            collect_open_files,
            current_worktree,
            real_device,
            run_whole_reap,
        )

        budget = getattr(args, "walk_budget_seconds", None)
        return run_whole_reap(
            repo_root,
            WholeReapSeams(
                run_fn=run_fn if run_fn is not None else run_git,
                now_fn=now_fn if now_fn is not None else time.time,
                device_of_fn=device_of_fn if device_of_fn is not None else real_device,
                own_worktree_fn=(
                    own_worktree_fn if own_worktree_fn is not None else current_worktree
                ),
                process_cwds_fn=(
                    process_cwds_fn if process_cwds_fn is not None else default_process_cwds
                ),
                before_reread_fn=before_reread_fn,
                open_files_fn=open_files_fn if open_files_fn is not None else collect_open_files,
                walk_budget_seconds=(
                    DEFAULT_WALK_BUDGET_SECONDS if budget is None else float(budget)
                ),
            ),
            remote=reap_config.remote,
            base_branch=base_branch,
            branches=reap_config,
            only=tuple(dict.fromkeys(getattr(args, "only", None) or ())),
        )
    # Judged against what has landed on the remote, not a local base that may lag it
    # (#596); the local base stays a second proof target, so local merges count too.
    proof_base = proof_base_ref(repo_root, base_branch, remote=reap_config.remote)
    # One reading of the remote's heads serves the counts, every landed proof and every
    # branch delete of the run, so each is judged on the same view of the remote.
    live_reads = LiveReads(repo_root)
    proof_targets = tuple(dict.fromkeys((proof_base, base_branch)))
    landed_fn = landed_proof_fn(repo_root, proof_targets, live_heads_fn=live_reads)
    landed_tip_fn = landed_tip_proof_fn(repo_root, proof_targets, live_heads_fn=live_reads)
    # #696: a recorded no-value removal whose judged tip covers HEAD is a proof too.
    from claude_code_hooks_daemon.core.conceded_removals import conceded_removal_fn

    conceded_fn = conceded_removal_fn(repo_root, reap_config)
    reap = bool(getattr(args, "reap", False))
    reap_branches = bool(getattr(args, "reap_branches", False))
    raw_only = getattr(args, "only", None)
    if isinstance(raw_only, str):
        # A bare string would iterate as characters and match by substring.
        raise TypeError(f"--only must be a list of worktree names, not a string: {raw_only!r}")
    # Exact names, each once, in the order given.
    only: tuple[str, ...] = tuple(dict.fromkeys(raw_only or ()))

    collect_kwargs = {"run_fn": run_fn} if run_fn is not None else {}
    # `age_fn`/`process_cwds_fn` (Plan 00372) apply ONLY to the worktree
    # collector — `collect_orphaned_branches`, `reap_worktree` and
    # `prune_branch` below never accept either, so this call resolves all
    # three params to concrete, correctly-typed values itself rather than
    # reusing `collect_kwargs`: a single dict cannot hold three differently
    # typed values and still `**`-unpack against three differently typed
    # parameters, and passing either to a branch command would raise a
    # TypeError at runtime regardless.
    git = run_fn if run_fn is not None else run_git

    def collect() -> tuple[WorktreeState, ...]:
        return collect_worktree_states(
            repo_root,
            proof_base,
            run_fn=git,
            landed_fn=landed_fn,
            landed_tip_fn=landed_tip_fn,
            live_heads_fn=live_reads,
            conceded_fn=conceded_fn,
            age_fn=age_fn if age_fn is not None else default_worktree_age,
            process_cwds_fn=(
                process_cwds_fn if process_cwds_fn is not None else default_process_cwds
            ),
            only=only,
        )

    states = collect()
    # Plan 00352: a branch whose worktree has already gone is invisible to the
    # worktree collector, so it is reported here — the moment a human needs to
    # know is the moment they finish reaping its siblings. `--only` names a
    # WORKTREE, so the branch report is suppressed rather than filtered.
    orphans = (
        ()
        if only
        else collect_orphaned_branches(
            repo_root, base_branch, config=_branches_config(repo_root), **collect_kwargs
        )
    )
    # Plan 00571: merged branches with no worktree that pruning skips for their NAME
    # are named, so `--reap-branches` never silently leaves a merged branch behind.
    skipped_merged = (
        collect_skipped_merged_branches(
            repo_root, base_branch, config=_branches_config(repo_root), **collect_kwargs
        )
        if reap_branches and not only
        else ()
    )
    for name in skipped_merged:
        print(
            f"SKIPPED {name}: merged into {base_branch} with no worktree, but not agent-owned "
            f"(not agent-* or WorktreeCreate-recorded); delete it with "
            f"`{branch_cleanup.sweep_clean_command()}`"
        )
    if not states and not orphans and not only:
        print("No agent worktrees found.")
        return 0

    unmatched = 0
    if only:
        # Naming some narrows the TARGETS; it never overrides the predicate, so a
        # named worktree that is not reapable is still refused below. A name that
        # matches nothing is reported on its own and the others carry on.
        keys = [(state.name, state.branch) for state in states]
        chosen: set[int] = set()
        for name in only:
            match resolve_only_name(name, keys):
                case ():
                    # A typo that quietly does nothing reads exactly like success.
                    unmatched += 1
                    outside = _registered_worktree(git, repo_root, name)
                    if outside is None:
                        print(f"No agent worktree named {name!r}. Run without --only to list them.")
                    else:
                        print(_outside_roots_message(name, outside))
                case (hit,):
                    chosen.add(hit)
                case hits:
                    unmatched += 1
                    candidates = ", ".join(str(states[i].path) for i in hits)
                    print(
                        f"{name!r} names more than one worktree, so none was selected: "
                        f"{candidates}. Name one by its directory."
                    )
        states = tuple(state for i, state in enumerate(states) if i in chosen)

    # A live agent's worktree and branch are never reaped: a `running` work-queue
    # record or a git lock marks them, whatever the predicate below says.
    def read_holds() -> tuple[agent_ownership.RunningHolds | None, frozenset[Path] | None]:
        """The running holds and git-locked paths; None for either that cannot be read."""
        read = agent_ownership.read_running_holds(_daemon_untracked_dir(repo_root), repo_root)
        listing = git(repo_root, "worktree", "list", "--porcelain")
        if listing.returncode != 0:
            return read, None
        return read, frozenset(
            record.path for record in parse_worktree_porcelain(listing.stdout) if record.locked
        )

    scratch_cache: list[ScratchConfig | None] = []

    def project_scratch(repo: Path) -> ScratchConfig | None:
        """The project's scratch config, read once per run; None keeps scratch."""
        if not scratch_cache:
            scratch_cache.append(project_scratch_config(repo))
        return scratch_cache[0]

    def blockers_of(path: Path) -> Sequence[str]:
        # `is_reapable` reads `git status`, which lists no ignored file, and git
        # deletes ignored files on a plain remove: scratch would go with it.
        return (blockers_fn or branch_cleanup.worktree_blockers)(
            path, branch_cleanup.removal_regenerable()
        )

    def verdict_of(
        state: WorktreeState,
        holds: agent_ownership.RunningHolds | None,
        locked_paths: frozenset[Path] | None,
    ) -> WorktreeVerdict:
        """The one verdict (Plan 00646 Task 2.1); an empty process read is liveness unknown."""
        refusal = reap_refusal_reason(state) if is_other_side(state.side) else None
        if refusal is not None:
            # Made on the other side (or of unknown side): only that side can judge it,
            # and the refusal names that side and its route.
            return WorktreeVerdict(
                VerdictKind.HUMAN, refusal, foreign_side=True, names_worktree=True
            )
        return judge_worktree(
            facts_for_state(
                state,
                holds=holds,
                locked_paths=locked_paths,
                liveness_known=bool((process_cwds_fn or default_process_cwds)()),
                blockers=blockers_of,
                disposable_fn=lambda path, found: merged_leftovers_disposable(
                    path, found, run_fn=git, scratch=project_scratch(repo_root)
                ),
                unstarted=lambda: unstarted_refusal(
                    repo_root,
                    state.branch,
                    state.path,
                    grace_hours=reap_config.unstarted_grace_hours,
                ),
                run_fn=git,
            )
        )

    def reread(state: WorktreeState) -> tuple[WorktreeState | None, WorktreeVerdict | None]:
        """``state`` read afresh and judged again; None for both when it is no longer listed."""
        fresh = next((found for found in collect() if found.path == state.path), None)
        if fresh is None:
            return None, None
        return fresh, verdict_of(fresh, *read_holds())

    holds, locked_paths = read_holds()
    refused = 0
    # F-BYPS L1: an evacuation takes time, so after one, nothing read before it
    # is trusted: each later worktree is read again.
    asked = False
    for state in states:
        verdict = verdict_of(state, holds, locked_paths)
        if verdict.kind is VerdictKind.REMOVE and asked:
            fresh, fresh_verdict = reread(state)
            if fresh is None or fresh_verdict is None:
                refused += 1
                print(f"KEEP    {state.name}: no longer listed as an agent worktree")
                continue
            state, verdict = fresh, fresh_verdict
        if verdict.kind is not VerdictKind.REMOVE:
            refused += 1
            print(f"KEEP    {verdict.line(state.name)}")
            continue
        # What the verdict rests on, read now and compared again at the removal.
        proof = read_proof(state.path, run_fn=git) if reap else None
        if reap and proof is None:
            refused += 1
            print(f"KEEP    {state.name}: its tip and status could not be read, so no proof")
            continue
        if proof is not None and proof.tip != state.tip:
            refused += 1
            print(
                f"KEEP    {state.name}: the tip it was judged at "
                f"({(state.tip or 'unreadable')[:12]}) is not the tip now ({proof.tip[:12]}), "
                "so nothing was removed"
            )
            continue
        if verdict.dispose_first:
            # Plan 00657: a proven-merged worktree's leftovers are deleted, never archived.
            from claude_code_hooks_daemon.core.scratch_deletion import EVENTS_FILE_NAME

            # #962: the dry run reads every refusal the delete reads, so both give one verdict.
            disposal = dispose_leftovers(
                state.path,
                events_path=repo_root / "untracked" / EVENTS_FILE_NAME,
                prove_merged=default_merged_proof(reap_config, resolved_default, run_fn=git),
                run_fn=git,
                scratch=project_scratch(repo_root),
                dry_run=not reap,
            )
            if disposal.offered:
                for line in disposal.lines:
                    print(line)
            elif not reap:
                for line in disposal.lines:
                    print(line)
                refused += 1
                continue
            else:
                for line in disposal.lines:
                    print(line)
                if not disposal.deleted:
                    refused += 1
                    continue
                proof = read_proof(state.path, run_fn=git)
                if proof is None or proof.tip != state.tip or proof.changed:
                    refused += 1
                    print(f"KEEP    {state.name}: it changed while its leftovers were deleted")
                    continue
                fresh, fresh_verdict = reread(state)
                if fresh is None or fresh_verdict is None:
                    refused += 1
                    print(f"KEEP    {state.name}: no longer listed as an agent worktree")
                    continue
                state, verdict = fresh, fresh_verdict
                asked = True
        if verdict.blockers:
            refused += 1
            print(
                f"KEEP    {state.name}: {branch_cleanup.blockers_line(state.path, verdict.blockers)}"
            )
            continue
        # The state carries the path git reported. Rebuilding it here picked
        # `.claude/worktrees/` unconditionally, which named a path that does
        # not exist for every worktree under the other sanctioned root.
        outcome = reap_worktree(
            repo_root,
            state,
            blockers_fn=blockers_of,
            dry_run=not reap,
            proof=proof,
            run_fn=git,
            live_heads_fn=live_reads,
            branches=reap_config,
            conceded_fn=conceded_fn,
        )
        if outcome.blocked:
            refused += 1
            print(f"KEEP    {outcome.detail}")
            continue
        # Under `--reap` an unremoved worktree means git refused or failed, which
        # is not a dry run: nothing about the run was hypothetical.
        label = "REAPED " if outcome.removed else ("FAILED " if reap else "DRY-RUN")
        print(f"{label} {outcome.detail}")

    if asked:
        # A hold put on during the question must stop a branch prune too.
        holds, _locked = read_holds()
    unmerged = 0
    for branch in orphans:
        if holds is None:
            print(
                f"ORPHAN  {branch.name}: the work queue could not be read, so a running agent "
                "cannot be ruled out; left alone"
            )
            continue
        if branch.name in holds.branches:
            print(f"ORPHAN  {branch.name}: a running work-queue agent owns it; left alone")
            continue
        # `--reap-branches` is deliberately NOT folded into `--reap`: someone
        # with `--reap` in a script agreed to remove worktrees and the branches
        # attached to them, and must not start deleting standalone branches
        # because this command learned a new trick.
        try:
            branch_outcome = prune_branch(
                repo_root,
                branch,
                base_branch=base_branch,
                dry_run=not reap_branches,
            )
        except subprocess.CalledProcessError as exc:
            # An unclassifiable git failure (an expired budget) deleted nothing.
            logger.warning("worktree-reap: git failed pruning %s: %s", branch.name, exc)
            branch_outcome = PruneOutcome(
                branch.name,
                deleted=False,
                kept=True,
                detail=f"kept the branch {branch.name}: git failed ({exc.stderr or exc.returncode})",
            )
        label = (
            "PRUNED " if branch_outcome.deleted else "KEPT   " if branch_outcome.kept else "ORPHAN "
        )
        print(f"{label} {branch_outcome.detail}")
        # A merged branch the delete was asked to remove and did not is as much a
        # leftover as an unmerged one: the exit code must say so.
        if branch_outcome.kept or (not branch_outcome.deleted and not branch.merged_into_base):
            unmerged += 1

    if not reap:
        # "need a human" was the wording here, and it was false: nothing about
        # a refusal requires a human, and no rule blocks `git worktree remove`.
        # Five worktrees were handed to the owner across several sessions on
        # the strength of that phrase alone (Plan 00380).
        print(
            f"\n{len(states) - refused} reapable, {refused} refused pending "
            "inspection. Nothing was changed."
        )
        print("Re-run with --reap to remove the reapable ones and their branches.")
    if orphans and not reap_branches:
        print(
            f"{len(orphans)} branch(es) have no worktree at all. "
            "Re-run with --reap-branches to delete the merged ones."
        )
    return 1 if refused or unmerged or unmatched else 0


def cmd_skill_scan(args: argparse.Namespace) -> int:
    """Run the skill-opportunity scan pipeline (Plan 00274).

    Mines Claude Code session transcripts for repeated workloads and
    recurring points of confusion, and writes a report to
    ``untracked/reports/`` embedding the judging rubric. The judging is done
    by an in-session subagent dispatched at the report (Decision 9) — this
    command never invokes a model.

    Works with the ``skill_opportunity_detector`` handler disabled — a
    manual run is consent by definition; ``enabled`` gates only the
    SessionStart advisory.

    Returns:
        0 on any completed run (including model-stage skips — fail-open),
        2 when the project root cannot be resolved.
    """
    from datetime import date

    from claude_code_hooks_daemon.config.models import Config
    from claude_code_hooks_daemon.constants.handlers import HandlerID
    from claude_code_hooks_daemon.skill_scan.constants import (
        REPORTS_DIR_NAME,
        STATE_FILE_NAME,
    )
    from claude_code_hooks_daemon.skill_scan.extraction import derive_transcript_dir
    from claude_code_hooks_daemon.skill_scan.models import SkillScanOptions
    from claude_code_hooks_daemon.skill_scan.pipeline import run_scan
    from claude_code_hooks_daemon.skill_scan.state import (
        is_advisory_due,
        load_state,
        record_attempt,
        record_success,
    )
    from claude_code_hooks_daemon.utils.secret_redaction import (
        get_cached_secret_terms,
        resolve_secret_word_list_path,
    )

    resolved_root = resolve_tree_root(args)
    if resolved_root is None:
        return 2
    project_root = resolved_root

    config = Config.load_or_default(Config.project_config_path(project_root))
    options = SkillScanOptions.from_dict(
        handler_options(
            config.handlers.session_start.get(HandlerID.SKILL_OPPORTUNITY_DETECTOR.config_key)
        )
    )

    state_path = _daemon_untracked_dir(project_root) / STATE_FILE_NAME
    force = bool(getattr(args, "force", False))
    dry_run = bool(getattr(args, "dry_run", False))
    if not force and not dry_run:
        if not is_advisory_due(load_state(state_path), options.check_interval_days):
            print(
                "Skill scan not due yet (last scan within "
                f"{options.check_interval_days} days). Use --force to run anyway."
            )
            return 0

    configured_word_list = handler_options(
        config.handlers.pre_tool_use.get(HandlerID.SENSITIVE_CONTENT.config_key)
    ).get("secret_word_list_path")
    secret_terms = get_cached_secret_terms(
        resolve_secret_word_list_path(configured_word_list, project_root)
    )

    result = run_scan(
        project_root=project_root,
        options=options,
        report_dir=project_root / "untracked" / REPORTS_DIR_NAME,
        secret_terms=secret_terms,
        today=date.today(),
        dry_run=dry_run,
        window_days=getattr(args, "window_days", None),
    )

    stats = result.stats
    print(
        f"files={stats.files} lines={stats.lines} user_records={stats.user_records} "
        f"genuine={stats.genuine} unparseable={stats.unparseable}"
    )
    if dry_run:
        print("--- DRY RUN: digest that would be sent to the model ---")
        print(result.digest)
        return 0

    if stats.genuine == 0:
        # An empty window is NOT recorded as a completed scan: a missing or
        # mistyped transcript directory would otherwise silence the advisory
        # for the whole interval. Record an attempt (quietens nagging for a
        # day) and name the directory that was read so the operator can check.
        transcript_dir = (
            Path(options.transcript_dir)
            if options.transcript_dir is not None
            else derive_transcript_dir(project_root)
        )
        print(
            f"WARNING: no genuine prompts found in transcript directory "
            f"{transcript_dir} — check the path if this is unexpected. "
            "Not recording a completed scan; the advisory will retry."
        )
        record_attempt(state_path)
    elif result.report_path is not None:
        record_success(state_path, report_path=str(result.report_path))
    if result.report_path is not None:
        print(f"Report written: {result.report_path}")
        print(
            "Next: dispatch a subagent at this report — it judges the prompt "
            "under '## Judging' and its answer is appended under '## Findings'. "
            "Human review before any skill is created."
        )
    return 0


def _housekeeping_run_refusal(
    args: argparse.Namespace, run_step: str, runnable: tuple[str, ...]
) -> str:
    """Why ``housekeeping --run STEP`` may not run; "" when it may.

    A mutating step never falls back to auto-detecting the project from the
    working directory (Plan 00474 N768): a parse that lost the root would
    otherwise act on whichever checkout the caller stood in. ``bin/hooks-daemon``
    always names it.
    """
    if run_step not in runnable:
        return f"--run cannot execute {run_step!r}; runnable steps: {', '.join(runnable)}"
    if getattr(args, "list_steps", False) or getattr(args, "apply", None):
        return "--run cannot be combined with --list or --apply; run it on its own"
    if getattr(args, "project_root", None) is None:
        return (
            "--run needs an explicit --project-root (the daemon wrapper passes one); "
            "it never acts on a project found from the working directory"
        )
    return ""


def cmd_housekeeping(args: argparse.Namespace) -> int:
    """Print the full housekeeping pass as a procedure (Plan 00330 Phase 3).

    The routed ``housekeeping`` skill subcommand lands here. Nothing runs in
    this process: the procedure names every step in pass order with the
    command that runs it and its disposition (RUN or HELD), and the agent
    dispatches one sub-agent per step. A HELD step -- every mutating step
    except the idempotent formatters -- is released only by naming it on
    ``--apply``.

    ``--run STEP`` is the one exception: it executes a step in-process, and
    only a step in ``RUNNABLE_STEP_NAMES`` -- the unconfirmed scratch apply
    (Plan 00627 R13), which is how that step acts with no terminal question.

    Returns:
        0 when the procedure (or ``--list``) was printed, 2 when ``--apply``
        names an unknown step, ``--run`` names a step it cannot run, or the
        project root is not a directory; with ``--run``, the step's own code.
    """
    from claude_code_hooks_daemon.daemon.housekeeping import (
        HOUSEKEEPING_STEPS,
        RUNNABLE_STEP_NAMES,
        UnknownStepError,
        plan_pass,
        render_procedure,
    )

    run_step: str | None = getattr(args, "run_step", None)
    if run_step is not None:
        refusal = _housekeeping_run_refusal(args, run_step, RUNNABLE_STEP_NAMES)
        if refusal:
            print(f"ERROR: {refusal}", file=sys.stderr)
            return 2

    project_root = resolve_tree_root(args)
    if project_root is None:
        return 2

    if run_step is not None:
        return run_scratch_sweep_apply_step(project_root)

    if bool(getattr(args, "list_steps", False)):
        for step in HOUSEKEEPING_STEPS:
            kind = "mutating" if step.mutates else "report-only"
            gate = ", confirmation required" if step.confirmation_required else ""
            print(f"{step.name:<24} {kind}{gate}: {step.purpose}")
        return 0

    try:
        planned = plan_pass(apply=list(getattr(args, "apply", None) or []))
    except UnknownStepError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    # The wrapper the procedure prints in front of each verb: a client
    # install carries it under the daemon clone, self-install at the root.
    client_wrapper = project_root / ".claude" / "hooks-daemon" / "bin" / "hooks-daemon"
    cli = client_wrapper if client_wrapper.is_file() else project_root / "bin" / "hooks-daemon"
    reports_dir = str(getattr(args, "reports_dir", None) or "untracked/reports")
    print(render_procedure(planned, cli=str(cli), reports_dir=reports_dir))
    return 0


def _report_transcripts_root(args: argparse.Namespace, project_root: Path) -> Path:
    """The transcripts directory a report reads: ``--transcripts-dir``, else derived.

    A derived directory that does not exist is named on stderr. The report
    still runs (a fresh project has no transcripts yet), but an empty report
    must never hide WHERE it looked (00466 N27).
    """
    from claude_code_hooks_daemon.utils.claude_config import claude_project_dir

    override = getattr(args, "transcripts_dir", None)
    if override:
        return Path(override)
    try:
        return claude_project_dir(project_root, must_exist=True)
    except FileNotFoundError as e:
        print(f"NOTE: {e}; reporting no transcripts.", file=sys.stderr)
        return claude_project_dir(project_root)


def cmd_tool_report(args: argparse.Namespace) -> int:
    """Produce the tools-vs-tokens usage report (Plan 00293).

    Scans the project's Claude Code session transcripts for per-tool call
    counts, pairs them with the measured schema token costs, and prints a
    ranked recommendation report. RECOMMENDS only — nothing is disabled.
    Privacy: only tool names and counts are read out of the transcripts;
    content never reaches the report.

    Args:
        args: Parsed CLI arguments with optional ``project_root``,
            ``transcripts_dir`` (override for tests/unusual layouts),
            ``json_output`` and ``no_write``.

    Returns:
        0 on success (a project with no transcripts yet still reports),
        2 on operational errors.
    """
    from claude_code_hooks_daemon.config.models import Config
    from claude_code_hooks_daemon.tool_report.analyser import analyse_transcripts
    from claude_code_hooks_daemon.tool_report.plugin_costs import plugin_listing_costs
    from claude_code_hooks_daemon.tool_report.report import (
        build_report,
        render_markdown,
        report_to_json,
    )
    from claude_code_hooks_daemon.utils.claude_plugins import resolve_enabled_plugins

    resolved_root = resolve_tree_root(args)
    if resolved_root is None:
        return 2
    project_root = resolved_root
    config = Config.load_or_default(Config.project_config_path(project_root))

    transcripts_root = _report_transcripts_root(args, project_root)

    summary = analyse_transcripts(transcripts_root)
    report = build_report(
        summary,
        never_want=config.tool_policy.never_want_map(),
        low_use_max_calls=config.tool_policy.low_use_max_calls,
        plugin_costs=plugin_listing_costs(resolve_enabled_plugins(project_root)),
    )
    markdown = render_markdown(report)
    payload = report_to_json(report)

    if getattr(args, "json_output", False):
        print(json.dumps(payload, indent=2))
    else:
        print(markdown)

    if not getattr(args, "no_write", False):
        reports_dir = _daemon_untracked_dir(project_root) / "reports"
        try:
            reports_dir.mkdir(parents=True, exist_ok=True)
            (reports_dir / "tool-report.md").write_text(markdown, encoding="utf-8")
            (reports_dir / "tool-report.json").write_text(
                json.dumps(payload, indent=2) + "\n", encoding="utf-8"
            )
        except OSError as exc:
            print(f"ERROR: cannot write report files: {exc}", file=sys.stderr)
            return 2
        if not getattr(args, "json_output", False):
            print(f"Report written to {reports_dir}/tool-report.{{md,json}}")

    return 0


def cmd_block_report(args: argparse.Namespace) -> int:
    """Produce the rule and handler block-frequency report (Plan 00116, Plan 00644).

    Scans the project's Claude Code session transcripts for hook DENY
    events, attributes each to a rule and a blocking handler by deny-message
    fingerprint, and prints a per-rule table with a recommended
    ``claude_md.hot_rules.add`` list (denies >= ``min_blocks`` AND distinct
    agents >= ``min_agents``) plus a frequency-only handler table.
    RECOMMENDS only: the committed config is the contract the injector reads.
    With ``--export`` it instead writes ``block-report-export.json``: per-rule
    counts for library rules only, with no paths, ids or text. Privacy: only
    rule and handler names and counts are read out of the transcripts.

    Args:
        args: Parsed CLI arguments with optional ``project_root``,
            ``transcripts_dir`` (override for tests/unusual layouts),
            ``json_output``, ``no_write`` and ``export``.

    Returns:
        0 on success (a project with no transcripts yet still reports),
        2 on operational errors.
    """
    from claude_code_hooks_daemon.block_report.analyser import analyse_transcripts
    from claude_code_hooks_daemon.block_report.report import (
        build_export,
        build_report,
        render_markdown,
        report_to_json,
    )
    from claude_code_hooks_daemon.config.models import Config

    resolved_root = resolve_tree_root(args)
    if resolved_root is None:
        return 2
    project_root = resolved_root
    config = Config.load_or_default(Config.project_config_path(project_root))
    promotion = config.claude_md.promotion

    # Plan 00430: without this, handler discovery cannot construct the five
    # handlers that read ProjectContext.project_root() in __init__, so their
    # rule IDs are missing from the attribution index and their denies land
    # in unattributed_denies. Degrades exactly as before (no config file
    # found, or an invalid one) rather than erroring — see
    # _init_project_context_for_cli's own docstring for the failure modes.
    _init_project_context_for_cli(args)

    transcripts_root = _report_transcripts_root(args, project_root)

    summary = analyse_transcripts(transcripts_root)

    if getattr(args, "export", False):
        from claude_code_hooks_daemon.version import __version__

        export = build_export(summary, daemon_version=__version__)
        if getattr(args, "json_output", False):
            print(json.dumps(export, indent=2))
        if not getattr(args, "no_write", False):
            reports_dir = _daemon_untracked_dir(project_root) / "reports"
            try:
                reports_dir.mkdir(parents=True, exist_ok=True)
                (reports_dir / "block-report-export.json").write_text(
                    json.dumps(export, indent=2) + "\n", encoding="utf-8"
                )
            except OSError as exc:
                print(f"ERROR: cannot write export file: {exc}", file=sys.stderr)
                return 2
            if not getattr(args, "json_output", False):
                print(f"Export written to {reports_dir}/block-report-export.json")
        return 0

    report = build_report(
        summary,
        promoted_handlers=promotion.promoted_handlers,
        hot_rule_ids=config.claude_md.hot_rules.effective_ids(),
        min_blocks=promotion.min_blocks,
        min_agents=promotion.min_agents,
    )
    markdown = render_markdown(report)
    payload = report_to_json(report)

    if getattr(args, "json_output", False):
        print(json.dumps(payload, indent=2))
    else:
        print(markdown)

    if not getattr(args, "no_write", False):
        reports_dir = _daemon_untracked_dir(project_root) / "reports"
        try:
            reports_dir.mkdir(parents=True, exist_ok=True)
            (reports_dir / "block-report.md").write_text(markdown, encoding="utf-8")
            (reports_dir / "block-report.json").write_text(
                json.dumps(payload, indent=2) + "\n", encoding="utf-8"
            )
        except OSError as exc:
            print(f"ERROR: cannot write report files: {exc}", file=sys.stderr)
            return 2
        if not getattr(args, "json_output", False):
            print(f"Report written to {reports_dir}/block-report.{{md,json}}")

    return 0


_EXPLAIN_UNKNOWN_RULE_HINT = "Run 'hooks-daemon explain-rule --list' to see every known rule ID."
# Last line of `explain-rule --list` (TOOLING-SPEC 5.1c: a listing gives the route to full docs).
_EXPLAIN_RULE_LIST_FOOTER = "Full detail for any rule: hooks-daemon explain-rule <ID>"
_EXPLAIN_UNKNOWN_HANDLER_HINT = (
    "Run 'hooks-daemon explain-handler --list' to see every known handler name "
    "(including advisory handlers with no declared rules, which "
    "'explain-rule --list' omits), or 'hooks-daemon explain-rule --list' for rule IDs."
)


def _find_config_file_for_cli(args: argparse.Namespace) -> Path | None:
    """Best-effort ``hooks-daemon.yaml`` lookup for CLI commands that must run
    without a validated installation.

    Deliberately NOT ``get_project_path``/``resolve_tree_root``: both can
    print an error and ``sys.exit`` when no valid installation is found,
    which would break the Task 6.1 robustness requirement that
    ``explain-rule``/``explain-handler`` (and every other caller of this
    helper — Plan 00430 widened it beyond enumeration to ``block-report``)
    work without a running daemon (and, by extension, without a fully
    validated installation). This returns ``None`` instead so the caller can
    degrade to whatever it does without ``ProjectContext`` — some handlers
    are then skipped, exactly as ``DocsGenerator`` already tolerates.

    Args:
        args: Parsed CLI arguments, optionally carrying ``project_root``.

    Returns:
        Path to an existing ``hooks-daemon.yaml``, or ``None``.
    """
    override = getattr(args, "project_root", None)
    if override:
        candidate = Path(override) / ".claude" / "hooks-daemon.yaml"
        return candidate if candidate.exists() else None

    current = Path.cwd()
    while current != current.parent:
        if not is_inside_daemon_directory(current):
            candidate = current / ".claude" / "hooks-daemon.yaml"
            if candidate.exists():
                return candidate
        current = current.parent
    return None


def _init_project_context_for_cli(args: argparse.Namespace) -> None:
    """Initialise ``ProjectContext`` for a CLI command, if possible.

    Handler constructors that read ``ProjectContext.project_root()`` (e.g.
    ``markdown_organization``, ``npm_command``) raise otherwise, and are
    silently skipped by ``collect_handler_rules`` — losing their rules from
    ``explain-rule`` and their denies from ``block-report`` attribution
    (Plan 00430). A no-op if already initialised (idempotent, safe to call
    from every command below) or if no config file can be found — the
    caller then runs exactly as degraded as it did before this call existed.

    Args:
        args: Parsed CLI arguments, optionally carrying ``project_root``.
    """
    if ProjectContext.is_initialized():
        return
    config_file = _find_config_file_for_cli(args)
    if config_file is None:
        return
    try:
        ProjectContext.initialize(config_file)
    except (ValueError, RuntimeError) as exc:
        logger.debug(
            "Could not initialise ProjectContext for rule lookup from %s",
            config_file,
            exc_info=True,
        )
        print(
            f"WARNING: could not initialise project context from {config_file}: {exc}",
            file=sys.stderr,
        )


def _dbf_classification_line(defect_class: DefectClass | None) -> str:
    """The line saying whether a handler is a Defence (owner ruling C1) or a guardrail."""
    if defect_class is None:
        return DefenceBeforeFix.GUARDRAIL_LINE
    return DefenceBeforeFix.defence_line(defect_class)


def _print_check_entry(check: "CheckEntry") -> None:
    """Print a plan-QA / docs-QA check: its statement and the umbrella rule(s) to read next."""
    print(f"Check: {check.check_id}")
    print(f"Stages: {', '.join(check.stages)}")
    print()
    print(check.statement)
    print()
    if check.umbrella_rule_ids:
        for rule_id in check.umbrella_rule_ids:
            print(f"Reported under {rule_id}: hooks-daemon explain-rule {rule_id}")
    else:
        print("Reported only by the advisory session-start sweep; no deny names it.")


def cmd_explain_rule(args: argparse.Namespace) -> int:
    """Print the full verbatim detail for a rule, or list every known rule ID.

    Plan 00116 Task 6.1, Decision F. Enumeration is fully dynamic — it walks
    the handlers package directly (no daemon required), so a rule declared
    by any handler's ``get_rules()`` is found automatically, including
    handlers migrated after this command was written.

    Args:
        args: Parsed CLI arguments with ``rule_id`` (optional positional)
            and ``list_rules`` (``--list`` flag).

    Returns:
        0 on success (detail printed, or the full list printed); 1 if the
        rule ID is unknown or missing with no ``--list``.
    """
    from claude_code_hooks_daemon.core.rule import RuleFormatter
    from claude_code_hooks_daemon.rule_explain.checks import (
        collect_check_entries,
        find_check,
        near_check_matches,
    )
    from claude_code_hooks_daemon.rule_explain.lookup import (
        discover_handler_rules,
        find_rule,
        near_rule_matches,
    )

    _init_project_context_for_cli(args)
    handlers = discover_handler_rules(include_project_handlers=True)

    if getattr(args, "list_rules", False):
        for handler in handlers:
            for rule in handler.rules:
                print(f"{rule.rule_id}\t{handler.config_key}\t{rule.blocked}")
        print(_EXPLAIN_RULE_LIST_FOOTER)
        return 0

    rule_id = getattr(args, "rule_id", None)
    if not rule_id:
        print(
            "ERROR: explain-rule requires a rule ID, or --list to see every known rule.",
            file=sys.stderr,
        )
        return 1

    found = find_rule(handlers, rule_id)
    if found is None:
        check_entries = collect_check_entries()
        check = find_check(check_entries, rule_id)
        if check is not None:
            _print_check_entry(check)
            return 0
        typed = rule_id.strip().lower().removeprefix("r-")
        suggestions = sorted(
            {*near_rule_matches(handlers, rule_id), *near_check_matches(check_entries, rule_id)},
            key=lambda name: (
                -difflib.SequenceMatcher(None, typed, name.lower().removeprefix("r-")).ratio(),
                name,
            ),
        )
        print(f"ERROR: unknown rule ID: {rule_id}", file=sys.stderr)
        if suggestions:
            print(f"Did you mean: {', '.join(suggestions)}?", file=sys.stderr)
        print(_EXPLAIN_UNKNOWN_RULE_HINT, file=sys.stderr)
        return 1

    handler, rule = found
    formatter = RuleFormatter()
    print(f"Rule: {rule.rule_id}")
    print(f"Handler: {handler.config_key} ({handler.class_name})")
    print()
    print(formatter.verbose(rule))
    print()
    print(_dbf_classification_line(handler.defect_class))
    print(DefenceBeforeFix.EXPLAIN_LINE)
    return 0


def cmd_explain_handler(args: argparse.Namespace) -> int:
    """Print a handler's rules (IDs + terse) plus its get_claude_md() text,
    or list every known handler name.

    Plan 00116 Task 6.1, Decision F. ``--list`` (Plan 00295 Task 3.4) exists
    because ``explain-rule --list`` enumerates RULES, not handlers -- an
    advisory handler with no declared ``Rule`` objects (most of this
    daemon's SessionStart advisories) never appears there, even though
    ``explain-handler <name>`` answers it fine. This command's own listing
    walks the same ``discover_handler_rules()`` result directly, so a
    rules-less handler is never omitted.

    Args:
        args: Parsed CLI arguments with ``name`` (optional positional) — a
            config key (e.g. ``destructive_git``) or a class name,
            case-insensitive — and ``list_handlers`` (``--list`` flag).

    Returns:
        0 on success (detail printed, or the full list printed); 1 if the
        handler name is unknown or missing with no ``--list``.
    """
    from claude_code_hooks_daemon.core.rule import RuleFormatter
    from claude_code_hooks_daemon.rule_explain.lookup import (
        discover_handler_rules,
        find_handler,
        near_handler_matches,
    )

    _init_project_context_for_cli(args)
    handlers = discover_handler_rules(include_project_handlers=True)

    if getattr(args, "list_handlers", False):
        for handler_entry in handlers:
            print(
                f"{handler_entry.config_key}\t{handler_entry.class_name}\t"
                f"{len(handler_entry.rules)} rule(s)"
            )
        return 0

    name = getattr(args, "name", None) or ""
    if not name:
        print(
            "ERROR: explain-handler requires a handler name, or --list to see every known handler.",
            file=sys.stderr,
        )
        return 1

    handler = find_handler(handlers, name)
    if handler is None:
        suggestions = near_handler_matches(handlers, name)
        print(f"ERROR: unknown handler: {name}", file=sys.stderr)
        if suggestions:
            print(f"Did you mean: {', '.join(suggestions)}?", file=sys.stderr)
        print(_EXPLAIN_UNKNOWN_HANDLER_HINT, file=sys.stderr)
        return 1

    print(f"Handler: {handler.config_key} ({handler.class_name})")
    print()

    if handler.rules:
        formatter = RuleFormatter()
        print("Rules:")
        for rule in handler.rules:
            print(f"  {formatter.terse(rule)}")
        print()
    else:
        print("Rules: (none declared)")
        print()

    if handler.claude_md:
        print("CLAUDE.md guidance:")
        print(handler.claude_md)
    else:
        print("CLAUDE.md guidance: (none)")

    print()
    print(_dbf_classification_line(handler.defect_class))
    print(DefenceBeforeFix.EXPLAIN_LINE)
    return 0


_STATUS_LINE_EVENT_DIR = "status_line"


class _StatusLineSegmentEntry:
    """One status-line handler's explanation, resolved for `status-line-explained`.

    Deliberately not a frozen dataclass: ``error`` is set in place when
    ``explain_segment()`` raises, and this type never leaves this module.
    """

    __slots__ = ("class_name", "config_key", "enabled", "error", "explanation", "priority")

    def __init__(
        self,
        *,
        config_key: str,
        class_name: str,
        enabled: bool,
        priority: int,
    ) -> None:
        self.config_key = config_key
        self.class_name = class_name
        self.enabled = enabled
        self.priority = priority
        self.explanation: SegmentExplanation | None = None
        self.error: str | None = None


def _collect_status_line_segment_entries(
    project_root: Path | None,
) -> list[_StatusLineSegmentEntry]:
    """Discover every status-line handler and resolve its explanation.

    Resolution never aborts the whole command: a handler that fails to
    instantiate or whose ``explain_segment()`` raises is recorded with
    ``error`` set rather than dropped, mirroring
    ``rule_explain.lookup.collect_handler_rules``' one-broken-handler
    guarantee.

    Args:
        project_root: Resolved project root, or ``None`` if unresolvable
            (config/enabled-state then defaults to "no config found").

    Returns:
        One entry per discovered status-line handler class, sorted by
        resolved priority (status-line order — lower priority renders first).
    """
    from claude_code_hooks_daemon.constants.config import resolve_priority
    from claude_code_hooks_daemon.handlers.registry import (
        HandlerRegistry,
        _get_config_key,
        event_dir_name_matches_module,
        handler_is_enabled,
    )

    event_config: dict[str, Any] = {}
    if project_root is not None:
        config_path = project_root / ".claude" / "hooks-daemon.yaml"
        if config_path.exists():
            try:
                config = Config.load(config_path)
                event_config = config.handlers.model_dump().get(_STATUS_LINE_EVENT_DIR) or {}
            except (PydanticValidationError, OSError, ValueError) as exc:
                log_and_continue(
                    logger,
                    exc,
                    reason="an unloadable config leaves every status-line segment listed with its default enablement and priority; the explanation is still useful and config errors are reported by their own commands",
                    level=logging.DEBUG,
                )

    registry = HandlerRegistry()
    registry.discover()

    entries: list[_StatusLineSegmentEntry] = []
    for handler_class_name in registry.list_handlers():
        handler_class = registry.get_handler_class(handler_class_name)
        if handler_class is None:
            continue
        if not event_dir_name_matches_module(_STATUS_LINE_EVENT_DIR, handler_class.__module__):
            continue

        config_key = _get_config_key(handler_class_name)
        handler_config = event_config.get(config_key) or {}

        try:
            instance = handler_class()
        except Exception as exc:
            logger.exception(
                "Failed to instantiate %s for status-line-explained", handler_class_name
            )
            entry = _StatusLineSegmentEntry(
                config_key=config_key, class_name=handler_class_name, enabled=False, priority=0
            )
            entry.error = f"could not instantiate: {exc}"
            entries.append(entry)
            continue

        enabled = handler_is_enabled(
            event_config, config_key, instance.tags, default_enabled=handler_class.default_enabled
        )
        priority = resolve_priority(handler_config, instance.priority)
        entry = _StatusLineSegmentEntry(
            config_key=config_key,
            class_name=handler_class_name,
            enabled=enabled,
            priority=priority,
        )
        if not isinstance(instance, StatusLineSegmentHandler):
            # Every module under handlers/status_line/ is expected to subclass
            # StatusLineHandlerBase (== StatusLineSegmentHandler); this is a
            # defensive narrowing (satisfies mypy) as much as a real guard
            # against a future module that does not.
            entry.error = f"{handler_class_name} does not implement explain_segment()"
            entries.append(entry)
            continue
        try:
            entry.explanation = instance.explain_segment()
        except Exception as exc:
            logger.exception("explain_segment() failed for %s", handler_class_name)
            entry.error = str(exc)
        entries.append(entry)

    entries.sort(key=lambda e: e.priority)
    return entries


def _render_status_line_explained_text(entries: list[_StatusLineSegmentEntry]) -> None:
    """Print the text-mode rendering: a reference icon line, then per-segment detail."""
    enabled_entries = [e for e in entries if e.enabled and e.explanation is not None]
    disabled_entries = [e for e in entries if not e.enabled]
    broken_entries = [e for e in entries if e.enabled and e.explanation is None]

    icon_line = " | ".join(
        "".join(e.explanation.glyphs)
        for e in enabled_entries
        if e.explanation and e.explanation.glyphs
    )
    print(
        "Status line, in priority order (REFERENCE line — glyphs shown together; "
        "a live render also needs session-only data, such as the model, context "
        "%, and current directory, that this command cannot see):"
    )
    print()
    print(f"  {icon_line}" if icon_line else "  (no segment currently renders a glyph)")
    print()

    for e in enabled_entries:
        explanation = e.explanation
        assert explanation is not None
        glyph_text = " ".join(explanation.glyphs) if explanation.glyphs else "(no glyph)"
        print(f"{explanation.name}  [{e.config_key}]")
        print(f"  {glyph_text}")
        print(f"  What it is: {explanation.what_it_is}")
        print(f"  How to read it: {explanation.how_to_read}")
        print(f"  Right now: {explanation.current_value}")
        print()

    if broken_entries:
        print("Failed to explain (enabled, but explain_segment() raised):")
        for e in broken_entries:
            print(f"  - {e.class_name} [{e.config_key}]: {e.error}")
        print()

    if disabled_entries:
        print("Not enabled:")
        for e in disabled_entries:
            name = e.explanation.name if e.explanation is not None else e.class_name
            print(f"  - {name} [{e.config_key}]")
        print()


def _render_status_line_explained_json(entries: list[_StatusLineSegmentEntry]) -> None:
    """Print the JSON-mode rendering: one object per discovered handler."""
    payload = []
    for e in entries:
        explanation = e.explanation
        payload.append(
            {
                "config_key": e.config_key,
                "class_name": e.class_name,
                "enabled": e.enabled,
                "priority": e.priority,
                "glyphs": list(explanation.glyphs) if explanation else [],
                "name": explanation.name if explanation else e.class_name,
                "what_it_is": explanation.what_it_is if explanation else "",
                "how_to_read": explanation.how_to_read if explanation else "",
                "current_value": explanation.current_value if explanation else "",
                "error": e.error,
            }
        )
    print(json.dumps(payload, indent=2))


def cmd_status_line_explained(args: argparse.Namespace) -> int:
    """Explain every status-line segment for the CURRENT project.

    Plan 00369, field report: "🧹 1 stale — i have forgotten what this
    means". Renders, in status-line priority order, a reference icon line
    plus every segment's glyph(s)/what-it-is/how-to-read/current-value —
    both for handlers currently enabled and (in a separate section) those
    disabled by config. Robust the same way ``explain-rule``/``explain-handler``
    are: works without a running daemon, and degrades gracefully when no
    project config can be resolved.

    Args:
        args: Parsed CLI arguments with ``project_root`` (optional override)
            and ``output_format`` (``"text"`` default, or ``"json"``).

    Returns:
        0 always — an individual handler failing to explain itself is
        reported inline, not treated as a command failure (mirrors
        ``collect_handler_rules``).
    """
    _init_project_context_for_cli(args)

    override = getattr(args, "project_root", None)
    project_root = Path(override).resolve() if override else None
    if project_root is None:
        config_file = _find_config_file_for_cli(args)
        project_root = config_file.parent.parent if config_file is not None else None

    entries = _collect_status_line_segment_entries(project_root)

    if getattr(args, "output_format", "text") == "json":
        _render_status_line_explained_json(entries)
    else:
        _render_status_line_explained_text(entries)

    return 0


#: The collector is SHARED with the `session_actions_directive` SessionStart
#: handler (Plan 00416 Task 2.3), which counts the same list to decide whether
#: the ccy supervisor should type its directive. Two implementations of "what
#: is ACTION_REQUIRED right now" would let the directive and the command it
#: names disagree, and a directive that fires while this command reports
#: nothing teaches the agent to ignore the next one.
_SessionActionEntry = SessionActionItem
_collect_session_action_entries = collect_session_action_items


def _render_session_actions_text(entries: list[_SessionActionEntry]) -> None:
    """Print the text-mode rendering: one line per ACTION_REQUIRED item."""
    if not entries:
        print("No ACTION_REQUIRED items — every declared verifier is currently passing.")
        return
    print(f"{len(entries)} ACTION_REQUIRED item(s):")
    for entry in entries:
        print(f"  - [{entry.config_key}] {entry.handler_name} ({entry.class_name})")


def _render_session_actions_json(entries: list[_SessionActionEntry]) -> None:
    """Print the JSON-mode rendering: one object per ACTION_REQUIRED item."""
    payload = [
        {
            "config_key": e.config_key,
            "class_name": e.class_name,
            "handler_name": e.handler_name,
        }
        for e in entries
    ]
    print(json.dumps(payload, indent=2))


def cmd_session_actions(args: argparse.Namespace) -> int:
    """Print exactly the SessionStart items currently ACTION_REQUIRED.

    Plan 00416 Task 1.2. Lets the agent (or the supervisor, Task 2.3) re-fetch
    the must-do list on demand — naming a command rather than relying on
    scrolling back through a long-past SessionStart block. Works without a
    running daemon, the same way `explain-rule`/`explain-handler`/
    `status-line-explained` do.

    Args:
        args: Parsed CLI arguments with ``project_root`` (optional override)
            and ``output_format`` (``"text"`` default, or ``"json"``).

    Returns:
        0 always — an individual handler that cannot be checked is excluded,
        not treated as a command failure (mirrors `status-line-explained`).
    """
    _init_project_context_for_cli(args)

    override = getattr(args, "project_root", None)
    project_root = Path(override).resolve() if override else None
    if project_root is None:
        config_file = _find_config_file_for_cli(args)
        project_root = config_file.parent.parent if config_file is not None else None

    entries = _collect_session_action_entries(project_root)

    if getattr(args, "output_format", "text") == "json":
        _render_session_actions_json(entries)
    else:
        _render_session_actions_text(entries)

    return 0


def _run_routine_project_root(args: argparse.Namespace) -> Path | None:
    """The project root for a ``run-routine`` invocation.

    Mirrors ``cmd_session_actions``: an explicit override wins, else the
    config file's grandparent, so the verb works without a running daemon.
    """
    _init_project_context_for_cli(args)
    override = getattr(args, "project_root", None)
    if override:
        return Path(override).resolve()
    config_file = _find_config_file_for_cli(args)
    return config_file.parent.parent if config_file is not None else None


def cmd_routine_qa(args: argparse.Namespace) -> int:
    """Report drift across the Routine tree.

    Plan 00412 Task 2.4, and the analogue of ``plan-qa --sweep``. Every check
    it runs exists because the failure it catches is silent: a recurring
    obligation that stops being met produces an ABSENCE, which looks exactly
    like everything being fine.

    Args:
        args: Parsed CLI arguments with an optional ``project_root``.

    Returns:
        1 when anything was reported, so a caller can gate on it; 0 when the
        tree is clean or the project declares no routines.
    """
    import datetime as _datetime

    from claude_code_hooks_daemon.routines.git_ancestry import GitAncestry
    from claude_code_hooks_daemon.routines.qa import sweep

    project_root = _run_routine_project_root(args)
    if project_root is None:
        print("routine-qa: could not resolve the project root", file=sys.stderr)
        return 1

    findings = sweep(
        project_root,
        today=_datetime.date.today(),
        ancestry=GitAncestry(project_root),
    )
    if not findings:
        print("Routine tree: no drift.")
        return 0

    for finding in findings:
        print(f"[{finding.level}] {finding.routine}: {finding.message}")
        print(f"    -> {finding.remediation}")
    print(f"\n{len(findings)} finding(s).")
    return 1


def _run_state_label(state: object | None) -> str:
    """How a run's derived state reads in a listing.

    Two renamings, both because the derived vocabulary is honest about the
    RECORD while a listing is read by someone asking about the WORLD.

    ``None`` is "never run" — the absence of a record, which D6 keeps out of
    the state vocabulary entirely so nothing can report an unrun routine as
    having a state.

    ``FAILED`` is "unfinished". From the record alone, a run still in progress
    and a run that died are IDENTICAL — that indistinguishability is the point
    of deriving the state rather than writing it. Telling them apart needs a
    grace window (D11's "period plus grace"), which nothing here has yet, so
    the listing says what it knows: this run has no terminal event. Calling it
    `failed` would accuse a run that is running fine.

    Args:
        state: A :class:`routines.ledger.RunState`, or None for never run.

    Returns:
        The label to print.
    """
    from claude_code_hooks_daemon.routines.ledger import RunState

    if state is None:
        return "never run"
    if state is RunState.FAILED:
        return "unfinished"
    return str(state)


def cmd_run_routine(args: argparse.Namespace) -> int:
    """Start or finish a Routine run, or list what the project declares.

    Plan 00412 Task 2.3. The honest contract, from D7: a cron PROMPTS a run
    and the record PROVES one. This verb is the entry point a cron prompt (or
    a session-start surface) names — it opens the record, hands over the
    procedure, and later records the outcome. It cannot execute the procedure
    itself, and does not pretend to.

    Args:
        args: Parsed CLI arguments — ``identifier``, ``list_routines``,
            ``finish``, ``outcome``, ``from_ref``, ``to_ref``, ``note``,
            ``run_id`` and an optional ``project_root``.

    Returns:
        0 on success, 1 when the routine, the procedure or the finish
        arguments cannot be resolved.
    """
    from claude_code_hooks_daemon.routines.intervals import RunInterval
    from claude_code_hooks_daemon.routines.ledger import (
        LedgerEvent,
        RunEvent,
        RunState,
        append_event,
        next_from_ref,
        next_run_id,
        read_events,
        run_states,
    )
    from claude_code_hooks_daemon.routines.resolver import (
        ProcedureMissingError,
        RoutineNotFoundError,
        find_routine,
        list_routines,
        read_procedure,
    )

    project_root = _run_routine_project_root(args)
    if project_root is None:
        print("run-routine: could not resolve the project root", file=sys.stderr)
        return 1

    if getattr(args, "list_routines", False):
        routines = list_routines(project_root)
        if not routines:
            print("No routines declared (CLAUDE/Routine/ is empty or absent).")
            return 0
        for routine in routines:
            states = run_states(read_events(routine))
            # "never run" is the ABSENCE of a record, not a state -- so it is
            # reported from an empty map rather than looked up in one (D6).
            last = list(states.values())[-1] if states else None
            print(f"{routine.name}  {_run_state_label(last)}")
        return 0

    identifier = getattr(args, "identifier", None)
    if not identifier:
        print("run-routine: name a routine, or pass --list", file=sys.stderr)
        return 1

    try:
        routine = find_routine(project_root, identifier)
    except RoutineNotFoundError as error:
        print(f"run-routine: {error}", file=sys.stderr)
        return 1

    now = datetime.datetime.now(datetime.UTC)
    events = read_events(routine)

    if not getattr(args, "finish", False):
        try:
            procedure = read_procedure(routine)
        except ProcedureMissingError as error:
            print(f"run-routine: {error}", file=sys.stderr)
            return 1
        run_id = next_run_id(events, now)
        append_event(routine, RunEvent(run_id=run_id, event=LedgerEvent.STARTED, at=now))
        print(f"Started run {run_id} of {routine.name}.")
        # Every procedure in the tree opens by telling its reader to work the
        # interval out from the last recorded run. Stating it here is what keeps
        # that a derivation rather than a recollection: read it wrongly once and
        # the run records ground it did not cover, and no later run can tell.
        derived_from_ref = next_from_ref(events)
        if derived_from_ref is None:
            print(
                "Interval: no recorded run has covered anything, so this run's `from` "
                "is whatever the procedure below says a FIRST run uses.\n"
            )
        else:
            print(
                f"Interval: this run's `from` is {derived_from_ref} — the `to` of the last run "
                "that recorded covering anything, read out of RUNS/ with nothing "
                "mutable consulted.\n"
            )
        print(procedure)
        print(
            f"\nWhen the run ends, record it:\n"
            f"  hooks-daemon run-routine {identifier} --finish "
            f"--outcome clean|findings --from <ref> --to <ref>\n"
            f"A run that finds nothing is recorded as `clean`, which is NOT "
            f"the same as leaving no record."
        )
        return 0

    # An unfinished run is indistinguishable from an abandoned one FROM THE
    # RECORD -- which is exactly why `failed` is derived rather than written.
    # So the open runs are the ones currently deriving to FAILED.
    open_runs = [run_id for run_id, state in run_states(events).items() if state is RunState.FAILED]
    run_id = getattr(args, "run_id", None) or ""
    if not run_id:
        if len(open_runs) != 1:
            print(
                f"run-routine: {len(open_runs)} unfinished runs "
                f"({', '.join(open_runs) or 'none'}) — name one with --run",
                file=sys.stderr,
            )
            return 1
        run_id = open_runs[0]

    outcome = getattr(args, "outcome", None)
    if outcome is None:
        print(
            "run-routine: --finish needs --outcome clean|findings|skipped",
            file=sys.stderr,
        )
        return 1

    note: str = getattr(args, "note", "") or ""
    from_ref: str = getattr(args, "from_ref", None) or ""
    to_ref: str = getattr(args, "to_ref", None) or ""
    skipped = outcome == LedgerEvent.SKIPPED
    if not skipped and not (from_ref and to_ref):
        print(
            "run-routine: --outcome clean|findings needs --from and --to — a "
            "terminal record without its interval silently breaks gap detection",
            file=sys.stderr,
        )
        return 1

    interval = None if skipped else RunInterval(from_ref=from_ref, to_ref=to_ref)
    try:
        event = RunEvent(
            run_id=run_id,
            event=LedgerEvent(outcome),
            at=now,
            interval=interval,
            note=note,
        )
    except ValueError as error:
        print(f"run-routine: {error}", file=sys.stderr)
        return 1

    append_event(routine, event)
    print(f"Recorded run {run_id} of {routine.name} as {event.event}.")
    return 0


_BUG_REPORT_LOG_LINES = 100
_BUG_REPORT_DIR_NAME = "bug-reports"
_BUG_REPORT_ENV_VARS = (
    "HOSTNAME",
    "CLAUDE_HOOKS_SOCKET_PATH",
    "CLAUDE_HOOKS_PID_PATH",
    "HOOKS_DAEMON_ROOT_DIR",
    "HOOKS_DAEMON_MODE",
    "VIRTUAL_ENV",
)


def _report_code_mode_line(project_path: Path) -> str:
    """The Code Mode line both reporters print (Plan 00650 Task 5.3).

    Whether Code Mode was requested comes from the env var; whether it was in
    use comes from the REPL sighting this project's daemon records (see
    ``daemon/repl_sighting.py``).
    """
    from claude_code_hooks_daemon.utils.code_mode import (
        code_mode_report_line,
        code_mode_requested,
    )

    return code_mode_report_line(
        requested=code_mode_requested(),
        untracked_dir=_daemon_untracked_dir(project_path),
        now=time.time(),
    )


def cmd_bug_report(args: argparse.Namespace) -> int:
    """Generate comprehensive bug report with system diagnostics.

    Collects daemon version, system info, daemon status, configuration,
    loaded handlers, recent logs, environment variables, and a health
    summary into a structured markdown report.

    The report is generated even when the daemon is not running — missing
    sections are noted with appropriate messages.

    Args:
        args: Command-line arguments with description, output

    Returns:
        0 if report generated successfully, 1 on error
    """
    project_path = get_project_path(getattr(args, "project_root", None))
    pid_path = _resolve_pid_path(args, project_path)
    socket_path = _resolve_socket_path(args, project_path)
    description: str = getattr(args, "description", "No description provided")

    # Gather all sections
    sections: list[str] = []
    health_checks: list[tuple[str, bool]] = []

    # --- Header ---
    now = datetime.datetime.now(tz=datetime.UTC)
    sections.append(f"# Bug Report: {description}\n")
    sections.append(f"**Generated:** {now.strftime('%Y-%m-%d %H:%M:%S UTC')}\n")

    # --- Daemon Version ---
    sections.append("## Daemon Version\n")
    try:
        from claude_code_hooks_daemon.version import __version__

        sections.append(f"- **Version:** {__version__}")
        health_checks.append(("Version detected", True))
    except ImportError:
        sections.append("- **Version:** UNKNOWN (import failed)")
        health_checks.append(("Version detected", False))

    # Git commit hash
    git_hash = _bug_report_git_hash(project_path)
    sections.append(f"- **Git Commit:** {git_hash}")

    # Install mode
    config_path = project_path / ".claude" / "hooks-daemon.yaml"
    is_self_install = _bug_report_self_install_mode(config_path)
    sections.append(f"- **Install Mode:** {'self-install' if is_self_install else 'normal'}\n")

    # --- System Info ---
    sections.append("## System Info\n")
    sections.append(f"- **OS:** {platform.system()} {platform.release()}")
    sections.append(f"- **Architecture:** {platform.machine()}")
    sections.append(f"- **Python:** {platform.python_version()}")
    sections.append(f"- **Hostname:** {resolve_hostname()}\n")
    health_checks.append(("System info collected", True))

    # --- Daemon Status ---
    sections.append("## Daemon Status\n")
    pid = read_pid_file(str(pid_path))
    daemon_running = pid is not None

    if daemon_running:
        sections.append("- **Status:** RUNNING")
        sections.append(f"- **PID:** {pid}")
        sections.append(
            f"- **Socket:** {socket_path} ({'exists' if socket_path.exists() else 'MISSING'})"
        )
        sections.append(f"- **PID File:** {pid_path}")
        health_checks.append(("Daemon running", True))
    else:
        sections.append("- **Status:** NOT RUNNING")
        sections.append(f"- **Socket:** {socket_path}")
        sections.append(f"- **PID File:** {pid_path}")
        health_checks.append(("Daemon running", False))

    # Query daemon for health info if running
    if daemon_running:
        health_resp = send_daemon_request(
            socket_path, {"event": "_system", "hook_input": {"action": "health"}}
        )
        if health_resp and "result" in health_resp:
            result = health_resp["result"]
            stats = result.get("stats", {})
            sections.append(f"- **Uptime:** {stats.get('uptime_seconds', 0):.1f}s")
            sections.append(f"- **Requests Processed:** {stats.get('requests_processed', 0)}")
            sections.append(f"- **Errors:** {stats.get('errors', 0)}")
            health_checks.append(("Health query succeeded", True))
        else:
            sections.append("- **Health Query:** Failed (no response)")
            health_checks.append(("Health query succeeded", False))
    sections.append("")

    # --- Configuration ---
    sections.append("## Configuration\n")
    if config_path.exists():
        config_content = config_path.read_text()
        sections.append(f"**Path:** `{config_path}`\n")
        sections.append("```yaml")
        sections.append(config_content.rstrip())
        sections.append("```\n")
        health_checks.append(("Config file exists", True))
    else:
        sections.append(f"**Path:** `{config_path}` — FILE NOT FOUND\n")
        health_checks.append(("Config file exists", False))

    # --- Loaded Handlers ---
    sections.append("## Loaded Handlers\n")
    if daemon_running:
        handlers_resp = send_daemon_request(
            socket_path, {"event": "_system", "hook_input": {"action": "handlers"}}
        )
        if handlers_resp and "result" in handlers_resp:
            handlers = handlers_resp["result"].get("handlers", {})
            total = sum(
                len(h_list) if isinstance(h_list, list) else h_list for h_list in handlers.values()
            )
            sections.append(f"**Total:** {total}\n")
            for event_type, handler_list in handlers.items():
                if not handler_list:
                    continue
                sections.append(f"**{event_type}:**")
                if isinstance(handler_list, list):
                    for h in handler_list:
                        terminal = "T" if h.get("terminal", True) else "-"
                        sections.append(
                            f"- [{terminal}] {h.get('priority', 50):3d} {h.get('name', 'unknown')}"
                        )
                else:
                    sections.append(f"- Count: {handler_list}")
                sections.append("")
            health_checks.append(("Handlers loaded", True))
        else:
            sections.append("Daemon running but handler query failed.\n")
            health_checks.append(("Handlers loaded", False))
    else:
        sections.append("Daemon not running — cannot query handlers.\n")
        health_checks.append(("Handlers loaded", False))

    # --- Recent Logs ---
    sections.append("## Recent Logs\n")
    if daemon_running:
        logs_resp = send_daemon_request(
            socket_path,
            {
                "event": "_system",
                "hook_input": {
                    "action": "get_logs",
                    "count": _BUG_REPORT_LOG_LINES,
                    # Plan 00403 Task 1.5. Scrubbing rewrites paths, the remote
                    # and the hostname; it cannot reach what the daemon logged
                    # INSIDE a payload. Two of these records dump a whole
                    # `hook_input` — the verbatim Bash command, `session_name`,
                    # `session_id`, `prompt_id` — and a 100-line window is
                    # whatever the user was doing moments earlier, so what it
                    # holds is not predictable. Capture less, rather than
                    # scrub harder afterwards.
                    "elide_arguments": True,
                },
            },
        )
        if logs_resp and "result" in logs_resp:
            logs = logs_resp["result"].get("logs", [])
            if logs:
                sections.append(f"Last {len(logs)} log entries:\n")
                sections.append("```")
                for log_line in logs:
                    sections.append(log_line)
                sections.append("```\n")
            else:
                sections.append("No logs in buffer.\n")
            health_checks.append(("Logs accessible", True))
        else:
            sections.append("Daemon running but log query failed.\n")
            health_checks.append(("Logs accessible", False))
    else:
        sections.append("Daemon not running — cannot query logs.\n")
        health_checks.append(("Logs accessible", False))

    # --- Environment ---
    sections.append("## Environment\n")
    sections.append(f"- **Code Mode:** {_report_code_mode_line(project_path)}")
    for var_name in _BUG_REPORT_ENV_VARS:
        value = os.environ.get(var_name)
        display = value if value is not None else "(not set)"
        sections.append(f"- `{var_name}`: {display}")
    sections.append("")

    # --- Bug Description ---
    sections.append("## Bug Description\n")
    sections.append(description)
    sections.append("")

    # --- Health Summary ---
    sections.append("## Health Summary\n")
    for check_name, passed in health_checks:
        icon = "PASS" if passed else "FAIL"
        sections.append(f"- [{icon}] {check_name}")
    passed_count = sum(1 for _, p in health_checks if p)
    total_count = len(health_checks)
    sections.append(f"\n**Result:** {passed_count}/{total_count} checks passed\n")

    # --- Assemble report ---
    # Scrubbed at the single assembly point rather than per section, and that
    # placement is the design: this report is generated to be SHARED, on a
    # tracker that is public and that no later edit retracts. A per-field
    # approach leaks the first field somebody forgets, whereas `scrub_report`
    # is safe to run over a whole document — it skips values too short to
    # substitute without shredding the text.
    report = _scrub_bug_report("\n".join(sections), project_path)

    # --- Write output ---
    output_target: str | None = getattr(args, "output", None)

    if output_target == "-":
        print(report)
        return 0

    if output_target is None:
        # Default path: {untracked}/bug-reports/bug-report-{timestamp}.md
        untracked_dir = _bug_report_untracked_dir(project_path, is_self_install)
        reports_dir = untracked_dir / _BUG_REPORT_DIR_NAME
        reports_dir.mkdir(parents=True, exist_ok=True)
        timestamp = now.strftime("%Y%m%d-%H%M%S")
        output_path = reports_dir / f"bug-report-{timestamp}.md"
    else:
        output_path = Path(output_target)
        output_path.parent.mkdir(parents=True, exist_ok=True)

    output_path.write_text(report)
    print(f"Bug report saved to: {output_path}")
    return 0


_ISSUE_REPORT_DIR_NAME = "issue-reports"


def _issue_report_daemon_root() -> Path:
    """Where the installed daemon lives, in either layout.

    `src/claude_code_hooks_daemon/daemon/cli.py` sits three directories below
    the daemon root, which is this repository in self-install and
    `.claude/hooks-daemon/` in a client. Derived from the module rather than
    from the project root, because those two are the same directory in only one
    of the two layouts.
    """
    return Path(__file__).resolve().parent.parent.parent.parent


def _issue_report_load_fields(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    """Read the declared fields, or say why they could not be read.

    Returns ``(fields, error)`` rather than raising: a stack trace out of a
    report generator tells the reporter nothing they can act on, and this is
    the command someone runs when things are already going wrong.
    """
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        return None, f"could not read {path}: {exc.strerror}"
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        return None, f"{path} is not valid JSON: {exc}"
    if not isinstance(parsed, dict):
        # `json.loads` returns a list or a scalar just as happily, and `.get`
        # on either raises far away from here.
        return None, f"{path} must contain a JSON object of fields, not {type(parsed).__name__}"
    return parsed, None


def cmd_issue_report(args: argparse.Namespace) -> int:
    """Generate a filable upstream issue body from declared fields.

    Differs from ``bug-report`` in kind, not degree: that command writes a
    LOCAL diagnostic and scrubs what it gathered, while this one gathers only
    what :class:`ReportFields` names and refuses outright when a check fails.
    The tracker is PUBLIC and an issue cannot be retracted, so a refused report
    leaves no file at all.

    Args:
        args: Parsed arguments — ``fields`` (a JSON file), ``output``,
            ``latest`` (the newest known release) and ``project_root``.

    Returns:
        0 when a document was written, 1 on any refusal or unreadable input.
    """
    override = getattr(args, "project_root", None)
    project_path = get_project_path(Path(override) if override else None)
    fields_path = Path(args.fields)

    data, error = _issue_report_load_fields(fields_path)
    if data is None:
        print(f"Cannot generate an issue report: {error}")
        return 1

    from claude_code_hooks_daemon.install.release_notes import load_release_notes_between
    from claude_code_hooks_daemon.issue_report.build import build_report
    from claude_code_hooks_daemon.issue_report.upstream import filing_command
    from claude_code_hooks_daemon.version import __version__ as installed

    daemon_root = _issue_report_daemon_root()
    latest = getattr(args, "latest", None)

    notes: dict[str, str] = {}
    if latest:
        try:
            notes = {
                note.version: note.content for note in load_release_notes_between(installed, latest)
            }
        except ValueError as exc:
            # An unparseable or inverted range is the reporter's input, not a
            # fault: reported, and the currency gate then refuses on its own
            # terms rather than this raising out of the command.
            print(f"Could not read release notes between {installed} and {latest}: {exc}")

    report = build_report(
        data,
        project_root=project_path,
        daemon_root=daemon_root,
        daemon_version=installed,
        install_mode=(
            "self-install"
            if _bug_report_self_install_mode(project_path / ".claude" / "hooks-daemon.yaml")
            else "normal"
        ),
        # Deliberately no hostname: see `ReportFields`, where its absence is
        # the guarantee rather than something scrubbed away later.
        platform_text=(
            f"{platform.system()} {platform.machine()}, Python {platform.python_version()}"
        ),
        generated_at=datetime.datetime.now(tz=datetime.UTC).strftime("%Y-%m-%d"),
        release_notes=notes,
        latest_version=latest,
        home=Path.home(),
        # The last backstop over the fields the reporter TYPED. Everything else
        # this generator does is "never collect it"; free text is the one place
        # that cannot reach, and a project's declared list is the only thing
        # that knows which strings matter. Resolved here rather than inside
        # assembly so assembly stays a pure function.
        blocked_terms=get_active_secret_terms(),
        code_mode=_report_code_mode_line(project_path),
    )

    if report.problems:
        print(f"This report cannot be filed yet — {len(report.problems)} thing(s) to fix:\n")
        for problem in report.problems:
            print(f"  - {problem.reason}\n")
        return 1

    output_target: str | None = getattr(args, "output", None)
    if output_target == "-":
        print(report.document)
        return 0

    if output_target is None:
        reports_dir = project_path / "untracked" / _ISSUE_REPORT_DIR_NAME
        reports_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.datetime.now(tz=datetime.UTC).strftime("%Y%m%d-%H%M%S")
        output_path = reports_dir / f"issue-report-{stamp}.md"
    else:
        output_path = Path(output_target)
        output_path.parent.mkdir(parents=True, exist_ok=True)

    output_path.write_text(report.document)
    print(f"Issue report written to: {output_path}")
    print(
        "\nRead it before filing. It carries no hostname, no config dump and no logs — "
        "check the prose you wrote says nothing it should not, then file it with:\n\n"
        f"  {filing_command(str(output_path))}\n\n"
        "`--repo` is not optional there: without it `gh` takes the target from the "
        "working directory, which in a client project is the CLIENT'S own tracker."
    )
    return 0


def _bug_report_git_remote(project_path: Path) -> str | None:
    """The origin URL, which names the client and often a private host."""
    result = run_git(project_path, "remote", "get-url", "origin", timeout=Timeout.GIT_CONTEXT)
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def _scrub_bug_report(report: str, project_path: Path) -> str:
    """Strip the client's identity from an assembled bug report.

    Every identifier is resolved HERE rather than threaded through the report
    builder, so a future section cannot be added that forgets to scrub itself —
    the whole document passes through this one call on its way to disk or
    stdout.
    """
    from claude_code_hooks_daemon.utils.report_scrubbing import scrub_report

    return scrub_report(
        report,
        project_root=project_path,
        home=Path.home(),
        hostname=os.environ.get("HOSTNAME") or socket.gethostname(),
        git_remote=_bug_report_git_remote(project_path),
        secret_terms=get_active_secret_terms(),
    )


def _bug_report_git_hash(project_path: Path) -> str:
    """Get git commit hash for the daemon source.

    Args:
        project_path: Project root directory

    Returns:
        Short git hash or 'unknown' if not available
    """
    result = run_git(project_path, "rev-parse", "--short", "HEAD", timeout=Timeout.GIT_CONTEXT)
    if result.returncode == 0:
        return result.stdout.strip()
    return "unknown"


def _bug_report_self_install_mode(config_path: Path) -> bool:
    """Check if the daemon is in self-install mode.

    Args:
        config_path: Path to hooks-daemon.yaml

    Returns:
        True if self_install_mode is enabled
    """
    if not config_path.exists():
        return False
    try:
        config_dict = ConfigLoader.load(config_path)
        return bool(config_dict.get("daemon", {}).get("self_install_mode", False))
    except Exception:
        # Config parsing failure is non-critical for bug reports — default to normal mode
        return False


def _bug_report_untracked_dir(project_path: Path, is_self_install: bool) -> Path:
    """Get the untracked directory for bug report output.

    Args:
        project_path: Project root directory
        is_self_install: Whether running in self-install mode

    Returns:
        Path to the untracked directory
    """
    if is_self_install:
        return project_path / "untracked"
    return project_path / ".claude" / "hooks-daemon" / "untracked"


def main() -> int:
    """Main CLI entry point.

    Returns:
        Exit code (0 for success, 1 for error)
    """
    parser = build_parser()
    args = apply_global_project_root(parser.parse_args())
    # Taken out of the environment so the daemon a start forks never carries
    # a caller's hint on (round 9b); the relaunch below passes it on itself.
    args.caller_logical_root = os.environ.pop(CALLER_ROOT_ENV_VAR, None) or None

    # Execute command
    if not hasattr(args, "func"):
        parser.print_help()
        return 1

    _reexec_daemon_launch_with_explicit_project_root(args)

    try:
        return cast("int", args.func(args))
    except SecretWordListUnreadableError as exc:
        # Skill scan, bug report and issue report all scrub their output with
        # the word list; without readable terms they would emit unscrubbed
        # text, so they stop here and name the path (never a term).
        print(f"Error: {exc}", file=sys.stderr)
        return 1


def build_parser() -> argparse.ArgumentParser:
    """The CLI's argument parser, every subcommand included."""
    from claude_code_hooks_daemon.version import __version__

    parser = argparse.ArgumentParser(
        description="Claude Code Hooks Daemon - Lifecycle Management\n"
        "Run from project root or any subdirectory.",
        prog="claude-hooks-daemon",
    )

    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
        help="Print the installed daemon version and exit",
    )

    # Global arguments, shared with the proof that reads a daemon's own
    # command line (Plan 00466 N203).
    add_global_arguments(parser)

    subparsers = parser.add_subparsers(dest="command", help="Command to run")

    # start command
    parser_start = subparsers.add_parser("start", help="Start daemon")
    parser_start.set_defaults(func=cmd_start)

    # stop command
    parser_stop = subparsers.add_parser("stop", help="Stop daemon")
    parser_stop.set_defaults(func=cmd_stop)

    # status command
    parser_status = subparsers.add_parser("status", help="Check daemon status")
    parser_status.set_defaults(func=cmd_status)

    # restart command
    parser_restart = subparsers.add_parser("restart", help="Restart daemon")
    parser_restart.set_defaults(func=cmd_restart)

    # logs command
    parser_logs = subparsers.add_parser("logs", help="Query in-memory logs")
    parser_logs.add_argument(
        "-n",
        "--count",
        type=int,
        default=None,
        help="Number of recent log entries to show (default: all)",
    )
    parser_logs.add_argument(
        "-l",
        "--level",
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
        help="Filter logs by minimum level",
    )
    parser_logs.add_argument(
        "-f",
        "--follow",
        action="store_true",
        help="Follow logs (tail -f style)",
    )
    parser_logs.set_defaults(func=cmd_logs)

    # health command
    parser_health = subparsers.add_parser("health", help="Check daemon health")
    parser_health.set_defaults(func=cmd_health)

    parser_ping = subparsers.add_parser(
        "ping", help="Exit 0 only if the daemon answers a request (liveness probe)"
    )
    parser_ping.set_defaults(func=cmd_ping)

    # check-source-fresh command (Plan 00371)
    parser_check_source_fresh = subparsers.add_parser(
        "check-source-fresh",
        help="Verify the running daemon's loaded code matches the working tree",
    )
    parser_check_source_fresh.set_defaults(func=cmd_check_source_fresh)

    # check command — verbose env/config audit (the report SessionStart hides)
    parser_check = subparsers.add_parser(
        "check",
        help="Verbose environment & configuration audit (Claude Code settings, "
        "container runtime, git fileMode, hook registration)",
    )
    parser_check.set_defaults(func=cmd_check)

    # get-mode command
    parser_get_mode = subparsers.add_parser("get-mode", help="Get current daemon mode")
    parser_get_mode.add_argument(
        "--json",
        action="store_true",
        help="Output as JSON",
    )
    parser_get_mode.set_defaults(func=cmd_get_mode)

    # set-mode command
    parser_set_mode = subparsers.add_parser("set-mode", help="Set daemon mode")
    parser_set_mode.add_argument(
        "mode",
        choices=["default", "unattended"],
        help="Mode to set: default (normal), unattended (block Stop events)",
    )
    parser_set_mode.add_argument(
        "-m",
        "--message",
        help="Custom message for the mode (e.g., task instructions for unattended mode)",
    )
    parser_set_mode.set_defaults(func=cmd_set_mode)

    # session-mode command (Plan 00501 Task 3.3): one session's modes
    parser_session_mode = subparsers.add_parser(
        "session-mode",
        help=(
            "Show or change this session's session modes "
            "(get | focus <task> | focus off | unblock)"
        ),
    )
    parser_session_mode.add_argument(
        "verb",
        nargs="?",
        default="get",
        choices=["get", "focus", "unblock"],
        help="get (default), focus, or unblock (end a goal-loop block; not awaiting-human)",
    )
    parser_session_mode.add_argument(
        "words", nargs="*", help="focus: the task, or off/done/end/disable"
    )
    parser_session_mode.add_argument(
        "--session", help="Session id (default: $CLAUDE_CODE_SESSION_ID)"
    )
    parser_session_mode.add_argument("--json", action="store_true", help="get: output JSON")
    parser_session_mode.set_defaults(func=cmd_session_mode)

    # goals command (Plan 00501 Task 8.3): automated goals off/on for one session
    parser_goals = subparsers.add_parser(
        "goals",
        help="Turn automated goals off (off | manual) or back on (on | auto) for this session",
    )
    parser_goals.add_argument(
        "word",
        choices=sorted(SessionModeIPC.GOALS_AUTO_WORDS | SessionModeIPC.GOALS_MANUAL_WORDS),
        help="off/manual: enter manual goals; on/auto: automated goals again",
    )
    parser_goals.add_argument("--session", help="Session id (default: $CLAUDE_CODE_SESSION_ID)")
    parser_goals.set_defaults(func=cmd_goals)

    # mode-history command (Plan 00501 Task 4.3): live modes and transitions
    parser_mode_history = subparsers.add_parser(
        "mode-history",
        help="Show every session's live session modes and the recent mode transitions",
    )
    parser_mode_history.add_argument("--session", help="Only this session (default: every one)")
    parser_mode_history.add_argument(
        "--limit",
        type=_positive_int,
        default=SessionModeIPC.DEFAULT_HISTORY_LIMIT,
        help=f"Transitions to show (default {SessionModeIPC.DEFAULT_HISTORY_LIMIT})",
    )
    parser_mode_history.add_argument("--json", action="store_true", help="Output JSON")
    parser_mode_history.set_defaults(func=cmd_mode_history)

    # session-state command (Plan 00601): one session's versioned state document
    parser_session_state = subparsers.add_parser(
        "session-state",
        help="Show one session's state (modes, last turn edge, usage, pause) as versioned JSON",
    )
    parser_session_state.add_argument("--session", required=True, help="Session id")
    parser_session_state.add_argument("--json", action="store_true", help="Output JSON")
    parser_session_state.add_argument(
        "--watch",
        action="store_true",
        help="Print one JSON line per change until interrupted (implies JSON output)",
    )
    parser_session_state.add_argument(
        "--interval",
        type=_positive_seconds,
        default=2.0,
        help="Seconds between checks for --watch (default 2)",
    )
    parser_session_state.set_defaults(func=cmd_session_state)

    # handlers command
    parser_handlers = subparsers.add_parser("handlers", help="List registered handlers")
    parser_handlers.add_argument(
        "--json",
        action="store_true",
        help="Output as JSON",
    )
    parser_handlers.add_argument(
        "--count",
        action="store_true",
        help="Print only the total number of registered handlers (machine-readable)",
    )
    parser_handlers.set_defaults(func=cmd_handlers)

    # config command
    parser_config = subparsers.add_parser("config", help="Show loaded configuration")
    parser_config.add_argument(
        "--json",
        action="store_true",
        help="Output as JSON",
    )
    parser_config.set_defaults(func=cmd_config)

    parser_exceptions = subparsers.add_parser(
        "exceptions",
        help="List every exception to a guard (config exclusions, disabled or downgraded "
        "handlers, in-file hatches, QA exception files) with the reason it carries",
    )
    parser_exceptions.add_argument("--json", action="store_true", help="Output as JSON")
    parser_exceptions.add_argument(
        "--project-root", type=Path, help="Project root (auto-detected by default)"
    )
    parser_exceptions.set_defaults(func=cmd_exceptions)

    # repair command
    parser_repair = subparsers.add_parser("repair", help="Repair broken venv (runs uv sync)")
    parser_repair.set_defaults(func=cmd_repair)

    # list-venvs command (Plan 00099)
    parser_list_venvs = subparsers.add_parser(
        "list-venvs",
        help="List fingerprint-keyed venvs under untracked/ (Plan 00099)",
    )
    parser_list_venvs.add_argument(
        "--json", action="store_true", help="Emit JSON instead of a human-readable table"
    )
    parser_list_venvs.set_defaults(func=cmd_list_venvs)

    # disk-usage command (Plan 00181 Task 5.1) — read-only accumulation report
    parser_disk_usage = subparsers.add_parser(
        "disk-usage",
        help="Report daemon untracked/ disk accumulation and reclaimable space (Plan 00181)",
    )
    parser_disk_usage.add_argument(
        "--json", action="store_true", help="Emit JSON instead of a human-readable table"
    )
    parser_disk_usage.set_defaults(func=cmd_disk_usage)

    # check-permissions command (Plan 00239) — the BATCH half of the umask fix.
    # A umask governs creates only, so every already-deployed daemon keeps its
    # world-writable artefacts until this is run against it.
    parser_check_permissions = subparsers.add_parser(
        "check-permissions",
        help="Report (or --fix) group/other-writable daemon artefacts (Plan 00239)",
    )
    parser_check_permissions.add_argument(
        "--fix",
        action="store_true",
        help="Strip group/other bits from every reported artefact",
    )
    parser_check_permissions.set_defaults(func=cmd_check_permissions)

    # prune-venvs command (Plan 00099)
    parser_prune_venvs = subparsers.add_parser(
        "prune-venvs",
        help="Delete stale / legacy venvs (Plan 00099)",
    )
    parser_prune_venvs.add_argument(
        "--legacy",
        action="store_true",
        help="Remove the pre-v3.7.0 untracked/venv/ directory",
    )
    parser_prune_venvs.add_argument(
        "--all-except-current",
        action="store_true",
        help=argparse.SUPPRESS,  # removed (Plan 00517); still parsed so it explains itself
    )
    parser_prune_venvs.add_argument(
        "--stale",
        action="store_true",
        help="Remove every venv proven stale (readable lock_hash that differs, or legacy)",
    )
    parser_prune_venvs.add_argument(
        "--unproven",
        metavar="PATH",
        help=(
            "Remove ONE venv the code cannot prove stale (missing or unreadable metadata, or "
            "another view's slug), after confirming no process uses it; see list-venvs"
        ),
    )
    parser_prune_venvs.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the removal plan without deleting anything",
    )
    parser_prune_venvs.add_argument(
        "--force",
        action="store_true",
        help="Required for actual deletion (combined with a selection flag)",
    )
    parser_prune_venvs.set_defaults(func=cmd_prune_venvs)

    # write-venv-metadata command (Plan 00100 Task 3.3)
    parser_write_venv_metadata = subparsers.add_parser(
        "write-venv-metadata",
        help="Write .daemon-metadata.json inside a provisioned venv (Plan 00100)",
    )
    parser_write_venv_metadata.add_argument(
        "--venv-path",
        required=True,
        help="Absolute path to the venv directory that just finished provisioning",
    )
    parser_write_venv_metadata.add_argument(
        "--fingerprint",
        required=True,
        help="Fingerprint embedded in the venv directory name (e.g. 'workspace-py311-2fa8b3c1')",
    )
    parser_write_venv_metadata.add_argument(
        "--daemon-version",
        required=True,
        help="Daemon version stamp (vMAJOR.MINOR.PATCH) to record in the metadata",
    )
    parser_write_venv_metadata.add_argument(
        "--project-root",
        default=None,
        help="Project root for lock-hash computation (defaults to current working directory)",
    )
    parser_write_venv_metadata.set_defaults(func=cmd_write_venv_metadata)

    # record-venv-tracking command (Plan 00594 Task 5.1)
    parser_record_tracking = subparsers.add_parser(
        "record-venv-tracking",
        help="Record or clear the ref a branch install tracks in .daemon-metadata.json",
    )
    parser_record_tracking.add_argument("--venv-path", required=True, help="The venv directory")
    parser_record_tracking.add_argument(
        "--tracked-ref", default=None, help="Exact tracked ref; omit to clear (release install)"
    )
    parser_record_tracking.add_argument(
        "--tracked-sha", default=None, help="Full sha the tracked ref resolved to"
    )
    parser_record_tracking.add_argument(
        "--last-release-tag", default=None, help="Release installed before the branch install"
    )
    parser_record_tracking.set_defaults(func=cmd_record_venv_tracking)

    # init-config command
    parser_init_config = subparsers.add_parser(
        "init-config", help="Generate configuration template"
    )
    parser_init_config.add_argument(
        "--minimal", action="store_true", help="Generate minimal configuration (no examples)"
    )
    parser_init_config.add_argument(
        "--force", action="store_true", help="Overwrite existing configuration file"
    )
    parser_init_config.add_argument(
        "--stdout",
        action="store_true",
        help="Print the template to stdout for review instead of writing it (needs no --force)",
    )
    parser_init_config.set_defaults(func=cmd_init_config)

    # generate-playbook command
    parser_gen_playbook = subparsers.add_parser(
        "generate-playbook", help="Generate acceptance test playbook from handler definitions"
    )
    parser_gen_playbook.add_argument(
        "--include-disabled",
        action="store_true",
        help="Include tests from disabled handlers",
    )
    parser_gen_playbook.add_argument(
        "--format",
        choices=["markdown", "json"],
        default="markdown",
        help="Output format: markdown (default) or json",
    )
    parser_gen_playbook.add_argument(
        "--filter-type",
        choices=["blocking", "advisory", "context"],
        help="Filter tests by type (json format only)",
    )
    parser_gen_playbook.add_argument(
        "--filter-handler",
        help="Filter tests by handler name substring (json format only)",
    )
    parser_gen_playbook.set_defaults(func=cmd_generate_playbook)

    # acceptance-fixture command (GitHub #1000)
    parser_fixture = subparsers.add_parser(
        "acceptance-fixture",
        help=(
            "Perform an acceptance test's declared setup or cleanup: the sanctioned route "
            "for a guard fixture the guard refuses through Bash"
        ),
    )
    parser_fixture.add_argument("phase", choices=["setup", "cleanup"])
    parser_fixture.add_argument(
        "test", help="the test's number in the generated playbook, or its exact title"
    )
    parser_fixture.add_argument(
        "--include-disabled",
        action="store_true",
        help="number the tests as generate-playbook --include-disabled does",
    )
    parser_fixture.set_defaults(func=cmd_acceptance_fixture)

    # generate-docs command
    parser_gen_docs = subparsers.add_parser(
        "generate-docs",
        help="Generate .claude/HOOKS-DAEMON.md from live config and handler metadata",
    )
    parser_gen_docs.add_argument(
        "--include-disabled",
        action="store_true",
        help="Include disabled handlers in output",
    )
    parser_gen_docs.add_argument(
        "--output",
        type=str,
        help="Output file path (default: .claude/HOOKS-DAEMON.md)",
    )
    parser_gen_docs.add_argument(
        "--project-root",
        type=Path,
        default=None,
        help="Project root directory (default: auto-detect)",
    )
    parser_gen_docs.set_defaults(func=cmd_generate_docs)

    # regenerate-docs command — force-regenerate BOTH HOOKS-DAEMON.md and the
    # CLAUDE.md <hooksdaemon> block in one shot (no daemon restart needed).
    parser_regen_docs = subparsers.add_parser(
        "regenerate-docs",
        help="Force-regenerate .claude/HOOKS-DAEMON.md and the CLAUDE.md <hooksdaemon> block",
    )
    parser_regen_docs.add_argument(
        "--include-disabled",
        action="store_true",
        help="Include disabled handlers in HOOKS-DAEMON.md output",
    )
    parser_regen_docs.add_argument(
        "--output",
        type=str,
        help="HOOKS-DAEMON.md output file path (default: .claude/HOOKS-DAEMON.md)",
    )
    parser_regen_docs.add_argument(
        "--project-root",
        type=Path,
        default=None,
        help="Project root directory (default: auto-detect)",
    )
    parser_regen_docs.set_defaults(func=cmd_regenerate_docs)

    # config-diff command
    parser_config_diff = subparsers.add_parser(
        "config-diff", help="Compare user config against default config"
    )
    parser_config_diff.add_argument(
        "user_config", type=str, help="Path to user's current config YAML"
    )
    parser_config_diff.add_argument(
        "default_config", type=str, help="Path to default/example config YAML"
    )
    parser_config_diff.set_defaults(func=cmd_config_diff)

    # config-merge command
    parser_config_merge = subparsers.add_parser(
        "config-merge", help="Merge user customizations onto new default config"
    )
    parser_config_merge.add_argument(
        "user_config", type=str, help="Path to user's current config YAML"
    )
    parser_config_merge.add_argument(
        "old_default_config", type=str, help="Path to default config from current version"
    )
    parser_config_merge.add_argument(
        "new_default_config", type=str, help="Path to default config from new version"
    )
    parser_config_merge.set_defaults(func=cmd_config_merge)

    # settings-merge command
    parser_settings_merge = subparsers.add_parser(
        "settings-merge",
        help="Merge the daemon's settings.json into a client's, preserving theirs",
    )
    parser_settings_merge.add_argument(
        "--client", type=str, required=True, help="Path to the project's settings.json"
    )
    parser_settings_merge.add_argument(
        "--new-default",
        dest="new_default",
        type=str,
        required=True,
        help="Path to the settings.json this daemon version ships",
    )
    parser_settings_merge.add_argument(
        "--old-default",
        dest="old_default",
        type=str,
        default=None,
        help=(
            "Path to the PREVIOUS version's settings.json, when a handover captured one. "
            "Without it no baseline is guessed: client values are preserved, none upgraded."
        ),
    )
    parser_settings_merge.set_defaults(func=cmd_settings_merge)

    # permission-surface command (Plan 00474)
    parser_permission_surface = subparsers.add_parser(
        "permission-surface",
        help=(
            "Print, as settings.json JSON, the PermissionRequest hook and deny rules "
            "daemon.omit_permission_surface removes (read-only; for user-level settings)"
        ),
    )
    parser_permission_surface.set_defaults(func=cmd_permission_surface)

    # Plan 00359: the release pipeline's slate-clean gate.
    parser_release_slate = subparsers.add_parser(
        "release-slate-check",
        help=(
            "Report everything in flight before a release: HEAD's CI state, plans "
            "mid-work, branches ahead of main, live worktrees. Exit 0 clean, 2 in "
            "flight (a human decides), 1 could not determine."
        ),
    )
    parser_release_slate.add_argument(
        "--accept",
        action="store_true",
        help=(
            "The human has seen the in-flight report and decided to proceed: the report "
            "still prints, but exit 2 becomes 0. Does NOT rescue exit 1."
        ),
    )
    parser_release_slate.add_argument(
        "--json", action="store_true", help="Emit the report as JSON instead of text"
    )
    parser_release_slate.add_argument(
        "--consume",
        metavar="TEAMCHAT_TOKEN",
        help=(
            "Use up the teamchat release authorisation (teamchat:<event-id>) when the "
            "check exits 0; a refusal to consume exits 1 (#646)"
        ),
    )
    parser_release_slate.set_defaults(func=cmd_release_slate_check)

    # config-validate command. `validate-config` is accepted too: it is the
    # order a human reaches for first, and an older skill text routed it.
    parser_config_validate = subparsers.add_parser(
        "config-validate",
        aliases=["validate-config"],
        help="Validate config against Pydantic schema",
    )
    parser_config_validate.add_argument(
        "config_path",
        type=str,
        nargs="?",
        default=None,
        help="Path to config YAML to validate (default: the project's .claude/hooks-daemon.yaml)",
    )
    parser_config_validate.set_defaults(func=cmd_config_validate)

    # optimise-checklist (Plan 00330) — the registry-derived checklist the
    # optimise skill step reads instead of a hardcoded handler list
    parser_optimise_checklist = subparsers.add_parser(
        "optimise-checklist",
        help="Score every registered handler for this project (the optimise step's checklist)",
    )
    parser_optimise_checklist.add_argument(
        "--config",
        metavar="PATH",
        default=None,
        help="Path to hooks-daemon.yaml (default: <project-root>/.claude/hooks-daemon.yaml)",
    )
    parser_optimise_checklist.add_argument(
        "--format",
        choices=["text", "json"],
        default="text",
        help="Output format: text (default) or json",
    )
    parser_optimise_checklist.set_defaults(func=cmd_optimise_checklist)

    # check-config-migrations command
    parser_check_migrations = subparsers.add_parser(
        "check-config-migrations",
        help="Show config options added/renamed since your previous version",
    )
    parser_check_migrations.add_argument(
        "--from",
        dest="from_version",
        required=True,
        metavar="VERSION",
        help="Version you are upgrading from (e.g. 2.10.0)",
    )
    parser_check_migrations.add_argument(
        "--to",
        dest="to_version",
        required=True,
        metavar="VERSION",
        help="Version you are upgrading to (e.g. 2.15.2)",
    )
    parser_check_migrations.add_argument(
        "--config",
        metavar="PATH",
        default=None,
        help="Path to hooks-daemon.yaml (default: auto-detect from project root)",
    )
    parser_check_migrations.add_argument(
        "--format",
        choices=["text", "json"],
        default="text",
        help="Output format: text (default) or json",
    )
    parser_check_migrations.add_argument(
        "--manifests-dir",
        dest="manifests_dir",
        metavar="PATH",
        default=None,
        help="Override manifest directory (for testing)",
    )
    parser_check_migrations.add_argument(
        "--include-unreleased",
        dest="include_unreleased",
        action="store_true",
        help="Also read the UNRELEASED staging manifests (automatic for a non-release install)",
    )
    _add_report_offload_arguments(
        parser_check_migrations, default_subdir=_REPORT_OFFLOAD_CONFIG_SUBDIR
    )
    parser_check_migrations.set_defaults(func=cmd_check_config_migrations)

    # check-effective-handlers command (Plan 00493)
    parser_effective = subparsers.add_parser(
        "check-effective-handlers",
        help="List handlers an upgrade starts or stops running for this project's config",
    )
    parser_effective.add_argument(
        "--from",
        dest="from_version",
        required=True,
        metavar="VERSION",
        help="Version upgraded from",
    )
    parser_effective.add_argument(
        "--to", dest="to_version", required=True, metavar="VERSION", help="Version upgraded to"
    )
    parser_effective.add_argument(
        "--config",
        metavar="PATH",
        default=None,
        help="Path to hooks-daemon.yaml (default: auto-detect from project root)",
    )
    parser_effective.add_argument(
        "--format",
        choices=["text", "json"],
        default="text",
        help="Output format: text (default) or json",
    )
    parser_effective.add_argument(
        "--apply",
        action="store_true",
        help=(
            "Write `enabled: true` into the config for each handler that would stop running, "
            "so the project keeps what it ran before (N360)"
        ),
    )
    parser_effective.set_defaults(func=cmd_check_effective_handlers)

    # audit-handler-keys command (Plan 00362)
    parser_audit_keys = subparsers.add_parser(
        "audit-handler-keys",
        help="Report handlers.<event>.<key> entries the registry does not know for that event",
    )
    parser_audit_keys.add_argument(
        "--config",
        metavar="PATH",
        default=None,
        help="Path to hooks-daemon.yaml (default: auto-detect from project root)",
    )
    parser_audit_keys.add_argument(
        "--format",
        choices=["text", "json"],
        default="text",
        help="Output format: text (default) or json",
    )
    parser_audit_keys.add_argument(
        "--migrated-from",
        dest="migrated_from",
        metavar="PATH",
        default=None,
        help="Pre-upgrade copy of the config; lists the relocations the upgrade applied",
    )
    parser_audit_keys.set_defaults(func=cmd_audit_handler_keys)

    # check-worktree-seed command
    parser_check_worktree_seed = subparsers.add_parser(
        "check-worktree-seed",
        help="Report worktree seed config drift against this repository (reports only)",
    )
    parser_check_worktree_seed.add_argument(
        "--config",
        metavar="PATH",
        default=None,
        help="Path to hooks-daemon.yaml (default: auto-detect from project root)",
    )
    parser_check_worktree_seed.add_argument(
        "--format",
        choices=["text", "json"],
        default="text",
        help="Output format: text (default) or json",
    )
    parser_check_worktree_seed.add_argument(
        "--project-root",
        type=Path,
        metavar="PATH",
        default=None,
        help="Repository root to scan (default: auto-detect)",
    )
    parser_check_worktree_seed.set_defaults(func=cmd_check_worktree_seed)

    # seed-worktree command: one positional, no options (Plan 00613; pinned by test)
    parser_seed_worktree = subparsers.add_parser(
        "seed-worktree",
        help="Apply the configured worktree_create seed list to a worktree made by hand",
    )
    parser_seed_worktree.add_argument(
        "worktree",
        help="A linked worktree of this repository (its top directory)",
    )
    parser_seed_worktree.set_defaults(func=cmd_seed_worktree)

    # check-truth-changes command
    parser_check_truth = subparsers.add_parser(
        "check-truth-changes",
        help="Show doc truth-changes (was -> now) to reconcile since your previous version",
    )
    parser_check_truth.add_argument(
        "--from",
        dest="from_version",
        required=True,
        metavar="VERSION",
        help="Version you are upgrading from (e.g. 3.15.0)",
    )
    parser_check_truth.add_argument(
        "--to",
        dest="to_version",
        required=True,
        metavar="VERSION",
        help="Version you are upgrading to (e.g. 3.18.0)",
    )
    parser_check_truth.add_argument(
        "--format",
        choices=["text", "json"],
        default="text",
        help="Output format: text (default) or json",
    )
    parser_check_truth.add_argument(
        "--truth-changes-dir",
        dest="truth_changes_dir",
        metavar="PATH",
        default=None,
        help="Override truth-changes directory (for testing)",
    )
    parser_check_truth.add_argument(
        "--include-unreleased",
        dest="include_unreleased",
        action="store_true",
        help="Also read the UNRELEASED staging manifests (automatic for a non-release install)",
    )
    _add_report_offload_arguments(parser_check_truth, default_subdir=_REPORT_OFFLOAD_TRUTH_SUBDIR)
    parser_check_truth.set_defaults(func=cmd_check_truth_changes)

    # check-post-upgrade-tasks command (Plan 00376)
    parser_post_upgrade = subparsers.add_parser(
        "check-post-upgrade-tasks",
        help="List the post-upgrade tasks to carry out for the versions you just crossed",
    )
    parser_post_upgrade.add_argument(
        "--from",
        dest="from_version",
        required=True,
        metavar="VERSION",
        help="Version you upgraded from (e.g. 3.62.1)",
    )
    parser_post_upgrade.add_argument(
        "--to",
        dest="to_version",
        required=True,
        metavar="VERSION",
        help="Version you upgraded to (e.g. 3.66.0)",
    )
    parser_post_upgrade.add_argument(
        "--format",
        choices=["text", "json"],
        default="text",
        help="Output format: text (default) or json",
    )
    parser_post_upgrade.add_argument(
        "--upgrades-dir",
        dest="upgrades_dir",
        metavar="PATH",
        default=None,
        help="Override the CLAUDE/UPGRADES directory (for testing)",
    )
    parser_post_upgrade.add_argument(
        "--include-unreleased",
        dest="include_unreleased",
        action="store_true",
        help="Also read the UNRELEASED staged tasks (automatic for a non-release install)",
    )
    parser_post_upgrade.add_argument(
        "--project-root",
        dest="project_root",
        type=Path,
        default=None,
        help="Project tree a task's **Detect** pattern is run against (default: auto-detect)",
    )
    parser_post_upgrade.set_defaults(func=cmd_check_post_upgrade_tasks)

    # issue-report command (Plan 00403) — a filable upstream issue body
    parser_issue_report = subparsers.add_parser(
        "issue-report",
        help=(
            "Build an upstream issue body from declared fields, refusing one that "
            "carries client material or fails a verification gate (exit 1 on refusal)"
        ),
    )
    parser_issue_report.add_argument(
        "--fields",
        dest="fields",
        metavar="PATH",
        required=True,
        help="JSON file of declared fields (summary, expected, observed, reproduction, ...)",
    )
    parser_issue_report.add_argument(
        "--output",
        dest="output",
        metavar="PATH",
        default=None,
        help="Where to write the report ('-' for stdout; default untracked/issue-reports/)",
    )
    parser_issue_report.add_argument(
        "--latest",
        dest="latest",
        metavar="VERSION",
        default=None,
        help="Newest released version, if known — enables the version-currency check",
    )
    parser_issue_report.add_argument(
        "--project-root",
        dest="project_root",
        metavar="PATH",
        default=None,
        help="Project root override (default: auto-detected)",
    )
    parser_issue_report.set_defaults(func=cmd_issue_report)

    # reference-repos command (Plan 00401) — freshness of governed clones
    parser_reference_repos = subparsers.add_parser(
        "reference-repos",
        help=(
            "Fetch every governed reference repo and report the ones that are stale "
            "or off their default branch (exit 1 on findings)"
        ),
    )
    parser_reference_repos.add_argument(
        "--json",
        dest="json_output",
        action="store_true",
        help="Emit every reading as JSON, including repos that cannot be checked",
    )
    parser_reference_repos.add_argument(
        "--all",
        dest="show_all",
        action="store_true",
        help="Also list every governed repo, including the current and un-checkable ones",
    )
    parser_reference_repos.add_argument(
        "--project-root",
        dest="project_root",
        metavar="PATH",
        default=None,
        help="Project root override (default: auto-detected)",
    )
    parser_reference_repos.set_defaults(func=cmd_reference_repos)

    # find-plan command (ledger 00413 N7) — the name lookup the number guard
    # denies a folder scan for. Searches the archives too, which is the whole
    # reason the folder scan is refused.
    parser_find_plan = subparsers.add_parser(
        "find-plan",
        help="Find plans by number, name or title — searches Completed/ too",
    )
    parser_find_plan.add_argument(
        "query",
        nargs="*",
        help="Plan number or free text; omit to list every plan",
    )
    parser_find_plan.add_argument(
        "--body",
        action="store_true",
        help="Also search the text of each PLAN.md, not only name and title",
    )
    parser_find_plan.add_argument(
        "--project-root",
        dest="project_root",
        metavar="PATH",
        default=None,
        help="Project root override (default: auto-detected)",
    )
    parser_find_plan.set_defaults(func=cmd_find_plan)

    # plans command (Plan 00649) — plans on a meta branch (hybrid storage)
    from claude_code_hooks_daemon.daemon.plans_cli import register_plans_parser

    register_plans_parser(subparsers)

    # pre-push-guard (Plan 00655): run by the git pre-push hook
    from claude_code_hooks_daemon.pre_push_guard import register_pre_push_parser

    register_pre_push_parser(subparsers)

    # plan-qa command (Plan 00144) — sweep / staged gate / single-file lint
    parser_plan_qa = subparsers.add_parser(
        "plan-qa",
        help="Run plan QA checks: --sweep (default, exit 1 on block-level drift only), --check-staged, --lint FILE",
    )
    parser_plan_qa.add_argument(
        "--sweep",
        action="store_true",
        help="Evaluate the whole plan tree for drift (default action)",
    )
    parser_plan_qa.add_argument(
        "--check-staged",
        dest="check_staged",
        action="store_true",
        help="Evaluate the staged tree with the commit-gate checks",
    )
    parser_plan_qa.add_argument(
        "--lint",
        type=Path,
        metavar="FILE",
        default=None,
        help="Run edit-time checks against one plan file's on-disk content",
    )
    parser_plan_qa.add_argument(
        "--list-checks",
        dest="list_checks",
        action="store_true",
        help="List every registered check and the stages it runs on",
    )
    parser_plan_qa.add_argument(
        "--json",
        dest="json_output",
        action="store_true",
        help="Emit findings as JSON",
    )
    parser_plan_qa.add_argument(
        "--project-root",
        dest="project_root",
        metavar="PATH",
        default=None,
        help="Project root override (default: auto-detected)",
    )
    parser_plan_qa.set_defaults(func=cmd_plan_qa)

    # tool-report command (Plan 00293) — tools-vs-tokens usage report
    parser_tool_report = subparsers.add_parser(
        "tool-report",
        help="Report tool usage from session transcripts vs schema token costs (recommends only)",
    )
    parser_tool_report.add_argument(
        "--json",
        dest="json_output",
        action="store_true",
        help="Print the machine-readable report instead of markdown",
    )
    parser_tool_report.add_argument(
        "--no-write",
        dest="no_write",
        action="store_true",
        help="Do not write report files under the daemon untracked/reports/ dir",
    )
    parser_tool_report.add_argument(
        "--transcripts-dir",
        dest="transcripts_dir",
        metavar="PATH",
        default=None,
        help="Transcripts directory override (default: ~/.claude/projects/<project-slug>)",
    )
    parser_tool_report.add_argument(
        "--project-root",
        dest="project_root",
        metavar="PATH",
        default=None,
        help="Project root override (default: auto-detected)",
    )
    parser_tool_report.set_defaults(func=cmd_tool_report)

    # block-report command (Plan 00116) — handler block-frequency report
    parser_block_report = subparsers.add_parser(
        "block-report",
        help=(
            "Report hook-deny frequency per rule and handler from session "
            "transcripts and recommend claude_md.hot_rules additions (recommends only)"
        ),
    )
    parser_block_report.add_argument(
        "--export",
        dest="export",
        action="store_true",
        help=(
            "Write block-report-export.json instead: per-rule deny/agent counts "
            "for library rules only (no paths, ids or text), safe to share"
        ),
    )
    parser_block_report.add_argument(
        "--json",
        dest="json_output",
        action="store_true",
        help="Print the machine-readable report instead of markdown",
    )
    parser_block_report.add_argument(
        "--no-write",
        dest="no_write",
        action="store_true",
        help="Do not write report files under the daemon untracked/reports/ dir",
    )
    parser_block_report.add_argument(
        "--transcripts-dir",
        dest="transcripts_dir",
        metavar="PATH",
        default=None,
        help="Transcripts directory override (default: ~/.claude/projects/<project-slug>)",
    )
    parser_block_report.add_argument(
        "--project-root",
        dest="project_root",
        metavar="PATH",
        default=None,
        help="Project root override (default: auto-detected)",
    )
    parser_block_report.set_defaults(func=cmd_block_report)

    # explain-rule / explain-handler commands (Plan 00116 Task 6.1, Decision F)
    parser_explain_rule = subparsers.add_parser(
        "explain-rule",
        help="Print the full detail for a rule ID, or --list every known rule",
    )
    parser_explain_rule.add_argument(
        "rule_id",
        nargs="?",
        default=None,
        help="Rule ID to explain, e.g. R-GIT-RESET-HARD (case-insensitive, R- optional)",
    )
    parser_explain_rule.add_argument(
        "--list",
        dest="list_rules",
        action="store_true",
        help="List every known rule ID with its owning handler",
    )
    parser_explain_rule.add_argument(
        "--project-root",
        dest="project_root",
        metavar="PATH",
        default=None,
        help="Project root override (default: auto-detected from cwd)",
    )
    parser_explain_rule.set_defaults(func=cmd_explain_rule)

    parser_explain_handler = subparsers.add_parser(
        "explain-handler",
        help="Print a handler's rules (IDs + terse) plus its CLAUDE.md guidance",
    )
    parser_explain_handler.add_argument(
        "name",
        nargs="?",
        default=None,
        help="Handler config key or class name, e.g. destructive_git (case-insensitive)",
    )
    parser_explain_handler.add_argument(
        "--list",
        dest="list_handlers",
        action="store_true",
        help=(
            "List every known handler name, including advisory handlers with no "
            "declared rules (which explain-rule --list omits)"
        ),
    )
    parser_explain_handler.add_argument(
        "--project-root",
        dest="project_root",
        metavar="PATH",
        default=None,
        help="Project root override (default: auto-detected from cwd)",
    )
    parser_explain_handler.set_defaults(func=cmd_explain_handler)

    # defences (Plan 00484 Task 3.2) — the active defences, for a DBF tool to read
    parser_defences = subparsers.add_parser(
        "defences",
        help="List every active defence (rule ID, handler, docs route, entry point)",
    )
    parser_defences.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        help="Emit one JSON record per defence instead of tab-separated lines",
    )
    parser_defences.add_argument(
        "--project-root",
        dest="project_root",
        metavar="PATH",
        type=Path,
        default=None,
        help="Project root override (default: auto-detected from cwd)",
    )
    parser_defences.set_defaults(func=cmd_defences)

    # status-line-explained command (Plan 00369) — explain every status-line
    # segment: icon(s), what it is, how to read it, current value.
    # `explain-status-line` is accepted as an alias for discoverability
    # alongside explain-rule/explain-handler.
    parser_status_line_explained = subparsers.add_parser(
        "status-line-explained",
        aliases=["explain-status-line"],
        help="Explain every status-line segment: icon(s), what it is, current value",
    )
    parser_status_line_explained.add_argument(
        "--format",
        dest="output_format",
        choices=["text", "json"],
        default="text",
        help="Output format (default: text)",
    )
    parser_status_line_explained.add_argument(
        "--project-root",
        dest="project_root",
        metavar="PATH",
        default=None,
        help="Project root override (default: auto-detected from cwd)",
    )
    parser_status_line_explained.set_defaults(func=cmd_status_line_explained)

    # session-actions command (Plan 00416 Task 1.2) — the currently
    # ACTION_REQUIRED SessionStart items, and nothing else.
    parser_session_actions = subparsers.add_parser(
        "session-actions",
        help="List SessionStart items that are currently ACTION_REQUIRED",
    )
    parser_session_actions.add_argument(
        "--format",
        dest="output_format",
        choices=["text", "json"],
        default="text",
        help="Output format (default: text)",
    )
    parser_session_actions.add_argument(
        "--project-root",
        dest="project_root",
        metavar="PATH",
        default=None,
        help="Project root override (default: auto-detected from cwd)",
    )
    parser_session_actions.set_defaults(func=cmd_session_actions)

    # run-routine command (Plan 00412 Task 2.3) — the entry point a cron
    # prompt or a session-start surface names. It opens the run record and
    # hands over the procedure; it cannot EXECUTE the procedure, and the
    # honest contract (D7) is that a cron prompts a run and the record proves
    # one.
    parser_run_routine = subparsers.add_parser(
        "run-routine",
        help="Start or finish a Routine run, or --list what this project declares",
    )
    parser_run_routine.add_argument(
        "identifier",
        nargs="?",
        default=None,
        help="Routine number (00001 or 1) or folder name",
    )
    parser_run_routine.add_argument(
        "--list",
        dest="list_routines",
        action="store_true",
        help="List declared routines with the state of their most recent run",
    )
    parser_run_routine.add_argument(
        "--finish",
        action="store_true",
        help="Record the outcome of an already-started run",
    )
    parser_run_routine.add_argument(
        "--outcome",
        choices=["clean", "findings", "skipped"],
        default=None,
        help="Run outcome; `clean` means ran and found nothing, which is NOT no record",
    )
    parser_run_routine.add_argument(
        "--from",
        dest="from_ref",
        metavar="REF",
        default=None,
        help="Commit or tag the run's coverage starts at",
    )
    parser_run_routine.add_argument(
        "--to",
        dest="to_ref",
        metavar="REF",
        default=None,
        help="Commit or tag the run's coverage ends at",
    )
    parser_run_routine.add_argument(
        "--run",
        dest="run_id",
        metavar="ID",
        default=None,
        help="Run to finish (only needed when more than one is unfinished)",
    )
    parser_run_routine.add_argument(
        "--note",
        default="",
        help="Free text recorded with the outcome; REQUIRED for --outcome skipped",
    )
    parser_run_routine.add_argument(
        "--project-root",
        dest="project_root",
        metavar="PATH",
        default=None,
        help="Project root override (default: auto-detected from cwd)",
    )
    parser_run_routine.set_defaults(func=cmd_run_routine)

    # routine-qa command (Plan 00412 Task 2.4) — the analogue of
    # `plan-qa --sweep` for the Routine tree.
    parser_routine_qa = subparsers.add_parser(
        "routine-qa",
        help="Report drift across the Routine tree (exit 1 when anything is found)",
    )
    parser_routine_qa.add_argument(
        "--project-root",
        dest="project_root",
        metavar="PATH",
        default=None,
        help="Project root override (default: auto-detected from cwd)",
    )
    parser_routine_qa.set_defaults(func=cmd_routine_qa)

    # docs-qa command (Plan 00284) — sweep / single-file lint (staged: not
    # implemented in this slice)
    parser_docs_qa = subparsers.add_parser(
        "docs-qa",
        help="Run docs QA checks: --sweep (default, exit 1 on block-level drift only), --lint FILE",
    )
    parser_docs_qa.add_argument(
        "--sweep",
        action="store_true",
        help="Rebuild the doc corpus and evaluate it for drift (default action)",
    )
    parser_docs_qa.add_argument(
        "--check-staged",
        dest="check_staged",
        action="store_true",
        help="Run commit-gate checks against the staged tree",
    )
    parser_docs_qa.add_argument(
        "--lint",
        type=Path,
        metavar="FILE",
        default=None,
        help="Run edit-time checks against one doc file's on-disk content",
    )
    parser_docs_qa.add_argument(
        "--footprint",
        action="store_true",
        help="Measure which instruction files load at session start vs on demand "
        "(use --json for machine-readable output)",
    )
    parser_docs_qa.add_argument(
        "--json",
        dest="json_output",
        action="store_true",
        help="Emit findings as JSON",
    )
    parser_docs_qa.add_argument(
        "--project-root",
        dest="project_root",
        metavar="PATH",
        default=None,
        help="Project root override (default: auto-detected)",
    )
    parser_docs_qa.set_defaults(func=cmd_docs_qa)

    # remote-docs command (Plan 00326) — capture, list, check and refresh
    # vendored upstream documentation. The procedure lives here rather than
    # in prose an agent re-derives per capture (the Plan 00324 lesson).
    parser_remote_docs = subparsers.add_parser(
        "remote-docs",
        help="Vendor upstream docs: add URL | list | check | refresh",
    )
    parser_remote_docs.add_argument(
        "remote_docs_action",
        choices=["add", "list", "check", "refresh", "index"],
        help="add: capture a URL; list: show the corpus; check: staleness "
        "(exit 1 when any document needs attention); refresh: re-fetch; "
        "index: re-render the corpus index without touching the network",
    )
    parser_remote_docs.add_argument(
        "url",
        nargs="?",
        default=None,
        help="URL to capture (add only); must be https",
    )
    parser_remote_docs.add_argument(
        "--path",
        type=Path,
        default=None,
        help="A single stored document to refresh",
    )
    parser_remote_docs.add_argument(
        "--all",
        dest="all_docs",
        action="store_true",
        help="Refresh every stored document",
    )
    parser_remote_docs.add_argument(
        "--licence",
        default=None,
        help="Licence to record (default: the `unreviewed` sentinel)",
    )
    parser_remote_docs.add_argument(
        "--stale-after-days",
        dest="stale_after_days",
        type=int,
        default=None,
        help="Freshness window in days for this capture",
    )
    parser_remote_docs.add_argument(
        "--verbatim",
        action="store_true",
        help=(
            "Store the raw response body instead of an extraction of it "
            "(records fidelity: verbatim). Use when the capture must be "
            "quotable exactly, e.g. a contract or specification. "
            "refresh: without this flag each document is re-fetched in the "
            "fidelity it recorded; with it, every target is re-fetched verbatim"
        ),
    )
    parser_remote_docs.add_argument(
        "--force",
        action="store_true",
        help=(
            "add: replace an existing capture of this URL, re-deriving "
            "frontmatter (also the fix for licence drift, since "
            "known_sources is only consulted at capture time)"
        ),
    )
    parser_remote_docs.add_argument(
        "--project-root",
        dest="project_root",
        metavar="PATH",
        default=None,
        help="Project root override (default: auto-detected)",
    )
    parser_remote_docs.set_defaults(func=cmd_remote_docs)

    # find-comment-blocks command (Plan 00284 Task 3.1g) — deterministic
    # finder feeding the hooks-daemon-docs-qa agent's worklist (Decision 7)
    parser_find_comment_blocks = subparsers.add_parser(
        "find-comment-blocks",
        help="List long comment blocks under PATHS (feeds the docs-qa agent's worklist)",
    )
    parser_find_comment_blocks.add_argument(
        "paths",
        nargs="+",
        help="Files and/or directories to scan (directories are expanded recursively)",
    )
    parser_find_comment_blocks.add_argument(
        "--min-lines",
        dest="min_lines",
        type=int,
        default=DEFAULT_MIN_BLOCK_LINES,
        help=f"Minimum block length in lines to report (default: {DEFAULT_MIN_BLOCK_LINES})",
    )
    parser_find_comment_blocks.add_argument(
        "--json",
        dest="json_output",
        action="store_true",
        help="Emit findings as JSON",
    )
    parser_find_comment_blocks.set_defaults(func=cmd_find_comment_blocks)

    # skill-scan command (Plan 00274) — mine transcripts for skill candidates
    parser_skill_scan = subparsers.add_parser(
        "skill-scan",
        help="Mine session transcripts for skill-creation opportunities (report-only)",
    )
    parser_skill_scan.add_argument(
        "--force",
        action="store_true",
        help="Run even when the TTL says a scan is not yet due",
    )
    parser_skill_scan.add_argument(
        "--dry-run",
        dest="dry_run",
        action="store_true",
        help="Stages 1-2 only: print the redacted digest, no model call, no report",
    )
    parser_skill_scan.add_argument(
        "--window-days",
        dest="window_days",
        type=int,
        default=None,
        help="Override the transcript mtime window (default: from config)",
    )
    parser_skill_scan.add_argument(
        "--project-root",
        dest="project_root",
        metavar="PATH",
        default=None,
        help="Project root override (default: auto-detected)",
    )
    parser_skill_scan.set_defaults(func=cmd_skill_scan)

    # housekeeping command (Plan 00330) — the full pass as a procedure, no step runs here
    parser_housekeeping = subparsers.add_parser(
        "housekeeping",
        help="Print the full housekeeping pass: report-only steps, then mutating, optimise last",
    )
    parser_housekeeping.add_argument(
        "--apply",
        action="append",
        metavar="STEP",
        default=None,
        help="Release a confirmation-gated mutating step to act (repeatable; see --list)",
    )
    parser_housekeeping.add_argument(
        "--run",
        dest="run_step",
        metavar="STEP",
        default=None,
        help="Execute one step in-process instead of printing the pass; only "
        "scratch-sweep-apply (permanently deletes the scratch entries the sweep finds due, "
        "without confirmation and without an archive; one event line per entry)",
    )
    parser_housekeeping.add_argument(
        "--list",
        dest="list_steps",
        action="store_true",
        help="List the steps in pass order with their disposition, and exit",
    )
    parser_housekeeping.add_argument(
        "--reports-dir",
        dest="reports_dir",
        default=None,
        help="Where each step's report file goes (default: untracked/reports)",
    )
    # SUPPRESS, not None (Plan 00474 N766): nothing here can stand in for the
    # global --project-root that bin/hooks-daemon passes before the verb.
    parser_housekeeping.add_argument(
        "--project-root",
        dest="project_root",
        metavar="PATH",
        default=argparse.SUPPRESS,
        help="Project root override (default: the global --project-root; --run needs one)",
    )
    parser_housekeeping.set_defaults(func=cmd_housekeeping)

    # worktree-reap command (Plan 00349) — report by default, act only on --reap
    parser_worktree_reap = subparsers.add_parser(
        "worktree-reap",
        help="Report stale agent worktrees; removes nothing unless --reap is given",
    )
    parser_worktree_reap.add_argument(
        "--project-root",
        dest="project_root",
        default=None,
        help="Project root override (default: auto-detected)",
    )
    parser_worktree_reap.add_argument(
        "--base-branch",
        dest="base_branch",
        default=None,
        help=(
            "Branch a worktree's commits must already be on (default: branches.default). "
            "Only the default or a declared integration line is accepted: this is the "
            "proof a deletion is measured against"
        ),
    )
    parser_worktree_reap.add_argument(
        "--reap",
        action="store_true",
        help=(
            "Actually remove the worktrees the predicate cleared, and their branches. "
            "A worktree holding ignored content a removal would lose (scratch notes, "
            "anything outside branches.cleanup_after_merge.regenerable) is kept"
        ),
    )
    parser_worktree_reap.add_argument(
        "--only",
        metavar="NAME",
        action="append",
        default=None,
        help=(
            "Act on this worktree alone (still subject to the same safety checks). "
            "May be given more than once to act on several; each gets its own result "
            "line, and a name matching no worktree is reported and makes the exit code "
            "non-zero"
        ),
    )
    # Separate from --reap on purpose (Plan 00352): someone with --reap in a
    # script agreed to remove worktrees and their attached branches, and must
    # not start deleting standalone branches because the command learned a new
    # trick. A new flag cannot surprise an existing caller.
    parser_worktree_reap.add_argument(
        "--reap-branches",
        dest="reap_branches",
        action="store_true",
        help="Also delete agent-* and WorktreeCreate-recorded branches that have no "
        "worktree, if fully merged. Other merged branches with no worktree are listed as "
        "SKIPPED, never deleted here: branch-sweep --clean deletes them",
    )
    parser_worktree_reap.add_argument(
        "--whole",
        action="store_true",
        help=(
            "With --reap: reap a done worktree whole. Its untracked/scratch entries are "
            "renamed into the main checkout's untracked/scratch/ttl-24h and the rest of "
            "its ignored files are removed with it, counted and never named. Commits only "
            "the worktree's reflog held are pinned under refs/reaped/<name>/<n>; a pin "
            "expires 14 days after the reap and is cleared only at the start of a --whole run"
        ),
    )
    parser_worktree_reap.add_argument(
        "--walk-budget-seconds",
        dest="walk_budget_seconds",
        type=float,
        default=None,
        help="Seconds the one walk of a worktree may take with --whole (default: 60)",
    )
    parser_worktree_reap.set_defaults(func=cmd_worktree_reap)

    # worktree-prune command (Plan 00646 Task 1.3) — the safe route for a shared checkout
    parser_worktree_prune = subparsers.add_parser(
        "worktree-prune",
        help="Prune worktree registrations, sparing records the other side of a shared "
        "checkout (container vs host) may own",
    )
    parser_worktree_prune.add_argument(
        "--project-root",
        dest="project_root",
        default=None,
        help="Project root override (default: auto-detected)",
    )
    parser_worktree_prune.set_defaults(func=cmd_worktree_prune)

    # cache-gaps command (Plan 00452 Phase 2) — does warming pay for THIS project?
    parser_cache_gaps = subparsers.add_parser(
        "cache-gaps",
        help="Report a session's idle-gap profile and prompt-cache cost",
    )
    parser_cache_gaps.add_argument(
        "--transcript",
        dest="transcript",
        metavar="PATH",
        default=None,
        help="Session transcript to analyse (default: the project's most recent)",
    )
    parser_cache_gaps.add_argument(
        "--format",
        choices=["text", "json"],
        default="text",
        help="Output format: text (default) or json",
    )
    parser_cache_gaps.set_defaults(func=cmd_cache_gaps)

    # spend command (Plan 00471 Task 2.1) — the subagent spend ledger of a session.
    parser_spend = subparsers.add_parser(
        "spend",
        help="Report per-agent or per-plan subagent spend for a session",
    )
    spend_target = parser_spend.add_mutually_exclusive_group()
    spend_target.add_argument(
        "--session",
        dest="session",
        metavar="ID",
        default=None,
        help="Session id (default: the project's most recent session)",
    )
    spend_target.add_argument(
        "--transcript",
        dest="transcript",
        metavar="PATH",
        default=None,
        help="The session's main transcript (its agents sit in <stem>/subagents/)",
    )
    parser_spend.add_argument(
        "--by",
        choices=["agent", "plan"],
        default="agent",
        help="Group rows by agent (default) or by plan",
    )
    parser_spend.add_argument("--json", action="store_true", help="Emit JSON")
    parser_spend.set_defaults(func=cmd_spend)

    # tiers command (Plan 00472 Task 3.4) — which model each subagent ran on, and why.
    parser_tiers = subparsers.add_parser(
        "tiers",
        help="Report subagent model tiers by source, model and role for a session",
    )
    tiers_target = parser_tiers.add_mutually_exclusive_group()
    tiers_target.add_argument(
        "--session",
        dest="session",
        metavar="ID",
        default=None,
        help="Session id (default: the project's most recent session)",
    )
    tiers_target.add_argument(
        "--transcript",
        dest="transcript",
        metavar="PATH",
        default=None,
        help="The session's main transcript (its agents sit in <stem>/subagents/)",
    )
    parser_tiers.add_argument(
        "--by",
        choices=["type", "role", "source"],
        default=None,
        help="Print only this grouping (default: the source, model and role tables)",
    )
    parser_tiers.add_argument("--json", action="store_true", help="Emit JSON")
    parser_tiers.set_defaults(func=cmd_tiers)

    # harvest-background command (Plan 00142, Layer B) — detect & surface, never kill
    parser_harvest = subparsers.add_parser(
        "harvest-background",
        help="Surface runaway background processes (high CPU / orphaned / over-TTL); never kills",
    )
    parser_harvest.add_argument(
        "--max-wall-seconds",
        dest="max_wall_seconds",
        type=int,
        default=600,
        help="Wall-time TTL for tracked process groups (default: 600)",
    )
    parser_harvest.add_argument(
        "--max-cpu-percent",
        dest="max_cpu_percent",
        type=float,
        default=400.0,
        help="Sustained %%CPU ceiling, applied to all processes (default: 400 == 4 cores)",
    )
    parser_harvest.add_argument(
        "--min-cpu-runtime-seconds",
        dest="min_cpu_runtime_seconds",
        type=int,
        default=60,
        help="Minimum elapsed time before a CPU breach counts (default: 60)",
    )
    parser_harvest.add_argument(
        "--state-file",
        dest="state_file",
        metavar="PATH",
        default=None,
        help="Override the tracked-process state file (default: daemon untracked dir)",
    )
    parser_harvest.add_argument(
        "--format",
        choices=["text", "json"],
        default="text",
        help="Output format: text (default) or json",
    )
    parser_harvest.set_defaults(func=cmd_harvest_background)

    # inject-goal command (Plan 00269) — manual goal-intent signal fallback
    parser_inject_goal = subparsers.add_parser(
        "inject-goal",
        help="Write a <session>.goal-intent signal for the ccy supervisor (manual fallback)",
    )
    parser_inject_goal.add_argument(
        "plan_number",
        metavar="NNNNN",
        help="5-digit plan number of an ACTIVE plan (e.g. 00269)",
    )
    parser_inject_goal.add_argument(
        "--project-root",
        dest="project_root",
        type=Path,
        default=None,
        help="Project root override (default: auto-detected)",
    )
    parser_inject_goal.set_defaults(func=cmd_inject_goal)

    # clear-goal command (Plan 00321) — retract a stale /goal condition.
    # No plan number: inject-goal's ACTIVE-plan requirement would refuse in
    # exactly the already-empty-ledger case this exists for.
    parser_clear_goal = subparsers.add_parser(
        "clear-goal",
        help="Retract this session's /goal condition (writes a <session>.goal-clear trigger)",
    )
    parser_clear_goal.add_argument(
        "--project-root",
        dest="project_root",
        type=Path,
        default=None,
        help="Project root override (default: auto-detected)",
    )
    parser_clear_goal.set_defaults(func=cmd_clear_goal)

    # signal command (Plan 00417) — the operator-signal closed channel:
    # reboot/shutdown warnings for the ccy supervisor, host-reachable.
    parser_signal = subparsers.add_parser(
        "signal",
        help="Write an operator-signal file for the ccy supervisor (reboot/shutdown warnings)",
    )
    parser_signal.add_argument(
        "kind",
        choices=("reboot-warning", "shutdown-warning", "reboot-cancelled"),
        help="Signal kind",
    )
    parser_signal.add_argument(
        "--minutes",
        type=int,
        default=None,
        metavar="N",
        help="Minutes until the reboot/shutdown (required for *-warning kinds only)",
    )
    parser_signal.add_argument(
        "--all-sessions",
        dest="all_sessions",
        action="store_true",
        help="Reach every live session of this project instead of just $CLAUDE_CODE_SESSION_ID",
    )
    parser_signal.add_argument(
        "--project-root",
        dest="project_root",
        type=Path,
        default=None,
        help="Project root override (default: auto-detected)",
    )
    parser_signal.set_defaults(func=cmd_signal)

    # approve-plan-close command (Plan 00367): a human's one-shot approval
    # for the plan_workflow.close_requires_human_approval gate
    parser_approve_close = subparsers.add_parser(
        "approve-plan-close",
        help=(
            "Record a human's one-shot approval to close plan NNNNN "
            "(plan_workflow.close_requires_human_approval)"
        ),
    )
    parser_approve_close.add_argument(
        "plan_number",
        metavar="NNNNN",
        help="Plan number whose next terminal status flip is approved (e.g. 00042)",
    )
    parser_approve_close.add_argument(
        "--project-root",
        dest="project_root",
        type=Path,
        default=None,
        help="Project root override (default: auto-detected)",
    )
    parser_approve_close.set_defaults(func=cmd_approve_plan_close)

    # approve-merge command (Plan 00367 Phase 4): a human's one-shot approval
    # for the worktree.merge_to_main_requires_human_approval gate
    parser_approve_merge = subparsers.add_parser(
        "approve-merge",
        help=(
            "Record a human's one-shot approval to merge BRANCH into main "
            "(worktree.merge_to_main_requires_human_approval)"
        ),
    )
    parser_approve_merge.add_argument(
        "branch",
        metavar="BRANCH",
        help="Branch (or PR) whose next merge into main is approved",
    )
    parser_approve_merge.add_argument(
        "--project-root",
        dest="project_root",
        type=Path,
        default=None,
        help="Project root override (default: auto-detected)",
    )
    parser_approve_merge.set_defaults(func=cmd_approve_merge)

    # cron-pause / cron-resume (ledger 00422 N4): the session-scoped spelling
    # for "cancel this declared cron for now"
    parser_cron_pause = subparsers.add_parser(
        "cron-pause",
        help=(
            "Pause one persistent_crons job for THIS session (expires within 24h); "
            "the stop enforcer then accepts it as missing"
        ),
    )
    parser_cron_pause.add_argument("job", metavar="JOB", help="Declared job id to pause")
    parser_cron_pause.add_argument(
        "--reason",
        required=True,
        help="Why it is paused; shown in the stop enforcer's output",
    )
    parser_cron_pause.add_argument(
        "--project-root",
        dest="project_root",
        type=Path,
        default=None,
        help="Project root override (default: auto-detected)",
    )
    parser_cron_pause.set_defaults(func=cmd_cron_pause)

    parser_cron_resume = subparsers.add_parser(
        "cron-resume",
        help="End this session's pause of one persistent_crons job",
    )
    parser_cron_resume.add_argument("job", metavar="JOB", help="Declared job id to resume")
    parser_cron_resume.add_argument(
        "--project-root",
        dest="project_root",
        type=Path,
        default=None,
        help="Project root override (default: auto-detected)",
    )
    parser_cron_resume.set_defaults(func=cmd_cron_resume)

    # usage-pause (Plan 00479): the owner's escape from a usage pause
    parser_usage_pause = subparsers.add_parser(
        "usage-pause",
        help=(
            "Show or lift a session's usage-ceiling pause "
            f"(run `! {daemon_cli_command_for_docs('usage-pause', 'clear')}` to lift it at once)"
        ),
    )
    parser_usage_pause.add_argument(
        "action", choices=["clear", "status"], help="clear: lift the pause; status: show it"
    )
    parser_usage_pause.add_argument(
        "--session",
        default=None,
        help="Session id (default: CLAUDE_CODE_SESSION_ID)",
    )
    parser_usage_pause.add_argument(
        "--project-root",
        dest="project_root",
        type=Path,
        default=None,
        help="Project root override (default: auto-detected)",
    )
    parser_usage_pause.set_defaults(func=cmd_usage_pause)

    # work-queue (Plan 00470 Task 3.3): the durable record of dispatched agents
    add_work_queue_parser(subparsers)

    # verdicts command (Plan 00209): report on the handler decision log
    parser_verdicts = subparsers.add_parser(
        "verdicts",
        help="Report on the handler verdict log: fire counts, verdict mix, "
        "override rate, never-fired handlers",
    )
    parser_verdicts.add_argument(
        "--log-file",
        dest="log_file",
        metavar="PATH",
        default=None,
        help="Override the verdicts.jsonl path (default: daemon untracked dir)",
    )
    parser_verdicts.add_argument(
        "--json",
        action="store_true",
        help="Output machine-readable JSON instead of a text report",
    )
    parser_verdicts.add_argument(
        "--include-synthetic",
        dest="include_synthetic",
        action="store_true",
        help="Include test-harness records (acceptance playbook probes, the "
        "forwarder socket test) in the figures. Excluded by default: they "
        "were half this project's own log and blending them with agent "
        "traffic makes every number describe neither",
    )
    parser_verdicts.set_defaults(func=cmd_verdicts)

    # delete-branch command (Plan 00206)
    parser_delete_branch = subparsers.add_parser(
        "delete-branch",
        help="Delete local branches only when their safety can be proven "
        "(the one supported way to delete a branch; a typed `git branch -d` is refused)",
    )
    parser_delete_branch.add_argument(
        "branches",
        nargs="+",
        metavar="BRANCH",
        help="Local branch name(s) to delete",
    )
    parser_delete_branch.add_argument(
        "--protected-ref",
        dest="protected_ref",
        default=None,
        help="Ref every proof is measured against (default: branches.default)",
    )
    parser_delete_branch.add_argument(
        "--dry-run",
        action="store_true",
        help="Classify and report without deleting anything",
    )
    parser_delete_branch.add_argument(
        "--format",
        choices=["text", "json"],
        default="text",
        help="Output format: text (default) or json",
    )
    parser_delete_branch.add_argument(
        "--remote-only",
        dest="remote_only",
        action="store_true",
        help="Delete the named REMOTE branch(es) instead of local ones, each only when "
        "the remote-delete proof accepts it (merged into the default or an integration "
        "line), under a lease on the proven tip; "
        "or, for an unmerged branch, when a remote-scope "
        f"no-value verdict (`branch-reject request <name> --remote-only {REASONS_ARGUMENT}`) covers exactly "
        "its remote tip",
    )
    parser_delete_branch.add_argument(
        "--approval",
        dest="approval",
        default=None,
        metavar="EVENT_ID",
        help="With --remote-only: the questions-room line ($id) in which a declared human "
        "of --approval-team replied `delete <branch>` to a thread whose headline (as "
        "teamchat verify returns it) names the remote, the branch and the full 40-hex tip, "
        "or `yes`/`approve`/`approved`/`go ahead` to one headed exactly `Delete "
        "<remote>/<branch> at <40-hex tip>` (or posted `approve-delete <remote> "
        "<branch> <40-hex tip>`). Deletes that one unmerged published "
        "branch at exactly that tip, once, under a lease on that tip; no "
        "backup ref is made",
    )
    parser_delete_branch.add_argument(
        "--approval-team",
        dest="approval_team",
        default=None,
        metavar="TEAM",
        help="The team whose questions room holds the --approval line",
    )
    parser_delete_branch.add_argument(
        "--tip",
        dest="approved_tip",
        default=None,
        metavar="SHA",
        help="The full 40-hex tip; optional, because the approval names it, and when given "
        "it must match",
    )
    parser_delete_branch.set_defaults(func=cmd_delete_branch)

    # branch-reject command family (Plan 00620)
    parser_branch_reject = subparsers.add_parser(
        "branch-reject",
        help="The no-value removal route for an unproven branch: the requester's reasons "
        "plus an independent reviewer verdict let delete-branch remove it",
    )
    reject_sub = parser_branch_reject.add_subparsers(dest="reject_command", required=True)
    parser_reject_request = reject_sub.add_parser(
        "request",
        help="Admit a review of one unproven branch and print the exact reviewer prompt(s); "
        "the only free text is the requester's --reasons, stored and never quoted into "
        "the prompt",
    )
    parser_reject_request.add_argument(
        "--reasons",
        required=True,
        help="Why this branch should be deleted (required; one line of at most 1000 "
        "characters, no control characters)",
    )
    parser_reject_request.add_argument(
        "branch",
        help="The unproven branch to review (local, or with --remote-only its remote copy)",
    )
    parser_reject_request.add_argument(
        "--remote-only",
        dest="remote_only",
        action="store_true",
        help="Review the REMOTE copy (branches.remote) of an unmerged branch, whatever the "
        "state of its pull requests, or with none; refused when the PR state cannot "
        "be read, the branch is merged or a worktree has it checked out. A no-value verdict "
        "for that exact tip lets `delete-branch --remote-only` delete it under a lease",
    )
    parser_reject_request.add_argument(
        "--format",
        choices=["text", "json"],
        default="text",
        help="Output format: text (default) or json",
    )
    parser_reject_request.set_defaults(func=cmd_branch_reject_request)
    parser_reject_digest = reject_sub.add_parser(
        "digest",
        help="List removals, git refusals and keeps not yet marked read, and the removal "
        "rate; writes nothing unless --mark-read",
    )
    parser_reject_digest.add_argument(
        "--mark-read",
        action="store_true",
        help="Mark exactly the listed entries read. This hides them from later digests "
        "only; it unlocks nothing",
    )
    parser_reject_digest.add_argument(
        "--format",
        choices=["text", "json"],
        default="text",
        help="Output format: text (default) or json",
    )
    parser_reject_digest.set_defaults(func=cmd_branch_reject_digest)
    parser_reject_report = reject_sub.add_parser(
        "report",
        help="The daily-report lines: each remote branch the no-value route retired "
        "(branch, tip, verdict, reviewer, reasons); writes nothing",
    )
    parser_reject_report.add_argument(
        "--hours",
        type=int,
        default=24,
        help="How far back to list retirements, in hours (default 24)",
    )
    parser_reject_report.add_argument(
        "--format",
        choices=["text", "json"],
        default="text",
        help="Output format: text (default) or json",
    )
    parser_reject_report.set_defaults(func=cmd_branch_reject_report)
    parser_reject_cite = reject_sub.add_parser(
        "cite",
        help="File a kept branch's completion work (a vote-3 complete) under a plan task "
        "or a GitHub issue; until cited, the creation guard names it",
    )
    parser_reject_cite.add_argument("branch", help="The branch vote 3 kept for completion")
    parser_reject_cite.add_argument(
        "--work",
        required=True,
        help="Where the completion work is filed: 'Plan NNNNN Task X.Y', 'Plan NNNNN' or '#N'",
    )
    parser_reject_cite.add_argument(
        "--remote-only",
        dest="remote_only",
        action="store_true",
        help="The keep is of the remote copy (branches.remote)",
    )
    parser_reject_cite.set_defaults(func=cmd_branch_reject_cite)
    parser_reject_extend = reject_sub.add_parser(
        "extend",
        help="Grant a kept branch's ONE extension: its completion date restarts today. "
        "Refused once extended, or once overdue",
    )
    parser_reject_extend.add_argument("branch", help="The branch vote 3 kept for completion")
    parser_reject_extend.add_argument(
        "--reason", required=True, help="Why the work needs more time (one line)"
    )
    parser_reject_extend.add_argument(
        "--remote-only",
        dest="remote_only",
        action="store_true",
        help="The keep is of the remote copy (branches.remote)",
    )
    parser_reject_extend.set_defaults(func=cmd_branch_reject_extend)

    # branch-sweep command (Plan 00558 Task 2.2)
    from claude_code_hooks_daemon.core.branch_cleanup import BULK_BATCH_SIZE
    from claude_code_hooks_daemon.core.branch_creation import EXIT_CREATION_REFUSED
    from claude_code_hooks_daemon.core.branch_sweep import JSON_RECORD_KEYS

    parser_branch_sweep = subparsers.add_parser(
        "branch-sweep",
        help="Report every branch by state: contained nowhere, merged, dormant, live, "
        "parked; and open work against branches.wip.cap (a report, never a gate)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Exit 0 for a report whatever it finds; 1 only when the inventory cannot run "
            "(not a git repository).\n\n"
            "--json prints {default_branch, default_ref, worktrees_known, open_work, cap, "
            "branches: [...]}. Every branch record carries these keys, in this order:\n  "
            + ", ".join(JSON_RECORD_KEYS)
            + "\n'group' is one of contained-nowhere, merged, patch-equivalent, dormant, "
            "live, parked, unclassified, not-work; 'action' is the command that secures or "
            "deletes the branch, or null."
        ),
    )
    parser_branch_sweep.add_argument(
        "--json",
        action="store_true",
        help="Print the full records as JSON (every branch, exempt and protected included)",
    )
    parser_branch_sweep.add_argument(
        "--all",
        action="store_true",
        help="Also list the default, integration-line, protected and exempt branches",
    )
    parser_branch_sweep.add_argument(
        "--clean",
        action="store_true",
        help="Plan the removal of every merged branch: prints each one "
        "with its proof and deletes nothing. Add --apply to delete",
    )
    parser_branch_sweep.add_argument(
        "--apply",
        action="store_true",
        help=f"With --clean: delete, in batches of {BULK_BATCH_SIZE}, printing a restore line per branch "
        "and making one remote push per batch, removing a linked worktree "
        "only when it holds nothing outside branches.cleanup_after_merge.regenerable. An "
        "interrupted run is resumed by running the same command again",
    )
    parser_branch_sweep.add_argument(
        "--dry-run",
        action="store_true",
        help="With --clean: the default; accepted for clarity, cannot be combined with --apply",
    )
    parser_branch_sweep.add_argument(
        "--remote",
        action="store_true",
        help="With --clean: also delete every merged branch on branches.remote, by the same "
        "proof the remote-delete guard uses (ancestor of the default or an integration line, "
        "live tip confirmed with ls-remote), each under a lease on its proven tip. "
        "Contacts the remote",
    )
    parser_branch_sweep.add_argument(
        "--budget-ms",
        type=_positive_int,
        default=None,
        metavar="N",
        help="Time budget in milliseconds for this run only, overriding branches.sweep.budget_ms "
        "(a positive integer); branches not measured in time stay unclassified",
    )
    parser_branch_sweep.set_defaults(func=cmd_branch_sweep)

    # scratch-sweep command (Plan 00627 Tasks 1.7 and 3.8): a dry run unless --apply.
    parser_scratch_sweep = subparsers.add_parser(
        "scratch-sweep",
        help="Judge every scratch entry (LIVE, STUCK, PROTECTED, REFERENCED, DISPOSABLE, "
        "UNCERTAIN); "
        "a read-only report unless --apply",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Exit 0 for a report, complete or not. The report says when the walk "
            "budget ran out or a directory could not be read.\n\n"
            "An entry holding a .scratch-keep at its top, of any kind (a file, a link, "
            "a directory), is KEPT (a "
            "human's pin; never acted on). An entry a tracked file names is REFERENCED. "
            "A repository in an entry is "
            "classified (a registered worktree, a related clone with unpushed or dirty "
            "work: PROTECTED; a standalone repository: ordinary content). The remote's "
            "live tips are read with git ls-remote."
        ),
    )
    parser_scratch_sweep.add_argument(
        "--json", action="store_true", help="Print every entry's record as JSON"
    )
    parser_scratch_sweep.add_argument(
        "--root",
        type=Path,
        default=None,
        metavar="PATH",
        help="The root to judge: a directory inside this project's untracked/ "
        "(default: untracked/scratch/); any other path is refused",
    )
    parser_scratch_sweep.add_argument(
        "--budget-seconds",
        type=_positive_seconds,
        default=SCRATCH_SWEEP_DEFAULT_SECONDS,
        metavar="N",
        help="Time budget for the whole walk "
        f"(default {SCRATCH_SWEEP_DEFAULT_SECONDS:g}); entries past it are reported STUCK",
    )
    parser_scratch_sweep.add_argument(
        "--max-inodes",
        type=_positive_int,
        default=SCRATCH_SWEEP_DEFAULT_MAX_INODES,
        metavar="N",
        help="Inode cap for the whole walk "
        f"(default {SCRATCH_SWEEP_DEFAULT_MAX_INODES}); entries past it are reported STUCK",
    )
    scratch_actions = parser_scratch_sweep.add_subparsers(dest="scratch_action")
    parser_scratch_restore = scratch_actions.add_parser(
        "restore", help="Restore an entry from an archive an older version made"
    )
    parser_scratch_restore.add_argument("archive_id", help="The archive id --apply printed")
    parser_scratch_restore.add_argument(
        "--entry", default=None, metavar="PATH", help="The original path, for a batch archive"
    )
    parser_scratch_keep = scratch_actions.add_parser(
        "keep", help="Pause an archive's expiry, bounded by scratch.keep.max_hours"
    )
    parser_scratch_keep.add_argument("archive_id", help="The archive id --apply printed")
    parser_scratch_keep.add_argument(
        "--reason", required=True, help="Why it is kept; a repeated reason is refused"
    )
    parser_scratch_keep.add_argument(
        "--hours",
        type=_positive_seconds,
        default=None,
        metavar="N",
        help="How long from now (default scratch.keep.max_hours)",
    )
    parser_scratch_keep.add_argument(
        "--entry", default=None, metavar="PATH", help="The original path, for a batch archive"
    )
    parser_scratch_held = scratch_actions.add_parser(
        "held",
        help="List the entries moved aside into the hold store, and its share (read-only)",
    )
    parser_scratch_held.add_argument(
        "--json", dest="held_json", action="store_true", help="Print the listing as JSON"
    )
    parser_scratch_restore_held = scratch_actions.add_parser(
        "restore-held", help="Move a held entry back; never replaces what is there"
    )
    parser_scratch_restore_held.add_argument("hold_id", help="The hold id `held` printed")
    parser_scratch_restore_held.add_argument(
        "--to",
        dest="restore_to",
        default=None,
        metavar="PATH",
        help="The full destination path (default: where it was held from)",
    )
    scratch_actions.add_parser(
        "references",
        help="List tracked files that name a concrete untracked/scratch/ entry (read-only)",
    )
    parser_scratch_purge = scratch_actions.add_parser(
        "purge-archives",
        help="Delete every archive in the store and its index (a dry run unless --apply)",
    )
    parser_scratch_purge.add_argument(
        "--apply", dest="purge_apply", action="store_true", help="Delete them, permanently"
    )
    parser_scratch_status = scratch_actions.add_parser(
        "status",
        help="List the live archives: id, original path, verdict, effective expiry "
        "with keeps applied (read-only; never creates the store)",
    )
    parser_scratch_status.add_argument(
        "--json", dest="status_json", action="store_true", help="Print the archives as JSON"
    )
    parser_scratch_sweep.set_defaults(func=cmd_scratch_sweep)

    # Internal (Plan 00648 Task 2.5): the daemon spawns this; it has no help line.
    parser_scratch_inventory_refresh = subparsers.add_parser(
        "scratch-inventory-refresh", help=argparse.SUPPRESS
    )
    parser_scratch_inventory_refresh.set_defaults(func=cmd_scratch_inventory_refresh)

    # scratch command (Plan 00627 Task 4.2): entries in the session directory.
    parser_scratch = subparsers.add_parser(
        "scratch",
        help="Work in this session's scratch directory (scratch new <name>, scratch retire <name>)",
    )
    scratch_verbs = parser_scratch.add_subparsers(dest="scratch_verb", required=True)
    parser_scratch_new = scratch_verbs.add_parser(
        "new",
        help=(
            "Make a scratch entry removed after its declared time limit and print its path: "
            "untracked/scratch/ttl-<limit>/<unix time>-<name> in the main checkout. The entry "
            "is always a DIRECTORY, whatever its name: write files inside it"
        ),
    )
    parser_scratch_new.add_argument(
        "name",
        help="One path segment of at most 200 bytes, not starting with '.' or '-'",
    )
    parser_scratch_new.add_argument(
        "--ttl",
        action=_OnceOnly,
        default=None,
        metavar="LIMIT",
        help="Required: how long the entry lives, one of 1m, 5m, 60m, 24h",
    )
    parser_scratch_new.add_argument(
        "--purpose", default=None, help="What the entry is for (accepted, not recorded)"
    )
    parser_scratch_new.add_argument(
        "--plan",
        default=None,
        metavar="NNNNN",
        help="The plan it belongs to (accepted, not recorded)",
    )
    parser_scratch_new.set_defaults(func=cmd_scratch_new)
    parser_scratch_retire = scratch_verbs.add_parser(
        "retire",
        help="Remove finished entries of THIS session's scratch directory now (or, with "
        "--worktree, a finished linked worktree's scratch), when each is proven to hold no "
        "value; refuses and names the reason otherwise",
        epilog="Judges each entry fresh with the sweep's verdicts (TTL ignored). With --worktree "
        "<path> it disposes of that linked worktree's own untracked/scratch so a plain "
        "worktree remove (no force) and delete-branch can follow: credentials-looking entries "
        "are deleted unread and named only by their top-level entry, and nested fixture "
        "repositories go only when every commit in them is already in the project's history. "
        "Plain content you wrote yourself (files, links, directories; no repository of any "
        "shape; one filesystem) is kept unless you name it, on both routes: only an entry "
        "named on the command line is removed, once nothing in it has changed for five "
        "minutes (--now waives that); the TTL sweep never removes it. Naming is your value "
        'call: it overrides "covered by no proof" and nothing else, so a tracked reference, '
        "a live, protected or stuck entry, a keep marker, a repository, an entry that is "
        "itself a link, a session directory and content that looks like credentials still "
        "refuse; links inside a named entry are removed as links, never followed. With "
        "--worktree an entry is a top-level name or <session>/<entry>. Removal is final: there "
        "is no archive. Exit 0 when every entry was retired, 1 when any was refused.",
    )
    parser_scratch_retire.add_argument(
        "entries",
        nargs="*",
        metavar="entry",
        action=_ExcludesAction,
        exclusive_with="worktree_manifest",
        help="An entry to remove: a name in this session's scratch directory, or with "
        "--worktree a top-level name or <session>/<entry> of that worktree's scratch",
    )
    retire_target = parser_scratch_retire.add_mutually_exclusive_group()
    retire_target.add_argument(
        "--worktree",
        metavar="PATH",
        default=None,
        help="A finished linked worktree: dispose of its own untracked/scratch (no session needed)",
    )
    retire_target.add_argument(
        "--worktree-manifest",
        metavar="FILE",
        default=None,
        action=_ExcludesAction,
        exclusive_with="entries",
        help="Applies the named entries of many worktrees in one run: one line per worktree, "
        "<absolute worktree path><TAB><entry><TAB><entry>..., judged exactly as --worktree "
        "does (plain content kept unless named); one result table, exit 0 only when every "
        "named entry was removed. The time budget is checked between worktrees; lines left "
        "unjudged are written to a new <file>.remaining, never over an existing one",
    )
    parser_scratch_retire.add_argument(
        "--dry-run", action="store_true", help="Judge and report; delete nothing"
    )
    parser_scratch_retire.add_argument(
        "--now",
        action="store_true",
        help="Also remove plain content changed in the last five minutes (a sub-agent may "
        "still be writing it); removal is final",
    )
    parser_scratch_retire.set_defaults(func=cmd_scratch_retire)

    # branch-preflight command (Plan 00594 Task 4.1)
    parser_branch_preflight = subparsers.add_parser(
        "branch-preflight",
        help="List every reason creating a branch is refused right now (open cap, parked, "
        "merged, dormant), each with its fix command; read-only",
        epilog=f"Exit 0 when a branch may be created, {EXIT_CREATION_REFUSED} when a pool "
        "refuses it, 1 when this is not a git repository. The creation deny prints the "
        "same report.",
    )
    parser_branch_preflight.add_argument(
        "name",
        nargs="?",
        default=None,
        help="The branch name you mean to create (also checks for a likely duplicate; "
        "an existing name is a reset, not a creation)",
    )
    parser_branch_preflight.add_argument(
        "--json",
        action="store_true",
        help="Print {may_create, blockers: [{rule_id, refuses, fixes, lines}], notices}",
    )
    parser_branch_preflight.set_defaults(func=cmd_branch_preflight)

    # branch-park command (Plan 00558 Task 4.3)
    parser_branch_park = subparsers.add_parser(
        "branch-park",
        help="Park a branch (exempts it from dormancy) with an empty Parked-Reason commit, "
        "then push it; --clear resumes the clock",
    )
    parser_branch_park.add_argument("name", help="Branch to park (local, or remote-only)")
    parser_branch_park.add_argument("--reason", help="Why the branch is parked (one line)")
    parser_branch_park.add_argument(
        "--superseded-by",
        help="The ref that supersedes the branch; required when the reason says the branch is "
        "superseded, and refused unless that ref holds all of the branch's work",
    )
    parser_branch_park.add_argument(
        "--clear",
        action="store_true",
        help="Unpark: write an Unparked commit so the dormancy clock runs again",
    )
    parser_branch_park.add_argument(
        "--commit",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Write the empty trailer commit at the tip (default: branches.park.commit, false). "
        "Without it the park is recorded in git config only, the tip is untouched and "
        "nothing is pushed; such a park is local to this clone",
    )
    parser_branch_park.add_argument(
        "--push",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Push the branch after parking it (default: branches.park.push, false)",
    )
    parser_branch_park.set_defaults(func=cmd_branch_park)

    # branch-block command (Plan 00637 Task 4.7)
    parser_branch_block = subparsers.add_parser(
        "branch-block",
        help="Mark a branch BLOCKED on a checkable blocker: a GitHub issue or PR (#N or URL), "
        "plan:N, or another open branch. No park clock runs while it waits; it is open work "
        "again when the blocker resolves. Free text, a resolved blocker and an unreadable "
        "lookup are refused",
    )
    parser_branch_block.add_argument("name", help="Local branch that is blocked (or to lift)")
    parser_branch_block.add_argument(
        "--on", help="The blocker: #N, an issue/PR URL, plan:N, branch"
    )
    parser_branch_block.add_argument(
        "--lift", action="store_true", help="Remove the block instead of adding one"
    )
    parser_branch_block.set_defaults(func=cmd_branch_block)

    # branch-keep command (Plan 00571 Phase 3)
    parser_branch_keep = subparsers.add_parser(
        "branch-keep",
        help="Keep a merged branch on purpose (a note on its tip naming the branch, pushed); "
        "the keep follows the branch NAME, so a rename drops it and another branch at the same "
        "commit is not kept. An unkept merged "
        "branch is stale, a keep lapses after branches.merged.max_age_days. --lift removes a "
        "keep that has no reason left to stand, so the branch is eligible for "
        "`branch-sweep --clean` again",
    )
    parser_branch_keep.add_argument("name", help="Merged branch to keep (any kept branch to lift)")
    parser_branch_keep.add_argument(
        "--reason", help="Why it is kept, or with --lift why the keep is lifted (one line)"
    )
    parser_branch_keep.add_argument(
        "--lift",
        action="store_true",
        help="Lift the keep on the branch instead of adding one (exit 2 when it is not kept)",
    )
    parser_branch_keep.set_defaults(func=cmd_branch_keep)

    # active-wip command: the parser and handler live in daemon/active_wip_cli.py
    from claude_code_hooks_daemon.daemon.active_wip_cli import register_active_wip_command

    register_active_wip_command(subparsers)

    # release-notes command
    parser_release_notes = subparsers.add_parser(
        "release-notes",
        help="Show daemon release notes (defaults to the installed version)",
    )
    parser_release_notes.add_argument(
        "--version",
        dest="version",
        metavar="VERSION",
        default=None,
        help="Show notes for a specific version (e.g. 3.27.0)",
    )
    parser_release_notes.add_argument(
        "--from",
        dest="from_version",
        metavar="VERSION",
        default=None,
        help="Range start, excluded (version you are upgrading from)",
    )
    parser_release_notes.add_argument(
        "--to",
        dest="to_version",
        metavar="VERSION",
        default=None,
        help="Range end, included (version you are upgrading to)",
    )
    parser_release_notes.add_argument(
        "--latest",
        dest="latest",
        action="store_true",
        help="Show the newest available version's notes",
    )
    parser_release_notes.add_argument(
        "--list",
        dest="list_versions",
        action="store_true",
        help="List all versions that have release notes",
    )
    parser_release_notes.add_argument(
        "--format",
        choices=["markdown", "json"],
        default="markdown",
        help="Output format: markdown (default) or json",
    )
    parser_release_notes.add_argument(
        "--releases-dir",
        dest="releases_dir",
        metavar="PATH",
        default=None,
        help="Override RELEASES directory (for testing)",
    )
    parser_release_notes.set_defaults(func=cmd_release_notes)

    # init-project-handlers command
    parser_init_ph = subparsers.add_parser(
        "init-project-handlers",
        help="Scaffold project-handlers directory with example handler and tests",
    )
    parser_init_ph.add_argument(
        "--force",
        action="store_true",
        help="Overwrite existing project-handlers directory",
    )
    parser_init_ph.set_defaults(func=cmd_init_project_handlers)

    # validate-project-handlers command
    parser_validate_ph = subparsers.add_parser(
        "validate-project-handlers",
        help="Validate project handler files (import, instantiate, check acceptance tests)",
    )
    parser_validate_ph.set_defaults(func=cmd_validate_project_handlers)

    # test-project-handlers command
    parser_test_ph = subparsers.add_parser(
        "test-project-handlers",
        help="Run project handler tests with pytest",
    )
    parser_test_ph.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Verbose test output",
    )
    parser_test_ph.set_defaults(func=cmd_test_project_handlers)

    # format-markdown command
    parser_format_md = subparsers.add_parser(
        "format-markdown",
        help="Format markdown files via mdformat + mdformat-gfm (auto-align tables)",
    )
    parser_format_md.add_argument(
        "path",
        type=Path,
        help="Markdown file or directory to format (directories are processed recursively)",
    )
    parser_format_md.add_argument(
        "--check",
        action="store_true",
        help="Dry-run mode: exit 1 if any file would be rewritten, do not modify files",
    )
    parser_format_md.set_defaults(func=cmd_format_markdown)

    # secret-meta (Plan 00272) — protected-file metadata, never content
    parser_secret_meta = subparsers.add_parser(
        "secret-meta",
        help="Report existence/size-bucket/mtime/mode/keyed-digest for a protected file (never content)",
    )
    parser_secret_meta.add_argument(
        "path",
        type=Path,
        help="Path of the protected file to inspect",
    )
    parser_secret_meta.add_argument(
        "--project-root",
        type=Path,
        help=(
            "Project root for config + key resolution (auto-detected by default; "
            "grants the plain hash only for files inside it)"
        ),
    )
    parser_secret_meta.set_defaults(func=cmd_secret_meta)

    # release-authorise (Plan 00643 Task 1.7) — a human's teamchat /release
    parser_release_authorise = subparsers.add_parser(
        "release-authorise",
        help="Accept a human's teamchat /release message as the trigger of a release",
    )
    parser_release_authorise.add_argument(
        "--teamchat", required=True, metavar="EVENT_ID", help="Event id of the /release message"
    )
    parser_release_authorise.add_argument(
        "--team", required=True, help="Team whose room holds the message"
    )
    parser_release_authorise.add_argument(
        "--json", action="store_true", help="Print the accepted record as JSON"
    )
    parser_release_authorise.add_argument(
        "--args",
        nargs="+",
        default=None,
        metavar="ARG",
        help="The release a standing grant is used for, e.g. --args minor accept-wip (#646)",
    )
    parser_release_authorise.set_defaults(func=cmd_release_authorise)

    # issue-validity (Plan 00490) — deterministic GitHub issue lookup and claim
    parser_issue_validity = subparsers.add_parser(
        "issue-validity",
        help=(
            "Check a GitHub issue (assignee, approved author); --claim assigns it to the "
            "signed-in account; --list-eligible lists open issues by approved authors"
        ),
    )
    parser_issue_validity.add_argument(
        "number", nargs="?", type=int, help="Issue number (omit with --list-eligible)"
    )
    parser_issue_validity.add_argument(
        "--claim",
        action="store_true",
        help="Assign an unassigned issue to the signed-in account (never a blocked one)",
    )
    parser_issue_validity.add_argument(
        "--list-eligible",
        action="store_true",
        help="List open issues whose author is in approved_issue_authors",
    )
    parser_issue_validity.add_argument(
        "--park",
        action="store_true",
        help=(
            "Label the issue agent-triaged and agent-needs-human and drop it from the "
            "Stop gate's workable-issues cache"
        ),
    )
    parser_issue_validity.add_argument("--json", action="store_true", help="Emit JSON")
    parser_issue_validity.add_argument(
        "--project-root", type=Path, help="Project root (auto-detected by default)"
    )
    parser_issue_validity.set_defaults(func=cmd_issue_validity)

    # team-seat (Plan 00631) — read-only: this session's per-team teamchat roles
    parser_team_seat = subparsers.add_parser(
        "team-seat",
        help=(
            "Print this session's teamchat seats: the role, duty and handle in each team, "
            "or absent/unresolved with the reason (exit 3 when unresolved)"
        ),
    )
    parser_team_seat.add_argument("--json", action="store_true", help="Emit JSON")
    parser_team_seat.add_argument(
        "--project-root", type=Path, help="Project root (auto-detected by default)"
    )
    parser_team_seat.set_defaults(func=cmd_team_seat)

    # project-census (Plan 00646 Task 4.2) — read-only: daemon installs under local roots
    parser_project_census = subparsers.add_parser(
        "project-census",
        help=(
            "Read-only census of the daemon installs under the roots in the local, gitignored "
            "census file: worktree sides and branch pools per project, scoped to this "
            "session's team seat"
        ),
    )
    parser_project_census.add_argument("--json", action="store_true", help="Emit JSON")
    parser_project_census.add_argument(
        "--output",
        type=Path,
        help="Write the census to this file instead of stdout (inside the untracked dir only)",
    )
    parser_project_census.add_argument(
        "--project-root", type=Path, help="Project root (auto-detected by default)"
    )
    parser_project_census.set_defaults(func=cmd_project_census)

    # probe (Plan 00466 N12) — a hand-built payload, marked as synthetic traffic
    parser_probe = subparsers.add_parser(
        "probe",
        help="Send one hook payload through the project's entry point, marked "
        "synthetic_source=manual-probe, and print the verdict",
    )
    parser_probe.add_argument(
        "event",
        help="Hook event: PreToolUse, pre-tool-use or pre_tool_use (any wired event)",
    )
    probe_payload = parser_probe.add_mutually_exclusive_group(required=True)
    probe_payload.add_argument("--json", help="The payload as a JSON object")
    probe_payload.add_argument("--file", type=Path, help="A file holding the JSON payload")
    parser_probe.add_argument(
        "--as",
        dest="probe_as",
        choices=["main", "sub"],
        default=None,
        help="Thread the probe stands for, so MAIN/SUB-scoped handlers judge it "
        "(default: main; sub also sends agent_id=manual-probe-agent)",
    )
    parser_probe.add_argument(
        "--only",
        metavar="HANDLER",
        default=None,
        help="Run only this handler (config key, e.g. destructive_git) instead of the whole "
        "chain, so a detector can be exercised alone",
    )
    parser_probe.add_argument(
        "--project-root",
        type=Path,
        help="Project whose .claude/hooks/ entry point is used (auto-detected by default)",
    )
    parser_probe.set_defaults(func=cmd_probe)

    # contract-status (Plan 00327) — is the vendored hooks contract current upstream?
    parser_contract_status = subparsers.add_parser(
        "contract-status",
        help=(
            "Raw-fetch the upstream hooks.md and compare its sha256 with the vendored "
            "contract's META.json (exit 0 unchanged, 1 changed, 2 error)"
        ),
    )
    parser_contract_status.add_argument(
        "--meta",
        type=Path,
        default=None,
        help="META.json to compare against (default: contracts/claude-code-hooks/META.json)",
    )
    parser_contract_status.add_argument(
        "--save",
        type=Path,
        default=None,
        help="Also write the raw fetched body to this path (the refresh procedure's step-1 capture)",
    )
    parser_contract_status.set_defaults(func=cmd_contract_status)

    # record-config-optimisation-run (Plan 00308) — the step records its own runs
    parser_record_config_optimisation_run = subparsers.add_parser(
        "record-config-optimisation-run",
        help="Record that the config-optimisation review ran against this version",
    )
    parser_record_config_optimisation_run.add_argument(
        "--project-root",
        type=Path,
        help="Project root for state resolution (trusted as-is; auto-detected by default)",
    )
    parser_record_config_optimisation_run.set_defaults(func=cmd_record_config_optimisation_run)

    # transport-probe (Plan 00290) — relay/nc rung availability, read-only
    parser_transport_probe = subparsers.add_parser(
        "transport-probe",
        help="Report Plan 00290 transport rung availability (relay binary, nc -U, per-event sockets)",
    )
    parser_transport_probe.add_argument(
        "--project-root",
        type=Path,
        help="Project root to probe (auto-detected by default)",
    )
    parser_transport_probe.add_argument(
        "--json",
        action="store_true",
        help="Emit JSON instead of a human-readable table",
    )
    parser_transport_probe.set_defaults(func=cmd_transport_probe)

    # transport (Plan 00294) — safe, verified, auto-reverting relay toggle
    parser_transport = subparsers.add_parser(
        "transport",
        help="Toggle the relay transport safely (on/off with built-in "
        "verification and auto-revert) or report its status",
    )
    parser_transport.add_argument(
        "action",
        choices=["on", "off", "status"],
        help="on/off: verified toggle with auto-revert; status: current rung, "
        "listeners, binary and last toggle result",
    )
    parser_transport.add_argument(
        "--json",
        action="store_true",
        help="Emit status as JSON (status action only)",
    )
    parser_transport.set_defaults(func=cmd_transport)

    # reconcile-settings (Plan 00185) — SSoT-derived settings.json hook merge
    parser_reconcile = subparsers.add_parser(
        "reconcile-settings",
        help="Add missing wired hook registrations to a settings.json (SSoT merge)",
    )
    parser_reconcile.add_argument(
        "path",
        type=Path,
        help="Path to settings.json (created with the full wired set if missing)",
    )
    parser_reconcile.add_argument(
        "--check",
        action="store_true",
        help="Dry-run: exit 1 if any wired registration is missing, do not modify the file",
    )
    parser_reconcile.set_defaults(func=cmd_reconcile_settings)

    # repair-install (Plan 00552) — terminal-runnable restore of stubs + init.sh
    parser_repair_install = subparsers.add_parser(
        REPAIR_INSTALL_VERB,
        help="Redeploy hook stubs and init.sh from the installed templates and check them "
        "(works with no session and no daemon)",
    )
    parser_repair_install.add_argument(
        "--project-root",
        type=Path,
        default=None,
        help="Project root (default: current directory)",
    )
    parser_repair_install.add_argument(
        "--check",
        action="store_true",
        help="Dry-run: report what is broken or would be redeployed; write nothing",
    )
    parser_repair_install.add_argument(
        "--reconcile-settings",
        action="store_true",
        help="Also add missing hook registrations to .claude/settings.json "
        "(never done without this flag; never on a conflicted file)",
    )
    parser_repair_install.set_defaults(func=cmd_repair_install)

    # deploy-plan-workflow (Plan 00185) — on-demand plan/journal asset (re)deploy
    parser_deploy_plan = subparsers.add_parser(
        "deploy-plan-workflow",
        help="(Re)deploy plan-workflow assets (mkplan.bash, journal templates) if enabled",
    )
    parser_deploy_plan.add_argument(
        "--project-root",
        type=Path,
        default=None,
        help="Project root (default: current directory)",
    )
    parser_deploy_plan.set_defaults(func=cmd_deploy_plan_workflow)

    # deploy-core-docs (Plan 00377 N5) — the dev-loop refresh for core docs,
    # the equivalent of `agents install` for CLAUDE/core/*.core.md.
    parser_deploy_core_docs = subparsers.add_parser(
        "deploy-core-docs",
        help="(Re)deploy daemon-owned CLAUDE/core/*.core.md from their templates",
    )
    parser_deploy_core_docs.add_argument(
        "--project-root",
        type=Path,
        default=None,
        help="Project root (default: current directory)",
    )
    parser_deploy_core_docs.set_defaults(func=cmd_deploy_core_docs)

    # agents (Plan 00279) — daemon-shipped agent-asset lifecycle
    parser_agents = subparsers.add_parser(
        "agents",
        help="Manage daemon-shipped agents in .claude/agents/ (list/status/install/remove)",
    )
    parser_agents.add_argument(
        "action",
        choices=["list", "status", "install", "remove"],
        help="list shipped agents; status shows deployment classification; "
        "install runs the config-gated deploy; remove deletes a pristine deployed agent",
    )
    parser_agents.add_argument(
        "name",
        nargs="?",
        default=None,
        help="Agent name (required for remove; optional for install)",
    )
    parser_agents.add_argument(
        "--project-root",
        type=Path,
        default=None,
        help="Project root (default: current directory)",
    )
    parser_agents.add_argument(
        "--force",
        action="store_true",
        help="With `install <name>`: discard a CUSTOMISED local copy and "
        "restore the shipped revision. Ignored by a bulk install, which "
        "never clobbers local edits.",
    )
    parser_agents.set_defaults(func=cmd_agents)

    # bug-report command
    parser_bug_report = subparsers.add_parser(
        "bug-report",
        help="Generate comprehensive bug report with system diagnostics",
    )
    parser_bug_report.add_argument(
        "description",
        type=str,
        help="Brief description of the bug",
    )
    parser_bug_report.add_argument(
        "-o",
        "--output",
        type=str,
        default=None,
        help="Output file path (default: auto-generated in untracked/bug-reports/). Use '-' for stdout.",
    )
    parser_bug_report.set_defaults(func=cmd_bug_report)

    return parser


def _reexec_daemon_launch_with_explicit_project_root(args: argparse.Namespace) -> None:
    """Launch ``start``/``restart`` with an explicit ``--project-root`` when
    none was given (Plan 00466 N59 gate fix).

    Daemonization (``cmd_start``) never replaces its own process image again
    after this point -- it only ``os.fork()``s, which copies argv/environ
    unchanged -- so the detached daemon's cmdline and environ are frozen at
    whatever the process this function launches was given. A caller that
    omits ``--project-root`` (the common case: production start scripts rely
    on cwd instead, see ``scripts/upgrade.sh``/``scripts/install_version.sh``)
    leaves the daemon provable only by the socket it listens on, and not at
    all while it is still starting or when its socket is not the project's
    natural one. The interpreter's venv is no proof (Plan 00466 round 6,
    Sh-1): one shared venv can start a daemon for another project root.
    Establishing the flag AND the recorded env var here (before any forking)
    bakes both into the daemon's own cmdline/environ instead, the sources
    ``verified_daemon_process`` trusts first.

    This used to replace the current process image in place (Python's
    ``os`` module offers several calls for that -- POSIX calls it "exec").
    It does not any more: bandit's B606 (``start_process_with_no_shell``)
    flags every one of those calls unconditionally -- regardless of how
    fixed or trusted its argv is -- and this project permits neither a
    suppression comment nor a new bandit skip (every existing ``subprocess``
    call already carries one; a project with zero exempt findings cannot
    absorb another). ``os.posix_spawn`` gives the same freshly-established
    argv/envp guarantee that a process-image replacement did -- unlike a
    later in-process ``os.environ[...] = ...`` mutation, which does not
    reliably reach ``/proc/<pid>/environ`` -- and it is outside bandit's
    B606 function list entirely, so no suppression is needed. The cost is
    one extra process hop: this process SPAWNS a child carrying the
    corrected argv/envp instead of replacing itself, then blocks on it and
    relays its exit status, which is externally indistinguishable (same
    stdout/stderr, same final exit code) for every caller of this CLI.

    A no-op for every other command, and for ``start``/``restart`` once
    ``--project-root`` is already present (including in the spawned child,
    which is what stops the recursion).
    """
    if getattr(args, "command", None) not in ("start", "restart"):
        return
    if getattr(args, "project_root", None) is not None:
        return

    project_path = get_project_path(getattr(args, "global_project_root", None))

    reexec_argv = [sys.executable, "-m", DAEMON_CLI_MODULE, "--project-root", str(project_path)]
    if getattr(args, "pid_file", None) is not None:
        reexec_argv += ["--pid-file", str(args.pid_file)]
    if getattr(args, "socket", None) is not None:
        reexec_argv += ["--socket", str(args.socket)]
    reexec_argv.append(args.command)

    reexec_env = dict(os.environ)
    reexec_env[PROJECT_ROOT_ENV_VAR] = str(project_path)
    caller_logical_root = getattr(args, "caller_logical_root", None)
    if caller_logical_root is not None:
        reexec_env[CALLER_ROOT_ENV_VAR] = caller_logical_root

    sys.stdout.flush()
    sys.stderr.flush()
    child_pid = os.posix_spawn(sys.executable, reexec_argv, reexec_env)
    _, wait_status = os.waitpid(child_pid, 0)
    sys.exit(os.waitstatus_to_exitcode(wait_status))


if __name__ == "__main__":
    sys.exit(main())
