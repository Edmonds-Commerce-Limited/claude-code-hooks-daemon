#!/bin/bash
#
# venv.sh - Unified virtual environment management using uv
#
# Provides functions to create and verify Python virtual environments at
# fingerprint-keyed paths using the uv package manager.
#
# Plan 00100 Task 1.2: `create_venv()` and `recreate_venv()` (legacy
# pre-v3.7.0 functions writing to `untracked/venv/`) were removed. The
# live entry point is `ensure_venv()`, which delegates to
# `create_venv_at_path()` for the fingerprint-keyed path.
#
# Usage:
#   source "$(dirname "$0")/venv.sh"
#   ensure_venv "$DAEMON_DIR"
#   verify_venv "$VENV_PYTHON"
#

# Ensure output.sh is loaded
if [ -z "${OUTPUT_SH_LOADED+x}" ]; then
    INSTALL_LIB_DIR="$(dirname "${BASH_SOURCE[0]}")"
    source "$INSTALL_LIB_DIR/output.sh"
fi

# Ensure uv is in PATH (installed in ~/.local/bin by default) for the install
# and worktree scripts that run a bare `uv`. Layer 2 (upgrade_version.sh) puts
# PATH back to the trusted list after its last source, so this directory never
# answers for its other tools there; it reaches uv through _venv_uv instead.
if [ -d "$HOME/.local/bin" ]; then
    export PATH="$HOME/.local/bin:$PATH"
fi

# The uv the human named for this run with `upgrade.sh --uv <path>`. Reset when
# this file is sourced so an inherited variable of the name never counts; only
# Layer 2 sets it, from the handoff its parent wrote.
unset -v VENV_UV_OVERRIDE
VENV_UV_OVERRIDE=""

#
# _venv_uv_search_dirs() - Print the fixed directories searched for uv after
# PATH, one per line: pipx's bin directory ($PIPX_BIN_DIR when it is an
# absolute path), the uv installer's and pipx's default ~/.local/bin, and the
# Homebrew prefixes. Never a directory the caller's PATH names.
#
_venv_uv_search_dirs() {
    case "${PIPX_BIN_DIR:-}" in
        /*) printf '%s\n' "$PIPX_BIN_DIR" ;;
    esac
    printf '%s\n' \
        "${HOME}/.local/bin" \
        "/opt/homebrew/bin" \
        "/usr/local/bin" \
        "/home/linuxbrew/.linuxbrew/bin"
}

#
# _venv_uv_dir_is_trusted() - True when $1 is owned by root or the current user
# and is neither group- nor world-writable, so no other account can plant a uv
# there. Homebrew's prefixes are user-owned on macOS, so root ownership alone
# would reject them.
#
_venv_uv_dir_is_trusted() {
    local PATH="/usr/bin:/bin"
    local dir="$1" owner="" perms=""
    [ -d "$dir" ] || return 1
    owner="$(stat -c '%u' "$dir" 2> /dev/null)" || owner="$(stat -f '%u' "$dir" 2> /dev/null)" || return 1
    [ "$owner" = "0" ] || [ "$owner" = "$(id -u)" ] || return 1
    perms="$(stat -c '%a' "$dir" 2> /dev/null)" || perms="$(stat -f '%Lp' "$dir" 2> /dev/null)" || return 1
    case "$perms" in *[!0-7]*) return 1 ;; esac
    [ $(($((8#$perms)) & 8#022)) -eq 0 ]
}

#
# _venv_uv() - Run uv with the given arguments.
#
# The uv named with `--uv` (VENV_UV_OVERRIDE) when there is one, else uv from
# PATH, else uv from the fixed directories in _venv_uv_search_dirs, each named
# explicitly so a caller whose PATH is fixed system locations only still finds
# it. The installer's ~/.local/bin is searched as it always was; the other
# directories must pass _venv_uv_dir_is_trusted. Returns 127 when none has one.
#
_venv_uv() {
    local uv_bin=""
    local dir=""
    if [ -n "${VENV_UV_OVERRIDE:-}" ]; then
        case "$VENV_UV_OVERRIDE" in
            /*) ;;
            *)
                print_error "--uv $VENV_UV_OVERRIDE is not an absolute path to an executable file"
                return 127
                ;;
        esac
        if [ ! -f "$VENV_UV_OVERRIDE" ] || [ ! -x "$VENV_UV_OVERRIDE" ]; then
            print_error "--uv $VENV_UV_OVERRIDE is not an absolute path to an executable file"
            return 127
        fi
        "$VENV_UV_OVERRIDE" "$@"
        return
    fi
    if uv_bin="$(command -v uv)"; then
        "$uv_bin" "$@"
        return
    fi
    while IFS= read -r dir; do
        if [ "$dir" != "${HOME}/.local/bin" ] && ! _venv_uv_dir_is_trusted "$dir"; then
            continue
        fi
        if [ -f "$dir/uv" ] && [ -x "$dir/uv" ]; then
            "$dir/uv" "$@"
            return
        fi
    done < <(_venv_uv_search_dirs)
    print_error "uv not found on PATH or in $(_venv_uv_search_dirs | paste -sd' ' -). Install uv into a trusted location (~/.local/bin, a Homebrew prefix, or \$PIPX_BIN_DIR), or pass the path yourself: upgrade.sh --uv <path>"
    return 127
}

#
# _venv_load_gate() - Make venv_python_usable available (Plan 00555 DBF)
#
# The single gate for "is this venv interpreter usable?" lives in
# scripts/lib/resolve_venv.sh. venv.sh has historical callers that source it
# before that library is loaded, so load it lazily from this file's own
# location. Returns 1 when the library is not on disk: the callers then treat
# the interpreter as NOT usable (fail closed) rather than trusting the exec bit.
#
_venv_load_gate() {
    if declare -F venv_python_usable > /dev/null; then
        return 0
    fi
    local lib="${BASH_SOURCE[0]%/*}"
    lib="${lib%/install}/lib/resolve_venv.sh"
    [ -f "$lib" ] || return 1
    # The library path is computed at runtime, so shellcheck cannot follow this
    # source (it is built from this script's own location).
    # shellcheck disable=SC1090
    source "$lib"
}

#
# verify_venv() - Verify venv exists and can import daemon package
#
# Args:
#   $1 - venv_python: Path to venv Python binary
#   $2 - daemon_dir: Path to daemon installation directory (for import test)
#
# Returns:
#   Exit code 0 if venv is valid, 1 if invalid
#
verify_venv() {
    local venv_python="$1"
    local daemon_dir="$2"

    if [ -z "$venv_python" ]; then
        print_error "verify_venv: venv_python parameter required"
        return 1
    fi

    # Exists, executable, runs, and runs the Python its pyvenv.cfg records
    if ! _venv_load_gate; then
        print_error "Cannot judge the venv: scripts/lib/resolve_venv.sh is missing"
        return 1
    fi
    if ! venv_python_usable "$venv_python"; then
        print_error "Virtual environment Python is not usable: $venv_python"
        [ -z "${_RV_PROBE_OUTPUT:-}" ] || print_error "  ${_RV_PROBE_OUTPUT}"
        return 1
    fi

    print_verbose "Venv Python executable: $venv_python"

    # If daemon_dir provided, test import
    if [ -n "$daemon_dir" ] && [ -d "$daemon_dir" ]; then
        print_verbose "Testing daemon package import..."

        local import_test
        import_test=$("$venv_python" -c "
import sys
from pathlib import Path

# Add src to path
daemon_dir = Path(sys.argv[1])
sys.path.insert(0, str(daemon_dir / 'src'))

try:
    import claude_code_hooks_daemon
    print('OK')
except ImportError as e:
    print(f'IMPORT_ERROR: {e}')
" "$daemon_dir" 2>&1) || import_test="${import_test:-Python ended without a message}"

        if [[ "$import_test" == "OK" ]]; then
            print_verbose "Daemon package imports successfully"
        else
            print_error "Daemon package import test failed: $import_test"
            print_error "Virtual environment may be missing dependencies"
            return 1
        fi
    fi

    print_success "Virtual environment verified"
    return 0
}

# Version stamp file name — lives inside the venv directory
VENV_VERSION_STAMP=".daemon-version"

#
# stamp_venv_version() - Write daemon version into venv directory
#
# Called after successful venv creation to record which daemon version
# the venv was built for. Enables stale-venv detection on upgrade.
#
# Args:
#   $1 - venv_path: Path to venv directory (e.g., .../untracked/venv)
#   $2 - version: Version string to stamp (e.g., v3.1.0)
#
# Returns:
#   Exit code 0 on success, 1 on failure
#
stamp_venv_version() {
    local venv_path="$1"
    local version="$2"

    if [ -z "$venv_path" ] || [ -z "$version" ]; then
        print_error "stamp_venv_version: venv_path and version required"
        return 1
    fi

    if [ ! -d "$venv_path" ]; then
        print_error "stamp_venv_version: venv directory does not exist: $venv_path"
        return 1
    fi

    # Explicit check: callers run this inside `||` lists, where `set -e` does not
    # stop on a failed redirect and the function would report success.
    if ! echo "$version" > "$venv_path/$VENV_VERSION_STAMP"; then
        print_error "stamp_venv_version: cannot write $venv_path/$VENV_VERSION_STAMP"
        return 1
    fi
    print_verbose "Stamped venv with version: $version"
    return 0
}

#
# get_venv_version() - Read daemon version from venv stamp
#
# Args:
#   $1 - venv_path: Path to venv directory
#
# Returns:
#   Prints version string to stdout (empty string if no stamp)
#   Exit code 0 always
#
get_venv_version() {
    local venv_path="$1"
    local stamp_file="$venv_path/$VENV_VERSION_STAMP"

    if [ -f "$stamp_file" ]; then
        cat "$stamp_file"
    else
        echo ""
    fi
}

#
# venv_version_matches() - Check if venv was built for the target version
#
# Args:
#   $1 - venv_path: Path to venv directory
#   $2 - target_version: Expected version string
#
# Returns:
#   Exit code 0 if versions match
#   Exit code 1 if mismatch or no stamp
#
venv_version_matches() {
    local venv_path="$1"
    local target_version="$2"

    if [ -z "$venv_path" ] || [ -z "$target_version" ]; then
        return 1
    fi

    local current_version
    current_version=$(get_venv_version "$venv_path")

    if [ -z "$current_version" ]; then
        print_verbose "No venv version stamp found (pre-stamp install)"
        return 1
    fi

    if [ "$current_version" = "$target_version" ]; then
        print_verbose "Venv version matches: $current_version"
        return 0
    else
        print_info "Venv version mismatch: have $current_version, need $target_version"
        return 1
    fi
}

# paths.py check-venv-fresh's exit for a venv proven built for another source
# (paths.CHECK_VENV_FRESH_EXIT_STALE).
VENV_LOCK_HASH_STALE_RC=3

#
# venv_lock_hash_matches() - Check if the venv's metadata lock_hash is current
#
# Plan 00100 Task 3.7: downgrade safety. The authoritative freshness signal
# is the `lock_hash` inside `.daemon-metadata.json`, not the legacy
# `.daemon-version` SemVer stamp. When dependencies are unchanged, a daemon
# upgrade or downgrade must reuse the existing venv.
#
# Shells out to the Python SSOT (paths.py check-venv-fresh) using the host
# python3 — stdlib-only, no venv required (by design, paths.py avoids Pydantic).
#
# Args:
#   $1 - daemon_dir: Path to daemon installation directory
#   $2 - venv_path: Path to venv directory to check
#
# Returns:
#   Exit code 0 if metadata lock_hash matches current project state
#   Exit code $VENV_LOCK_HASH_STALE_RC if readable metadata names another lock
#   Exit code 1 otherwise (missing metadata, no pyproject)
#
# Stderr from the Python SSOT is routed to print_verbose-level logging
# so diagnostic details remain visible when the daemon is started with
# HOOKS_DAEMON_VERBOSE_INSTALL=1. Stdout is discarded — the only interesting
# signal is the exit code.
#
venv_lock_hash_matches() {
    local daemon_dir="$1"
    local venv_path="$2"

    if [ -z "$daemon_dir" ] || [ -z "$venv_path" ]; then
        return 1
    fi

    # Plan 00104 Task 5.8: source the canonical library (scripts/lib/
    # resolve_venv.sh) so the "real venvs ship both bin/python and
    # bin/python3, fakes ship only one" rule lives in ONE place. Falls
    # back to in-place bin/python pick if the lib cannot be sourced —
    # venv.sh has historical callers (worktree setup, install_version)
    # that may run before the lib is on disk.
    #
    # Plan 00103 Decision 3 Rule A: do NOT probe the host for a generic
    # `python3` here. The caller has already guarded `[ -d "$venv_path" ]`
    # so the venv directory exists; use its own interpreter. If neither
    # bin/python nor bin/python3 is executable the venv is broken —
    # return 1 to force a rebuild rather than silently masquerading as fresh.
    #
    # BASH_SOURCE[0] inside a function points to the file the function
    # was defined in — venv.sh — regardless of whether INSTALL_LIB_DIR
    # is still set or has been clobbered by a sourcing caller.
    local _vlhm_install_dir
    _vlhm_install_dir="$(dirname "${BASH_SOURCE[0]}")"
    local venv_python=""
    local _vlhm_lib="${_vlhm_install_dir%/install}/lib/resolve_venv.sh"
    if [ -f "$_vlhm_lib" ]; then
        # The library path is computed at runtime, so shellcheck cannot follow this
        # source (it is built from this script's own location).
        # shellcheck disable=SC1090
        source "$_vlhm_lib"
        venv_python="$(resolve_venv_python_in_venv "$venv_path")" || venv_python=""
    fi
    # No gated interpreter (library missing, no interpreter, or one that fails
    # venv_python_usable) means the venv is broken: rebuild it.
    if [ -z "$venv_python" ]; then
        return 1
    fi

    # paths.py is invoked as a direct script (NOT `python -m ...`) so the
    # package __init__.py — which pulls Pydantic — is bypassed. Stays stdlib
    # only, so it loads even if the venv is mid-rebuild.
    local paths_script="$daemon_dir/src/claude_code_hooks_daemon/daemon/paths.py"
    if [ ! -f "$paths_script" ]; then
        return 1
    fi

    local stderr_capture
    stderr_capture="$(
        "$venv_python" "$paths_script" check-venv-fresh \
            --venv-path "$venv_path" \
            --daemon-dir "$daemon_dir" \
            2>&1 > /dev/null
    )"
    local rc=$?

    if [ -n "$stderr_capture" ]; then
        print_verbose "check-venv-fresh: $stderr_capture"
    fi
    return $rc
}

# ============================================================
# Venv build lock (Plan 00100 Phase 4)
# ============================================================
#
# Two daemons starting at once both reach ensure_venv's slow path, and each
# `rm -rf`s and `uv sync`s the SAME directory; the second's rm lands while
# the first's sync is mid-copy. The slow path therefore runs under a lock
# beside the venvs: {daemon_dir}/untracked/.venv-bootstrap.lock. The second
# starter waits for the first (bounded), then re-checks freshness under the
# lock and reuses the finished venv instead of rebuilding.
#
# Backend: `flock` by default -- Task 4.0's spike showed flock(2) excludes
# across processes sharing a Podman bind mount. Where flock is not installed,
# the "mkdir" backend stands in: a lock FILE (.venv-bootstrap.lock.d, holding
# the holder's pid) created exclusively by bash's noclobber redirect
# (O_CREAT|O_EXCL), with a stale-age check. The backend keeps its old name, but
# it no longer runs the external `mkdir`, whose exit status cannot be trusted
# to mean "created by me" (the uutils mkdir on Ubuntu 25.10+, Plan 00474
# N568). A DIRECTORY at that path, left by an older version (pid inside), is
# honoured as a held lock and reclaimed by age like any other.
# HOOKS_DAEMON_VENV_LOCK_BACKEND=flock|mkdir forces one, so an operator whose
# mount misbehaves under flock has a way out without editing this file.
#
# The fast path (venv present and fresh) never touches the lock: a starter
# with nothing to build must not queue behind one that has.
#
# Tunables (seconds):
#   HOOKS_DAEMON_VENV_LOCK_TIMEOUT            wait bound before giving up  (120)
#   HOOKS_DAEMON_VENV_LOCK_STALE_SECONDS      mkdir lock age presumed dead (600)
#   HOOKS_DAEMON_VENV_LOCK_HEARTBEAT_SECONDS  how often a live mkdir holder
#                                             refreshes its lock's age      (60)
#   HOOKS_DAEMON_VENV_BUILD_TIMEOUT           bound on a DETACHED build     (900)
#
# A mkdir lock's staleness is judged by age alone: a pid cannot be checked
# across the host and container views that share this directory. So every
# mkdir holder runs a heartbeat that keeps the lock's age below the stale
# threshold for as long as the holder lives (Plan 00456 review I2). The age is
# measured against a probe touched beside the lock, not against this reader's
# clock (_venv_fs_age).
#
VENV_LOCK_FILE_NAME=".venv-bootstrap.lock"
VENV_LOCK_TIMEOUT_DEFAULT=120
VENV_LOCK_STALE_SECONDS_DEFAULT=600
VENV_LOCK_HEARTBEAT_SECONDS_DEFAULT=60

# The record a DETACHED build (scripts/venv_bootstrap.sh) keeps while it holds
# the lock: key=value lines log=, started= (epoch), bound= (seconds) and, once
# the child runs, pid=. A waiter behind that build waits out the build's own
# bound rather than the generic lock bound (Plan 00456 review I4).
VENV_BUILD_RECORD_NAME=".venv-bootstrap.current"
# How the LAST build of one view ended, whichever path ran it: result=,
# finished_at=, exit=, log= (venv_write_build_result). One file PER VIEW, keyed
# by the venv fingerprint exactly as the build log is (venv_build_result_path),
# so two views of one checkout never overwrite each other's record.
VENV_BUILD_RESULT_GLOB=".venv-bootstrap-*.result"
# Set by _venv_write_holder_record: the daemon dir whose record this process wrote.
_VENV_HOLDER_RECORD_DIR=""
VENV_BUILD_TIMEOUT_DEFAULT=900
# After the bound, the build is sent TERM; this long later, KILL.
VENV_BUILD_KILL_GRACE_SECONDS=30

# try_acquire_venv_lock's "another process holds it" status (EX_TEMPFAIL):
# distinct from 1, which means the lock could not be taken at all.
VENV_LOCK_HELD=75

# Set by acquire_venv_lock / try_acquire_venv_lock / adopt_venv_lock,
# consumed by release_venv_lock.
_VENV_LOCK_BACKEND=""
_VENV_LOCK_FD=""
_VENV_LOCK_DIR=""
_VENV_LOCK_HEARTBEAT_PID=""
_VENV_LOCK_HEARTBEAT_PARENT=""
# Set by venv_heartbeat_start.
VENV_HEARTBEAT_PID=""
VENV_HEARTBEAT_PARENT=""

#
# venv_bootstrap_switched_off_by() - Which setting switches venv bootstrap off.
#
# Echoes "HOOKS_DAEMON_SKIP_VENV_BOOTSTRAP=1" or "CI=true" and returns 0 when
# one does (CI environments stub venvs out of band); returns 1 otherwise. The
# one definition ensure_venv and the bootstrap driver both consult.
#
venv_bootstrap_switched_off_by() {
    if [ "${HOOKS_DAEMON_SKIP_VENV_BOOTSTRAP:-0}" = "1" ]; then
        echo "HOOKS_DAEMON_SKIP_VENV_BOOTSTRAP=1"
        return 0
    fi
    if [ "${CI:-}" = "true" ]; then
        echo "CI=true"
        return 0
    fi
    return 1
}

#
# venv_build_timeout() - A detached build's bound in seconds, validated.
#
venv_build_timeout() {
    local bound="${HOOKS_DAEMON_VENV_BUILD_TIMEOUT:-$VENV_BUILD_TIMEOUT_DEFAULT}"
    if [[ ! "$bound" =~ ^[1-9][0-9]*$ ]]; then
        print_warning "venv bootstrap: HOOKS_DAEMON_VENV_BUILD_TIMEOUT must be a positive number of seconds, got '$bound'; using $VENV_BUILD_TIMEOUT_DEFAULT"
        bound="$VENV_BUILD_TIMEOUT_DEFAULT"
    fi
    echo "$bound"
}

#
# venv_build_record_field() - One key of a detached build's record.
#
# Args: $1 daemon_dir, $2 key. Echoes the value; returns 1 if the record or
# the key is absent.
#
venv_build_record_field() {
    _venv_kv_field "$1/untracked/$VENV_BUILD_RECORD_NAME" "$2"
}

#
# _venv_kv_field() - One key of a key=value state file. Returns 1 if absent.
#
_venv_kv_field() {
    local record="$1" wanted="$2" key value
    [ -f "$record" ] || return 1
    while IFS='=' read -r key value; do
        if [ "$key" = "$wanted" ]; then
            echo "$value"
            return 0
        fi
    done < "$record"
    return 1
}

#
# venv_build_result_path() - The result record of the build of this fingerprint.
#
# Args: $1 daemon_dir, $2 fingerprint. Beside the build log of the same key.
#
venv_build_result_path() {
    echo "$1/untracked/.venv-bootstrap-$2.result"
}

#
# venv_latest_build_result() - The newest result record of any view.
#
# Args: $1 daemon_dir. Echoes the path; returns 1 when no build recorded one.
# The readers that run without a venv cannot tell which view they are, so they
# show the newest record; its log= names the fingerprint.
#
venv_latest_build_result() {
    local candidate newest=""
    for candidate in "$1/untracked"/$VENV_BUILD_RESULT_GLOB; do
        [ -f "$candidate" ] || continue
        if [ -z "$newest" ] || [ "$candidate" -nt "$newest" ]; then
            newest="$candidate"
        fi
    done
    [ -n "$newest" ] || return 1
    echo "$newest"
}

#
# venv_build_result_field() - One key of the newest build result record.
#
venv_build_result_field() {
    local record
    record="$(venv_latest_build_result "$1")" || return 1
    _venv_kv_field "$record" "$2"
}

#
# venv_build_log_path() - The log a build for this fingerprint writes.
#
venv_build_log_path() {
    echo "$1/untracked/.venv-bootstrap-$2.log"
}

#
# _venv_write_kv_file() - Write key=value lines to a path atomically.
#
# Args: $1 path, then the lines. A failed write leaves the old file in place.
#
_venv_write_kv_file() {
    local path="$1"
    shift
    local tmp="$path.tmp.$$"
    printf '%s\n' "$@" > "$tmp" && mv -f "$tmp" "$path"
}

#
# venv_write_build_result() - Record how the last build ended.
#
# Args: $1 daemon_dir, $2 fingerprint, $3 result (succeeded|failed|timed-out),
# $4 exit code, $5 log path. One file per fingerprint (view), for every build
# path; a reader that knows nothing of the fingerprint (the stop hook, `status`)
# takes the newest (venv_latest_build_result). The timestamp is the portable UTC
# one; with no time source the record is not written and the reason is
# reported, never a record with an empty time.
#
venv_write_build_result() {
    local daemon_dir="$1" fingerprint="$2" result="$3" exit_code="$4" log="$5" finished_at
    if ! command -v _hp_timestamp > /dev/null; then
        local _vwbr_lib
        _vwbr_lib="$(dirname "${BASH_SOURCE[0]}")"
        _vwbr_lib="${_vwbr_lib%/install}/lib/portable_time.sh"
        [ -f "$_vwbr_lib" ] || { print_error "venv build result: $_vwbr_lib is missing; no result recorded"; return 1; }
        # The path is built from this script's own location at runtime.
        # shellcheck disable=SC1090  # path is computed at runtime from BASH_SOURCE
        source "$_vwbr_lib"
    fi
    if ! finished_at="$(_hp_timestamp '%Y-%m-%dT%H:%M:%SZ' --utc)"; then
        print_error "venv build result: cannot determine the current time; no result recorded"
        return 1
    fi
    _venv_write_kv_file "$(venv_build_result_path "$daemon_dir" "$fingerprint")" \
        "result=$result" "finished_at=$finished_at" "exit=$exit_code" "log=$log" || return 1
    # The named log must exist and end with the verdict, even for a path whose
    # output goes to the caller's terminal (an upgrade).
    printf 'venv build result: %s (exit %s) at %s\n' "$result" "$exit_code" "$finished_at" >> "$log"
}

#
# venv_record_build_outcome() - venv_write_build_result for a plain exit code.
#
# Args: $1 daemon_dir, $2 fingerprint, $3 exit code (0 = succeeded), $4 log
# path. The record is a diagnostic: when it cannot be written the writer has
# said why, and the build's own verdict stands.
#
venv_record_build_outcome() {
    local result="succeeded"
    [ "$3" -eq 0 ] || result="failed"
    if ! venv_write_build_result "$1" "$2" "$result" "$3" "$4"; then
        print_warning "venv build: the last-result record was not written"
    fi
    return 0
}

#
# _venv_write_holder_record() - Say who holds the lock now (acquire_venv_lock).
#
# The record a detached build keeps, in the same format, for every other
# holder: holder= (VENV_HOLDER_KIND, default ensure_venv), pid=, started=
# (epoch) and log= when VENV_HOLDER_LOG names one. No bound= is written, so a
# waiter behind it keeps the generic wait bound. A failure to write is a
# warning only: the lock itself is held and the build must not be refused for
# want of a diagnostic.
#
_venv_write_holder_record() {
    local daemon_dir="$1" started=""
    if command -v _hp_epoch_seconds > /dev/null; then
        started="$(_hp_epoch_seconds)" || started=""
    fi
    local -a lines=("holder=${VENV_HOLDER_KIND:-ensure_venv}" "pid=$$")
    [[ "$started" =~ ^[0-9]+$ ]] && lines+=("started=$started")
    [ -n "${VENV_HOLDER_LOG:-}" ] && lines+=("log=$VENV_HOLDER_LOG")
    _venv_write_kv_file "$daemon_dir/untracked/$VENV_BUILD_RECORD_NAME" "${lines[@]}" \
        || print_warning "venv lock: could not write the holder record under $daemon_dir/untracked"
    _VENV_HOLDER_RECORD_DIR="$daemon_dir"
    return 0
}

#
# _venv_clear_holder_record() - Remove the record this process wrote, if still ours.
#
_venv_clear_holder_record() {
    [ -n "$_VENV_HOLDER_RECORD_DIR" ] || return 0
    local pid
    if pid="$(venv_build_record_field "$_VENV_HOLDER_RECORD_DIR" pid)" && [ "$pid" = "$$" ]; then
        rm -f "$_VENV_HOLDER_RECORD_DIR/untracked/$VENV_BUILD_RECORD_NAME"
    fi
    _VENV_HOLDER_RECORD_DIR=""
}

#
# _venv_detached_build_wait() - How long a detached build may still hold the lock.
#
# Echoes the seconds left in the recorded build's bound (plus the KILL grace)
# and returns 0 while that is positive; returns 1 when no detached build is
# recorded or its bound has passed. Only consulted once the lock is known to
# be held.
#
_venv_detached_build_wait() {
    local daemon_dir="$1" started bound remaining now
    started="$(venv_build_record_field "$daemon_dir" started)" || return 1
    bound="$(venv_build_record_field "$daemon_dir" bound)" || return 1
    [[ "$started" =~ ^[0-9]+$ ]] && [[ "$bound" =~ ^[0-9]+$ ]] || return 1
    # Plan 00466 N30: `date +%s` is looked up on PATH; lazily source the
    # portable epoch-second helper (mirrors venv_lock_hash_matches's own
    # lazy load of resolve_venv.sh above, for the same reason -- venv.sh has
    # historical callers that may run before scripts/lib/ exists). An
    # unknown "now" returns 1, exactly like an unrecorded/malformed record
    # above -- the caller (_venv_lock_wait_bound) already treats that as
    # "fall back to the generic wait bound", so this never needs to guess.
    if ! command -v _hp_epoch_seconds > /dev/null; then
        local _vdbw_install_dir _vdbw_lib
        _vdbw_install_dir="$(dirname "${BASH_SOURCE[0]}")"
        _vdbw_lib="${_vdbw_install_dir%/install}/lib/portable_time.sh"
        [ -f "$_vdbw_lib" ] || return 1
        # The library path is computed at runtime, so shellcheck cannot follow this
        # source (it is built from this script's own location).
        # shellcheck disable=SC1090
        source "$_vdbw_lib"
    fi
    now="$(_hp_epoch_seconds)" || return 1
    remaining=$((started + bound + VENV_BUILD_KILL_GRACE_SECONDS - now))
    [ "$remaining" -gt 0 ] || return 1
    echo "$remaining"
}

#
# _venv_lock_wait_bound() - The wait bound for a lock found held.
#
# The generic bound, or the recorded detached build's remaining bound when
# that is longer, announced. Args: $1 daemon_dir, $2 generic bound.
#
_venv_lock_wait_bound() {
    local daemon_dir="$1" bound="$2" build_wait
    if build_wait="$(_venv_detached_build_wait "$daemon_dir")" && [ "$build_wait" -gt "$bound" ]; then
        local log
        log="$(venv_build_record_field "$daemon_dir" log)" || log="(not recorded)"
        print_info "ensure_venv: a background venv build holds the lock (log: $log) — waiting up to ${build_wait}s, its own bound"
        bound="$build_wait"
    fi
    echo "$bound"
}

#
# venv_heartbeat_seconds() - The heartbeat interval in seconds, validated.
#
venv_heartbeat_seconds() {
    local interval="${HOOKS_DAEMON_VENV_LOCK_HEARTBEAT_SECONDS:-$VENV_LOCK_HEARTBEAT_SECONDS_DEFAULT}"
    if [[ ! "$interval" =~ ^[1-9][0-9]*$ ]]; then
        print_warning "ensure_venv: HOOKS_DAEMON_VENV_LOCK_HEARTBEAT_SECONDS must be a positive number of seconds, got '$interval'; using $VENV_LOCK_HEARTBEAT_SECONDS_DEFAULT"
        interval="$VENV_LOCK_HEARTBEAT_SECONDS_DEFAULT"
    fi
    echo "$interval"
}

#
# venv_heartbeat_start() - Keep a path's mtime fresh while this process lives.
#
# Touches $1 every venv_heartbeat_seconds until this process exits or $1 goes,
# and sets VENV_HEARTBEAT_PID for venv_heartbeat_stop (a global, not stdout: a
# command substitution would make the heartbeat a child this shell cannot
# wait for). It writes nothing to
# the caller's streams (a command substitution capturing the caller must not
# wait on it); its stderr goes to $2. Its sleep runs as a waited-on job, so a
# stop signal reaches the loop at once and the loop takes the sleep with it:
# no orphaned sleep outlives a stop.
#
venv_heartbeat_start() {
    local path="$1" errors="$2" owner="$$" interval
    interval="$(venv_heartbeat_seconds)"
    (
        _hb_sleep=""
        # A sleep that already ended leaves kill nothing to do; its complaint
        # is the only output, and it is not an error here.
        trap '_hb_out="$(kill "$_hb_sleep" 2>&1)"; exit 0' TERM
        # kill -0's own complaint, once the owner is gone, is the loop's exit.
        while _hb_probe="$(kill -0 "$owner" 2>&1)" && [ -e "$path" ]; do
            touch "$path"
            sleep "$interval" &
            _hb_sleep="$!"
            wait "$_hb_sleep"
        done
    ) < /dev/null > /dev/null 2>> "$errors" &
    VENV_HEARTBEAT_PID="$!"
    # Recorded while the heartbeat is certainly unreaped, for venv_heartbeat_stop.
    # A heartbeat that already ended (its path was gone) has no parent to record.
    if ! VENV_HEARTBEAT_PARENT="$(_venv_parent_of "$VENV_HEARTBEAT_PID")"; then
        VENV_HEARTBEAT_PARENT=""
    fi
}

#
# _venv_parent_of() - Echo $1's parent pid; fail when $1 is gone.
#
# The twin of resolve_venv.sh's _rv_parent_of: each library must stand alone,
# and tests/integration/test_venv_heartbeat_signal_target.py holds the two to
# the same answer. Builtins over /proc where it exists; `ps` elsewhere (macOS).
#
_venv_parent_of() {
    local stat rest parent
    local -a fields
    if [ -d /proc/self ]; then
        [ -r "/proc/$1/stat" ] || return 1
        read -r stat < "/proc/$1/stat" || return 1
        # comm sits in parentheses and may hold spaces; ppid follows state.
        rest="${stat##*) }"
        read -r -a fields <<< "$rest"
        parent="${fields[1]:-}"
    else
        parent="$(ps -o ppid= -p "$1")" || return 1
        parent="${parent// /}"
    fi
    [ -n "$parent" ] || return 1
    printf '%s\n' "$parent"
}

#
# venv_heartbeat_stop() - Stop a heartbeat venv_heartbeat_start returned, and wait for it.
#
# Args: $1 its pid, $2 the parent venv_heartbeat_start recorded for it.
#
# The heartbeat ends on its own once its path is gone, and its pid is then free
# for any process to reuse, minutes before this runs. So it is signalled only
# while that pid still has the parent recorded at start (Plan 00466 N59).
#
venv_heartbeat_stop() {
    local pid="$1" parent="${2:-}" out rc=0
    [ -n "$pid" ] || return 0
    if [ -z "$parent" ] || [ "$(_venv_parent_of "$pid")" != "$parent" ]; then
        print_verbose "heartbeat $pid had already stopped"
        return 0
    fi
    if ! out="$(kill "$pid" 2>&1)"; then
        print_verbose "heartbeat $pid had already stopped: $out"
        return 0
    fi
    # Reaped here, so its sleep is gone by the time this returns.
    wait "$pid" || rc=$?
    print_verbose "heartbeat $pid stopped (status $rc)"
}

#
# _venv_lock_start_heartbeat() - Keep a mkdir lock fresh while this process holds it.
#
# Only for a holder that KEEPS the lock (acquire_venv_lock, adopt_venv_lock):
# a try-then-release caller such as the hook path never runs one. Its errors
# go beside the lock file; release_venv_lock removes them with it.
#
_venv_lock_start_heartbeat() {
    local lock_dir="$1"
    venv_heartbeat_start "$lock_dir" "$lock_dir.heartbeat.log"
    _VENV_LOCK_HEARTBEAT_PID="$VENV_HEARTBEAT_PID"
    _VENV_LOCK_HEARTBEAT_PARENT="$VENV_HEARTBEAT_PARENT"
}

#
# _venv_lock_stop_heartbeat() - Stop this process's lock heartbeat, if it runs one.
#
_venv_lock_stop_heartbeat() {
    venv_heartbeat_stop "$_VENV_LOCK_HEARTBEAT_PID" "$_VENV_LOCK_HEARTBEAT_PARENT"
    _VENV_LOCK_HEARTBEAT_PID=""
    _VENV_LOCK_HEARTBEAT_PARENT=""
}

#
# _venv_lock_backend() - Echo the lock backend to use: "flock" or "mkdir".
#
# Returns 1 (with an error) on an unrecognised HOOKS_DAEMON_VENV_LOCK_BACKEND.
#
_venv_lock_backend() {
    local backend="${HOOKS_DAEMON_VENV_LOCK_BACKEND:-}"
    if [ -z "$backend" ]; then
        if command -v flock > /dev/null; then
            backend="flock"
        else
            backend="mkdir"
        fi
    fi
    case "$backend" in
        flock | mkdir)
            echo "$backend"
            return 0
            ;;
        *)
            print_error "ensure_venv: HOOKS_DAEMON_VENV_LOCK_BACKEND must be 'flock' or 'mkdir', got '$backend'"
            return 1
            ;;
    esac
}

#
# _venv_lock_dir_mtime() - Epoch mtime of a path (GNU stat, then BSD stat).
#
_venv_lock_dir_mtime() {
    local path="$1" mtime
    if mtime="$(stat -c %Y "$path" 2>&1)" && [[ "$mtime" =~ ^[0-9]+$ ]]; then
        echo "$mtime"
        return 0
    fi
    if mtime="$(stat -f %m "$path" 2>&1)" && [[ "$mtime" =~ ^[0-9]+$ ]]; then
        echo "$mtime"
        return 0
    fi
    return 1
}

#
# _venv_fs_age() - Seconds since a path's mtime, measured by the filesystem's clock.
#
# Touches a probe file beside the path and subtracts the path's mtime from the
# probe's, so this reader's own clock is never used. A host and a container or
# VM that share the directory can run clocks minutes apart (a Docker Desktop VM
# after the host sleeps). Reading `date` against a stamp the other side wrote
# would then show a live holder as stale (final review N9). On a share whose
# server applies the timestamps, both stamps come from the server's clock.
#
# Args: $1 path. Echoes the age; returns 1 if it cannot be measured.
#
_venv_fs_age() {
    local path="$1" probe now stamp
    probe="$(dirname "$path")/.venv-bootstrap.clock-probe.$$"
    touch "$probe" || return 1
    if ! now="$(_venv_lock_dir_mtime "$probe")"; then
        rm -f "$probe"
        return 1
    fi
    rm -f "$probe"
    stamp="$(_venv_lock_dir_mtime "$path")" || return 1
    echo $((now - stamp))
}

#
# _venv_mkdir_lock_is_stale() - Has a mkdir lock outlived its holder?
#
# Args: $1 lock_dir. Echoes the lock's age in seconds and returns 0 when it is
# at least HOOKS_DAEMON_VENV_LOCK_STALE_SECONDS old; returns 1 otherwise,
# including when the age cannot be measured.
#
_venv_mkdir_lock_is_stale() {
    local lock_dir="$1" age
    local stale="${HOOKS_DAEMON_VENV_LOCK_STALE_SECONDS:-$VENV_LOCK_STALE_SECONDS_DEFAULT}"
    age="$(_venv_fs_age "$lock_dir")" || return 1
    [ "$age" -ge "$stale" ] || return 1
    echo "$age"
}

#
# _venv_lock_try_once() - One attempt at the lock; never waits.
#
# Requires _VENV_LOCK_BACKEND to be set. A stale mkdir lock is reclaimed
# (announced) before the attempt.
#
# Returns 0 holding the lock, $VENV_LOCK_HELD if another process holds it,
# 1 with a message if the lock cannot be created at all.
#
_venv_lock_try_once() {
    local daemon_dir="$1"
    local lock_file="$daemon_dir/untracked/$VENV_LOCK_FILE_NAME"
    mkdir -p "$daemon_dir/untracked"

    if [ "$_VENV_LOCK_BACKEND" = "flock" ]; then
        exec {_VENV_LOCK_FD}>"$lock_file"
        if flock -n "$_VENV_LOCK_FD"; then
            return 0
        fi
        exec {_VENV_LOCK_FD}>&-
        _VENV_LOCK_FD=""
        return "$VENV_LOCK_HELD"
    fi

    local lock_dir="$lock_file.d" create_err age
    if [ -e "$lock_dir" ] && age="$(_venv_mkdir_lock_is_stale "$lock_dir")"; then
        print_warning "ensure_venv: removing stale venv lock $lock_dir (${age}s old, its holder is presumed dead)"
        rm -rf "$lock_dir" "$lock_dir.heartbeat.log"
    fi
    # Exclusive create (noclobber is O_CREAT|O_EXCL), scoped to the subshell.
    if create_err="$( (set -C && echo "$$" > "$lock_dir") 2>&1)"; then
        _VENV_LOCK_DIR="$lock_dir"
        return 0
    fi
    if [ ! -e "$lock_dir" ]; then
        print_error "ensure_venv: cannot create venv lock $lock_dir: $create_err"
        return 1
    fi
    return "$VENV_LOCK_HELD"
}

#
# try_acquire_venv_lock() - Take the venv build lock only if it is free now.
#
# For callers that must not queue behind a build in progress (the hook path,
# Plan 00456): a held lock means a build is already running.
#
# Args:
#   $1 - daemon_dir
#
# Returns 0 holding the lock, $VENV_LOCK_HELD (75) if another process holds
# it, 1 with a message on any other failure. Pair a 0 with release_venv_lock
# (or hand it to a child with venv_lock_handoff_spec + forget_venv_lock).
#
try_acquire_venv_lock() {
    local daemon_dir="$1"
    if [ -z "$daemon_dir" ]; then
        print_error "try_acquire_venv_lock: daemon_dir required"
        return 1
    fi
    _VENV_LOCK_BACKEND="$(_venv_lock_backend)" || return 1
    local rc=0
    _venv_lock_try_once "$daemon_dir" || rc=$?
    if [ "$rc" -ne 0 ]; then
        _VENV_LOCK_BACKEND=""
    fi
    return "$rc"
}

#
# venv_lock_is_held() - Is another process holding the venv build lock?
#
# Read-only: never creates the lock file or untracked/, so a caller that ends
# up changing nothing leaves nothing behind. A stale mkdir lock counts as free
# (the next acquire reclaims it).
#
# Returns 0 if held, 1 if free, absent, or the backend is unusable (the
# acquire that follows reports that error properly).
#
venv_lock_is_held() {
    local daemon_dir="$1" backend
    local lock_file="$daemon_dir/untracked/$VENV_LOCK_FILE_NAME"
    backend="$(_venv_lock_backend)" || return 1

    if [ "$backend" = "flock" ]; then
        [ -f "$lock_file" ] || return 1
        local probe_fd held=0
        exec {probe_fd}<"$lock_file"
        if ! flock -n "$probe_fd"; then
            held=1
        fi
        exec {probe_fd}<&-
        [ "$held" = 1 ]
        return
    fi

    [ -e "$lock_file.d" ] || return 1
    local stale_age
    if stale_age="$(_venv_mkdir_lock_is_stale "$lock_file.d")"; then
        print_verbose "venv_lock_is_held: $lock_file.d is ${stale_age}s old, so its holder is presumed dead"
        return 1
    fi
    return 0
}

#
# venv_lock_handoff_spec() - Describe the lock held here so a child can adopt it.
#
# Echoes "flock:<fd>" or "mkdir:<dir>". The child is started with the spec in
# HOOKS_DAEMON_VENV_LOCK_INHERITED and inherits the flock descriptor (or owns
# the mkdir-backend lock file); this process then calls forget_venv_lock. The lock is
# never free in between, so no other starter can slip in.
#
venv_lock_handoff_spec() {
    if [ "$_VENV_LOCK_BACKEND" = "flock" ] && [ -n "$_VENV_LOCK_FD" ]; then
        echo "flock:$_VENV_LOCK_FD"
        return 0
    fi
    if [ "$_VENV_LOCK_BACKEND" = "mkdir" ] && [ -n "$_VENV_LOCK_DIR" ]; then
        echo "mkdir:$_VENV_LOCK_DIR"
        return 0
    fi
    print_error "venv_lock_handoff_spec: this process does not hold the venv lock"
    return 1
}

#
# forget_venv_lock() - Drop this process's claim after handing the lock off.
#
# Closes this process's copy of the flock descriptor (the child's copy keeps
# the lock) and leaves a mkdir-backend lock file in place for the child to
# remove. Returns 0.
#
forget_venv_lock() {
    if [ "$_VENV_LOCK_BACKEND" = "flock" ] && [ -n "$_VENV_LOCK_FD" ]; then
        exec {_VENV_LOCK_FD}>&-
    fi
    # The adopting child runs its own heartbeat.
    _venv_lock_stop_heartbeat
    _VENV_LOCK_FD=""
    _VENV_LOCK_DIR=""
    _VENV_LOCK_BACKEND=""
    return 0
}

#
# adopt_venv_lock() - Take ownership of a lock handed over by a parent.
#
# Reads HOOKS_DAEMON_VENV_LOCK_INHERITED (see venv_lock_handoff_spec) and
# confirms the lock really is daemon_dir's venv lock and is held through it,
# so release_venv_lock frees it. The spec is an environment variable, so it is
# never trusted to name the lock: a mkdir spec must be exactly daemon_dir's
# lock file (release removes it), and a flock descriptor must be open on
# daemon_dir's lock file where /proc can say so. The variable is then unset,
# so nothing the build runs inherits it.
#
# Args:
#   $1 - daemon_dir
#
# Returns 0 owning the lock, 1 with a message otherwise.
#
adopt_venv_lock() {
    local daemon_dir="$1"
    local spec="${HOOKS_DAEMON_VENV_LOCK_INHERITED:-}"
    local lock_file="$daemon_dir/untracked/$VENV_LOCK_FILE_NAME"
    unset HOOKS_DAEMON_VENV_LOCK_INHERITED
    if [ -z "$daemon_dir" ]; then
        print_error "adopt_venv_lock: daemon_dir required"
        return 1
    fi
    case "$spec" in
        flock:*)
            local fd="${spec#flock:}"
            if [[ ! "$fd" =~ ^[0-9]+$ ]] || ! flock -n "$fd"; then
                print_error "adopt_venv_lock: inherited descriptor '$fd' does not hold the venv lock"
                return 1
            fi
            if [ -e "/proc/$$/fd/$fd" ]; then
                local opened expected
                opened="$(readlink "/proc/$$/fd/$fd")"
                expected="$(cd -P "$daemon_dir/untracked" && pwd)/$VENV_LOCK_FILE_NAME"
                if [ "$opened" != "$expected" ]; then
                    print_error "adopt_venv_lock: inherited descriptor '$fd' is open on $opened, not $expected"
                    return 1
                fi
            fi
            _VENV_LOCK_BACKEND="flock"
            _VENV_LOCK_FD="$fd"
            ;;
        mkdir:*)
            local dir="${spec#mkdir:}"
            if [ "$dir" != "$lock_file.d" ]; then
                print_error "adopt_venv_lock: inherited lock '$dir' is not this daemon's venv lock ($lock_file.d)"
                return 1
            fi
            if [ ! -f "$dir" ]; then
                print_error "adopt_venv_lock: inherited lock file is gone: $dir"
                return 1
            fi
            echo "$$" >| "$dir"
            _VENV_LOCK_BACKEND="mkdir"
            _VENV_LOCK_DIR="$dir"
            _venv_lock_start_heartbeat "$dir"
            ;;
        *)
            print_error "adopt_venv_lock: HOOKS_DAEMON_VENV_LOCK_INHERITED is not a lock spec: '$spec'"
            return 1
            ;;
    esac
    return 0
}

#
# acquire_venv_lock() - Take the venv build lock for daemon_dir, bounded.
#
# Args:
#   $1 - daemon_dir
#
# Returns 0 holding the lock; 1 with a clear message if the wait bound
# passes or the lock cannot be created. Pair with release_venv_lock.
#
acquire_venv_lock() {
    _venv_acquire_lock_raw "$@" || return $?
    _venv_write_holder_record "$1"
}

_venv_acquire_lock_raw() {
    local daemon_dir="$1"
    local timeout="${HOOKS_DAEMON_VENV_LOCK_TIMEOUT:-$VENV_LOCK_TIMEOUT_DEFAULT}"
    local lock_file="$daemon_dir/untracked/$VENV_LOCK_FILE_NAME"

    if [ -z "$daemon_dir" ]; then
        print_error "acquire_venv_lock: daemon_dir required"
        return 1
    fi
    _VENV_LOCK_BACKEND="$(_venv_lock_backend)" || return 1

    if [ "$_VENV_LOCK_BACKEND" = "flock" ]; then
        local rc=0
        _venv_lock_try_once "$daemon_dir" || rc=$?
        if [ "$rc" -ne "$VENV_LOCK_HELD" ]; then
            return "$rc"
        fi
        timeout="$(_venv_lock_wait_bound "$daemon_dir" "$timeout")"
        print_info "ensure_venv: another process holds the venv lock ($lock_file) — waiting up to ${timeout}s for its build to finish"
        exec {_VENV_LOCK_FD}>"$lock_file"
        if flock -w "$timeout" "$_VENV_LOCK_FD"; then
            return 0
        fi
        exec {_VENV_LOCK_FD}>&-
        _VENV_LOCK_FD=""
        print_error "ensure_venv: gave up waiting for the venv lock after ${timeout}s: $lock_file"
        print_error "  Another daemon start or 'hooks-daemon repair' is still building the venv, or its holder died. Retry once it has finished."
        return 1
    fi

    local lock_dir="$lock_file.d"
    local waited=0 announced=0 rc
    while :; do
        rc=0
        _venv_lock_try_once "$daemon_dir" || rc=$?
        if [ "$rc" -eq 0 ]; then
            # Held for a build, however long it takes: keep it fresh.
            _venv_lock_start_heartbeat "$lock_dir"
            return 0
        fi
        if [ "$rc" -ne "$VENV_LOCK_HELD" ]; then
            return "$rc"
        fi
        if [ "$waited" -ge "$timeout" ]; then
            print_error "ensure_venv: gave up waiting for the venv lock after ${timeout}s: $lock_dir"
            print_error "  Another daemon start or 'hooks-daemon repair' is still building the venv. If none is running, remove that lock and retry."
            return 1
        fi
        if [ "$announced" = 0 ]; then
            timeout="$(_venv_lock_wait_bound "$daemon_dir" "$timeout")"
            print_info "ensure_venv: another process holds the venv lock ($lock_dir) — waiting up to ${timeout}s for its build to finish"
            announced=1
        fi
        sleep 1
        waited=$((waited + 1))
    done
}

#
# release_venv_lock() - Release whatever acquire_venv_lock took. Returns 0.
#
# A mkdir-backend lock is removed only while it still names this process: if
# it was reclaimed as stale meanwhile, it is someone else's lock now, and
# removing it would admit a third builder. The pid is the lock file's content
# (or, for an older version's lock directory, its pid file).
#
release_venv_lock() {
    _venv_clear_holder_record
    if [ "$_VENV_LOCK_BACKEND" = "flock" ] && [ -n "$_VENV_LOCK_FD" ]; then
        exec {_VENV_LOCK_FD}>&-
        _VENV_LOCK_FD=""
    elif [ "$_VENV_LOCK_BACKEND" = "mkdir" ] && [ -n "$_VENV_LOCK_DIR" ]; then
        _venv_lock_stop_heartbeat
        local holder=""
        if [ -f "$_VENV_LOCK_DIR" ]; then
            holder="$(cat "$_VENV_LOCK_DIR")"
        elif [ -f "$_VENV_LOCK_DIR/pid" ]; then
            holder="$(cat "$_VENV_LOCK_DIR/pid")"
        fi
        if [ "$holder" = "$$" ]; then
            rm -rf "$_VENV_LOCK_DIR" "$_VENV_LOCK_DIR.heartbeat.log"
        else
            print_warning "ensure_venv: not removing $_VENV_LOCK_DIR: it now belongs to pid '${holder:-unknown}', not this process ($$)"
        fi
        _VENV_LOCK_DIR=""
    fi
    _VENV_LOCK_BACKEND=""
    return 0
}

#
# _venv_is_fresh() - The two fast-path checks ensure_venv runs, in order.
#
# Args: $1 daemon_dir, $2 venv_path, $3 target_version. Returns 0 if the
# venv at venv_path can be reused as-is.
#
_venv_is_fresh() {
    local daemon_dir="$1" venv_path="$2" target_version="$3"
    [ -d "$venv_path" ] || return 1
    # Plan 00555 Task 2.3: a caller that has proved the venv unusable although
    # its lock hash matches (it cannot import the package) forces a rebuild.
    # Set by `venv_bootstrap.sh repair --rebuild`, in that process only.
    if [ "${_VENV_FORCE_REBUILD:-0}" = "1" ]; then
        print_info "ensure_venv: rebuild forced — not reusing $venv_path"
        return 1
    fi
    # Plan 00555 DBF: a venv the version-aware gate rejects (its pyvenv.cfg
    # records another major.minor than its interpreter now runs, or it does not
    # run at all) is never fresh, whatever its lock hash or stamp say. Reusing
    # it made the build's own success judge fail and wrote a `.failed` marker.
    # A gate that cannot be loaded fails closed: the venv is rebuilt.
    if ! _venv_load_gate || ! venv_python_usable "$venv_path/bin/python"; then
        print_info "ensure_venv: $venv_path has an unusable interpreter — not reusing it${_RV_PROBE_OUTPUT:+: ${_RV_PROBE_OUTPUT}}"
        return 1
    fi
    # Plan 00100 Task 3.7: lock_hash is authoritative. A daemon upgrade or
    # downgrade with unchanged deps (pyproject.toml + uv.lock) must reuse the
    # existing venv — the legacy `.daemon-version` SemVer stamp is advisory.
    local lock_rc=0
    venv_lock_hash_matches "$daemon_dir" "$venv_path" || lock_rc=$?
    if [ "$lock_rc" -eq 0 ]; then
        print_verbose "ensure_venv: lock_hash unchanged — reusing $venv_path"
        return 0
    fi
    # Plan 00474 N469: metadata that names another lock proves the venv lacks
    # what the dependency change added, whatever the stamp says.
    if [ "$lock_rc" -eq "$VENV_LOCK_HASH_STALE_RC" ]; then
        print_info "ensure_venv: pyproject.toml or uv.lock changed since $venv_path was built"
        return 1
    fi
    # Fallback: no usable metadata but the legacy stamp matches. Kept for
    # pre-Phase-3 venvs that predate `.daemon-metadata.json`.
    if venv_version_matches "$venv_path" "$target_version"; then
        print_verbose "ensure_venv: venv up-to-date at $venv_path (stamp match)"
        return 0
    fi
    return 1
}

# _VENV_NOT_FRESH / _VENV_RESTAMP_FAILED: _reuse_venv_if_fresh's non-reuse statuses.
_VENV_NOT_FRESH=1
_VENV_RESTAMP_FAILED=2

#
# _reuse_venv_if_fresh() - Reuse a fresh venv AND record the version now live.
#
# A reused venv keeps the stamp of the commit it was built for, so after a
# branch install moves to a newer commit with unchanged dependencies `status`
# would name the old one. Every reuse therefore rewrites the stamp; it never
# rebuilds. Args as _venv_is_fresh.
#
# Returns 0 reused and restamped, $_VENV_NOT_FRESH to build, and
# $_VENV_RESTAMP_FAILED when the venv is fresh but the stamp cannot be written
# (the caller fails, as it does when the build path's stamp fails).
#
_reuse_venv_if_fresh() {
    local venv_path="$2" target_version="$3"
    _venv_is_fresh "$@" || return "$_VENV_NOT_FRESH"
    stamp_venv_version "$venv_path" "$target_version" || return "$_VENV_RESTAMP_FAILED"
}

# _require_venv_python_bin() - fail loudly when no interpreter was passed.
#
# Args: $1 - calling function name (for the message), $2 - python_bin value.
_require_venv_python_bin() {
    if [ -z "${2:-}" ]; then
        print_error "$1: python_bin (argument 3) is required - pass the resolved interpreter (find_latest_python / HOOKS_DAEMON_PYTHON); there is no bare python3 fallback"
        return 1
    fi
    return 0
}

#
# ensure_venv() - Auto-bootstrap venv for current Python environment fingerprint
#
# Plan 00099: the entry point init.sh calls on every daemon start. Computes
# the fingerprint of the target Python, then:
#   - venv missing                  -> create + stamp
#   - venv present, stamp missing   -> recreate + stamp (lazy upgrade from pre-stamp builds)
#   - venv present, stamp mismatch  -> recreate + stamp
#   - venv present, stamp matches   -> no-op (fast path)
#
# The (re)create branches run under the venv build lock (see
# acquire_venv_lock above): concurrent starters build once and share it.
#
# Honors HOOKS_DAEMON_SKIP_VENV_BOOTSTRAP=1 and CI=true to skip entirely
# (CI environments stub venvs out of band).
#
# Args:
#   $1 - daemon_dir: Path to daemon installation directory
#   $2 - target_version: Daemon version to stamp into the venv (e.g. v3.7.0)
#   $3 - python_bin (REQUIRED): resolved Python to fingerprint and build with.
#        There is no default: an empty value fails loudly (return 1).
#
# Side effect:
#   Prints the computed venv path to stdout on success so callers can
#   capture it (e.g. `VENV_PATH="$(ensure_venv ...)"`). Log messages go
#   to stderr via print_* helpers.
#
# Returns:
#   Exit code 0 on success (including skip), 1 on failure
#
ensure_venv() {
    local daemon_dir="$1"
    local target_version="$2"
    local python_bin="${3:-}"
    _require_venv_python_bin ensure_venv "$python_bin" || return 1

    local fingerprint rc=0
    fingerprint="$(_ensure_venv_fingerprint "$daemon_dir" "$target_version" "$python_bin")" || rc=$?
    if [ "$rc" -eq "$_ENSURE_VENV_SKIPPED" ]; then
        return 0
    fi
    if [ "$rc" -ne 0 ]; then
        return 1
    fi

    local venv_path="$daemon_dir/untracked/venv-$fingerprint"

    # Fast path, lock-free: a fresh venv is reused as-is.
    local reuse_rc=0
    _reuse_venv_if_fresh "$daemon_dir" "$venv_path" "$target_version" || reuse_rc=$?
    if [ "$reuse_rc" -eq 0 ]; then
        echo "$venv_path"
        return 0
    fi
    if [ "$reuse_rc" -eq "$_VENV_RESTAMP_FAILED" ]; then
        return 1
    fi

    # Slow path: (re)create under the build lock.
    local log
    log="$(venv_build_log_path "$daemon_dir" "$fingerprint")"
    VENV_HOLDER_LOG="$log" acquire_venv_lock "$daemon_dir" || return 1
    local build_rc=0
    _ensure_venv_build "$daemon_dir" "$venv_path" "$target_version" "$python_bin" "$fingerprint" || build_rc=$?
    release_venv_lock
    venv_record_build_outcome "$daemon_dir" "$fingerprint" "$build_rc" "$log"
    return "$build_rc"
}

#
# ensure_venv_locked() - ensure_venv for a caller that already holds the lock.
#
# Same arguments, output and return codes as ensure_venv, minus the lock: the
# caller took it (try_acquire_venv_lock, acquire_venv_lock, or adopt_venv_lock
# in a detached child) and releases it. Taking it again here would block on
# the caller's own lock, since flock(2) excludes a second descriptor even
# within one process.
#
ensure_venv_locked() {
    local daemon_dir="$1"
    local target_version="$2"
    local python_bin="${3:-}"
    _require_venv_python_bin ensure_venv_locked "$python_bin" || return 1

    local fingerprint rc=0
    fingerprint="$(_ensure_venv_fingerprint "$daemon_dir" "$target_version" "$python_bin")" || rc=$?
    if [ "$rc" -eq "$_ENSURE_VENV_SKIPPED" ]; then
        return 0
    fi
    if [ "$rc" -ne 0 ]; then
        return 1
    fi

    _ensure_venv_build "$daemon_dir" "$daemon_dir/untracked/venv-$fingerprint" \
        "$target_version" "$python_bin" "$fingerprint"
}

# _ensure_venv_fingerprint's "bootstrap is switched off here" status.
_ENSURE_VENV_SKIPPED=3

#
# _ensure_venv_fingerprint() - Validate ensure_venv's arguments, echo the fingerprint.
#
# Args: $1 daemon_dir, $2 target_version, $3 python_bin.
#
# Returns 0 with the fingerprint on stdout, $_ENSURE_VENV_SKIPPED when
# HOOKS_DAEMON_SKIP_VENV_BOOTSTRAP=1 or CI=true switches bootstrap off, 1 on
# an error (already reported).
#
_ensure_venv_fingerprint() {
    local daemon_dir="$1" target_version="$2" python_bin="$3"

    if [ -z "$daemon_dir" ] || [ -z "$target_version" ]; then
        print_error "ensure_venv: daemon_dir and target_version required"
        return 1
    fi

    # CI gate: allow opt-out for CI environments that stub venvs
    local switched_off
    if switched_off="$(venv_bootstrap_switched_off_by)"; then
        print_verbose "ensure_venv: skipped ($switched_off)"
        return "$_ENSURE_VENV_SKIPPED"
    fi

    # Compute fingerprint via the SSOT helper. Must be sourced by the caller.
    if ! declare -F python_venv_fingerprint > /dev/null; then
        print_error "ensure_venv: python_venv_fingerprint not loaded — source scripts/install/python_fingerprint.sh first"
        return 1
    fi

    # Plan 00124: pass daemon_dir as the slug root so the venv is keyed by the
    # project-path slug (venv-{slug}-py{MM}-{hash}), matching the Python
    # resolver's keyed lookup (paths.py get_venv_path / resolve_existing_venv).
    # Without the root the bare slug-less key collides between a host view and a
    # container view of the same bind-mounted project that share a Python
    # fingerprint — they would then fight over one shared venv.
    if ! python_venv_fingerprint "$python_bin" "$daemon_dir"; then
        print_error "ensure_venv: failed to compute fingerprint for $python_bin"
        return 1
    fi
}

#
# _ensure_venv_build() - The mutating half of ensure_venv; runs under the lock.
#
# Args: $1 daemon_dir, $2 venv_path, $3 target_version, $4 python_bin,
#       $5 fingerprint. Echoes venv_path on success.
#
_ensure_venv_build() {
    local daemon_dir="$1" venv_path="$2" target_version="$3"
    local python_bin="$4" fingerprint="$5"

    # Re-check under the lock: the process that held it may have built the
    # very venv this one queued up to build. Reuse it rather than rebuild.
    local reuse_rc=0
    _reuse_venv_if_fresh "$daemon_dir" "$venv_path" "$target_version" || reuse_rc=$?
    if [ "$reuse_rc" -eq 0 ]; then
        print_verbose "ensure_venv: venv built by another process while waiting — reusing $venv_path"
        echo "$venv_path"
        return 0
    fi
    if [ "$reuse_rc" -eq "$_VENV_RESTAMP_FAILED" ]; then
        return 1
    fi

    if [ -d "$venv_path" ]; then
        print_info "ensure_venv: stamp mismatch — rebuilding $venv_path"
        rm -rf "$venv_path"
    else
        print_info "ensure_venv: creating venv at $venv_path"
    fi

    HOOKS_DAEMON_PYTHON="$python_bin" \
        create_venv_at_path "$daemon_dir" "$venv_path" "true" || return 1

    stamp_venv_version "$venv_path" "$target_version" || return 1

    # Plan 00100 Task 3.3: persist atomic .daemon-metadata.json via the Python
    # SSOT so the daemon's startup resolver can treat the venv's python_path as
    # authoritative and compare the project lock_hash to decide stale/fresh.
    # Failure here is non-fatal — the venv still works, but startup will treat
    # the metadata as missing and fall back to fingerprint/scan precedence.
    if ! "$venv_path/bin/python" -m claude_code_hooks_daemon.daemon.cli \
        write-venv-metadata \
        --venv-path "$venv_path" \
        --fingerprint "$fingerprint" \
        --daemon-version "$target_version" \
        --project-root "$daemon_dir"; then
        print_verbose "ensure_venv: write-venv-metadata failed (non-fatal)"
    fi

    echo "$venv_path"
    return 0
}

#
# _uv_in_container() - Best-effort container detection for the install path.
#
# Plan 00125: in a container the project (and its untracked/ dir) is typically
# bind-mounted from the host, so the venv target sits on the host fs while uv's
# cache lives on the container's overlay fs — cross-device, so `uv` hardlink
# fails even when the TARGET fs type is not overlay/nfs (which the fs-type probe
# in create_venv_at_path cannot see). Detecting the container lets us pick copy
# mode up front and skip the failed attempt + warning.
#
# Signals: the `container` env var (Podman/systemd set `container=podman`),
# Podman's /run/.containerenv, and Docker's /.dockerenv. The marker paths are
# overridable via HOOKS_DAEMON_CONTAINERENV_PATH / HOOKS_DAEMON_DOCKERENV_PATH
# so the negative case is testable from inside a real container.
#
# Returns: 0 if a container is detected, 1 otherwise.
#
_uv_in_container() {
    case "${container:-}" in
        podman | docker | oci | crio)
            return 0
            ;;
    esac
    if [ -f "${HOOKS_DAEMON_CONTAINERENV_PATH:-/run/.containerenv}" ]; then
        return 0
    fi
    if [ -f "${HOOKS_DAEMON_DOCKERENV_PATH:-/.dockerenv}" ]; then
        return 0
    fi
    return 1
}

# Prints an interpreter's X.Y version; used to check a built venv's Python.
_VENV_VERSION_PROBE='import sys; print("%d.%d" % sys.version_info[:2])'

#
# create_venv_at_path() - Create venv at an explicit path (fingerprint-keyed)
#
# Thin wrapper around `uv sync` that lets callers specify the venv location
# directly. Used by ensure_venv() — the public entry point — as part of the
# fingerprint-keyed venv scheme introduced in v3.7.0.
#
# Args:
#   $1 - daemon_dir: Path to daemon project (for `uv sync --project`)
#   $2 - venv_path: Absolute path where the venv should be created
#   $3 - quiet (optional, default: false)
#
# Returns:
#   Exit code 0 on success, 1 on failure (including a venv whose Python is
#   not the requested HOOKS_DAEMON_PYTHON's version)
#
create_venv_at_path() {
    local daemon_dir="$1"
    local venv_path="$2"
    local quiet="${3:-false}"

    if [ -z "$daemon_dir" ] || [ -z "$venv_path" ]; then
        print_error "create_venv_at_path: daemon_dir and venv_path required"
        return 1
    fi

    mkdir -p "$daemon_dir/untracked"
    if [ ! -f "$daemon_dir/untracked/.gitignore" ]; then
        echo "/untracked/" > "$daemon_dir/untracked/.gitignore"
    fi

    # 00466 N114: uv reads a bare name such as `python3` as a VERSION request
    # ("any 3.x") and builds on its own preferred interpreter, not the one on
    # PATH that the venv's fingerprint was computed from. So uv is handed the
    # resolved path, and the built venv's version is checked against it below.
    local python_args=()
    local requested_python="" requested_version=""
    if [ -n "${HOOKS_DAEMON_PYTHON:-}" ]; then
        if ! requested_python="$(command -v "$HOOKS_DAEMON_PYTHON")"; then
            print_error "create_venv_at_path: interpreter '$HOOKS_DAEMON_PYTHON' was not found, so the venv cannot be built on it"
            return 1
        fi
        if ! requested_version="$("$requested_python" -c "$_VENV_VERSION_PROBE")"; then
            print_error "create_venv_at_path: could not read the version of $requested_python"
            return 1
        fi
        python_args=(--python "$requested_python")
    fi

    # Plan 00100 Task 0.1: hardlink-first with copy fallback.
    # - Plan 00047 set UV_LINK_MODE=copy as default to silence the "Failed to
    #   hardlink" warning on overlay-fs (container) installs.
    # - Plan 00100 v2 reverses the default: hardlink is faster and avoids the
    #   copy-then-rename file-visibility race (field bug 2026-04-23 on
    #   /srv/example-app/front). If uv emits the "Failed to hardlink"
    #   warning, retry once with UV_LINK_MODE=copy — preserving Plan 00047's
    #   container-safety behaviour as a fallback, not the default.
    #
    # Plan 00114 F3 (Decision 3): proactively detect hardlink-hostile
    # filesystems (overlay-fs / NFS — the common container case) BEFORE the
    # first sync and pick copy mode up front. This removes both the scary
    # "uv hardlink failed" warning AND the wasted first attempt that the
    # warn-then-retry path incurred on EVERY container install. On normal
    # disks we keep hardlink-first. An explicit UV_LINK_MODE from the
    # environment is honoured (we no longer blanket-unset it — that erased an
    # operator's deliberate choice). first_link_mode holds the link mode for
    # the FIRST sync: the operator's explicit value, "copy" on a hardlink-hostile
    # fs, or empty (= uv's hardlink-first default). It is applied as an inline
    # `UV_LINK_MODE="$first_link_mode" uv sync` assignment in the copy branch
    # below — never an unconditional `export UV_LINK_MODE=copy` (which would
    # force copy on every filesystem; pinned by test_verify_venv_file_visibility).
    local first_link_mode="${UV_LINK_MODE:-}"
    if [ -z "$first_link_mode" ]; then
        local target_fs="" probe_dir="$venv_path"
        # Probe the nearest existing ancestor (the venv leaf does not exist yet).
        while [ -n "$probe_dir" ] && [ ! -e "$probe_dir" ]; do
            probe_dir="$(dirname "$probe_dir")"
        done
        # Filesystem-type probe for the overlay/NFS hardlink-hostile check.
        # `stat -f -c %T` is GNU coreutils only (`-f`=filesystem, `-c`=format);
        # on BSD/macOS `-f` is the format-string flag, so the call errors
        # (`stat: %T: stat: No such file or directory`) mid-install. overlayfs
        # — the main hardlink-hostile case — is Linux-only, so probe only under
        # GNU stat (Linux); elsewhere leave detection inconclusive and let the
        # warn-then-retry fallback below catch genuine hardlink failures
        # (Plan 00122 BUG 2).
        if [ -n "$probe_dir" ] && [ "$(uname -s)" = "Linux" ]; then
            local stat_out
            if stat_out="$(command stat -f -c %T "$probe_dir")"; then
                target_fs="$stat_out"
            fi
        fi
        case "$target_fs" in
            overlay* | nfs*)
                print_info "Detected hardlink-hostile filesystem ($target_fs) at $venv_path — using UV_LINK_MODE=copy."
                first_link_mode="copy"
                ;;
            *)
                # Normal disk (or detection inconclusive): hardlink-first. The
                # warn-then-retry fallback below still catches genuine hardlink
                # failures the detection did not anticipate.
                first_link_mode=""
                ;;
        esac
        # Plan 00125: the fs-type probe above only sees the TARGET filesystem.
        # In a container the target is usually bind-mounted from the host (a
        # normal fs) while uv's cache is on the container's overlay fs — so the
        # probe reports a normal fs yet hardlink still fails cross-device. When
        # the probe did not already pick copy, fall back to container detection
        # and choose copy up front. This removes the hardlink warning + wasted
        # first attempt on EVERY container install/upgrade.
        if [ -z "$first_link_mode" ] && _uv_in_container; then
            print_info "Detected container environment — using UV_LINK_MODE=copy for venv creation (uv cache and bind-mounted target are typically cross-device, so hardlink would fail)."
            first_link_mode="copy"
        fi
    fi

    # Plan 00555 Task 3.1: `dev` is an optional-dependencies extra, so a plain
    # sync omits it. A self-install (the daemon's own checkout) is where the
    # daemon is developed and gets it; a client install must not (the layout
    # rule is bin/hooks-daemon's: only <project>/.claude/hooks-daemon is one).
    local extra_args=()
    if [ "$(basename "$daemon_dir")" != "hooks-daemon" ] \
            || [ "$(basename "$(dirname "$daemon_dir")")" != ".claude" ]; then
        extra_args=(--extra dev)
    fi

    local uv_output="/tmp/uv_sync_output.$$.txt"
    local uv_rc=0

    # Plan 00346 Task 2.3: every sync below passes --frozen.
    #
    # A bare `uv sync` treats uv.lock as a cache rather than an instruction: if
    # it disagrees with pyproject.toml, uv RE-LOCKS against PyPI, installs that
    # new resolution and rewrites the lockfile. So a checkout whose two files
    # have drifted apart gets a package set nobody recorded, silently, and a
    # lockfile edited to agree with it.
    #
    # This does not make a sound install fail. uv only re-locks when the two
    # files disagree, and run_dependency_check.sh already gates exactly that
    # with `uv lock --check` -- so --frozen turns a state the project treats as
    # a defect into an error rather than a silent substitution.

    # First attempt: proactively-chosen link mode. Two explicit invocations —
    # the hardlink branch runs with UV_LINK_MODE absent (uv's default), the copy
    # branch applies it inline via a variable (not a hardcoded literal).
    if [ -n "$first_link_mode" ]; then
        if UV_LINK_MODE="$first_link_mode" UV_PROJECT_ENVIRONMENT="$venv_path" \
                _venv_uv sync --frozen --project "$daemon_dir" "${extra_args[@]}" "${python_args[@]}" \
                > "$uv_output" 2>&1; then
            uv_rc=0
        else
            uv_rc=$?
        fi
    else
        if UV_PROJECT_ENVIRONMENT="$venv_path" \
                _venv_uv sync --frozen --project "$daemon_dir" "${extra_args[@]}" "${python_args[@]}" \
                > "$uv_output" 2>&1; then
            uv_rc=0
        else
            uv_rc=$?
        fi
    fi

    # Detect overlay-fs "Failed to hardlink files" warning and retry with copy.
    # Plan 00105 Phase 5 Task 5.2: announce loudly via print_warning rather
    # than print_verbose. The previous behaviour hid the fallback unless the
    # operator set HOOKS_DAEMON_VERBOSE_INSTALL=1, which is exactly the
    # silent-fallback antipattern flagged in project memory
    # `feedback_silent_fallback_antipattern.md`. The retry itself is preserved
    # (essential for overlay-fs container installs) — only the silence is gone.
    if [ -f "$uv_output" ] && grep -q "Failed to hardlink" "$uv_output"; then
        print_warning "uv hardlink failed (likely overlay-fs) — retrying with UV_LINK_MODE=copy. Set UV_LINK_MODE=copy in your environment to skip the hardlink attempt and silence this notice."
        rm -rf "$venv_path"  # clean slate for the retry
        if UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT="$venv_path" _venv_uv sync --frozen --project "$daemon_dir" "${extra_args[@]}" "${python_args[@]}" \
                > "$uv_output" 2>&1; then
            uv_rc=0
        else
            uv_rc=$?
        fi
    fi

    if [ "$uv_rc" -ne 0 ]; then
        print_error "Failed to create virtual environment at $venv_path"
        if [ -f "$uv_output" ]; then
            cat "$uv_output" >&2
            rm -f "$uv_output"
        fi
        return 1
    fi

    # Plan 00100 Task 0.1: force metadata flush before verify_venv runs.
    # `uv sync` with copy mode does copy-then-rename; the rename may land in
    # the page cache without being visible to a subsequent `[ -f ]` check on
    # overlay-fs / NFS / slow disks. `sync -f <path>` is filesystem-scoped
    # (fast); plain `sync` is the macOS/fallback.
    #
    # Plan 00104 Task 5.3 / hostile review C-6: do NOT silence stderr.
    # The previous shape (sync -f, redirect-to-null, OR plain-sync) hid
    # every reason `sync -f` might fail behind a generic fallback —
    # exactly the antipattern documented in the project memory
    # `feedback_silent_fallback_antipattern.md` (the v3.9.0 field bug).
    # Capture stderr; treat known platform/fs limitations as silent
    # (macOS lacks `-f`, overlay-fs returns the "not supported" errno);
    # surface anything else through print_verbose so operators running with
    # HOOKS_DAEMON_VERBOSE_INSTALL=1 see real failures.
    local sync_stderr
    if sync_stderr="$(sync -f "$venv_path" 2>&1)"; then
        :
    else
        case "$sync_stderr" in
            *"Operation not supported"*|*"unrecognized option"*|*"-f: invalid option"*|*"illegal option"*|*"invalid option"*)
                : # documented platform/fs limitation — silent fallback OK
                ;;
            *)
                print_verbose "sync -f failed unexpectedly (falling back to plain sync): $sync_stderr"
                ;;
        esac
        sync
    fi

    if [ -n "$requested_version" ]; then
        local built_version=""
        if ! built_version="$("$venv_path/bin/python" -c "$_VENV_VERSION_PROBE")" \
                || [ "$built_version" != "$requested_version" ]; then
            print_error "create_venv_at_path: $venv_path was built on Python ${built_version:-(unreadable)}, but it was requested on $requested_python (Python $requested_version). uv did not use the requested interpreter; refusing a venv whose Python differs from its fingerprint."
            # Removed, not left behind: the resolver's venv-* glob would
            # otherwise still find it and run the daemon on it.
            rm -rf "$venv_path"
            rm -f "$uv_output"
            return 1
        fi
    fi

    if [ "$quiet" = "true" ]; then
        print_verbose "Virtual environment created at: $venv_path"
    else
        print_success "Virtual environment created at: $venv_path"
    fi

    rm -f "$uv_output"
    return 0
}

#
# install_package_editable() - Install package in editable mode
#
# Installs the daemon package in editable mode (-e) into the venv.
#
# Args:
#   $1 - venv_python: Path to venv Python binary
#   $2 - daemon_dir: Path to daemon installation directory
#   $3 - quiet (optional, default: false)
#
# Returns:
#   Exit code 0 on success, 1 on failure
#
install_package_editable() {
    local venv_python="$1"
    local daemon_dir="$2"
    local quiet="${3:-false}"

    if [ -z "$venv_python" ]; then
        fail_fast "install_package_editable: venv_python parameter required"
    fi

    if [ -z "$daemon_dir" ]; then
        fail_fast "install_package_editable: daemon_dir parameter required"
    fi

    if ! _venv_load_gate || ! venv_python_usable "$venv_python"; then
        fail_fast "install_package_editable: venv Python not usable: $venv_python"
    fi

    print_info "Installing daemon package in editable mode..."

    # Use uv pip (which works with uv-created venvs), told which venv to use.
    # Quiet keeps uv's output off the terminal on success only: a failure
    # prints it, so the reason is never lost.
    if [ "$quiet" = "true" ]; then
        local pip_output=""
        if pip_output="$(_venv_uv pip install -e "$daemon_dir" --python "$venv_python" 2>&1)"; then
            print_success "Daemon package installed"
            return 0
        else
            print_error "Failed to install daemon package"
            printf '%s\n' "$pip_output" >&2
            return 1
        fi
    else
        if _venv_uv pip install -e "$daemon_dir" --python "$venv_python"; then
            print_success "Daemon package installed"
            return 0
        else
            print_error "Failed to install daemon package"
            return 1
        fi
    fi
}

#
# eager_cleanup_stale_venvs() - Plan 00100 Task 3.9
#
# Remove the pre-v3.7.0 `{daemon_dir}/untracked/venv` directory, and every
# `venv-*` entry that is positively stale: not the current venv, readable
# `.daemon-metadata.json` whose lock_hash differs from the current source's,
# and a name carrying this view's path slug or no slug (paths.py
# `list-stale-venvs`). Another view's slugged venv, a venv whose lock_hash
# matches, a venv with missing or unreadable metadata, and every venv when the
# current lock_hash cannot be computed are kept. Emits one log line per entry:
#   "Removed stale venv: <path> (reason: <reason>)"
#   "Kept venv: <path> (reason: <reason>)"
#
# Called by upgrade_version.sh AFTER restart_daemon_verified confirms the
# new daemon is RUNNING on the current venv — so a failed upgrade preserves
# prior state (rollback safety).
#
# Plain (non-upgrade) daemon start is UNCHANGED: lazy-rebuild-via-stamp in
# ensure_venv still governs, so a host venv is not evicted when a container
# starts up alongside it.
#
# Arguments:
#   $1 - daemon_dir      (absolute)
#   $2 - current_venv    (absolute, the venv the daemon was just verified on)
#
# Interpreter: the current venv's bin/python, else HOOKS_DAEMON_PYTHON, never a
# bare python3. With neither usable (or a failing list-stale-venvs) it prints a
# WARNING to stderr and removes nothing.
#
# Returns 0 always: cleanup is housekeeping that runs after the new daemon is
# verified RUNNING, so a failure to tidy must not fail the upgrade -- but it is
# never silent.
#
eager_cleanup_stale_venvs() {
    local daemon_dir="$1"
    local current_venv="$2"
    local untracked_dir="$daemon_dir/untracked"

    if [ -z "$daemon_dir" ] || [ -z "$current_venv" ]; then
        return 0
    fi
    if [ ! -d "$untracked_dir" ]; then
        return 0
    fi

    local current_abs
    if [ -d "$current_venv" ]; then
        current_abs="$(cd "$current_venv" && pwd)"
    else
        current_abs="$current_venv"
    fi

    local legacy_bare="$untracked_dir/venv"
    if [ -d "$legacy_bare" ] && [ "$(cd "$legacy_bare" && pwd)" != "$current_abs" ]; then
        echo "Removed stale venv: $legacy_bare (reason: legacy-name)"
        rm -rf "$legacy_bare"
    fi

    # The slug and lock_hash rules live in paths.py (stdlib-only, run as a
    # direct script); bash only deletes what it reports as `remove`.
    local paths_script="$daemon_dir/src/claude_code_hooks_daemon/daemon/paths.py"
    if [ ! -f "$paths_script" ]; then
        echo "Kept venv-* entries: cannot classify them (no paths.py)"
        return 0
    fi

    # paths.py needs the daemon's minimum Python, so it runs on the venv's own
    # interpreter, else the one the upgrade resolved (HOOKS_DAEMON_PYTHON) --
    # never a bare python3 from PATH, which may be too old to import it.
    local interpreter=""
    if _venv_load_gate && venv_python_usable "$current_abs/bin/python"; then
        interpreter="$current_abs/bin/python"
    elif [ -n "${HOOKS_DAEMON_PYTHON:-}" ] && [ -x "${HOOKS_DAEMON_PYTHON}" ]; then
        interpreter="$HOOKS_DAEMON_PYTHON"
    fi
    if [ -z "$interpreter" ]; then
        echo "WARNING: stale venv-* cleanup SKIPPED: no usable interpreter." >&2
        echo "  Not usable: $current_abs/bin/python" >&2
        [ -z "${_RV_PROBE_OUTPUT:-}" ] || echo "  Reason: ${_RV_PROBE_OUTPUT}" >&2
        echo "  HOOKS_DAEMON_PYTHON: ${HOOKS_DAEMON_PYTHON:-<unset>} (unset or not executable)" >&2
        echo "  Stale venv-* entries were left in place; see: bin/hooks-daemon list-venvs" >&2
        return 0
    fi

    local verdicts
    if ! verdicts="$("$interpreter" "$paths_script" list-stale-venvs \
        --daemon-dir "$daemon_dir" --current-venv "$current_abs")"; then
        echo "WARNING: stale venv-* cleanup SKIPPED: $interpreter could not run list-stale-venvs (error above)." >&2
        echo "  Stale venv-* entries were left in place; see: bin/hooks-daemon list-venvs" >&2
        return 0
    fi

    # The classifier gives names. The path is built here, so what is removed is
    # always an entry of the untracked folder.
    local verdict name reason entry_path
    while IFS=$'\t' read -r verdict name reason; do
        [ -n "$verdict" ] || continue
        entry_path="$untracked_dir/$name"
        if [ "$verdict" = "remove" ]; then
            case "$name" in
                */*) verdict="refused" ;;
                venv | venv-*) ;;
                *) verdict="refused" ;;
            esac
        fi
        case "$verdict" in
            refused)
                echo "WARNING: not a venv name, so nothing was removed for it: '$name'" >&2
                ;;
            remove)
                echo "Removed stale venv: $entry_path (reason: $reason)"
                rm -rf "$entry_path"
                ;;
            keep)
                echo "Kept venv: $entry_path (reason: $reason)"
                ;;
            unproven)
                echo "Kept venv: $entry_path (UNPROVEN, not removed: $reason; see: bin/hooks-daemon list-venvs)"
                ;;
        esac
    done <<< "$verdicts"

    return 0
}
