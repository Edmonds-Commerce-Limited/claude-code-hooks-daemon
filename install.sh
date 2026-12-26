#!/bin/bash
#
# Claude Code Hooks Daemon - One-Line Installer (Layer 1)
#
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/Edmonds-Commerce-Limited/claude-code-hooks-daemon/main/install.sh -o /tmp/hooks-daemon-install.sh && bash /tmp/hooks-daemon-install.sh
#
# This is a minimal Layer 1 script that:
# 1. Validates project root (.claude and .git must exist)
# 2. Clones daemon repository to .claude/hooks-daemon/
# 3. Delegates to Layer 2 (scripts/install_version.sh) for full setup
# 4. Falls back to legacy install.py if Layer 2 not available
#
# Environment variables:
#   DAEMON_BRANCH - Git branch/tag to install (default: main)
#   FORCE         - Set to "true" to reinstall over existing installation
#

set -euo pipefail
# A git hook names its own repository in these, and they win over git -C.
unset GIT_DIR GIT_WORK_TREE GIT_COMMON_DIR GIT_INDEX_FILE

# Configuration
DAEMON_REPO="https://github.com/Edmonds-Commerce-Limited/claude-code-hooks-daemon.git"
DAEMON_BRANCH="${DAEMON_BRANCH:-main}"
FORCE="${FORCE:-false}"

# Minimal output functions (can't source library before clone)
if [ -t 1 ]; then
    _RED='\033[0;31m'; _GREEN='\033[0;32m'; _YELLOW='\033[1;33m'
    _BLUE='\033[0;34m'; _NC='\033[0m'
else
    _RED=''; _GREEN=''; _YELLOW=''; _BLUE=''; _NC=''
fi

_ok()   { echo -e "${_GREEN}OK${_NC} $1"; }
_err()  { echo -e "${_RED}ERR${_NC} $1" >&2; }
_warn() { echo -e "${_YELLOW}WARN${_NC} $1"; }
_info() { echo -e "${_BLUE}>>>${_NC} $1"; }
_fail() { _err "$1"; echo ""; echo "Installation aborted."; exit 1; }

# BEGIN linked-worktree-guard
# No daemon is provisioned or installed inside a LINKED git worktree (one made
# by `git worktree add`): its hooks come from the main checkout's install
# (GitHub issue #597). This block is carried byte-identical in provision.sh,
# install.sh, scripts/upgrade.sh, the skill's install.sh, init.sh and bin/hooks-daemon, because
# each is fetched or deployed standalone and cannot source another;
# tests/integration/test_linked_worktree_refusal.py pins that.

# _hooks_daemon_linked_worktree_main <dir> - succeeds, printing the main
# checkout, when <dir> is inside a linked worktree: its git directory differs
# from the common directory every worktree shares. A plain checkout, the main
# worktree, a directory outside a repository and a host without git return 1.
# git's own GIT_* variables are dropped for that one call: a git hook exports
# them (GIT_DIR overrides -C), so a hook in a worktree would otherwise make
# every directory, the main checkout included, read as that worktree (#1040).
_hooks_daemon_linked_worktree_main() {
    local _dirs _git_dir _common_dir
    command -v git > /dev/null || return 1
    _dirs="$(env -u GIT_DIR -u GIT_WORK_TREE -u GIT_COMMON_DIR -u GIT_INDEX_FILE git -C "$1" rev-parse --path-format=absolute --git-dir --git-common-dir 2>&1)" || return 1
    { IFS= read -r _git_dir && IFS= read -r _common_dir; } <<< "$_dirs" || return 1
    [ "${_git_dir:0:1}" = "/" ] || return 1
    [ "${_common_dir:0:1}" = "/" ] || return 1
    [ "$_git_dir" != "$_common_dir" ] || return 1
    dirname "$_common_dir"
}

# _hooks_daemon_refuse_linked_worktree <what> <dir> - exits 1, naming the main
# checkout, when <dir> is inside a linked worktree; returns 0 otherwise.
_hooks_daemon_refuse_linked_worktree() {
    local _main
    _main="$(_hooks_daemon_linked_worktree_main "$2")" || return 0
    printf '%s\n' \
        "REFUSED: $1 does not run in a linked git worktree." \
        "  $2 is a worktree of the main checkout $_main." \
        "  A daemon is never provisioned or installed inside a worktree. This session" \
        "  should use the main checkout's install (run Claude Code from $_main)," \
        "  or work here without the daemon. Nothing was changed." >&2
    exit 1
}
# END linked-worktree-guard

# ============================================================
# Main
# ============================================================

echo ""
echo "============================================================"
echo " Claude Code Hooks Daemon - Installer"
echo "============================================================"
echo ""

PROJECT_ROOT="$(pwd)"
DAEMON_DIR="$PROJECT_ROOT/.claude/hooks-daemon"

# Step 1: Minimal prerequisites (git required for clone)
_info "Checking prerequisites..."
command -v git &>/dev/null || _fail "git is not installed. Please install git first."
_ok "git found"
_hooks_daemon_refuse_linked_worktree "install.sh" "$PROJECT_ROOT"

# Step 2: Validate project root
_info "Validating project root..."
[ -d ".git" ]    || _fail "No .git directory found. Run from a git repository root."
# A fresh repository has no .claude/ yet; the installer owns creating it.
mkdir -p .claude || _fail "Could not create the .claude directory."
git remote get-url origin 2>/dev/null || _fail "No git remote 'origin' configured.
  The daemon requires a remote named 'origin'.
  Fix: git remote add origin <your-repo-url>"
_ok "Project root: $PROJECT_ROOT"

# Step 3: Clone daemon repository
_info "Checking daemon installation..."
if [ -d "$DAEMON_DIR" ]; then
    if [ "$FORCE" = "true" ]; then
        _warn "Removing existing installation (FORCE=true)..."
        rm -rf "$DAEMON_DIR"
    else
        _err "Daemon already installed at $DAEMON_DIR"
        echo ""
        echo "To reinstall: curl -sSL <url> | FORCE=true bash"
        echo "Or remove:    rm -rf $DAEMON_DIR"
        exit 1
    fi
fi

_info "Cloning from $DAEMON_REPO (branch: $DAEMON_BRANCH)..."
if ! git clone --branch "$DAEMON_BRANCH" --depth 1 "$DAEMON_REPO" "$DAEMON_DIR" >/dev/null 2>&1; then
    _fail "Failed to clone daemon repository"
fi
_ok "Daemon cloned to $DAEMON_DIR"

# Step 4: Delegate to Layer 2 (with fallback to legacy)
LAYER2_SCRIPT="$DAEMON_DIR/scripts/install_version.sh"

if [ -f "$LAYER2_SCRIPT" ]; then
    _info "Delegating to version-specific installer..."
    exec bash "$LAYER2_SCRIPT" "$PROJECT_ROOT" "$DAEMON_DIR"
else
    # Fallback: legacy install flow for older tags without Layer 2
    _warn "Layer 2 installer not found (older version). Using legacy flow..."

    # Legacy: install dependencies
    _info "Installing dependencies with uv..."
    if command -v uv &>/dev/null || {
        curl -LsSf https://astral.sh/uv/install.sh | sh >/dev/null 2>&1
        export PATH="$HOME/.local/bin:$PATH"
        command -v uv &>/dev/null
    }; then
        cd "$DAEMON_DIR"
        mkdir -p untracked
        echo "/untracked/" > untracked/.gitignore
        # Best-effort pre-warm (Plan 00200 Task 5.5): install.py below is the
        # legacy flow's real venv setup, so a failure here isn't fatal -- but
        # it must not be SILENT the way the previous unconditional-success
        # suppression made it (both streams AND the exit code discarded, no
        # trace at all). Only stdout is suppressed here; stderr still reaches
        # the terminal so a real failure is visible in addition to the warning.
        if ! UV_PROJECT_ENVIRONMENT="$(pwd)/untracked/venv" uv sync --project . >/dev/null; then
            _warn "uv sync pre-warm failed in legacy install flow; continuing (install.py verifies/creates the venv)"
        fi
        cd - >/dev/null
    fi

    # Legacy: run install.py
    if [ -f "$DAEMON_DIR/install.py" ]; then
        _info "Running legacy installer (install.py)..."
        python3 "$DAEMON_DIR/install.py" --force
    else
        _fail "No installer found in cloned repository"
    fi
fi
