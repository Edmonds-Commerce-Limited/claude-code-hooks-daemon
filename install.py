#!/usr/bin/env python3
"""Install claude-code-hooks-daemon into a Claude Code project.

DEPRECATION NOTICE:
    This script is superseded by the modular bash installer:
      - Layer 1: install.sh (curl-fetched entry point)
      - Layer 2: scripts/install_version.sh (version-specific orchestrator)
      - Library: scripts/install/*.sh (shared modules)

    The new architecture eliminates code duplication between install and
    upgrade paths, adds config preservation with diff/merge/validate, and
    provides full state rollback on failure.

    This file is retained for backward compatibility with older tags that
    don't have the Layer 2 installer. New installations should use:
      curl -sSL <repo>/install.sh | bash

This script:
1. Backs up existing .claude/hooks directory (if exists)
2. Creates all hook entry point files
3. Creates .claude/settings.json registering all hooks
4. Creates .claude/hooks-daemon.yaml with handler configuration
"""

import argparse
import json
import os
import runpy
import subprocess
import sys
from pathlib import Path

# `tomllib` (3.11+) is imported next; refuse an older interpreter in one line first.
runpy.run_path(
    str(Path(__file__).resolve().parent / "src" / "claude_code_hooks_daemon" / "python_floor.py")
)["require_min_python"]("install.py")

import tomllib
from datetime import datetime
from typing import Any

# The [project].name this repository declares in its own pyproject.toml. Used as
# an offline signal for "project_root IS the hooks-daemon repo itself" so the
# installer can distinguish that from a consumer project that merely cloned the
# daemon into .claude/hooks-daemon/ as a dependency (Issue #3).
_DAEMON_PACKAGE_NAME = "claude-code-hooks-daemon"

# Directory this installer scaffolds project-level handlers into. MUST stay in
# lockstep with ``ProjectHandlersConfig.directory``'s default in
# ``src/claude_code_hooks_daemon/config/models.py`` — that model is the SSoT for
# where the daemon actually SCANS. Guarded by
# ``tests/unit/install/test_project_handlers_dirname_ssot.py``: this constant
# previously read ``.claude/hooks/handlers``, a path nothing ever loaded, so a
# client that scaffolded handlers here got silence rather than an error.
_PROJECT_HANDLERS_DIRNAME = ".claude/project-handlers"


def _event_json_key(config_key: str) -> str:
    """Convert a snake_case event config key to its PascalCase JSON key.

    ``pre_tool_use`` -> ``PreToolUse``. Mirrors ``EventIDMeta.json_key`` in
    ``src/claude_code_hooks_daemon/constants/events.py``; derived here rather
    than imported because this installer must run before the package is
    importable. The scaffolder previously used ``config_key.replace("_", "")``,
    which produced ``pretooluse`` — a name matching nothing in the docs.
    """
    return "".join(part.title() for part in config_key.split("_"))


class InstallationError(Exception):
    """Error during installation validation."""

    pass


def is_hooks_daemon_repo(directory: Path) -> bool:
    """Check if directory is the hooks-daemon repository by git remote.

    Uses git remote URL as source of truth rather than magic path detection.
    This correctly identifies the hooks-daemon repo even if cloned with a
    different directory name.

    Args:
        directory: Directory to check

    Returns:
        True if directory is the hooks-daemon repository
    """
    try:
        result = subprocess.run(
            ["git", "-C", str(directory), "remote", "get-url", "origin"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode != 0:
            return False
        remote_url = result.stdout.strip().lower()
        # Match any of the known hooks-daemon repo URLs
        hooks_daemon_patterns = [
            "claude-code-hooks-daemon",
            "claude_code_hooks_daemon",
        ]
        return any(pattern in remote_url for pattern in hooks_daemon_patterns)
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return False


def _load_config_safe(project_root: Path) -> dict[str, Any] | None:
    """Safely load config file without raising exceptions.

    Args:
        project_root: Project root directory

    Returns:
        Config dict, or None if the file is absent, unreadable, malformed, or
        does not parse to a mapping (a YAML file whose top level is a list or
        scalar is not a config).
    """
    import yaml

    config_file = project_root / ".claude" / "hooks-daemon.yaml"
    if not config_file.exists():
        return None

    try:
        with config_file.open() as f:
            loaded = yaml.safe_load(f)
        return loaded if isinstance(loaded, dict) else None
    except (OSError, yaml.YAMLError) as exc:
        # FAIL FAST (Plan 00200 Task 5.5): callers already treat a falsy
        # return as "no config" and fall back to a safe default, so the
        # return-None contract stays -- but a silent bare `except: return
        # None` couldn't distinguish "no config" from "config exists but is
        # malformed", which is exactly the confusing case worth a diagnostic.
        print(f"⚠️  Could not read/parse {config_file}: {exc}", file=sys.stderr)
        return None


def _project_root_is_daemon_repo(project_root: Path) -> bool:
    """Return True if ``project_root`` itself is the hooks-daemon repository.

    Detected offline via ``pyproject.toml`` ``[project].name`` matching this
    package, so it works without a git remote. This does NOT fire for a consumer
    project that merely cloned the daemon into ``.claude/hooks-daemon/`` as a
    dependency — the documented manual-install layout, which creates
    ``.claude/hooks-daemon/src`` at the consumer's root (Issue #3).

    Args:
        project_root: Directory to check.

    Returns:
        True if ``project_root/pyproject.toml`` declares the daemon package.
    """
    pyproject = project_root / "pyproject.toml"
    if not pyproject.is_file():
        return False
    try:
        with pyproject.open("rb") as fh:
            data = tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError):
        return False
    project_table = data.get("project")
    if not isinstance(project_table, dict):
        return False
    return project_table.get("name") == _DAEMON_PACKAGE_NAME


def _validate_not_nested(project_root: Path) -> None:
    """Fail fast if nested installation detected.

    Checks for two scenarios:
    1. Existing nested structure (.claude/hooks-daemon/.claude)
    2. Trying to install in the hooks-daemon repo without self_install_mode

    Args:
        project_root: Project root to validate

    Raises:
        InstallationError: If nested installation detected
    """
    # Check for nested hooks-daemon installation inside hooks-daemon
    # Having .claude/hooks-daemon/.claude is fine (the repo has its own .claude dir).
    # A true nested install is .claude/hooks-daemon/.claude/hooks-daemon.
    nested_install = project_root / ".claude" / "hooks-daemon" / ".claude" / "hooks-daemon"
    if nested_install.exists():
        raise InstallationError(
            f"NESTED INSTALLATION DETECTED!\n"
            f"Found: {nested_install}\n"
            f"Remove {project_root / '.claude' / 'hooks-daemon'} and reinstall."
        )

    # Fail fast only if project_root ITSELF is the hooks-daemon repo being
    # installed without self_install_mode. A consumer project that merely cloned
    # the daemon into .claude/hooks-daemon/ (the documented manual-install
    # layout, which creates .claude/hooks-daemon/src at the consumer root) is NOT
    # this case and must be allowed through — previously this over-broad marker
    # check blocked every legitimate manual install (Issue #3).
    if _project_root_is_daemon_repo(project_root):
        # Check for self_install_mode in the repo's own config
        config = _load_config_safe(project_root)
        if config:
            daemon_config = config.get("daemon", {})
            if daemon_config.get("self_install_mode", False):
                return  # Self-install mode enabled, allow

        raise InstallationError(
            f"Cannot install: {project_root} is the hooks-daemon repository itself.\n"
            f"To develop on hooks-daemon itself, set 'self_install_mode: true' in config."
        )


def validate_installation_target(project_root: Path, self_install_requested: bool = False) -> None:
    """Comprehensive pre-flight validation before installation.

    Validates:
    1. Not inside an existing hooks-daemon installation
    2. Not the hooks-daemon repo itself (unless self_install_mode)
    3. No nested structure exists

    Args:
        project_root: Project root to install into
        self_install_requested: Whether --self-install flag was passed

    Raises:
        InstallationError: If installation would create invalid state
    """
    # 1. Check not inside an existing hooks-daemon installation. Keyed on a
    # REAL clone (_project_root_is_daemon_repo), not merely on the directory
    # existing: a self-install checkout generates a bare bin/hooks-daemon
    # symlink under its own .claude/hooks-daemon/ (Plan 00455), and worktrees
    # and client-mode test fixtures live UNDER this repo -- treating that
    # link-only marker as "an installation" would refuse them all.
    for parent in project_root.parents:
        candidate = parent / ".claude" / "hooks-daemon"
        if candidate.exists() and _project_root_is_daemon_repo(candidate):
            raise InstallationError(
                f"Cannot install: {project_root} is inside an existing installation at {parent}"
            )

    # 2. Check git remote if this looks like a git repo
    if (project_root / ".git").exists():
        if is_hooks_daemon_repo(project_root):
            # Check if self-install is being requested or already configured
            config = _load_config_safe(project_root)
            has_self_install_config = config and config.get("daemon", {}).get(
                "self_install_mode", False
            )

            if not self_install_requested and not has_self_install_config:
                raise InstallationError(
                    "This is the hooks-daemon repository.\n"
                    "To install for development, use --self-install flag or add to "
                    ".claude/hooks-daemon.yaml:\n"
                    "  daemon:\n"
                    "    self_install_mode: true"
                )

    # 3. Check for nested structure
    _validate_not_nested(project_root)


def find_project_root(explicit_root: Path | None = None) -> Path:
    """Find project root by looking for .claude directory.

    No magic path detection - uses explicit paths and git remote as source of truth.

    Args:
        explicit_root: Explicitly specified project root (overrides detection)

    Returns:
        Path to project root directory

    Raises:
        InstallationError: If nested installation detected
    """
    if explicit_root:
        resolved = explicit_root.resolve()
        # Validate but don't check self_install_mode yet (that's done in main)
        return resolved

    current = Path.cwd()

    # Search upward for .claude directory
    for candidate in [current, *current.parents]:
        claude_dir = candidate / ".claude"
        if claude_dir.exists():
            return candidate

    # Not found - return current directory and we'll create .claude
    # (validation happens in main() after we know about --self-install flag)
    return current


def backup_existing_hooks(project_root: Path) -> None:
    """Backup existing .claude/hooks directory if it exists."""
    hooks_dir = project_root / ".claude" / "hooks"

    if hooks_dir.exists():
        backup_dir = project_root / ".claude" / "hooks.bak"

        # If backup already exists, add timestamp
        if backup_dir.exists():
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            backup_dir = project_root / ".claude" / f"hooks.bak.{timestamp}"

        hooks_dir.rename(backup_dir)
        print(f"✅ Backed up existing hooks to {backup_dir.relative_to(project_root)}")

    # Create fresh hooks directory
    hooks_dir.mkdir(parents=True, exist_ok=True)


_STOP_EVENT_NAMES = ("Stop", "SubagentStop")

# WorktreeCreate needs the "worktree" response mode: Claude Code parses this
# hook's stdout as the created worktree PATH, so the forwarder must extract
# .worktreePath from the daemon response and print it RAW (Plan 00188).
_WORKTREE_CREATE_EVENT_NAME = "WorktreeCreate"

# SessionStart starts provision.sh --background DETACHED (Plan 00477 Task 5.2),
# which syncs a pulled daemon.expected_version upgrade. The block sits directly
# under SCRIPT_DIR, ahead of the relay guard the forwarder generator inserts
# above init.sh, so the generated forwarder carries it at every transport config.
# The wording must not contain the guard's own marker text: the generator strips
# a block by that marker, and a comment quoting it would be mistaken for one.
_SESSION_START_BACKGROUND_SYNC_BLOCK = """# Plan 00477 Task 5.2: a pulled daemon.expected_version upgrade is synced by
# provision.sh --background, started here DETACHED so this hook never waits on
# it. It decides for itself whether anything needs syncing, records its outcome
# for the SessionStart version check to report, and writes its own log. It sits
# above the relay guard block so a relay-enabled project starts it too, and is
# skipped on the relay's --no-relay fallback, which already passed here.
if [[ "${1:-}" != "--no-relay" && -f "$SCRIPT_DIR/../provision.sh" ]]; then
    if command -v setsid > /dev/null; then
        setsid bash "$SCRIPT_DIR/../provision.sh" --background < /dev/null > /dev/null 2>&1 &
    else
        nohup bash "$SCRIPT_DIR/../provision.sh" --background < /dev/null > /dev/null 2>&1 &
    fi
fi
"""
_SESSION_START_EVENT_NAME = "SessionStart"

# The status-line wrapper's basename. It is NOT a member of the forwarder map
# below — that map drives both the generic forwarder generator and the `hooks`
# settings block, and the status line belongs to neither: it has bespoke
# plain-text logic and registers under the top-level `statusLine` key. It is
# still invoked the same way, hence the shared name (Plan 00102 Phase 6).
_STATUS_LINE_BASH_KEY = "status-line"

# Single source of truth for install.py: bash_key -> JSON event name for every
# daemon forwarder hook (StatusLine excluded — it uses the custom status-line
# script + top-level statusLine settings key). create_all_hooks() generates a
# forwarder per entry; create_settings_json() registers each one. Adding a
# newly-wired event (Plan 00170) is a single append here. Mirrors the daemon's
# own .claude/hooks/ directory and EventID wired catalogue.
_DAEMON_FORWARDER_HOOKS: dict[str, str] = {
    "pre-tool-use": "PreToolUse",
    "post-tool-use": "PostToolUse",
    "session-start": "SessionStart",
    "permission-request": "PermissionRequest",
    "notification": "Notification",
    "user-prompt-submit": "UserPromptSubmit",
    "stop": "Stop",
    "subagent-stop": "SubagentStop",
    "pre-compact": "PreCompact",
    "session-end": "SessionEnd",
    # Plan 00170: zero-handler-passthrough events (wired for coverage; no
    # built-in handler — client projects may attach their own).
    "setup": "Setup",
    "permission-denied": "PermissionDenied",
    "cwd-changed": "CwdChanged",
    "worktree-create": "WorktreeCreate",
    "worktree-remove": "WorktreeRemove",
    "user-prompt-expansion": "UserPromptExpansion",
    "post-tool-use-failure": "PostToolUseFailure",
    "post-tool-batch": "PostToolBatch",
    "subagent-start": "SubagentStart",
    "task-created": "TaskCreated",
    "task-completed": "TaskCompleted",
    "stop-failure": "StopFailure",
    "teammate-idle": "TeammateIdle",
    "instructions-loaded": "InstructionsLoaded",
    "config-change": "ConfigChange",
    "file-changed": "FileChanged",
    "post-compact": "PostCompact",
    "elicitation": "Elicitation",
    "elicitation-result": "ElicitationResult",
    "message-display": "MessageDisplay",
}

# Forwarders that carry an explicit per-invocation timeout in settings.json.
_HOOKS_WITH_TIMEOUT: frozenset[str] = frozenset({"pre-tool-use", "post-tool-use"})

# Decision-hook forwarders registered with `"onFailure": "block"`, so a forwarder
# crash or timeout refuses the call instead of letting it through (Plan 00650).
# Kept identical to hook_registration._BASH_KEYS_FAILING_CLOSED by a drift test.
_HOOKS_FAILING_CLOSED: frozenset[str] = frozenset({"pre-tool-use", "permission-request"})

# Ownership banner stamped into every script this installer generates into the
# CLIENT's .claude/ (Plan 00217). These files are daemon-owned but deliberately
# NOT git-ignored — they only work when committed — so they land inside the
# project's own quality gates with nothing on them saying whose they are.
#
# The text is duplicated rather than imported from
# claude_code_hooks_daemon.install.client_owned_assets: install.py runs
# standalone, before the package is importable. The coupling is enforced
# through the artifact instead — tests/unit/install/test_client_owned_assets.py
# reads the GENERATED files and asserts they carry OWNERSHIP_MARKER, so drift
# between the two fails the suite.
_OWNERSHIP_BANNER = """# DAEMON-OWNED FILE - do not edit. Deployed into your project by the
# claude-code-hooks-daemon installer and refreshed on every upgrade, so local
# changes are discarded. See CLAUDE/LLM-INSTALL.md, "Which Files Under
# .claude/ Are Yours?", for the full list and the linter exclusions."""


def create_forwarder_script(hooks_dir: Path, hook_name: str, event_name: str) -> Path:
    """Create a forwarder script that routes to daemon via Unix socket.

    Args:
        hooks_dir: Path to .claude/hooks directory
        hook_name: Hook filename (e.g., 'pre-tool-use')
        event_name: Event name for JSON (e.g., 'PreToolUse')

    Returns:
        Path to the created forwarder script.
    """
    hook_file = hooks_dir / hook_name

    # Plan 00101 Phase 9: Stop / SubagentStop need the bash wrapper to
    # translate the daemon's JSON `decision=block` into exit-code-2 + stderr
    # so Claude Code v2.1.114 honours the hard re-entry. The shared
    # `forward_stop_event` helper in init.sh does the translation; the
    # wrapper is a one-liner. All other events use the generic forwarder
    # which fires-and-forgets the JSON to stdout.
    if event_name in _STOP_EVENT_NAMES:
        hook_content = f"""#!/bin/bash
#
{_OWNERSHIP_BANNER}
#
# Claude Code Hooks - {event_name} Forwarder
#
# Forwards {event_name} hook calls to daemon via Unix socket.
# CRITICAL: Pipes JSON directly - NEVER store in shell variables.
# CRITICAL: All errors output valid JSON to stdout for agent visibility.
#
# Plan 00101 Phase 9: forward_stop_event in init.sh translates the daemon's
# JSON decision=block response into the exit-code-2 + stderr contract that
# Claude Code v2.1.114 honours for hard re-entry. The daemon CANNOT set
# this process's exit code from its own Python — the bash wrapper must.
#

set -uo pipefail  # not -e: forward_stop_event returns 2 on block (desired)

SCRIPT_DIR="$(cd "$(dirname "${{BASH_SOURCE[0]}}")" && pwd)"
source "$SCRIPT_DIR/../init.sh"

# Try to start daemon - if it fails, output proper JSON error to stdout
if ! ensure_daemon; then
    emit_hook_error "{event_name}" "daemon_startup_failed" \\
        "Failed to start hooks daemon. Use the hooks-daemon skill to check logs (Skill tool: skill=hooks-daemon, args=logs)"
    exit 0  # Exit 0 so Claude processes the JSON response
fi

forward_stop_event "{event_name}"
exit $?  # propagate 0 (allow) or 2 (block / hard re-entry)
"""
    elif event_name == _WORKTREE_CREATE_EVENT_NAME:
        hook_content = f"""#!/bin/bash
#
{_OWNERSHIP_BANNER}
#
# Claude Code Hooks - {event_name} Forwarder
#
# Forwards {event_name} hook calls to daemon via Unix socket.
# CRITICAL: Pipes JSON directly - NEVER store in shell variables.
# CRITICAL: All errors output valid JSON to stdout for agent visibility.
#

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${{BASH_SOURCE[0]}}")" && pwd)"
source "$SCRIPT_DIR/../init.sh"

# Try to start daemon - if it fails, output proper JSON error to stdout
if ! ensure_daemon; then
    emit_hook_error "{event_name}" "daemon_startup_failed" \\
        "Failed to start hooks daemon. Use the hooks-daemon skill to check logs (Skill tool: skill=hooks-daemon, args=logs)"
    exit 0  # Exit 0 so Claude processes the JSON response
fi

# Plan 00188: "worktree" response mode. Claude Code parses this hook's stdout as
# the created worktree PATH, so the transport extracts .worktreePath from the
# daemon response and prints it RAW (never '{{}}', which would become a bad path).
# send_request_stdin handles socket errors internally (non-zero exit on failure).
send_request_stdin "{event_name}" "worktree"
"""
    else:
        background_sync = (
            _SESSION_START_BACKGROUND_SYNC_BLOCK if event_name == _SESSION_START_EVENT_NAME else ""
        )
        hook_content = f"""#!/bin/bash
#
{_OWNERSHIP_BANNER}
#
# Claude Code Hooks - {event_name} Forwarder
#
# Forwards {event_name} hook calls to daemon via Unix socket.
# CRITICAL: Pipes JSON directly - NEVER store in shell variables.
# CRITICAL: All errors output valid JSON to stdout for agent visibility.
#

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${{BASH_SOURCE[0]}}")" && pwd)"
{background_sync}source "$SCRIPT_DIR/../init.sh"

# Try to start daemon - if it fails, output proper JSON error to stdout
if ! ensure_daemon; then
    emit_hook_error "{event_name}" "daemon_startup_failed" \\
        "Failed to start hooks daemon. Use the hooks-daemon skill to check logs (Skill tool: skill=hooks-daemon, args=logs)"
    exit 0  # Exit 0 so Claude processes the JSON response
fi

# Plan 00156: no jq. send_request_stdin wraps the raw stdin hook_input into
# {{event, hook_input}} itself (the python3 transport it already spawns). The
# payload stays on stdin — control-character safe; only the hardcoded event-name
# literal is passed as an argument.
# send_request_stdin handles socket errors internally and outputs JSON on failure.
send_request_stdin "{event_name}"
"""

    hook_file.write_text(hook_content)
    hook_file.chmod(0o755)  # Make executable

    return hook_file


def create_status_line_script(hooks_dir: Path) -> Path:
    """Create status-line script with custom logic for displaying status.

    Status line has different logic than standard forwarders:
    - Returns plain text (not JSON)
    - Joins context array into a single line
    - Has fallback for empty responses

    Args:
        hooks_dir: Path to .claude/hooks directory

    Returns:
        Path to created hook file
    """
    hook_file = hooks_dir / "status-line"

    # Banner prepended rather than interpolated: the body below is a PLAIN
    # string because it contains bash ``${...}`` expansions that an f-string
    # would try to evaluate as Python.
    hook_content = f"#!/bin/bash\n#\n{_OWNERSHIP_BANNER}\n" + """#
# Claude Code Hooks - Status Line
#
# Forwards Status event to daemon via Unix socket and outputs plain text.
# This hook is called by Claude Code to populate the status line display.
#

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/../init.sh"

# Ensure daemon is running (lazy startup)
if ! ensure_daemon; then
    # ERROR: Daemon failed to start - make it visible
    echo "⚠️ DAEMON FAILED"
    exit 1
fi

# Plan 00156: no jq. send_request_stdin (status mode) injects
# hook_event_name=Status into the payload, wraps it into the request envelope,
# and extracts .text/.error from the daemon response with the same fallback the
# old `jq -r` produced. Status event returns {"text": "..."} directly.
send_request_stdin "Status" "status"
"""

    hook_file.write_text(hook_content)
    hook_file.chmod(0o755)  # Make executable

    return hook_file


def check_git_filemode(project_root: Path) -> bool:
    """Check if git core.fileMode is disabled.

    Args:
        project_root: Project root directory

    Returns:
        True if core.fileMode=false, False otherwise
    """
    import subprocess

    try:
        result = subprocess.run(
            ["git", "config", "--get", "core.fileMode"],
            cwd=project_root,
            capture_output=True,
            text=True,
            timeout=5,
        )
        # core.fileMode=false means git doesn't track permission changes
        return result.returncode == 0 and result.stdout.strip().lower() == "false"
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return False


def update_git_index_executable(project_root: Path, hook_files: list[Path]) -> tuple[bool, bool]:
    """Update git index to mark hook files as executable.

    Required when core.fileMode=false - git won't track permission changes
    automatically, so we must explicitly update the index.

    Args:
        project_root: Project root directory
        hook_files: List of hook file paths to mark as executable

    Returns:
        Tuple of (success, files_were_tracked)
        - success: True if update succeeded or files aren't tracked yet
        - files_were_tracked: True if files were already in git index
    """
    import subprocess

    # Convert paths to relative paths from project root
    relative_paths = []
    for hook_file in hook_files:
        try:
            rel_path = hook_file.relative_to(project_root)
            relative_paths.append(str(rel_path))
        except ValueError:
            # File not under project_root, skip
            continue

    if not relative_paths:
        return False, False

    try:
        # First check if any files are actually tracked in git
        # git ls-files returns tracked files
        result = subprocess.run(
            ["git", "ls-files", *relative_paths],
            cwd=project_root,
            capture_output=True,
            text=True,
            timeout=5,
        )

        # If no tracked files found, return success but indicate files aren't tracked
        if not result.stdout.strip():
            return True, False

        # Files are tracked, update the index
        subprocess.run(
            ["git", "update-index", "--chmod=+x", *relative_paths],
            cwd=project_root,
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
        return True, True
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, FileNotFoundError):
        return False, False


def copy_init_script(project_root: Path, daemon_dir: Path, self_install: bool = False) -> None:
    """Copy init.sh script to .claude directory.

    Args:
        project_root: Project root directory
        daemon_dir: Path to daemon repository
        self_install: If True, create symlink instead of copying
    """
    import shutil

    source_init = daemon_dir / "init.sh"
    dest_init = project_root / ".claude" / "init.sh"

    if not source_init.exists():
        raise FileNotFoundError(f"init.sh not found at {source_init}")

    if self_install:
        # For self-installation, create symlink to avoid duplication. The
        # target MUST be repo-relative, not absolute: an absolute symlink
        # bakes in this machine's checkout path (e.g. /workspace/init.sh)
        # and dangles on every other clone (MT-1, Plan 00198).
        if dest_init.exists() or dest_init.is_symlink():
            dest_init.unlink()
        relative_target = os.path.relpath(source_init, start=dest_init.parent)
        dest_init.symlink_to(relative_target)
        print("   ✅ Symlinked init.sh")
    else:
        shutil.copy2(source_init, dest_init)
        dest_init.chmod(0o755)  # Make executable
        print("   ✅ Copied init.sh")


def create_all_hooks(hooks_dir: Path) -> list[Path]:
    """Create all Claude Code hook forwarder scripts.

    Returns:
        List of created hook file paths
    """
    print("\n📝 Creating hook forwarder scripts...")

    # All hooks now use daemon forwarder pattern (SSoT: _DAEMON_FORWARDER_HOOKS)
    hook_files: list[Path] = []
    for hook_name, event_name in _DAEMON_FORWARDER_HOOKS.items():
        hook_file = create_forwarder_script(hooks_dir, hook_name, event_name)
        hook_files.append(hook_file)
        print(f"   ✅ {hook_name}")

    # Create status-line script (custom logic, not a standard forwarder)
    status_line_file = create_status_line_script(hooks_dir)
    hook_files.append(status_line_file)
    print("   ✅ status-line")

    return hook_files


def _free_backup_path(preferred: Path) -> Path:
    """A backup path that does not already hold someone else's copy.

    The timestamp has one-second resolution, so two installs inside the same
    second would otherwise resolve to the same name and the second rename would
    destroy the first backup — which is the copy holding the client's ORIGINAL
    file, the one worth keeping.
    """
    if not preferred.exists():
        return preferred
    stamped = preferred.with_name(f"{preferred.name}.{datetime.now().strftime('%Y%m%d_%H%M%S')}")
    candidate = stamped
    suffix = 1
    while candidate.exists():
        candidate = stamped.with_name(f"{stamped.name}-{suffix}")
        suffix += 1
    return candidate


def _readable_settings(settings_file: Path) -> dict[str, Any]:
    """The client's current settings, or an empty dict if there is nothing usable.

    An unreadable or non-object document is treated as absent rather than as an
    error: the backup already holds it verbatim, and the install still has to
    produce a working settings.json.
    """
    try:
        parsed = json.loads(settings_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def create_settings_json(project_root: Path) -> None:
    """Create .claude/settings.json registering all hooks.

    Takes no `force` flag: the daemon owns this file and rewrites it on every
    invocation, so forcing changed nothing about what gets written — it only
    ever skipped the backup.
    """
    settings_file = project_root / ".claude" / "settings.json"

    # Read BEFORE the backup rename moves the file out from under us. Emitting a
    # fresh document instead discards a client's `permissions`, `plansDirectory`
    # and anything else they keep here — deterministically, on every reinstall,
    # with no concurrency involved (Plan 00176 Q6). Two of those keys are
    # security controls, so the backup being recoverable is not good enough.
    #
    # This is the merge's safety property without the merge: start from the
    # CLIENT's document and edit the daemon-owned parts of it. It is not the
    # real merge, and cannot be — install.py runs before any venv exists and so
    # cannot import the daemon. The limit that buys: a client hook sharing an
    # array with a daemon forwarder is not preserved here, because separating
    # them needs the command discriminator, and this file already carries a
    # hand-kept copy of the wired set. The upgrade routes do preserve it.
    settings: dict[str, Any] = _readable_settings(settings_file)

    # Back up an existing settings.json, INCLUDING under --force. Backing up
    # only when NOT forcing had it exactly backwards: --force reinstalls over an
    # existing install, so it is the invocation most likely to be overwriting a
    # customised file, and it was the one that overwrote with no copy at all.
    if settings_file.exists():
        backup_file = _free_backup_path(project_root / ".claude" / "settings.json.bak")
        settings_file.rename(backup_file)
        print(f"✅ Backed up existing settings.json to {backup_file.relative_to(project_root)}")

    # Plan 00102 Tier 1: invoke each hook wrapper via `bash <abs-path>` so the
    # exec bit on .claude/hooks/* is irrelevant — bash reads the script as
    # data, the kernel never has to honour +x. This eliminates a whole class
    # of silent breakage (core.fileMode=false, Windows clones, tarball
    # transfers, IDE-save mode loss, `cp` without `-p`).
    #
    # The status line goes through the SAME helper (Phase 6). It was once
    # exempted here as "a separate code path", which is not true: Claude Code
    # documents statusLine as a shell command, and the exempted string
    # `"$CLAUDE_PROJECT_DIR"/.claude/hooks/status-line` names no file on disk,
    # so it could only ever have worked by being expanded by a shell.
    def _hook_cmd(bash_key: str) -> str:
        return f'bash "$CLAUDE_PROJECT_DIR"/.claude/hooks/{bash_key}'

    # Derive every hook registration from the single forwarder SSoT so a
    # newly-wired event needs no edit here (Plan 00170). PreToolUse/PostToolUse
    # carry an explicit timeout; PreToolUse/PermissionRequest fail closed; all
    # others use Claude Code's defaults.
    # Seeded from the client's own hooks block, so an event the daemon does not
    # wire is carried through rather than dropped.
    existing_hooks = settings.get("hooks")
    hooks_section: dict[str, Any] = dict(existing_hooks) if isinstance(existing_hooks, dict) else {}
    for bash_key, json_key in _DAEMON_FORWARDER_HOOKS.items():
        command: dict[str, Any] = {"type": "command", "command": _hook_cmd(bash_key)}
        if bash_key in _HOOKS_WITH_TIMEOUT:
            command["timeout"] = 60
        if bash_key in _HOOKS_FAILING_CLOSED:
            command["onFailure"] = "block"
        hooks_section[json_key] = [{"hooks": [command]}]

    # The status line is a RECOMMENDED default, not a daemon-owned one: supplied
    # when the client has expressed no opinion, never overwritten when they have.
    if "statusLine" not in settings:
        settings["statusLine"] = {
            "type": "command",
            "command": _hook_cmd(_STATUS_LINE_BASH_KEY),
        }
    settings["hooks"] = hooks_section

    settings_file.write_text(json.dumps(settings, indent=2) + "\n")
    print(f"✅ Created {settings_file.relative_to(project_root)}")


def create_daemon_env(project_root: Path, daemon_root: str) -> None:
    """Create .claude/hooks-daemon.env to override daemon root directory.

    Args:
        project_root: Project root directory
        daemon_root: Path to daemon root directory
    """
    env_file = project_root / ".claude" / "hooks-daemon.env"

    env_content = f"""# Claude Code Hooks Daemon - Environment Configuration
#
# This file overrides default daemon paths for self-installation or custom setups.
# It is sourced by init.sh before daemon startup.

# Root directory of the hooks daemon installation
# Default: $PROJECT_PATH/.claude/hooks-daemon
# Self-install: $PROJECT_PATH (project root)
HOOKS_DAEMON_ROOT_DIR="{daemon_root}"
"""

    env_file.write_text(env_content)
    print(f"✅ Created {env_file.relative_to(project_root)}")


def create_daemon_config(project_root: Path, self_install: bool = False) -> None:
    """Create .claude/hooks-daemon.yaml configuration.

    Takes no `force` flag, for the same reason `create_settings_json` above
    does not: the template is written on every invocation regardless, so
    forcing changed nothing about what gets written — it only ever skipped the
    backup, which is the one thing --force most needs to keep.
    """
    config_file = project_root / ".claude" / "hooks-daemon.yaml"

    # Back up an existing config, INCLUDING under --force, for the reason
    # `setup_claude_settings` already records above: --force reinstalls over an
    # existing install, so it is the invocation most likely to be overwriting a
    # customised file. What is lost here is not a generated default — it is the
    # client's handlers, exclude_paths, extra_whitelist and plugins.
    #
    # `_free_backup_path` rather than a bespoke timestamp: its one-second
    # resolution means two installs in the same second resolve to one name, and
    # the second rename would destroy the copy holding the ORIGINAL file.
    if config_file.exists():
        backup_file = _free_backup_path(project_root / ".claude" / "hooks-daemon.yaml.bak")
        config_file.rename(backup_file)
        print(f"✅ Backed up existing hooks-daemon.yaml to {backup_file.relative_to(project_root)}")

    # Restart command differs between self-install and normal install
    if self_install:
        python_cmd = "untracked/venv/bin/python"
        docs_ref = "CLAUDE/LLM-INSTALL.md"
    else:
        python_cmd = ".claude/hooks-daemon/untracked/venv/bin/python"
        docs_ref = ".claude/hooks-daemon/CLAUDE/LLM-INSTALL.md"

    header = (
        "# Claude Code Hooks Daemon - Handler Configuration\n"
        "#\n"
        "# AFTER EDITING THIS FILE: restart the daemon for changes to take effect:\n"
        f"#   {python_cmd} -m claude_code_hooks_daemon.daemon.cli restart\n"
        "#\n"
        "# Verify it is running:\n"
        f"#   {python_cmd} -m claude_code_hooks_daemon.daemon.cli status\n"
        "#   Expected output: Daemon: RUNNING\n"
        "#\n"
        "# Slash command shortcut (if installed): /hooks-daemon restart\n"
        "#\n"
        f"# Full handler reference: {docs_ref}\n"
        "\n"
    )

    config = header + """version: "1.0"

# Daemon configuration
daemon:
  idle_timeout_seconds: 600  # Auto-shutdown after 10 minutes of inactivity
  log_level: INFO

  # enable_hello_world_handlers: true  # Uncomment to test hooks are working
                                       # Shows "✅ {Event} hook system active" messages

# Built-in handler configuration
# Handlers run in priority order (lower number = earlier execution)
# Priority ranges: 5=test, 10-20=safety, 25-45=workflow, 50-60=tool usage
handlers:
  # PreToolUse handlers (run before every tool call)
  pre_tool_use:
    # SAFETY HANDLERS (Priority 10-20)
    destructive_git:       # Blocks git reset --hard, git clean -f, etc
      enabled: true
      priority: 10

    sed_blocker:           # Blocks sed command usage (use Edit tool instead)
      enabled: true
      priority: 10

    absolute_path:         # Enforces absolute paths in file operations
      enabled: true
      priority: 12

    worktree_file_copy:    # Prevents copying files between git worktrees
      enabled: true
      priority: 15

    git_stash:             # Warns about git stash (stashes can be lost)
      enabled: true
      priority: 20

    # CODE QUALITY HANDLERS (Priority 25-45)
    qa_suppression:        # Blocks QA suppression annotations in every supported
      enabled: true        # language (noqa, type: ignore, eslint-disable, nolint,
      priority: 30         # @SuppressWarnings, pragma warning disable, allow(...))

    tdd_enforcement:       # Enforces test-first development
      enabled: true
      priority: 35

    # WORKFLOW HANDLERS (Priority 40-50)
    validate_plan_number:  # Validates plan number format (001-, 002-, etc)
      enabled: false       # Optional - enable for projects using CLAUDE/Plan/
      priority: 40

    plan_time_estimates:   # Blocks time estimates in plan files
      enabled: false       # Optional - enable for projects using CLAUDE/Plan/
      priority: 45

    plan_workflow:         # Provides guidance when creating plans
      enabled: false       # Optional - enable for projects using CLAUDE/Plan/
      priority: 45

    npm_command:           # Restricts npm commands to approved list
      enabled: false       # Optional - enable for strict npm usage control
      priority: 50

    markdown_organization: # Enforces markdown file organization rules
      enabled: false       # Optional - enable for strict md organization
      priority: 50

    # TOOL USAGE HANDLERS (Priority 50-60)
    web_search_year:       # Fixes year in web search queries (uses current year)
      enabled: true
      priority: 55

    british_english:       # Warns about American English spelling
      enabled: true
      priority: 60

  # PostToolUse handlers (run after tool execution)
  # Example — note the `options:` nesting, which the validator requires; only
  # `enabled`, `priority` and `options` are valid directly under a handler:
  #   validate_eslint_on_write:  # Runs ESLint after file writes
  #     enabled: false
  #     priority: 10
  post_tool_use: {}

  # SessionStart handlers (run when session starts)
  session_start: {}

  # PreCompact handlers (run before conversation compaction)
  pre_compact: {}

  # SessionEnd handlers (run when session ends)
  session_end: {}

  # SubagentStop handlers (run when subagent completes)
  # Example:
  #   remind_prompt_library:
  #     enabled: false
  #     priority: 20
  subagent_stop: {}

  # UserPromptSubmit handlers (run when user submits prompt)
  user_prompt_submit: {}

  # Other hook events
  permission_request: {}
  notification: {}
  stop: {}

  # Status line handlers (provide custom status line display)
  status_line: {}

# Project-level handlers (custom handlers in .claude/hooks/handlers/)
# Uncomment and customize to add custom handlers:
# plugins:
#   paths: []  # Optional: additional Python module search paths
#   plugins:   # List of plugin configurations
#     # Example: Single handler from a file
#     - path: ".claude/hooks/handlers/pre_tool_use/my_handler.py"
#       handlers: ["MyHandler"]  # Optional: specific class names (null = load all)
#       enabled: true
#
#     # Example: Load all handlers from a directory module
#     - path: ".claude/hooks/handlers/post_tool_use/"
#       handlers: null  # Load all Handler classes found
#       enabled: true
plugins:
  paths: []
  plugins: []
"""

    config_file.write_text(config)
    print(f"✅ Created {config_file.relative_to(project_root)}")


def create_project_handler_structure(project_root: Path) -> None:
    """Create project-level handler directory structure with examples.

    Creates .claude/project-handlers/ with subdirectories for each hook event,
    README files, and example handler templates.

    The directory name must match ``ProjectHandlersConfig.directory``'s default
    in ``config/models.py``. It previously read ``.claude/hooks/handlers``, which
    the daemon never scans — handlers scaffolded there loaded for nobody.

    Args:
        project_root: Path to project root directory
    """
    print("\n📝 Creating project handler structure...")

    handlers_root = project_root / _PROJECT_HANDLERS_DIRNAME
    handlers_root.mkdir(parents=True, exist_ok=True)

    # Hook events. Clients may attach project handlers to any wired event —
    # including the Plan 00170 zero-handler-passthrough events for which the
    # daemon ships no built-in handler.
    hook_events = [
        "pre_tool_use",
        "post_tool_use",
        "session_start",
        "session_end",
        "permission_request",
        "notification",
        "user_prompt_submit",
        "stop",
        "subagent_stop",
        "pre_compact",
        "setup",
        "permission_denied",
        "cwd_changed",
        "worktree_create",
        "worktree_remove",
        "user_prompt_expansion",
        "post_tool_use_failure",
        "post_tool_batch",
        "subagent_start",
        "task_created",
        "task_completed",
        "stop_failure",
        "teammate_idle",
        "instructions_loaded",
        "config_change",
        "file_changed",
        "post_compact",
        "elicitation",
        "elicitation_result",
        "message_display",
    ]

    # Create main README
    main_readme = handlers_root / "README.md"
    if not main_readme.exists():
        main_readme.write_text("""# Project-Level Handlers

This directory contains **project-specific** handlers for Claude Code hooks.

## When to Use Project-Level Handlers

Use project-level handlers when you need custom hook behaviour that is:
- Specific to this project's workflow
- Not generally useful for other projects
- Related to project-specific conventions or policies

## Handler Development Workflow

1. **TDD Required** - Write tests FIRST, then implementation
2. **Use scaffolding tool** - Run handler creation command
3. **Implement matches() and handle()** methods
4. **Test thoroughly** - Minimum 95% coverage required
5. **Register in config** - Add to .claude/hooks-daemon.yaml

## Directory Structure

Each hook event has its own subdirectory:
- `pre_tool_use/` - Before tool execution
- `post_tool_use/` - After tool execution
- `session_start/` - When session begins
- (etc for all 10 hook events)

Each subdirectory contains:
- `README.md` - Event-specific guide
- Handler Python files
- `tests/` - Test files (required)

## Creating a New Handler

See individual event README files for examples and templates.

For general handler development, see:
.claude/hooks-daemon/README.md
""")
        print("   ✅ Created main README")

    # Create subdirectory for each event
    for event in hook_events:
        event_dir = handlers_root / event
        event_dir.mkdir(exist_ok=True)

        # Create tests subdirectory
        tests_dir = event_dir / "tests"
        tests_dir.mkdir(exist_ok=True)

        # Create event-specific README.
        #
        # This previously emitted "[TODO: Describe when this hook event is
        # triggered]" plus "- [Example 1/2/3]" into EVERY event directory of
        # EVERY client project — unfilled placeholders the installer had no way
        # to fill and the client had no reason to. Point at the canonical docs
        # instead of shipping brackets nobody will ever complete.
        event_readme = event_dir / "README.md"
        if not event_readme.exists():
            json_key = _event_json_key(event)
            event_readme.write_text(f"""# {json_key} Handlers

Project-level handlers for the **{json_key}** hook event.

## When This Hook Fires

See the {json_key} section of the hook system reference:
`.claude/hooks-daemon/CLAUDE/Code/HooksSystem.md`

Claude Code itself defines the event contract — that document tracks it, and
`.claude/hooks-daemon/scripts/debug_hooks.sh` captures the real payload this
event delivers in your project.

## Creating a Handler

See `example_handler.py.example` for a complete template, and
`.claude/hooks-daemon/CLAUDE/PROJECT_HANDLERS.md` for the full guide.

## Testing

All handlers MUST have tests in the `tests/` directory.
Minimum 95% coverage required.
""")

        # Create example handler template (only for pre_tool_use as reference)
        if event == "pre_tool_use":
            example_handler = event_dir / "example_handler.py.example"
            if not example_handler.exists():
                example_handler.write_text(
                    '''"""ExampleHandler - template for project-level handlers."""

import sys
from pathlib import Path

# Add daemon to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent.parent / "hooks-daemon/src"))

from claude_code_hooks_daemon.core import Handler, HookResult
from claude_code_hooks_daemon.core.utils import get_bash_command, get_file_path


class ExampleHandler(Handler):
    """Example handler showing the basic pattern.

    Replace this docstring with your handler's purpose.
    """

    def __init__(self) -> None:
        """Initialise handler with name and priority."""
        super().__init__(
            name="example-handler",
            priority=50,  # Adjust priority (5-60 range)
            terminal=True  # Set False for non-blocking guidance
        )

    def matches(self, hook_input: dict) -> bool:
        """Check if this handler should execute.

        Args:
            hook_input: Hook input dictionary from Claude Code

        Returns:
            True if handler should execute, False otherwise
        """
        # Example: Match all Bash tool calls
        command = get_bash_command(hook_input)
        if command and "example" in command:
            return True

        # Example: Match file operations
        file_path = get_file_path(hook_input)
        if file_path and file_path.startswith("/forbidden/"):
            return True

        return False

    def handle(self, hook_input: dict) -> HookResult:
        """Execute handler logic.

        Args:
            hook_input: Hook input dictionary from Claude Code

        Returns:
            HookResult with decision and optional reason/context
        """
        # Example: Block with reason
        return HookResult(
            decision="deny",
            reason="This is an example denial message",
        )

        # Example: Allow with guidance (non-terminal handler)
        # return HookResult(
        #     decision="allow",
        #     context="Example guidance message",
        # )
'''
                )

            example_test = tests_dir / "test_example_handler.py.example"
            if not example_test.exists():
                example_test.write_text('''"""Tests for ExampleHandler."""

import pytest
import sys
from pathlib import Path

# Add project handlers to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from example_handler import ExampleHandler


class TestExampleHandler:
    """Test suite for ExampleHandler."""

    def test_handler_initialization(self):
        """Test handler is properly initialized."""
        handler = ExampleHandler()
        assert handler.name == "example-handler"
        assert handler.priority == 50
        assert handler.terminal is True

    def test_matches_bash_with_example_keyword(self):
        """Test handler matches Bash commands containing 'example'."""
        handler = ExampleHandler()
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": "echo example test"}
        }
        assert handler.matches(hook_input) is True

    def test_does_not_match_other_bash(self):
        """Test handler ignores Bash commands without keyword."""
        handler = ExampleHandler()
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": "ls -la"}
        }
        assert handler.matches(hook_input) is False

    def test_handle_returns_deny(self):
        """Test handler returns deny decision."""
        handler = ExampleHandler()
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": "echo example"}
        }
        result = handler.handle(hook_input)
        assert result.decision == "deny"
        assert "example denial" in result.reason.lower()


# Run tests with: python3 -m pytest tests/test_example_handler.py -v
''')

    print(f"   ✅ Created {len(hook_events)} event directories with README files")
    print("   ✅ Created example handler and test templates in pre_tool_use/")


def verify_installation(project_root: Path) -> bool:
    """Verify installation was successful.

    Returns:
        True if all checks pass, False otherwise
    """
    print("\n🔍 Verifying installation...")

    # File existence checks (excluding .gitignore)
    checks = [
        (project_root / ".claude" / "init.sh", "init.sh"),
        (project_root / ".claude" / "hooks" / "pre-tool-use", "pre-tool-use hook"),
        (project_root / ".claude" / "settings.json", "settings.json"),
        (project_root / ".claude" / "hooks-daemon.yaml", "hooks-daemon.yaml"),
    ]

    all_good = True
    for path, description in checks:
        if path.exists():
            print(f"   ✅ {description}")
        else:
            print(f"   ❌ {description} NOT FOUND")
            all_good = False

    # Validate .gitignore CONTENT (not just existence)
    gitignore_valid, missing = verify_gitignore_content(project_root)
    if gitignore_valid:
        print("   ✅ .gitignore (with required patterns)")
    else:
        print("   ❌ .gitignore INVALID")
        if missing == ["File does not exist"]:
            print("      File does not exist")
        elif missing == ["File is empty"]:
            print("      File is empty")
        else:
            print(f"      Missing required patterns: {', '.join(missing)}")
        print("      See instructions above for required content")
        all_good = False

    return all_good


def verify_gitignore_content(project_root: Path) -> tuple[bool, list[str]]:
    """Verify .gitignore contains required patterns by READING the file.

    Args:
        project_root: Project root directory

    Returns:
        Tuple of (is_valid, missing_patterns)
    """
    gitignore_path = project_root / ".claude" / ".gitignore"

    if not gitignore_path.exists():
        return False, ["File does not exist"]

    # READ the file content
    content = gitignore_path.read_text()

    if not content.strip():
        return False, ["File is empty"]

    # Critical patterns that MUST be present
    required_patterns = [
        "hooks-daemon/",
        "hooks.bak/",
        "*.sock",
        "*.pid",
    ]

    missing = [p for p in required_patterns if p not in content]

    return len(missing) == 0, missing


def show_gitignore_instructions(project_root: Path, daemon_dir: Path) -> None:
    """Show MANDATORY instructions for creating .claude/.gitignore.

    Reads the daemon's own .claude/.gitignore as the template and displays it
    with strong instructions. Never writes the file automatically.

    Args:
        project_root: Project root directory
        daemon_dir: Daemon repository directory (source of template)
    """
    root_gitignore = project_root / ".gitignore"
    claude_gitignore = project_root / ".claude" / ".gitignore"
    template_gitignore = daemon_dir / ".claude" / ".gitignore"

    # Check if root .gitignore blocks .claude/
    if root_gitignore.exists():
        content = root_gitignore.read_text()
        blocking_patterns = [".claude/", ".claude/*", "/.claude/", "/.claude/*"]

        for pattern in blocking_patterns:
            if pattern in content:
                print("\n⚠️  CRITICAL: Git Integration Issue Detected")
                print(f"   Your root .gitignore contains: {pattern}")
                print("   This will prevent .claude/ configuration files from being tracked.")
                print("\n🔧 REQUIRED Action:")
                print("   1. Remove '.claude/' from your root .gitignore")
                print("   2. Create .claude/.gitignore (instructions below)")
                print()
                break

    # Show MANDATORY .gitignore creation instructions
    if not claude_gitignore.exists():
        print("\n" + "=" * 70)
        print("⚠️  CRITICAL: .claude/.gitignore MUST be created")
        print("=" * 70)
        print("\nWithout this file, you will commit generated files (hooks-daemon/,")
        print("*.bak files, runtime files) which should NOT be in version control.")
        print("\n🔧 REQUIRED Action: Create .claude/.gitignore with this content:")
        print("\n" + "-" * 70)

        # Read and display template - FATAL if missing
        if not template_gitignore.exists():
            print("\n❌ FATAL ERROR: Template .gitignore not found")
            print(f"   Expected at: {template_gitignore}")
            print("   This file is required for installation.")
            print("\n   The daemon repository is corrupted or incomplete.")
            print(
                "   Please clone from: https://github.com/Edmonds-Commerce-Limited/claude-code-hooks-daemon"
            )
            sys.exit(1)

        template_content = template_gitignore.read_text()
        print(template_content)

        print("-" * 70)
        print("\n📋 Copy command:")
        print(f"   cp {template_gitignore} {claude_gitignore}")
        print("\n📚 Template source (single source of truth):")
        print(
            "   https://github.com/Edmonds-Commerce-Limited/claude-code-hooks-daemon/blob/main/.claude/.gitignore"
        )
        print("\n" + "=" * 70)
        print()


def main() -> int:
    """Main installation function."""
    # Parse command-line arguments
    parser = argparse.ArgumentParser(
        description="Install claude-code-hooks-daemon into a Claude Code project"
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite existing configuration files without prompting",
    )
    parser.add_argument(
        "--self-install",
        action="store_true",
        help="Install hooks on the daemon repository itself (self-installation mode)",
    )
    parser.add_argument(
        "--project-root",
        type=Path,
        help="Explicitly specify the project root directory (must contain or will create .claude/)",
    )
    args = parser.parse_args()

    print("🚀 Claude Code Hooks Daemon Installer\n")

    # Find project root
    project_root = find_project_root(explicit_root=args.project_root)

    # Validate project root
    if not project_root.exists():
        print(f"❌ Error: Project root does not exist: {project_root}")
        return 1

    print(f"📁 Project root: {project_root}")

    # Find daemon directory (where this script lives)
    daemon_dir = Path(__file__).parent.resolve()

    # Detect self-installation early (needed for validation)
    self_install = args.self_install or (daemon_dir == project_root)

    # Pre-flight validation - fail fast if installation would create invalid state
    try:
        validate_installation_target(project_root, self_install_requested=self_install)
    except InstallationError as e:
        print(f"❌ Installation Error:\n{e}")
        return 1

    # CLIENT PROJECT SAFETY CHECKS (skip for self-install mode)
    if not self_install:
        print("\n🔍 Running client installation safety checks...")
        # Import validator only when needed (after venv is set up)
        sys.path.insert(0, str(Path(__file__).parent / "src"))
        from claude_code_hooks_daemon.install import ClientInstallValidator

        validation_result = ClientInstallValidator.validate_pre_install(project_root)

        # Display warnings
        for warning in validation_result.warnings:
            print(f"⚠️  {warning}")

        # Display errors and fail if any
        if not validation_result.passed:
            print(
                f"\n❌ Pre-installation validation failed with {len(validation_result.errors)} error(s):\n"
            )
            for error in validation_result.errors:
                print(f"❌ {error}\n")
            print("Installation aborted. Please fix the issues above and try again.")
            return 1

        print("✅ Pre-installation checks passed")

    # Create .claude directory if it doesn't exist
    claude_dir = project_root / ".claude"
    claude_dir.mkdir(exist_ok=True)

    # Backup existing hooks
    backup_existing_hooks(project_root)

    # Show MANDATORY .gitignore instructions (never writes file automatically)
    show_gitignore_instructions(project_root, daemon_dir)

    # Log self-installation mode if applicable
    if self_install:
        print("🔄 Self-installation mode detected")

    # Copy init.sh to .claude directory
    print("\n📝 Copying lifecycle scripts...")
    copy_init_script(project_root, daemon_dir, self_install=self_install)

    # Create all hook files
    hooks_dir = project_root / ".claude" / "hooks"
    hook_files = create_all_hooks(hooks_dir)

    # Handle git core.fileMode=false (permission tracking disabled)
    if check_git_filemode(project_root):
        print("\n⚠️  Git Permission Tracking Disabled")
        print("   Detected: core.fileMode=false")
        print("   Git will NOT track executable permission changes automatically.")

        success, files_tracked = update_git_index_executable(project_root, hook_files)

        if files_tracked:
            # Files are already tracked - index was updated
            print("\n   ✅ Git index updated - hook files marked as executable")
            print("\n   ⚠️  ACTION REQUIRED:")
            print("      You must commit these permission changes:")
            print("      git commit -m 'chore: Make Claude hook dispatcher scripts executable'")
        elif success:
            # Files not yet tracked - need to add them first
            print("\n   💡 Hook files are not yet tracked by git")
            print("\n   ⚠️  ACTION REQUIRED:")
            print("      1. Add hook files to git:")
            print("         git add .claude/hooks/*")
            print("      2. Mark as executable in git index:")
            hook_paths = " ".join([str(f.relative_to(project_root)) for f in hook_files])
            print(f"         git update-index --chmod=+x {hook_paths}")
            print("      3. Commit the changes:")
            print("         git commit -m 'chore: Add Claude hook dispatcher scripts'")
        else:
            # Error occurred
            print("\n   ⚠️  Failed to check/update git index")
            print("\n   Manual fix required:")
            print("      1. Add hook files: git add .claude/hooks/*")
            hook_paths = " ".join([str(f.relative_to(project_root)) for f in hook_files])
            print(f"      2. Mark executable: git update-index --chmod=+x {hook_paths}")
            print("      3. Commit: git commit -m 'chore: Add Claude hook dispatcher scripts'")

    # Plan 00552: keep git from writing conflict markers into daemon-owned files.
    # Skipped for self-install: this repo edits its own hooks on branches.
    if not self_install:
        from claude_code_hooks_daemon.install.git_attributes import ensure_managed_block

        if ensure_managed_block(project_root):
            print("   ✅ Wrote managed .gitattributes block (commit it)")

    # Create configuration files
    print("\n📝 Creating configuration files...")
    create_settings_json(project_root)
    create_daemon_config(project_root, self_install=self_install)

    # Create daemon environment file for self-installation
    if self_install:
        create_daemon_env(project_root, daemon_root="$PROJECT_PATH")

    # Create project handler directory structure
    create_project_handler_structure(project_root)

    # Verify installation
    if verify_installation(project_root):
        # POST-INSTALLATION SAFETY CHECKS (skip for self-install mode)
        if not self_install:
            print("\n🔍 Running post-installation verification...")
            # Deferred import (after venv set-up); the pre-install branch above
            # has already put ``src`` on sys.path, and a repeat import is a
            # sys.modules cache hit.
            from claude_code_hooks_daemon.install import ClientInstallValidator

            validation_result = ClientInstallValidator.validate_post_install(project_root)

            # Display warnings
            for warning in validation_result.warnings:
                print(f"⚠️  {warning}")

            # Display errors and fail if any
            if not validation_result.passed:
                print(
                    f"\n❌ Post-installation validation failed with {len(validation_result.errors)} error(s):\n"
                )
                for error in validation_result.errors:
                    print(f"❌ {error}\n")
                print("\n⚠️  Installation files were created but validation failed.")
                print("This may indicate a bug in the installer. Please file a bug report.")
                return 1

            print("✅ Post-installation verification passed")

        print("\n🎉 Installation complete!")
        print("\n📚 Daemon Architecture:")
        print("   • Lazy startup - daemon starts on first hook call")
        print("   • Auto-shutdown after 10 minutes of inactivity")
        print("   • Sub-millisecond response times after warmup")
        print("\n📚 Daemon Management:")
        print("   • Start:   python3 -m claude_code_hooks_daemon.daemon.cli start")
        print("   • Stop:    python3 -m claude_code_hooks_daemon.daemon.cli stop")
        print("   • Status:  python3 -m claude_code_hooks_daemon.daemon.cli status")
        print("   • Restart: python3 -m claude_code_hooks_daemon.daemon.cli restart")
        print("\n📚 Installation Summary:")
        print("Files Created by Installer:")
        print("   • .claude/init.sh - Daemon lifecycle functions")
        print("   • .claude/hooks/* - Forwarder scripts (route to daemon)")
        print("   • .claude/settings.json - Hook registration")
        print("   • .claude/hooks-daemon.yaml - Handler configuration")
        print("\nFiles Verified (Created Manually):")
        print("   • .claude/.gitignore - Git exclusion patterns")
        print("\n⚠️  Remember to commit .claude/ files (except hooks-daemon/) to git!")
        return 0
    else:
        print("\n❌ Installation failed - some files missing")
        return 1


if __name__ == "__main__":
    sys.exit(main())
