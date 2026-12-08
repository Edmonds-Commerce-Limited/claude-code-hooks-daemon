#!/bin/bash
#
# project_detection.sh - Unified project root detection and validation
#
# Detects Claude Code project root, validates structure, and determines
# installation mode (normal vs self-install).
#
# Usage:
#   source "$(dirname "$0")/lib/project_detection.sh"
#   PROJECT_ROOT=$(detect_project_root)
#   validate_project_structure "$PROJECT_ROOT"
#   INSTALL_MODE=$(detect_install_mode "$PROJECT_ROOT")
#

# Ensure output.sh is loaded
if [ -z "${OUTPUT_SH_LOADED+x}" ]; then
    INSTALL_LIB_DIR="$(dirname "${BASH_SOURCE[0]}")"
    source "$INSTALL_LIB_DIR/output.sh"
fi

# Ensure the SSOT venv resolver is loaded so get_venv_python can honour the
# fingerprint-keyed layout (v3.7.0+) with scan-fallback (v3.8.1+) and the
# legacy path (pre-v3.7.0) in one consistent precedence.
if ! declare -F resolve_existing_venv_python > /dev/null; then
    _pd_helper_dir="$(dirname "${BASH_SOURCE[0]}")"
    if [ -f "$_pd_helper_dir/venv_resolver.sh" ]; then
        # shellcheck source=venv_resolver.sh
        source "$_pd_helper_dir/venv_resolver.sh"
    fi
    unset _pd_helper_dir
fi

#
# detect_project_root() - Find project root by walking up directory tree
#
# Searches for .claude/hooks-daemon.yaml starting from current directory
# and walking up the directory tree.
#
# Returns:
#   Prints project root path to stdout if found
#   Exit code 0 if found, 1 if not found
#
detect_project_root() {
    local dir
    dir="$(pwd)"

    # Primary signal: config file exists (ideal state)
    while [ "$dir" != "/" ]; do
        if [ -f "$dir/.claude/hooks-daemon.yaml" ]; then
            echo "$dir"
            return 0
        fi
        dir="$(dirname "$dir")"
    done

    # Fallback signal: daemon repo exists but config missing (broken install).
    # `-e`, not `-d`: a worktree or submodule clone stores .git as a FILE.
    dir="$(pwd)"
    while [ "$dir" != "/" ]; do
        if [ -e "$dir/.claude/hooks-daemon/.git" ]; then
            echo "$dir"
            return 0
        fi
        dir="$(dirname "$dir")"
    done

    return 1
}

#
# detect_project_root_current_dir() - Check if current directory is project root
#
# Simpler check used by install.sh - only checks current directory,
# doesn't walk up tree.
#
# Returns:
#   Prints current directory to stdout if it's a project root
#   Exit code 0 if current dir is project root, 1 if not
#
detect_project_root_current_dir() {
    local pwd
    pwd="$(pwd)"

    if [ -d ".claude" ] && [ -e ".git" ]; then
        echo "$pwd"
        return 0
    fi

    return 1
}

#
# validate_project_structure() - Validate project has required directories
#
# Args:
#   $1 - Project root path
#   $2 - require_git (optional, default: true)
#        If true, requires .git (a directory, or the file a linked
#        worktree or submodule has instead)
#        If false, only requires .claude directory
#
# Returns:
#   Exit code 0 if valid, exits via fail_fast if invalid
#
validate_project_structure() {
    local project_root="$1"
    local require_git="${2:-true}"

    if [ -z "$project_root" ]; then
        fail_fast "validate_project_structure: project_root parameter required"
    fi

    print_verbose "Validating project structure at: $project_root"

    # Check for .claude directory
    if [ ! -d "$project_root/.claude" ]; then
        fail_fast "No .claude directory found at: $project_root
This script must be run from a Claude Code project root.

Expected directory structure:
  your-project/
  ├── .claude/
  ├── .git/
  └── ..."
    fi
    print_verbose ".claude directory exists"

    # Check for .git (if required). `-e`, not `-d`: a linked worktree or a
    # submodule stores .git as a FILE and is a valid repository root.
    if [ "$require_git" = "true" ]; then
        if [ ! -e "$project_root/.git" ]; then
            fail_fast "No .git found at: $project_root
This script must be run from a git repository root (a clone, a linked
worktree or a submodule).

Expected directory structure:
  your-project/
  ├── .claude/
  ├── .git/
  └── ..."
        fi
        print_verbose ".git exists"
    fi

    return 0
}

#
# detect_install_mode() - Determine if project uses self-install mode
#
# Checks daemon.self_install_mode in .claude/hooks-daemon.yaml
#
# Args:
#   $1 - Project root path
#
# Returns:
#   Prints "self-install" or "normal" to stdout
#   Exit code 0 on success, 1 on failure
#
detect_install_mode() {
    local project_root="$1"

    if [ -z "$project_root" ]; then
        echo "normal"
        return 1
    fi

    local config_file="$project_root/.claude/hooks-daemon.yaml"

    if [ ! -f "$config_file" ]; then
        echo "normal"
        return 0
    fi

    # Parse the YAML with the RESOLVED interpreter, never a bare python3 from
    # PATH: the daemon's venv bin/python first (it always carries PyYAML),
    # else the interpreter the prerequisite check validated and exported as
    # HOOKS_DAEMON_PYTHON (a re-install whose venv is gone). The daemon dir is
    # .claude/hooks-daemon for a normal install, the project root otherwise.
    # No resolved interpreter, or one without PyYAML, is a loud failure:
    # guessing "normal" would misclassify a self-install checkout.
    local resolve_dir="$project_root"
    if [ -d "$project_root/.claude/hooks-daemon" ]; then
        resolve_dir="$project_root/.claude/hooks-daemon"
    fi
    local mode_python=""
    if declare -F resolve_existing_venv_python > /dev/null; then
        mode_python="$(resolve_existing_venv_python "$resolve_dir")" || mode_python=""
    fi
    if [ -z "$mode_python" ]; then
        mode_python="${HOOKS_DAEMON_PYTHON:-}"
    fi
    if [ -z "$mode_python" ]; then
        echo "detect_install_mode: no resolved Python interpreter under $resolve_dir and HOOKS_DAEMON_PYTHON is unset; cannot read self_install_mode." >&2
        echo "normal"
        return 1
    fi

    local self_install
    self_install=$("$mode_python" -c "
import sys
try:
    import yaml
except ImportError:
    print('PyYAML is not importable from ' + sys.executable, file=sys.stderr)
    sys.exit(1)

try:
    with open(sys.argv[1]) as f:
        config = yaml.safe_load(f) or {}
    if config.get('daemon', {}).get('self_install_mode', False):
        print('self-install')
    else:
        print('normal')
except Exception:
    print('normal')
" "$config_file") || {
        echo "detect_install_mode: could not read $config_file with $mode_python." >&2
        echo "normal"
        return 1
    }

    if [ -z "$self_install" ]; then
        echo "normal"
    else
        echo "$self_install"
    fi

    return 0
}

#
# get_daemon_dir() - Get daemon installation directory based on mode
#
# Args:
#   $1 - Project root path
#   $2 - Install mode ("self-install" or "normal")
#
# Returns:
#   Prints daemon directory path to stdout
#
get_daemon_dir() {
    local project_root="$1"
    local install_mode="$2"

    if [ -z "$project_root" ]; then
        fail_fast "get_daemon_dir: project_root parameter required"
    fi

    if [ "$install_mode" = "self-install" ]; then
        echo "$project_root"
    else
        echo "$project_root/.claude/hooks-daemon"
    fi
}

#
# get_venv_python() - Get path to venv Python binary based on mode
#
# Resolution delegates to the SSOT helper resolve_existing_venv_python, which
# honours the fingerprint-keyed layout (v3.7.0+) and the scan-fallback for a
# fingerprint mismatch (v3.8.1+). The pre-v3.7.0 unversioned layout is NOT
# honoured — v3.7.0 retired it and Plan 00103 Decision 2 made the resolver
# fail loudly rather than fall back to it.
#
# Args:
#   $1 - Project root path
#   $2 - Install mode ("self-install" or "normal")
#
# Returns:
#   Prints venv Python path to stdout
#
get_venv_python() {
    local project_root="$1"
    local install_mode="$2"

    if [ -z "$project_root" ]; then
        fail_fast "get_venv_python: project_root parameter required"
    fi

    local daemon_dir
    if [ "$install_mode" = "self-install" ]; then
        daemon_dir="$project_root"
    else
        daemon_dir="$project_root/.claude/hooks-daemon"
    fi

    # A missing resolver is a programming error in the caller (it failed to
    # source venv_resolver.sh), so it fail_fasts like the project_root
    # precondition above. This used to echo the pre-v3.7.0 unversioned path as
    # a sentinel, on the theory that the caller's own "venv missing" branch
    # would fire. It did — but naming a layout that v3.7.0 retired sent the
    # operator to repair a path that was never meant to be there (Plan 00193).
    if ! declare -F resolve_existing_venv_python > /dev/null; then
        fail_fast "get_venv_python: resolve_existing_venv_python not available; source scripts/install/venv_resolver.sh first"
    fi
    resolve_existing_venv_python "$daemon_dir"
}

#
# detect_and_validate_project() - All-in-one detection and validation
#
# Combines detection, validation, and mode detection into single function.
# This is the recommended high-level function for most use cases.
#
# Args:
#   $1 - search_mode (optional, default: "walk-up")
#        "walk-up": Walk up directory tree to find project root
#        "current": Only check current directory
#
# Returns:
#   Sets global variables:
#     PROJECT_ROOT - Absolute path to project root
#     INSTALL_MODE - "self-install" or "normal"
#     DAEMON_DIR - Path to daemon installation directory
#     VENV_PYTHON - Path to venv Python binary
#   Exit code 0 on success, exits via fail_fast on failure
#
detect_and_validate_project() {
    local search_mode="${1:-walk-up}"

    print_verbose "Detecting project root (search_mode=$search_mode)..."

    # Detect project root
    if [ "$search_mode" = "current" ]; then
        PROJECT_ROOT=$(detect_project_root_current_dir)
    else
        PROJECT_ROOT=$(detect_project_root)
    fi

    if [ -z "$PROJECT_ROOT" ]; then
        fail_fast "Could not find project root.
No .claude/hooks-daemon.yaml found in current directory or any parent directory.
Current directory: $(pwd)

Make sure you're running this from within a Claude Code project."
    fi

    print_verbose "Project root: $PROJECT_ROOT"

    # Check if config file is missing (detected via fallback signal)
    NEEDS_CONFIG_REPAIR="false"
    if [ ! -f "$PROJECT_ROOT/.claude/hooks-daemon.yaml" ]; then
        NEEDS_CONFIG_REPAIR="true"
        print_verbose "Config file missing - will be repaired during upgrade"
    fi
    export NEEDS_CONFIG_REPAIR

    # Validate structure
    validate_project_structure "$PROJECT_ROOT"

    # Detect install mode
    if ! INSTALL_MODE=$(detect_install_mode "$PROJECT_ROOT"); then
        fail_fast "Could not determine the install mode for $PROJECT_ROOT (see the detect_install_mode message above)."
    fi
    print_verbose "Install mode: $INSTALL_MODE"

    # Set derived paths
    DAEMON_DIR=$(get_daemon_dir "$PROJECT_ROOT" "$INSTALL_MODE")
    VENV_PYTHON=$(get_venv_python "$PROJECT_ROOT" "$INSTALL_MODE")

    print_verbose "Daemon directory: $DAEMON_DIR"
    print_verbose "Venv Python: $VENV_PYTHON"

    # Export for use by calling script
    export PROJECT_ROOT
    export INSTALL_MODE
    export DAEMON_DIR
    export VENV_PYTHON

    return 0
}
