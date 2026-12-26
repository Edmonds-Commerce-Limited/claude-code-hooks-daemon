#!/bin/bash
#
# Claude Code Hooks Daemon - Upgrade Script (Layer 1)
#
# SECURITY: Always fetch the latest version from GitHub before running:
#   curl -fsSL https://raw.githubusercontent.com/.../scripts/upgrade.sh -o /tmp/upgrade.sh
#   less /tmp/upgrade.sh   # Review contents
#   bash /tmp/upgrade.sh --project-root /path/to/project [VERSION]
#
# This is a minimal Layer 1 script that:
# 1. Takes explicit project root (no magic detection)
# 2. Checks out target version (Layer 2 stops the daemon, through the CLI)
# 3. Cleans up nested install artifacts
# 4. Delegates to Layer 2 (scripts/upgrade_version.sh)
#
# Arguments:
#   --project-root PATH  - REQUIRED: Project root directory
#   VERSION              - Git tag to upgrade to (optional, defaults to latest)
#   --unattended         - No human present; refuse what needs one (exit 5)
#   --lock-wait=SECONDS  - Poll for the upgrade lock this long
#
# Exit codes of this script: Layer 2's own, plus 1 (refused argument
# combination), 5 (--unattended: needs a human, nothing changed) and 75 (the
# upgrade lock is held by another upgrade or sync, nothing changed).
#
# The upgrade lock (see the upgrade-lock block below) is taken right after the
# project root is validated and held until this script exits, across Layer 2.
# An --unattended run that Layer 2 ends other than by success, the reading stop
# or a held lock leaves an attempt record at
# <daemon dir>/untracked/auto-upgrade/v<version>.state.
#

set -euo pipefail
# A git hook names its own repository in these, and they win over git -C.
unset GIT_DIR GIT_WORK_TREE GIT_COMMON_DIR GIT_INDEX_FILE

# Plan 00376 fresh review BLOCKER 1: a function exported into the environment
# (BASH_FUNC_*) would shadow the tools the upgrade runs; none is wanted here.
while read -r _ _ _imported_function; do
    unset -f "$_imported_function"
done < <(declare -F)

# ============================================================
# Argument parsing
# ============================================================

PROJECT_ROOT=""
TARGET_VERSION=""
# Plan 00308: forwarded to Layer 2 (upgrade_version.sh) via UPGRADE_FLAGS,
# which already checks it — opts out of the mandatory post-upgrade
# config-optimisation review reminder.
UPGRADE_FLAGS=""
UV_OVERRIDE=""
_RELEASE_ROUTE="false"
# --unattended: nobody is at the terminal. Forwarded to Layer 2, and it only
# ever adds refusals (exit 5 = needs a human, nothing changed).
_UNATTENDED="false"
# Plan 00625 "Inert Until Phase 9": an unattended run must verify the release
# tag's signature first, and that check is not wired yet, so --unattended is
# refused by every route (agent, by hand, cron) whatever the config says. It is
# a constant, not a variable or a config key, so nothing at run time can flip
# it; it flips only in the change that wires the signature check (Phase 9).
readonly _UNATTENDED_SIGNATURE_GATE_WIRED=0
# --lock-wait=SECONDS: how long to poll for the upgrade lock before giving up.
_LOCK_WAIT=0

while [ $# -gt 0 ]; do
    case "$1" in
        --skip-config-optimisation)
            UPGRADE_FLAGS="$UPGRADE_FLAGS --skip-config-optimisation"
            shift
            ;;
        --skip-reading-confirmation=*|--skip-reading-confirmation)
            # Plan 00376: the caller confirms it has read what Layer 2's
            # pre-deploy gate listed, with the digest the gate's stop
            # printed; without it, a gate with anything to show stops the
            # upgrade before deploying. The bare flag matches no listing.
            UPGRADE_FLAGS="$UPGRADE_FLAGS $1"
            shift
            ;;
        --project-root)
            [ -n "${2:-}" ] || { echo "ERR --project-root requires a path argument" >&2; exit 1; }
            PROJECT_ROOT="$2"
            shift 2
            ;;
        --unattended)
            _UNATTENDED="true"
            UPGRADE_FLAGS="$UPGRADE_FLAGS --unattended"
            shift
            ;;
        --lock-wait=*|--lock-wait)
            if [ "$1" = "--lock-wait" ]; then
                [ -n "${2:-}" ] || { echo "ERR --lock-wait requires a number of seconds" >&2; exit 1; }
                _LOCK_WAIT="$2"
                shift 2
            else
                _LOCK_WAIT="${1#--lock-wait=}"
                shift
            fi
            case "$_LOCK_WAIT" in
                '' | *[!0-9]*) echo "ERR --lock-wait $_LOCK_WAIT is not a number of seconds" >&2; exit 1 ;;
            esac
            ;;
        --release)
            # Plan 00594 Task 5.1: back from a branch install to a release.
            _RELEASE_ROUTE="true"
            shift
            ;;
        --uv|--uv=*)
            # N271: the uv that builds the venv, for this run only. It decides
            # what code the daemon runs, so it is the human's to name, here and
            # nowhere else (no environment variable, no config key); Layer 2
            # takes it as an argument and checks it again.
            if [ "$1" = "--uv" ]; then
                [ -n "${2:-}" ] || { echo "ERR --uv requires a path argument" >&2; exit 1; }
                UV_OVERRIDE="$2"
                shift 2
            else
                UV_OVERRIDE="${1#--uv=}"
                shift
            fi
            case "$UV_OVERRIDE" in
                /*) ;;
                *) echo "ERR --uv $UV_OVERRIDE is not an absolute path to an executable file" >&2; exit 1 ;;
            esac
            if [ ! -f "$UV_OVERRIDE" ] || [ ! -x "$UV_OVERRIDE" ]; then
                echo "ERR --uv $UV_OVERRIDE is not an absolute path to an executable file" >&2
                exit 1
            fi
            ;;
        --help|-h)
            echo "Usage: upgrade.sh --project-root PATH [--skip-reading-confirmation=DIGEST] [--skip-config-optimisation] [--unattended] [--lock-wait=SECONDS] [--uv PATH] [VERSION]"
            echo ""
            echo "  --project-root PATH        Project root directory (REQUIRED)"
            echo "  --uv PATH                  Absolute path to the uv that builds the venv, for this run,"
            echo "                             when uv is not in a trusted location (~/.local/bin, \$PIPX_BIN_DIR,"
            echo "                             a Homebrew prefix). Run it yourself, not through an agent."
            echo "  --skip-config-optimisation Opt out of the mandatory post-upgrade config-optimisation review"
            echo "  --skip-reading-confirmation=DIGEST"
            echo "                             Confirm you have read what the pre-deploy gate listed;"
            echo "                             DIGEST is the value its stop printed for that listing"
            echo "  --unattended               No human is present: refuse (exit 5) anything that needs one"
            echo "  --lock-wait=SECONDS        Poll this long for the upgrade lock (default: do not wait;"
            echo "                             a held lock exits 75)"
            echo "  --release                  Return to the release installed before an unreleased"
            echo "                             install (the latest release if none was recorded)"
            echo "  VERSION                    Git tag to upgrade to (default: latest)"
            exit 0
            ;;
        --already-bootstrapped)
            # Plan 00114 F1: backward-compat allowlist for historical bootstrap
            # flags. Pre-v3.15 skill shims (still in the wild) self-bootstrap by
            # re-exec'ing this script with --already-bootstrapped. This script no
            # longer uses that flag, but REJECTING it created a bootstrap deadlock
            # (the fix is delivered BY the upgrade the broken shim blocks). Accept
            # and ignore it. Genuinely-unknown flags are still rejected below
            # (typo protection — see the -* case).
            echo "WARN Ignoring legacy bootstrap flag (no longer required): $1" >&2
            shift
            ;;
        -*)
            echo "ERR Unknown option: $1" >&2
            echo "Usage: upgrade.sh --project-root PATH [--skip-reading-confirmation=DIGEST] [--skip-config-optimisation] [--unattended] [--lock-wait=SECONDS] [--uv PATH] [VERSION]" >&2
            exit 1
            ;;
        *)
            # Positional arg = version
            TARGET_VERSION="$1"
            shift
            ;;
    esac
done

# Minimal output functions
if [ -t 1 ]; then
    _RED='\033[0;31m'; _GREEN='\033[0;32m'; _YELLOW='\033[1;33m'
    _BLUE='\033[0;34m'; _BOLD='\033[1m'; _NC='\033[0m'
else
    _RED=''; _GREEN=''; _YELLOW=''; _BLUE=''; _BOLD=''; _NC=''
fi

_ok()   { echo -e "${_GREEN}OK${_NC} $1"; }
_err()  { echo -e "${_RED}ERR${_NC} $1" >&2; }
_warn() { echo -e "${_YELLOW}WARN${_NC} $1"; }
_info() { echo -e "${_BLUE}>>>${_NC} $1"; }
_fail() { _err "$1"; exit 1; }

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

# BEGIN upgrade-lock
# The shared upgrade lock. Every route that moves the daemon clone (upgrade.sh
# and provision.sh, foreground and background) takes this ONE lock; the block is
# carried byte-identical in both scripts (tests/integration/test_upgrade_lock.py
# pins that), because each is fetched or deployed standalone and cannot source
# the other. The functions print nothing: callers read the return code and
# $_UPGRADE_LOCK_HOLDER.
#
# The lock is a file created with noclobber (O_CREAT|O_EXCL), never a directory,
# holding the owner record (token, host, boot_id, pidns, pid, pid_start,
# started, purpose). The owner rewrites <lock>.beat from a background loop that
# ends when the owner process is gone. A lock is taken over only when its owner
# is provably dead (same boot and pid namespace, pid gone or reused) or expired
# (no sign of life for _UPGRADE_LOCK_EXPIRY_SECONDS), and the takeover itself is
# serialised by numbered generations <lock>.takeover.<N>, each made with an
# exclusive create and never removed by another taker. Release removes the lock only if it still
# carries this run's token. No process is ever signalled.
_UPGRADE_LOCK_HEARTBEAT_SECONDS="${_UPGRADE_LOCK_HEARTBEAT_SECONDS:-20}"
_UPGRADE_LOCK_EXPIRY_SECONDS=600
_UPGRADE_LOCK_TAKEOVER_STALE_SECONDS=60
_UPGRADE_LOCK_FILE=""
_UPGRADE_LOCK_TOKEN=""
_UPGRADE_LOCK_HEARTBEAT_PID=""
_UPGRADE_LOCK_HOLDER=""
_UPGRADE_LOCK_REC=""
_UPGRADE_LOCK_CREATE_ERR=""

# _git_answers_for_another <dir> - succeeds when <dir> has a .git that git cannot
# use, so that git answers for the repository around <dir> instead.
_git_answers_for_another() {
    local _prefix
    [[ -e "$1/.git" || -L "$1/.git" ]] || return 1
    _prefix="$(git -C "$1" rev-parse --show-prefix 2> /dev/null)" || return 1
    [[ -n "$_prefix" ]]
}

# _upgrade_lock_path <project-root> - the lock file: inside the git common
# directory (shared by every worktree, never tracked, never in git status),
# else <root>/.claude/ for a project without a repository that git can use.
_upgrade_lock_path() {
    local _root="$1" _common _resolved
    if ! _git_answers_for_another "$_root" \
        && _common="$(git -C "$_root" rev-parse --git-common-dir 2>&1)"; then
        case "$_common" in
            /*) ;;
            *) _common="$_root/$_common" ;;
        esac
        if _resolved="$(cd "$_common" && pwd -P)"; then
            printf '%s/hooks-daemon-upgrade.lock\n' "$_resolved"
            return 0
        fi
    fi
    printf '%s/.claude/hooks-daemon-upgrade.lock\n' "$_root"
}

# _upgrade_lock_mtime <file> - the file's modification time in epoch seconds.
_upgrade_lock_mtime() {
    local _out
    if _out="$(stat -c %Y "$1" 2>&1)"; then
        printf '%s\n' "$_out"
        return 0
    fi
    if _out="$(stat -f %m "$1" 2>&1)"; then
        printf '%s\n' "$_out"
        return 0
    fi
    return 1
}

# _upgrade_lock_pid_start <pid> - field 22 of /proc/<pid>/stat, which tells a
# pid from a later process that reused the number.
_upgrade_lock_pid_start() {
    local _stat _fields
    _stat="$(cat "/proc/$1/stat" 2>&1)" || return 1
    _stat="${_stat##*) }"
    read -r -a _fields <<< "$_stat"
    [ -n "${_fields[19]:-}" ] || return 1
    printf '%s\n' "${_fields[19]}"
}

# _upgrade_lock_pid_alive <pid> - the process exists and is not a zombie.
_upgrade_lock_pid_alive() {
    local _stat _out
    if [ -r /proc/self/stat ]; then
        _stat="$(cat "/proc/$1/stat" 2>&1)" || return 1
        _stat="${_stat##*) }"
        case "$_stat" in
            Z* | X*) return 1 ;;
        esac
        return 0
    fi
    _out="$(ps -p "$1" 2>&1)" || return 1
    return 0
}

# _upgrade_lock_read <file> - load the file into $_UPGRADE_LOCK_REC.
_upgrade_lock_read() {
    _UPGRADE_LOCK_REC=""
    _UPGRADE_LOCK_REC="$(cat "$1" 2>&1)" || { _UPGRADE_LOCK_REC=""; return 1; }
}

# _upgrade_lock_rec_field <key> - a value from the loaded record.
_upgrade_lock_rec_field() {
    local _line
    while IFS= read -r _line; do
        case "$_line" in
            "$1="*) printf '%s\n' "${_line#*=}"; return 0 ;;
        esac
    done <<< "$_UPGRADE_LOCK_REC"
    return 1
}

# _upgrade_lock_proc_is_ours - /proc describes this shell's pid namespace. Not
# so in a pid namespace whose /proc was never remounted: there a pid of ours
# names some other process (or none) in /proc, so a pid proves nothing.
_upgrade_lock_proc_is_ours() {
    local _self="" _rest
    [ -r /proc/self/stat ] || return 1
    read -r _self _rest < /proc/self/stat || return 1
    [ "$_self" = "$BASHPID" ]
}

# _upgrade_lock_pidns - this process's pid namespace, or empty when /proc cannot
# vouch for its pids (which sends every judge to the expiry rule).
_upgrade_lock_pidns() {
    _upgrade_lock_proc_is_ours || return 1
    readlink /proc/self/ns/pid
}

# _upgrade_lock_record <token> <purpose> - the owner record of THIS process.
_upgrade_lock_record() {
    local _host _boot _ns _start
    _host="${HOSTNAME:-}"
    if [ -z "$_host" ]; then
        _host="$(hostname 2>&1)" || _host="unknown"
    fi
    _boot="$(cat /proc/sys/kernel/random/boot_id 2>&1)" || _boot=""
    _ns="$(_upgrade_lock_pidns 2>&1)" || _ns=""
    _start="$(_upgrade_lock_pid_start "$$")" || _start=""
    printf 'token=%s\nhost=%s\nboot_id=%s\npidns=%s\npid=%s\npid_start=%s\nstarted=%s\npurpose=%s\n' \
        "$1" "$_host" "$_boot" "$_ns" "$$" "$_start" "$(date +%s)" "$2"
}

# _upgrade_lock_create <file> <content> - create the file, failing when it exists.
_upgrade_lock_create() {
    local _err
    if _err="$( (set -C; printf '%s\n' "$2" > "$1") 2>&1 )"; then
        return 0
    fi
    _UPGRADE_LOCK_CREATE_ERR="$_err"
    return 1
}

# _upgrade_lock_beat <lock> - rewrite <lock>.beat with the current epoch.
_upgrade_lock_beat() {
    local _tmp="$1.beat.$$"
    date +%s > "$_tmp" && mv -f "$_tmp" "$1.beat"
}

# _upgrade_lock_heartbeat <lock> <token> <owner-pid> - runs in the background:
# rewrite the beat every _UPGRADE_LOCK_HEARTBEAT_SECONDS, and end as soon as the
# owner and its writer are both gone, or the lock is no longer this owner's.
_upgrade_lock_heartbeat() {
    local _lock="$1" _token="$2" _owner="$3" _ticks=0 _stored _wpid
    while :; do
        sleep 1
        _upgrade_lock_read "$_lock" || return 0
        _stored="$(_upgrade_lock_rec_field token)" || return 0
        [ "$_stored" = "$_token" ] || return 0
        if ! _upgrade_lock_pid_alive "$_owner"; then
            _wpid="$(_upgrade_lock_rec_field writer)" || return 0
            _upgrade_lock_pid_alive "$_wpid" || return 0
        fi
        _ticks=$((_ticks + 1))
        if [ "$_ticks" -ge "$_UPGRADE_LOCK_HEARTBEAT_SECONDS" ]; then
            _ticks=0
            _upgrade_lock_beat "$_lock" || return 0
        fi
    done
}

# _upgrade_lock_owner_dead <pid> <pid_start> - the pid is gone, or now belongs to
# a later process. Only meaningful in the judge's own boot and pid namespace.
_upgrade_lock_owner_dead() {
    local _cur_start
    _upgrade_lock_pid_alive "$1" || return 0
    _cur_start="$(_upgrade_lock_pid_start "$1")" || return 0
    [ "$_cur_start" != "$2" ]
}

# _upgrade_lock_judge <file> [expiry-seconds] - 0: the holder is provably dead or
# expired (takeable), 1: held, 2: the file is gone. Sets $_UPGRADE_LOCK_HOLDER to
# describe the holder. A record may name a second owner, the writer
# (_upgrade_lock_run_writer); it is dead only when every owner it names is.
_upgrade_lock_judge() {
    local _lock="$1" _expiry="${2:-$_UPGRADE_LOCK_EXPIRY_SECONDS}" _now _mtime _host _boot _ns _pid _pstart _started _purpose
    local _beat="" _newest _age _cur_boot _cur_ns _wpid _wstart
    _upgrade_lock_read "$_lock" || return 2
    _now="$(date +%s)"
    _host="$(_upgrade_lock_rec_field host)" || _host="?"
    _boot="$(_upgrade_lock_rec_field boot_id)" || _boot=""
    _ns="$(_upgrade_lock_rec_field pidns)" || _ns=""
    _pid="$(_upgrade_lock_rec_field pid)" || _pid=""
    _pstart="$(_upgrade_lock_rec_field pid_start)" || _pstart=""
    _started="$(_upgrade_lock_rec_field started)" || _started=""
    _purpose="$(_upgrade_lock_rec_field purpose)" || _purpose="?"
    _wpid="$(_upgrade_lock_rec_field writer)" || _wpid=""
    _wstart="$(_upgrade_lock_rec_field writer_start)" || _wstart=""
    _mtime="$(_upgrade_lock_mtime "$_lock")" || return 2
    case "$_pid" in '' | *[!0-9]*) _pid="" ;; esac
    case "$_wpid" in '' | *[!0-9]*) _wpid="" ;; esac
    case "$_started" in '' | *[!0-9]*) _started="" ;; esac
    _age=$((_now - ${_started:-$_mtime}))
    _UPGRADE_LOCK_HOLDER="host=$_host pid=${_pid:-?} purpose=$_purpose age=${_age}s"
    if [ -n "$_wpid" ]; then
        _UPGRADE_LOCK_HOLDER="$_UPGRADE_LOCK_HOLDER writer=$_wpid"
    fi

    # A record that is empty or half written: held until its file is old.
    if [ -z "$_pid" ] || [ -z "$_started" ]; then
        if [ $((_now - _mtime)) -gt "$_expiry" ]; then
            return 0
        fi
        return 1
    fi

    # Same kernel and same pid namespace: the pid means something, so a gone
    # pid, or one that now belongs to a different process, is a dead owner.
    # Only when /proc vouches for pids here, and the record carries a start.
    # A named writer without a start cannot be proved dead: held.
    _cur_boot="$(cat /proc/sys/kernel/random/boot_id 2>&1)" || _cur_boot=""
    _cur_ns="$(_upgrade_lock_pidns 2>&1)" || _cur_ns=""
    if [ -n "$_boot" ] && [ -n "$_ns" ] && [ -n "$_pstart" ] && [ "$_boot" = "$_cur_boot" ] && [ "$_ns" = "$_cur_ns" ]; then
        _upgrade_lock_owner_dead "$_pid" "$_pstart" || return 1
        if [ -n "$_wpid" ]; then
            [ -n "$_wstart" ] || return 1
            _upgrade_lock_owner_dead "$_wpid" "$_wstart" || return 1
        fi
        return 0
    fi

    # Anywhere else a pid proves nothing: only silence for a long time does.
    if [ -f "$_lock.beat" ]; then
        _beat="$(cat "$_lock.beat" 2>&1)" || _beat=""
    fi
    case "$_beat" in '' | *[!0-9]*) _beat="" ;; esac
    _newest="$_started"
    if [ -n "$_beat" ] && [ "$_beat" -gt "$_newest" ]; then
        _newest="$_beat"
    fi
    if [ $((_now - _newest)) -gt "$_expiry" ]; then
        return 0
    fi
    return 1
}

# _upgrade_lock_own <lock> <token> - this process now holds the lock: write the
# first beat and start the heartbeat with its descriptors closed, so a caller
# capturing this process's output never waits on the loop.
_upgrade_lock_own() {
    _UPGRADE_LOCK_FILE="$1"
    _UPGRADE_LOCK_TOKEN="$2"
    _upgrade_lock_beat "$1" || return 1
    _upgrade_lock_heartbeat "$1" "$2" "$$" >&- 2>&- <&- &
    _UPGRADE_LOCK_HEARTBEAT_PID="$!"
}

# _upgrade_lock_stored_token <lock> - print the token the lock file carries.
_upgrade_lock_stored_token() {
    _upgrade_lock_read "$1" || return 1
    _upgrade_lock_rec_field token
}

# _upgrade_lock_takeover_top <lock> - the highest takeover generation present
# (<lock>.takeover.<N>), 0 when there is none.
_upgrade_lock_takeover_top() {
    local _f _g _top=0
    for _f in "$1".takeover.*; do
        if [ ! -e "$_f" ]; then
            continue
        fi
        _g="${_f##*.takeover.}"
        case "$_g" in '' | *[!0-9]*) continue ;; esac
        _g=$((10#$_g))
        if [ "$_g" -gt "$_top" ]; then
            _top="$_g"
        fi
    done
    printf '%s\n' "$_top"
}

# _upgrade_lock_takeover <lock> <token> <record> - replace a stale lock, under a
# takeover generation. 0 taken, 1 busy or lost, 3 the lock vanished (retry).
#
# Takeover is serialised by generation files, and no process ever removes a
# takeover file it did not create: a check of a file followed by a removal by
# path can always remove a fresher file that replaced it, which let two takers
# in at once. The taker judges the highest generation N like a lock record (its
# creator provably dead, or silent for _UPGRADE_LOCK_TAKEOVER_STALE_SECONDS),
# creates N+1 exclusively, and only the one creator of N+1 goes on. A crashed
# taker's generation stays on disk, passed over, and costs nothing.
_upgrade_lock_takeover() {
    local _lock="$1" _token="$2" _rec="$3" _top _gen _take _tv=0 _verdict=0 _judged _now_token _holder
    _holder="$_UPGRADE_LOCK_HOLDER"
    _top="$(_upgrade_lock_takeover_top "$_lock")"
    if [ "$_top" -gt 0 ]; then
        _upgrade_lock_judge "$_lock.takeover.$_top" "$_UPGRADE_LOCK_TAKEOVER_STALE_SECONDS" || _tv=$?
        _UPGRADE_LOCK_HOLDER="$_holder"
        # 2, the generation vanished: its taker just finished, so busy too.
        if [ "$_tv" -ne 0 ]; then
            return 1
        fi
    fi
    _gen=$((_top + 1))
    _take="$_lock.takeover.$_gen"
    _upgrade_lock_create "$_take" "$_rec" || return 1
    # A generation above ours means a taker judged ours stale: not alone.
    if [ "$(_upgrade_lock_takeover_top "$_lock")" -ne "$_gen" ]; then
        rm -f "$_take"
        return 1
    fi
    _judged="$(_upgrade_lock_stored_token "$_lock")" || _judged=""
    _upgrade_lock_judge "$_lock" || _verdict=$?
    if [ "$_verdict" -eq 1 ]; then
        rm -f "$_take"
        return 1
    fi
    if [ "$_verdict" -eq 0 ]; then
        # Judged under the takeover file: remove the lock only if it is still
        # the very record that was judged, never a fresh one that replaced it.
        _now_token="$(_upgrade_lock_stored_token "$_lock")" || _now_token=""
        if [ "$_judged" != "$_now_token" ]; then
            rm -f "$_take"
            return 1
        fi
        rm -f "$_lock" "$_lock.beat"
    fi
    if _upgrade_lock_create "$_lock" "$_rec"; then
        rm -f "$_take"
        _upgrade_lock_own "$_lock" "$_token" || return 1
        return 0
    fi
    rm -f "$_take"
    _UPGRADE_LOCK_HOLDER="another process took the lock first"
    return 1
}

# _upgrade_lock_try <lock> <purpose> - one attempt. 0 acquired, 1 held,
# 2 error, 3 the lock vanished while it was judged (try again).
_upgrade_lock_try() {
    local _lock="$1" _purpose="$2" _token _rec _verdict=0 _rc=0
    mkdir -p "$(dirname "$_lock")" || return 2
    _token="$$.$(date +%s).$RANDOM.$RANDOM"
    _rec="$(_upgrade_lock_record "$_token" "$_purpose")" || return 2
    if _upgrade_lock_create "$_lock" "$_rec"; then
        _upgrade_lock_own "$_lock" "$_token" || return 2
        return 0
    fi
    _upgrade_lock_judge "$_lock" || _verdict=$?
    case "$_verdict" in
        0)
            _upgrade_lock_takeover "$_lock" "$_token" "$_rec" || _rc=$?
            return "$_rc"
            ;;
        1) return 1 ;;
        *) return 3 ;;
    esac
}

# _upgrade_lock_acquire <lock> <purpose> [wait-seconds] - take the lock, polling
# for up to wait-seconds while it is held. 0 acquired; 1 held (the holder is in
# $_UPGRADE_LOCK_HOLDER); 2 error (the reason is in $_UPGRADE_LOCK_HOLDER).
_upgrade_lock_acquire() {
    local _lock="$1" _purpose="$2" _wait="${3:-0}" _deadline _rc _vanished=0
    # 10#: a leading zero ("08") is decimal seconds, not an invalid octal number.
    _wait=$((10#$_wait))
    _deadline=$(($(date +%s) + _wait))
    while :; do
        _rc=0
        _upgrade_lock_try "$_lock" "$_purpose" || _rc=$?
        case "$_rc" in
            0) return 0 ;;
            1)
                # -gt, not -ge: the clock has whole seconds, so -ge could give
                # up after barely more than wait-1 seconds.
                if [ "$_wait" -le 0 ] || [ "$(date +%s)" -gt "$_deadline" ]; then
                    return 1
                fi
                sleep 1
                ;;
            3)
                _vanished=$((_vanished + 1))
                if [ "$_vanished" -gt 5 ]; then
                    _UPGRADE_LOCK_HOLDER="cannot create $_lock: $_UPGRADE_LOCK_CREATE_ERR"
                    return 2
                fi
                ;;
            *)
                _UPGRADE_LOCK_HOLDER="cannot take $_lock: $_UPGRADE_LOCK_CREATE_ERR"
                return 2
                ;;
        esac
    done
}

# _upgrade_lock_release - give the lock up if it is still this run's, stop the
# heartbeat (it ends by itself within a second once the lock is gone) and
# remove the beat. Safe to call twice, and when the lock was never taken.
_upgrade_lock_release() {
    local _stored="" _removed="false" _kept="false" _status=0 _wpid
    if [ -z "$_UPGRADE_LOCK_TOKEN" ]; then
        return 0
    fi
    if _upgrade_lock_read "$_UPGRADE_LOCK_FILE"; then
        _stored="$(_upgrade_lock_rec_field token)" || _stored=""
        if [ "$_stored" = "$_UPGRADE_LOCK_TOKEN" ]; then
            _wpid="$(_upgrade_lock_rec_field writer)" || _wpid=""
            if [ -n "$_wpid" ] && _upgrade_lock_pid_alive "$_wpid"; then
                # The writer outlives this process: the lock stays its, and
                # its heartbeat goes on beating until the writer is gone.
                _kept="true"
            else
                rm -f "$_UPGRADE_LOCK_FILE"
                _removed="true"
            fi
        fi
    fi
    if [ -n "$_UPGRADE_LOCK_HEARTBEAT_PID" ] && [ "$_kept" = "false" ]; then
        wait "$_UPGRADE_LOCK_HEARTBEAT_PID" || _status=$?
    fi
    if [ "$_removed" = "true" ]; then
        rm -f "$_UPGRADE_LOCK_FILE.beat"
    fi
    _UPGRADE_LOCK_TOKEN=""
    _UPGRADE_LOCK_HEARTBEAT_PID=""
    return 0
}

# _upgrade_lock_add_writer <pid> - name <pid> in this run's lock record as its
# writer, replacing the record in one rename. Fails when the lock is not ours.
_upgrade_lock_add_writer() {
    local _start _stored _line _body="" _tmp="$_UPGRADE_LOCK_FILE.rec.$1"
    [ -n "$_UPGRADE_LOCK_TOKEN" ] || return 1
    _upgrade_lock_read "$_UPGRADE_LOCK_FILE" || return 1
    _stored="$(_upgrade_lock_rec_field token)" || return 1
    [ "$_stored" = "$_UPGRADE_LOCK_TOKEN" ] || return 1
    _start="$(_upgrade_lock_pid_start "$1")" || _start=""
    while IFS= read -r _line; do
        case "$_line" in
            writer=* | writer_start=*) ;;
            *) _body="$_body$_line"$'\n' ;;
        esac
    done <<< "$_UPGRADE_LOCK_REC"
    printf '%swriter=%s\nwriter_start=%s\n' "$_body" "$1" "$_start" > "$_tmp" || return 1
    mv -f "$_tmp" "$_UPGRADE_LOCK_FILE"
}

# _upgrade_lock_run_writer <command...> - run the command in the foreground as
# the lock's writer. Its pid is in the record before it starts (the subshell
# names itself, then execs the command under the same pid), so the lock is
# held while the writer lives even when this process is killed outright, and
# the heartbeat goes on for it. Exits 75, running nothing, when the lock is
# not this run's. The pid is read in the subshell itself, never inside a
# command substitution, which would be a further child.
_upgrade_lock_run_writer() {
    (
        _me="${BASHPID:-}"
        if [ -z "$_me" ]; then
            _me="$(exec sh -c 'echo "$PPID"')"
        fi
        _upgrade_lock_add_writer "$_me" || exit 75
        exec "$@"
    )
}

# _upgrade_lock_hold_through_signals - a TERM or HUP ends this process only
# after the foreground command (the writer) has returned: bash runs a trap
# once the foreground child finishes, so the EXIT trap's release comes after
# the writer, never under it.
_upgrade_lock_hold_through_signals() {
    trap 'exit 143' TERM
    trap 'exit 129' HUP
}
# END upgrade-lock

#
# _version_lt() - True when $1 sorts strictly before $2 (semver, no `v` prefix)
#
# Pure bash rather than `sort -V`: this script is fetched standalone and exec'd
# from a temp file (see tests/integration/test_upgrade_sh_tmp_self_contained.py),
# so it cannot source a shared library and must not add a portability question
# it can answer itself. Both arguments are X.Y.Z by construction at every call
# site — one comes from the marker regex, the other from pyproject.toml.
#
_version_lt() {
    [ "$1" = "$2" ] && return 1

    local -a left right
    IFS=. read -r -a left <<< "$1"
    IFS=. read -r -a right <<< "$2"

    local i
    for i in 0 1 2; do
        local l="${left[i]:-0}" r="${right[i]:-0}"
        if (( l < r )); then return 0; fi
        if (( l > r )); then return 1; fi
    done
    return 1
}

#
# _remote_identity() - The repository a git remote URL names, so that two
# spellings of one repository compare equal: `host/owner/repo` for a URL or
# scp-like form (scheme, user and port dropped, host lowercased), the physical
# path for a local one. A trailing slash or `.git` never counts. Used by Step 5
# to tell an https-to-ssh rewrite of origin from a rewrite to somewhere else.
#
_remote_identity() {
    local url="${1%/}" rest host path
    case "$url" in
        file://*)
            path="${url#file://}"
            ;;
        *://*)
            rest="${url#*://}"
            host="${rest%%/*}"
            host="${host##*@}"
            host="${host%%:*}"
            path="${rest#*/}"
            printf '%s/%s\n' "$(printf '%s' "$host" | tr '[:upper:]' '[:lower:]')" "${path%.git}"
            return 0
            ;;
        /* | ./* | ../*)
            path="$url"
            ;;
        *:*)
            host="${url%%:*}"
            host="${host##*@}"
            path="${url#*:}"
            path="${path#/}"
            printf '%s/%s\n' "$(printf '%s' "$host" | tr '[:upper:]' '[:lower:]')" "${path%.git}"
            return 0
            ;;
        *)
            path="$url"
            ;;
    esac
    if [ -d "$path" ]; then
        path="$(cd "$path" && pwd -P)"
    fi
    printf '%s\n' "${path%.git}"
}

# ============================================================
# Python version detection
# ============================================================

#
# find_compatible_python() - Find a Python 3.11+ interpreter
#
# Plan 00110 Phase 4 Task 4.1: delegates to the canonical
# ``scripts/lib/python_discovery.sh::find_latest_python`` helper. Replaces
# the prior hardcoded candidate list (``python3.13`` / ``python3.12`` /
# ``python3.11``) and inline ``compgen`` discovery with one source of truth.
#
# Precedence (preserved unchanged from the prior implementation):
#   1. ``HOOKS_DAEMON_PYTHON`` — explicit override, validated, fails fast
#   2. Glob ``$PATH`` for ``python3.[1-9][0-9]``, pick highest minor
#
# When a daemon_dir is provided AND its pyproject.toml carries a
# ``requires-python`` lower bound, the helper raises the floor accordingly
# (the host-a-style cross-check from Plan 00104 Phase 7 Task 7.2).
#
# Sets and exports HOOKS_DAEMON_PYTHON so Layer 2 scripts can build the venv
# with it. Layer 2's pre-deploy gate never runs on it (Plan 00376).
#
# Returns:
#   0 - compatible Python found (HOOKS_DAEMON_PYTHON exported)
#   1 - no compatible Python found (exits via _fail)
#
# Plan 00110 Phase 6: defer sourcing python_discovery.sh until after the
# daemon_dir is known. The script may be curl-fetched into /tmp (the
# canonical "review-before-running" pattern) or exec'd from /tmp by the
# skill thin-shim — in both cases ``$(dirname "${BASH_SOURCE[0]}")/lib/``
# is empty. Resolving from the installed daemon dir first is the only
# layout that works for all three call sites:
#   - self-install (script sibling)
#   - downstream install (daemon dir = $PROJECT_ROOT/.claude/hooks-daemon)
#   - skill shim exec from /tmp (script sibling absent → daemon dir wins)
# Plan 00114 F2: when Layer 1 is curl-fetched into /tmp (the documented
# "review-before-running" flow) AND the installed daemon predates
# python_discovery.sh, BOTH local lookups miss and the upgrade aborts with
# "Canonical python discovery helper missing" — the documented escape hatch is
# itself broken. As a last resort, self-fetch the helper from the same
# ref/base-URL the skill thin-shim uses. Writes to a temp file cleaned by an
# EXIT trap. curl's exit code is captured EXPLICITLY (not via an inline
# `if curl && [ -s ]`) so a transient curl failure is distinguishable from an
# empty download.
# EXIT-time cleanup of the self-fetched temp file. The trap runs a direct
# `rm -f` (not a wrapper function) so shellcheck does not flag an
# only-invoked-via-trap helper as unreachable (SC2317). `rm -f ""` on an
# unset path is a harmless no-op that returns 0.
_PYTHON_DISCOVERY_FETCHED_TMP=""
# The pre-checkout config baseline preserved at Step 3c. It has to outlive
# Layer 2 (a child process that diffs against it), so it cannot be cleaned up
# at the point of use — and an upgrade that aborts anywhere after Step 3c used
# to leave it in the temp dir forever. Tracked separately from
# HOOKS_DAEMON_OLD_DEFAULT_CONFIG so an export the CALLER set is never deleted
# by us: this variable only ever holds a file this script created.
_PRESERVED_OLD_DEFAULT_TMP=""
# The settings baseline preserved at Step 3d, tracked for the same reason and
# on the same terms: only ever a file this script created.
_PRESERVED_OLD_DEFAULT_SETTINGS_TMP=""
# The private directory holding the one-shot handoff to Layer 2 (Step 8).
_HANDOFF_DIR=""
trap 'rm -f "$_PYTHON_DISCOVERY_FETCHED_TMP" "$_PRESERVED_OLD_DEFAULT_TMP" "$_PRESERVED_OLD_DEFAULT_SETTINGS_TMP"; if [ -n "$_HANDOFF_DIR" ]; then rm -rf -- "$_HANDOFF_DIR"; fi; _upgrade_lock_release' EXIT

_fetch_python_discovery_lib() {
    local ref base_url url tmp curl_path
    ref="${HOOKS_DAEMON_UPGRADE_REF:-main}"
    base_url="${HOOKS_DAEMON_UPGRADE_BASE_URL:-https://raw.githubusercontent.com/Edmonds-Commerce-Limited/claude-code-hooks-daemon}"
    url="$base_url/$ref/scripts/lib/python_discovery.sh"

    # Presence check: capture `command -v` output into a variable instead of
    # redirecting to a null sink, so nothing is discarded (no error-hiding).
    if ! curl_path="$(command -v curl)"; then
        return 1
    fi
    if [ -z "$curl_path" ]; then
        return 1
    fi
    if ! tmp="$(mktemp)"; then
        return 1
    fi
    # curl's exit status is consumed directly by the `if` (success only when
    # curl returns 0 AND the download is non-empty), so a transient fetch
    # failure is never swallowed — it falls through to the failure path.
    if curl -fsSL --max-time 30 -o "$tmp" "$url" && [ -s "$tmp" ]; then
        _PYTHON_DISCOVERY_FETCHED_TMP="$tmp"
        printf '%s\n' "$tmp"
        return 0
    fi
    rm -f "$tmp"
    return 1
}

_resolve_python_discovery_lib() {
    local daemon_dir="${1:-}"
    if [ -n "$daemon_dir" ] && [ -f "$daemon_dir/scripts/lib/python_discovery.sh" ]; then
        printf '%s\n' "$daemon_dir/scripts/lib/python_discovery.sh"
        return 0
    fi
    local sibling
    sibling="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/python_discovery.sh"
    if [ -f "$sibling" ]; then
        printf '%s\n' "$sibling"
        return 0
    fi
    # Plan 00114 F2: last-resort network self-fetch for the /tmp call site.
    local fetched
    if fetched="$(_fetch_python_discovery_lib)"; then
        printf '%s\n' "$fetched"
        return 0
    fi
    return 1
}

find_compatible_python() {
    local daemon_dir="${1:-}"
    local pyproject=""
    if [ -n "$daemon_dir" ] && [ -f "$daemon_dir/pyproject.toml" ]; then
        pyproject="$daemon_dir/pyproject.toml"
    fi

    local discovery_lib
    if ! discovery_lib="$(_resolve_python_discovery_lib "$daemon_dir")"; then
        # Plan 00114 F4: this only fires when the daemon dir lacks the helper,
        # the script has no sibling lib/, AND the F2 network self-fetch failed
        # (offline / behind a proxy). Surface actionable recovery — never leave
        # the user hard-stuck guessing the internal escape hatch.
        _fail "Canonical python discovery helper missing: searched ${daemon_dir:+$daemon_dir/scripts/lib/python_discovery.sh and }$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/python_discovery.sh, and the network self-fetch also failed.
Recovery options:
  1. Run the target release's own upgrade.sh, with its lib/ beside it, out of the installed clone (VERSION = the tag to install):
       d=\"\$(mktemp -d)\" && git -C \"\$PROJECT_ROOT/.claude/hooks-daemon\" fetch --tags && git -C \"\$PROJECT_ROOT/.claude/hooks-daemon\" archive VERSION scripts | tar -x -C \"\$d\" && bash \"\$d/scripts/upgrade.sh\" --project-root \"\$PROJECT_ROOT\" VERSION
  2. If a stale skill shim re-execs with a legacy flag, bypass its bootstrap:
       HOOKS_DAEMON_SKIP_BOOTSTRAP=1 bash \"\$PROJECT_ROOT/.claude/skills/hooks-daemon/scripts/upgrade.sh\""
    fi
    # shellcheck source=lib/python_discovery.sh
    . "$discovery_lib"

    local found
    if ! found="$(find_latest_python 3.11 "$pyproject")"; then
        exit 1
    fi
    HOOKS_DAEMON_PYTHON="$found"
    export HOOKS_DAEMON_PYTHON
    # The discovery library already parsed this interpreter's version; ask its helper
    # rather than probing the interpreter a second time here.
    local found_version
    found_version="$(_pd_probe_version "$found" || printf 'unknown')"
    _ok "Compatible Python found: $HOOKS_DAEMON_PYTHON (Python $found_version)"
    return 0
}

# ============================================================
# Main
# ============================================================

echo -e "${_BOLD}Claude Code Hooks Daemon - Upgrade${_NC}"
echo "========================================"

# Step 1: Validate project root
[ -n "$PROJECT_ROOT" ] || _fail "--project-root is required.\nUsage: upgrade.sh --project-root /path/to/project [VERSION]"
PROJECT_ROOT="$(cd "$PROJECT_ROOT" && pwd)" # Resolve to absolute path
[ -d "$PROJECT_ROOT" ] || _fail "Project root does not exist: $PROJECT_ROOT"
_ok "Project root: $PROJECT_ROOT"
_hooks_daemon_refuse_linked_worktree "upgrade" "$PROJECT_ROOT"

# --unattended refusals that depend on the arguments alone (exit 1): an
# unattended run only ever installs the next release by the standard route.
_NEEDS_HUMAN_EXIT=5
_LOCK_HELD_EXIT=75
# Layer 2 upgraded but its relay binary step failed: exit 4 AND this mark in the
# status file this script names (HOOKS_DAEMON_RELAY_STATUS_FILE). An exit 4 without
# the mark is a stop from an older release's Layer 2, whose gate exits 4 for an
# approval. Mirror RELAY_STEP_FAILED_EXIT_CODE and RELAY_STEP_FAILED_MARK in
# scripts/install/relay_provision.sh.
_RELAY_STEP_FAILED_EXIT=4
_RELAY_STEP_FAILED_MARK=relay-step-failed
_needs_human() {
    echo "NEEDS-HUMAN: $1" >&2
    echo "Nothing was changed. An unattended run does not go on from here; a person has to decide." >&2
    exit "$_NEEDS_HUMAN_EXIT"
}
if [ "$_UNATTENDED" = "true" ]; then
    if [ "$_UNATTENDED_SIGNATURE_GATE_WIRED" != 1 ]; then
        _needs_human "--unattended is not available yet: an unattended run must verify the release tag's signature, and that check is not wired (Plan 00625 Phase 9). Run the upgrade attended, without --unattended."
    fi
    if [ "$_RELEASE_ROUTE" = "true" ]; then
        _fail "--unattended cannot be combined with --release: leaving a branch install is a decision for a person, refusing."
    fi
    if [ -n "$UV_OVERRIDE" ]; then
        _fail "--unattended cannot be combined with --uv: the uv that builds the venv is a decision for a person, refusing."
    fi
    if [ -n "${HOOKS_DAEMON_UNSAFE_TRACK_REF:-}" ] || [ -n "${HOOKS_DAEMON_UNSAFE_TRACK_REF_BECAUSE:-}" ]; then
        _fail "--unattended cannot be combined with a branch install (HOOKS_DAEMON_UNSAFE_TRACK_REF): that is a decision for a person, refusing."
    fi
fi

# The upgrade lock: one holder at a time may move the daemon clone, so it is
# taken before anything below fetches or checks anything out, and held across
# Layer 2 until this script exits (the EXIT trap releases it).
_LOCK_FILE="$(_upgrade_lock_path "$PROJECT_ROOT")"
_LOCK_RC=0
_upgrade_lock_acquire "$_LOCK_FILE" "upgrade" "$_LOCK_WAIT" || _LOCK_RC=$?
if [ "$_LOCK_RC" -eq 1 ]; then
    _err "Another upgrade or sync holds the upgrade lock ($_UPGRADE_LOCK_HOLDER): $_LOCK_FILE"
    _info "Nothing was changed. Retry later, or pass --lock-wait=SECONDS to wait for it."
    exit "$_LOCK_HELD_EXIT"
elif [ "$_LOCK_RC" -ne 0 ]; then
    _fail "Could not take the upgrade lock: $_UPGRADE_LOCK_HOLDER"
fi
_upgrade_lock_hold_through_signals
_ok "Upgrade lock taken"

# --unattended: a release in flight owns the repository (exit 5).
if [ "$_UNATTENDED" = "true" ] && [ -e "$PROJECT_ROOT/untracked/release-state.json" ]; then
    _needs_human "a release is in progress (untracked/release-state.json exists)"
fi

# Step 1b: Record which project files are ALREADY uncommitted (ledger 00474 N588)
#
# UPGRADE_METADATA's modified_files must name only what THIS upgrade created,
# modified or deleted. A client gate may exempt every listed path as
# daemon-owned, so listing another agent's uncommitted work there silently
# exempts it. Taken before Step 3, the first step that can write into the
# project (it may clone the daemon there). Each dirty path is recorded with a
# hash of its content, so a file that was dirty AND that the upgrade then
# changed again is still listed. Inline, not a library: this script is fetched
# standalone (test_upgrade_sh_tmp_self_contained.py). No associative arrays,
# which macOS's bash 3.2 lacks. Pinned by
# tests/integration/test_upgrade_sh_modified_files_scope.py.

# _dirty_paths <root> <outfile> - write every path `git status` reports in
# <root> to <outfile>, NUL-separated: both sides of a rename or copy, and each
# untracked file individually. Paths are relative to <root>.
_dirty_paths() {
    local _root="$1" _out="$2" _listing _entry _rename_source="false"
    _listing="$(mktemp "${TMPDIR:-/tmp}/hooks_daemon_upgrade_status_XXXXXX")"
    if ! git -C "$_root" status --porcelain -z --untracked-files=all > "$_listing"; then
        rm -f "$_listing"
        return 1
    fi
    : > "$_out"
    while IFS= read -r -d '' _entry; do
        if [ "$_rename_source" = "true" ]; then
            # The field after a rename/copy entry is its source path, bare.
            _rename_source="false"
            printf '%s\0' "$_entry" >> "$_out"
            continue
        fi
        case "${_entry:0:2}" in
            *R* | *C*) _rename_source="true" ;;
        esac
        printf '%s\0' "${_entry:3}" >> "$_out"
    done < "$_listing"
    rm -f "$_listing"
}

# _dirty_path_record <root> <path> - one line naming the path's current
# content: "<state> <path>", the path %q-quoted so any name fits on one line.
# <state> is the blob hash of a file, "link:" and the hash of a symlink's
# target, "absent" for a
# deleted path, or "other" for a directory (a nested repository or submodule).
_dirty_path_record() {
    local _root="$1" _path="$2" _state
    if [ -L "$_root/$_path" ]; then
        _state="link:$(readlink "$_root/$_path" | git -C "$_root" hash-object --stdin)" || return 1
    elif [ -f "$_root/$_path" ]; then
        _state="$(git -C "$_root" hash-object --no-filters -- "$_path")" || return 1
    elif [ -e "$_root/$_path" ]; then
        _state="other"
    else
        _state="absent"
    fi
    printf '%s %q\n' "$_state" "$_path"
}

# _dirty_path_states <root> - one _dirty_path_record line per dirty path.
_dirty_path_states() {
    local _root="$1" _paths _path _status=0
    _paths="$(mktemp "${TMPDIR:-/tmp}/hooks_daemon_upgrade_paths_XXXXXX")"
    if _dirty_paths "$_root" "$_paths"; then
        while IFS= read -r -d '' _path; do
            _dirty_path_record "$_root" "$_path" || { _status=1; break; }
        done < "$_paths"
    else
        _status=1
    fi
    rm -f "$_paths"
    return "$_status"
}

# _upgrade_changed_paths <root> <before> - comma-separated paths dirty now
# whose record is not in <before> (a _dirty_path_states snapshot): new to the
# dirty set, or with different content. A path the upgrade restored to its
# committed content is clean, so it has nothing to commit and is not listed.
_upgrade_changed_paths() {
    local _root="$1" _before="$2" _paths _path _record _changed="" _status=0
    _paths="$(mktemp "${TMPDIR:-/tmp}/hooks_daemon_upgrade_paths_XXXXXX")"
    if _dirty_paths "$_root" "$_paths"; then
        while IFS= read -r -d '' _path; do
            _record="$(_dirty_path_record "$_root" "$_path")" || { _status=1; break; }
            case $'\n'"$_before"$'\n' in
                *$'\n'"$_record"$'\n'*) ;;
                *) _changed="${_changed}${_path}," ;;
            esac
        done < "$_paths"
    else
        _status=1
    fi
    rm -f "$_paths"
    [ "$_status" -eq 0 ] || return 1
    printf '%s\n' "${_changed%,}"
}

_PRE_UPGRADE_DIRTY=""
_PRE_UPGRADE_DIRTY_TAKEN="false"
if [ -e "$PROJECT_ROOT/.git" ]; then
    if _PRE_UPGRADE_DIRTY="$(_dirty_path_states "$PROJECT_ROOT")"; then
        _PRE_UPGRADE_DIRTY_TAKEN="true"
    else
        _warn "Could not record which project files were already uncommitted; modified_files will be empty, so name the files this upgrade changed yourself"
    fi
fi

# _is_upgrade_owned_path <path> - true when <path> (project-relative) is one the
# upgrade rewrites and the skill's commit step stages. Keep in step with skill
# step 7 (upgrade.md) and auto_upgrade.UPGRADE_OWNED_PATHS.
_is_upgrade_owned_path() {
    case "$1" in
        .claude/hooks-daemon/* | .claude/hooks-daemon.yaml | .claude/skills/hooks-daemon/* | \
            .claude/hooks/* | .claude/settings.json) return 0 ;;
    esac
    return 1
}

# --unattended: uncommitted work in a path the upgrade rewrites, or in the
# daemon clone itself, is a person's (exit 5). Other uncommitted work in the
# project is never staged by the upgrade, so it does not block (relayed ruling,
# DESIGN 11a item 5). No attempt record is written: the next session retries.
# A status that cannot be read cannot be shown clean, so that refuses too.
if [ "$_UNATTENDED" = "true" ] && [ -e "$PROJECT_ROOT/.git" ]; then
    _owned_dirty_list="$(mktemp "${TMPDIR:-/tmp}/hooks_daemon_upgrade_paths_XXXXXX")"
    if [ "$_PRE_UPGRADE_DIRTY_TAKEN" != "true" ] || ! _dirty_paths "$PROJECT_ROOT" "$_owned_dirty_list"; then
        rm -f "$_owned_dirty_list"
        _needs_human "the project's uncommitted changes could not be read, so the upgrade's paths cannot be shown clean"
    fi
    _owned_dirty=""
    while IFS= read -r -d '' _owned_path; do
        if _is_upgrade_owned_path "$_owned_path"; then
            _owned_dirty="$_owned_path"
            break
        fi
    done < "$_owned_dirty_list"
    rm -f "$_owned_dirty_list"
    if [ -n "$_owned_dirty" ]; then
        _needs_human "the project has uncommitted changes in a path the upgrade rewrites ($_owned_dirty)"
    fi
    _clone_dir="$PROJECT_ROOT/.claude/hooks-daemon"
    if [ -e "$_clone_dir/.git" ]; then
        if ! _clone_status="$(git -C "$_clone_dir" status --porcelain --untracked-files=normal)"; then
            _needs_human "the daemon clone's status could not be read, so it cannot be shown clean"
        fi
        if [ -n "$_clone_status" ]; then
            _needs_human "the daemon clone has uncommitted changes, which the upgrade's checkout would overwrite"
        fi
    fi
fi

# Step 2: Find compatible Python interpreter (3.11+)
#
# Plan 00104 Phase 7 Task 7.2: locate the daemon's pyproject.toml so the
# probe can cross-check requires-python. Prefer the namespaced install
# path; fall back to PROJECT_ROOT only when this script lives inside the
# daemon's own repo (self-install — scripts/upgrade.sh is daemon-only).
_DAEMON_PYPROJECT_DIR=""
if [ -f "$PROJECT_ROOT/.claude/hooks-daemon/pyproject.toml" ]; then
    _DAEMON_PYPROJECT_DIR="$PROJECT_ROOT/.claude/hooks-daemon"
elif [ -f "$PROJECT_ROOT/pyproject.toml" ] && [ -f "$PROJECT_ROOT/scripts/upgrade.sh" ]; then
    _DAEMON_PYPROJECT_DIR="$PROJECT_ROOT"
fi
find_compatible_python "$_DAEMON_PYPROJECT_DIR"

# Step 3: Determine daemon directory and mode
DAEMON_DIR="$PROJECT_ROOT/.claude/hooks-daemon"

# The daemon's own repository (self-install mode) is moved with git, never by this script:
# Layer 2 refuses it, so it is refused here, before a clone or a checkout changes anything.
# A config that cannot be read is not a "no" (GitHub #1175). A Python without PyYAML is
# normal here, before the daemon's venv is used: the key is then read from its line.
SELF_INSTALL="false"
_PROJECT_CONFIG="$PROJECT_ROOT/.claude/hooks-daemon.yaml"
if [ -f "$_PROJECT_CONFIG" ] && [ -n "${HOOKS_DAEMON_PYTHON:-}" ]; then
    _config_status=0
    SELF_INSTALL=$("$HOOKS_DAEMON_PYTHON" -c '
import importlib.util
import sys

if importlib.util.find_spec("yaml") is None:
    sys.exit(3)
import yaml

try:
    with open(sys.argv[1], encoding="utf-8") as config:
        daemon = (yaml.safe_load(config) or {}).get("daemon") or {}
    print("true" if daemon.get("self_install_mode", False) else "false")
except (OSError, ValueError, AttributeError, yaml.YAMLError) as exc:
    sys.exit(f"{sys.argv[1]}: {exc}")
' "$_PROJECT_CONFIG") || _config_status=$?
    if [ "$_config_status" -eq 3 ]; then
        _config_status=0
        SELF_INSTALL=$(awk '
            { sub(/(^|[ \t])#.*/, ""); gsub(/["\047]/, ""); line = tolower($0) }
            line ~ /(^|[{, \t])self_install_mode[ \t]*:[ \t]*(true|yes|on)([ \t,}\r]|$)/ { found = 1 }
            END { print (found ? "true" : "false") }
        ' "$_PROJECT_CONFIG") || _config_status=$?
    fi
    if [ "$_config_status" -ne 0 ]; then
        _unread="$_PROJECT_CONFIG could not be read (the cause is above), so it is not known whether this is the daemon's own repository"
        if [ "$_UNATTENDED" = "true" ]; then
            _needs_human "$_unread"
        fi
        _fail "$_unread. Nothing was changed. Correct the file, then run the upgrade again"
    fi
fi
if [ "$SELF_INSTALL" = "true" ]; then
    if [ "$_UNATTENDED" = "true" ]; then
        _needs_human "this is the daemon's own repository (self-install mode); --unattended never runs here"
    fi
    _fail "this is the daemon's own repository (self-install mode), which this script does not upgrade. Nothing was changed. Move it with git (git switch main && git pull --ff-only), then run bin/hooks-daemon repair and bin/hooks-daemon restart"
fi

# Plan 00291 Task 1.2: the fresh-clone client state. A teammate who clones an
# existing client repository gets its committed config and forwarders but no
# daemon checkout (gitignored) and no venv. That project is an EXISTING client
# and this script is its route -- the installer would treat it as green-field.
# The checkout is the only thing missing, so clone it here and carry on; every
# later step already tolerates the absent venv. Only a project that already
# carries a config qualifies: with no config there is nothing to upgrade, and
# the reader is sent to the install guide instead.
_DAEMON_DIR_CLONED_HERE="false"
if [ ! -e "$DAEMON_DIR" ]; then
    if [ -f "$PROJECT_ROOT/.claude/hooks-daemon.yaml" ]; then
        _CLONE_URL="${HOOKS_DAEMON_CLONE_URL:-https://github.com/Edmonds-Commerce-Limited/claude-code-hooks-daemon.git}"
        _info "No daemon checkout at $DAEMON_DIR but a config exists: cloning the daemon for this existing install..."
        git -C "$PROJECT_ROOT" -c protocol.file.allow=always clone --quiet "$_CLONE_URL" "$DAEMON_DIR" \
            || _fail "Could not clone the daemon into $DAEMON_DIR from $_CLONE_URL"
        _DAEMON_DIR_CLONED_HERE="true"
        _ok "Cloned daemon into $DAEMON_DIR"
    else
        _fail "No daemon checkout at $DAEMON_DIR and no config at $PROJECT_ROOT/.claude/hooks-daemon.yaml: this project has no daemon installed. Use a fresh install instead: see CLAUDE/LLM-INSTALL.md"
    fi
fi


# The daemon dir must be the TOPLEVEL of its OWN git repository.
#
# Safety-critical, because Step 6 force-resets this directory. "Is it a repo?"
# is the wrong question: for a PLAIN directory inside the user's own project,
# git walks UP and answers about the PARENT. A half-finished install leaves
# .claude/hooks-daemon/ as exactly such an ordinary directory — so a naive repo
# test would aim a hard reset at the user's own repository and discard their
# uncommitted work.
#
# `rev-parse --show-prefix` prints the queried directory's path RELATIVE to its
# repo toplevel, so it is empty exactly AT the toplevel. That accepts clones,
# worktrees and submodules — a worktree stores .git as a FILE, which the old
# `[ -d "$DAEMON_DIR/.git" ]` test wrongly rejected, and which is why
# scripts/dummy-client-repo.sh could not exercise this script at all.
#
# Deliberately NOT a `--show-toplevel` string comparison: that mis-fires
# whenever symlinks make two spellings of the same path differ.
# Pinned by tests/integration/test_upgrade_sh_daemon_dir_detection.py.
DAEMON_DIR_PREFIX="$(git -C "$DAEMON_DIR" rev-parse --show-prefix)" \
    || _fail "git could not read the daemon directory as a repository (its message is above): $DAEMON_DIR"
if [ -n "$DAEMON_DIR_PREFIX" ] && [ -e "$DAEMON_DIR/.git" ] \
    && ! git --git-dir="$DAEMON_DIR/.git" rev-parse --git-dir > /dev/null; then
    _fail "The daemon directory $DAEMON_DIR holds a .git that git does not accept as a repository (its message is above), so git answers for the repository above it. Nothing was changed. Repair the clone or reinstall the daemon"
fi
[ -z "$DAEMON_DIR_PREFIX" ] || _fail \
    "Daemon directory is not the root of its own git repository: $DAEMON_DIR (it sits ${DAEMON_DIR_PREFIX%/} inside a repository rooted above it, so upgrading here would modify THAT repository). Reinstall the daemon into $DAEMON_DIR."
_ok "Daemon directory: $DAEMON_DIR"

# Step 3b: Capture FROM_VERSION before checkout overwrites pyproject.toml.
# Plan 00109 Phase 1.3: emit UPGRADE_METADATA after Layer 2 returns. The
# from_version field is the version we are upgrading FROM, so it must be read
# from the daemon's current pyproject.toml BEFORE Step 6 checks out a new tag.
#
# Plan 00291 Task 1.3: when Step 3 cloned the daemon dir, its pyproject.toml
# is the CLONE's HEAD, not anything this client ever ran, so it says nothing
# about the FROM side. The project's committed HOOKS-DAEMON.md carries the
# version that generated it, which is the version the client last ran. If
# even that is absent the FROM side is unknown and stays empty; Layer 2
# then says so rather than guessing.
#
# Plan 00386 Task 2.3 (GitHub issue #38): the marker is read FIRST and
# unconditionally, not only when the daemon dir was cloned here. A leftover
# clone is exactly the case the issue reported — a v3.15.1 clone sat beside
# tracked assets deployed from v3.60.0, the `elif` below took the CLONE's
# version, and `check-truth-changes --from 3.15.1` emitted 73 entries of
# already-reconciled history instead of the true 5.
#
FROM_VERSION=""
# The version the clone itself carries. --unattended judges MAJOR and
# "strictly newer" against this alone, never against the tracked stamp.
_CLONE_VERSION=""
_TRACKED_VERSION=""
_DOCS_STAMP_FILE="$PROJECT_ROOT/.claude/HOOKS-DAEMON.md"
if [ -f "$_DOCS_STAMP_FILE" ]; then
    _TRACKED_VERSION="$(awk 'match($0, /Generated on [^(]*\(v[0-9]+\.[0-9]+\.[0-9]+\)/) { s = substr($0, RSTART, RLENGTH); sub(/.*\(/, "", s); sub(/\)$/, "", s); print s; exit }' "$_DOCS_STAMP_FILE")"
fi

if [ "$_DAEMON_DIR_CLONED_HERE" = "true" ]; then
    FROM_VERSION="$_TRACKED_VERSION"
    if [ -n "$FROM_VERSION" ]; then
        _ok "Previous version read from the committed HOOKS-DAEMON.md: $FROM_VERSION"
    else
        _warn "Previous version unknown: no daemon checkout existed and .claude/HOOKS-DAEMON.md carries no version stamp"
    fi
elif [ -f "$DAEMON_DIR/pyproject.toml" ]; then
    FROM_VERSION="$(awk -F'"' '/^version[[:space:]]*=/ {print $2; exit}' "$DAEMON_DIR/pyproject.toml")"
    if [ -n "$FROM_VERSION" ] && [[ ! "$FROM_VERSION" =~ ^v ]]; then
        FROM_VERSION="v$FROM_VERSION"
    fi
    _CLONE_VERSION="$FROM_VERSION"
    #
    # Prefer the marker ONLY when it is NEWER than the clone. FROM_VERSION
    # decides which truth-changes and config-migrations the PROJECT still owes,
    # and the project's docs and config were last reconciled by whatever
    # deployed them — the marker — not by whatever code happens to sit in the
    # gitignored clone.
    #
    # The "newer" guard is deliberately one-directional: it can only ever SHRINK
    # a range that a stale clone had inflated, never grow one. A clone AHEAD of
    # the marker means the marker is the stale half (an upgrade that never
    # regenerated the docs), and trusting it there would re-report work already
    # done — the very failure this fixes, in the opposite direction.
    #
    if [ -n "$_TRACKED_VERSION" ] && [ -n "$FROM_VERSION" ] \
        && _version_lt "${FROM_VERSION#v}" "${_TRACKED_VERSION#v}"; then
        _warn "Installed clone is $FROM_VERSION but this project's tracked assets were deployed from $_TRACKED_VERSION; using the tracked version as the upgrade FROM side"
        FROM_VERSION="$_TRACKED_VERSION"
    fi
fi
# Layer 2 reads this for its "Current version" line and the upgrade-guide
# range. Without it a client with no venv (the fresh-clone state) reported
# "Current version: unknown" although this script knew the answer.
if [ -n "$FROM_VERSION" ]; then
    export HOOKS_DAEMON_UPGRADE_PREVIOUS_VERSION="$FROM_VERSION"
fi

# Step 3c: Capture the OLD default config before the checkout overwrites it.
#
# Same reason as FROM_VERSION above, and the same deadline. Layer 2's config
# preservation diffs the user's config against "the default the previous
# version shipped" to decide which values are deliberate customisations and
# which are just the old defaults. Because this script checks the target out
# BEFORE invoking Layer 2, the example config Layer 2 finds on disk is the NEW
# one -- so every default the user had merely accepted looks like a deliberate
# choice, is preserved, and the new default never reaches them. Silent, and
# indistinguishable from correctly honouring a customisation.
#
# Preserved outside DAEMON_DIR because the checkout below is a `reset --hard`
# for a normal install, which would discard a copy kept inside the tree.
OLD_DEFAULT_EXAMPLE="$DAEMON_DIR/.claude/hooks-daemon.yaml.example"
if [ -f "$OLD_DEFAULT_EXAMPLE" ]; then
    HOOKS_DAEMON_OLD_DEFAULT_CONFIG="$(mktemp "${TMPDIR:-/tmp}/hooks_daemon_from_default_XXXXXX.yaml")"
    cp "$OLD_DEFAULT_EXAMPLE" "$HOOKS_DAEMON_OLD_DEFAULT_CONFIG"
    _PRESERVED_OLD_DEFAULT_TMP="$HOOKS_DAEMON_OLD_DEFAULT_CONFIG"
    # An exported path outlives the run that set it, so Layer 2 cannot tell a
    # baseline THIS run preserved from one left in the user's shell by an
    # earlier upgrade. Naming the owning process lets it say so: this one is
    # alive for as long as Layer 2 runs, a leftover names a process that has
    # exited.
    HOOKS_DAEMON_OLD_DEFAULT_PID=$$
    export HOOKS_DAEMON_OLD_DEFAULT_CONFIG HOOKS_DAEMON_OLD_DEFAULT_PID
    _ok "Preserved pre-upgrade config baseline for diffing"
fi

# Step 3d: Capture the OLD default settings.json, same deadline and same reason.
#
# The settings merge needs to tell a default the client merely ACCEPTED from one
# they deliberately chose, and the only thing that can say which is the file the
# previous version shipped. Settings differs from the config above in one way
# that makes it simpler: the daemon's own `.claude/settings.json` IS its shipped
# default, so there is no `.example` to resolve — copying that file before the
# checkout is the whole job. Without this the merge preserves every client value
# and upgrades none, which is safe but never delivers a new recommendation.
#
# Plan 00650: the shipped default is `.claude/settings.template.json`; a checkout
# from before that split shipped `.claude/settings.json` itself, so fall back.
OLD_DEFAULT_SETTINGS_SOURCE="$DAEMON_DIR/.claude/settings.template.json"
if [ ! -f "$OLD_DEFAULT_SETTINGS_SOURCE" ]; then
    OLD_DEFAULT_SETTINGS_SOURCE="$DAEMON_DIR/.claude/settings.json"
fi
if [ -f "$OLD_DEFAULT_SETTINGS_SOURCE" ]; then
    HOOKS_DAEMON_OLD_DEFAULT_SETTINGS="$(mktemp "${TMPDIR:-/tmp}/hooks_daemon_from_settings_XXXXXX.json")"
    cp "$OLD_DEFAULT_SETTINGS_SOURCE" "$HOOKS_DAEMON_OLD_DEFAULT_SETTINGS"
    _PRESERVED_OLD_DEFAULT_SETTINGS_TMP="$HOOKS_DAEMON_OLD_DEFAULT_SETTINGS"
    export HOOKS_DAEMON_OLD_DEFAULT_SETTINGS
    _ok "Preserved pre-upgrade settings baseline for merging"
fi

# Step 4: The daemon is stopped by Layer 2, through the CLI (ledger 00466 N245)
#
# This script signals no process. Its stop is Layer 2's Step 4, straight after
# the checkout below: daemon_control.sh's stop_daemon_safe, which runs the
# CLI's `stop`. That proves the pid before it signals: the owner's uid, a pidfd
# pin, a start before its PID file was written, and every spelling of the root.
# Running before the checkout with no venv, this script could only have
# matched a command line in shell, without any of that.

# Step 5: Fetch tags and determine target version
#
# --force is REQUIRED, not defensive. Without it, git refuses to update a local
# tag that already exists but points at a different object ("would clobber
# existing tag") and exits non-zero — which, under the `set -euo pipefail` at
# the top of this script, aborts the whole upgrade with an opaque message.
#
# That is exactly what an upstream history rewrite produces: every tag keeps its
# name and changes its hash. A client that has upgraded even once holds all 121
# tags at their pre-rewrite hashes, so without --force EVERY subsequent upgrade
# would fail for that client, permanently, with no self-service recovery.
#
# This script is fetched fresh from main HEAD by the skill shim on every run
# (Plan 00109), so this line protects the entire installed base as soon as it
# lands on main — including clients still running much older daemon versions.
_info "Fetching latest tags..."
# Plan 00376 review3 m2 / review4 MAJOR 3: a `url.<x>.insteadOf` rewrite (in
# any config scope, directly or through an include) or a config override in
# the environment silently changes where this fetch goes, and the Layer 2 this
# script launches comes from whatever it fetched. The config of the person
# running the upgrade is kept -- safe.directory, credential helpers and
# proxies live there -- but the environment overrides are dropped, origin must
# name exactly one URL, and a fetch URL that config rewrites to a DIFFERENT
# repository is refused. An https-to-ssh rewrite of the same repository passes.
unset GIT_CONFIG_PARAMETERS GIT_CONFIG_COUNT
for _git_config_name in "${!GIT_CONFIG_KEY_@}" "${!GIT_CONFIG_VALUE_@}"; do
    unset "$_git_config_name"
done
_ORIGIN_URLS="$(git -C "$DAEMON_DIR" config --get-all remote.origin.url)" \
    || _fail "The daemon clone has no origin remote: $DAEMON_DIR"
if [ "$(printf "%s\n" "$_ORIGIN_URLS" | wc -l)" -ne 1 ]; then
    _fail "Refusing to fetch: origin in $DAEMON_DIR names more than one URL:
$_ORIGIN_URLS"
fi
_FETCH_URL="$(git -C "$DAEMON_DIR" ls-remote --get-url origin)"
if [ "$(_remote_identity "$_ORIGIN_URLS")" != "$(_remote_identity "$_FETCH_URL")" ]; then
    _REWRITE_SOURCES=""
    if _REWRITE_SOURCES="$(git -C "$DAEMON_DIR" config --show-origin --get-regexp "^url\..*\.insteadof$")"; then
        _REWRITE_SOURCES="
Rewrites in effect:
$_REWRITE_SOURCES"
    fi
    _fail "Refusing to fetch: git configuration rewrites origin ($_ORIGIN_URLS) to $_FETCH_URL, a different repository. The upgrade runs code from what it fetches, so it only fetches from the repository origin names.$_REWRITE_SOURCES
If that is a mirror of the daemon repository, the owner can point origin at it directly: git -C \"$DAEMON_DIR\" remote set-url origin <mirror-url>"
fi
git -C "$DAEMON_DIR" fetch --tags --force --quiet

# Plan 00291: the guarded branch-install gate. First-party only: BOTH
# variables must be set, there is no positional spelling (a bare branch name
# is still normalised to a tag name below and fails), and exactly one of the
# two set is refused rather than ignored. scripts/install/branch_install.sh is
# the shared implementation Layer 2 sources; this script may be running from
# a curl-fetched copy with no library beside it, so it carries its own copy
# of the check -- keep the two in step.
#
# TARGET_VERSION is what Layer 2 checks out: a tag normally, the RESOLVED
# COMMIT for a branch install so Layer 2's own checkout cannot land on a
# stale local branch. TARGET_DISPLAY is what the operator reads and what the
# metadata block reports: the tag, or the vX.Y.Z+<ref>.<sha> stamp.
# TARGET_SEMVER is the bare release the target carries, for the manifest
# range below.
_TRACK_REF="${HOOKS_DAEMON_UNSAFE_TRACK_REF:-}"
_TRACK_REASON="${HOOKS_DAEMON_UNSAFE_TRACK_REF_BECAUSE:-}"
_BRANCH_INSTALL="false"

# Plan 00594 Task 5.1: --release is the one-step way back from a branch
# install. It targets the release a branch install recorded as installed before
# it (venv .daemon-metadata.json "last_release_tag"), else the latest tag, and
# runs as an ordinary release install, which needs no tracking variables and
# clears the tracking metadata.
if [ "$_RELEASE_ROUTE" = "true" ]; then
    if [ -n "$_TRACK_REF" ] || [ -n "$_TRACK_REASON" ]; then
        _fail "--release returns to a release and cannot be combined with the branch-install variables, refusing."
    fi
    if [ -n "$TARGET_VERSION" ]; then
        _fail "--release and a version argument ($TARGET_VERSION) cannot both be given: --release chooses the release itself, refusing."
    fi
    # Only the ACTIVE venv's record counts: other venvs (another Python, a
    # host or container view) stay on disk with records of older cycles. The
    # venv is named by the resolver the rest of the install uses.
    _RELEASE_RESOLVER="$DAEMON_DIR/scripts/install/venv_resolver.sh"
    _ACTIVE_VENV=""
    if [ -f "$_RELEASE_RESOLVER" ]; then
        # shellcheck source=install/venv_resolver.sh
        _ACTIVE_VENV="$(
            unset HOOKS_DAEMON_PYTHON HOOKS_DAEMON_VENV_PATH
            source "$_RELEASE_RESOLVER"
            resolve_existing_venv_dir "$DAEMON_DIR" 2>/dev/null
        )" || _ACTIVE_VENV=""
    fi
    if [ -n "$_ACTIVE_VENV" ] && [ -f "$_ACTIVE_VENV/.daemon-metadata.json" ] \
        && _recorded_tag="$(grep -o '"last_release_tag": *"v[0-9.]*"' "$_ACTIVE_VENV/.daemon-metadata.json")"; then
        TARGET_VERSION="$(cut -d'"' -f4 <<<"$_recorded_tag")"
    fi
    if [ -n "$TARGET_VERSION" ]; then
        _info "Returning to the release recorded before the branch install: $TARGET_VERSION"
    else
        _info "No earlier release was recorded; returning to the latest release."
    fi
fi
if [ -n "$_TRACK_REF" ] || [ -n "$_TRACK_REASON" ]; then
    if [ -z "$_TRACK_REF" ]; then
        _fail "HOOKS_DAEMON_UNSAFE_TRACK_REF_BECAUSE is set but HOOKS_DAEMON_UNSAFE_TRACK_REF is not: a branch install needs both, refusing."
    fi
    if [ -z "$_TRACK_REASON" ]; then
        _fail "HOOKS_DAEMON_UNSAFE_TRACK_REF is set but HOOKS_DAEMON_UNSAFE_TRACK_REF_BECAUSE is empty: a branch install needs a reason, refusing."
    fi
    if [ -n "$TARGET_VERSION" ]; then
        _fail "A version argument ($TARGET_VERSION) and HOOKS_DAEMON_UNSAFE_TRACK_REF ($_TRACK_REF) cannot both be given: the tracked ref IS the target, refusing."
    fi
    _BRANCH_INSTALL="true"
fi

TARGET_DISPLAY=""
TARGET_SEMVER=""
if [ "$_BRANCH_INSTALL" = "true" ]; then
    _info "Fetching tracked ref '$_TRACK_REF' from origin..."
    git -C "$DAEMON_DIR" fetch --force --quiet origin "$_TRACK_REF" \
        || _fail "Ref '$_TRACK_REF' not found on origin"
    TARGET_VERSION="$(git -C "$DAEMON_DIR" rev-parse FETCH_HEAD)"
    _TARGET_SHORT="$(git -C "$DAEMON_DIR" rev-parse --short FETCH_HEAD)"
    # Read the whole blob into a variable before parsing it: a reader that
    # stops at the version line would close a pipe git is still writing to,
    # and under pipefail that SIGPIPE (141) ends the install.
    _TARGET_PYPROJECT="$(git -C "$DAEMON_DIR" show "FETCH_HEAD:pyproject.toml")" \
        || _fail "Ref '$_TRACK_REF' carries no pyproject.toml"
    TARGET_SEMVER="$(awk -F'"' '/^version[[:space:]]*=/ {print $2; exit}' <<<"$_TARGET_PYPROJECT")"
    [ -n "$TARGET_SEMVER" ] || _fail "Ref '$_TRACK_REF' carries no [project].version in pyproject.toml"
    TARGET_SEMVER="v$TARGET_SEMVER"
    TARGET_DISPLAY="${TARGET_SEMVER}+${_TRACK_REF//\//-}.${_TARGET_SHORT}"
else
    if [ -z "$TARGET_VERSION" ]; then
        # Highest VERSION, as version_check orders it: the newest commit's tag
        # is a patch release on an older line as often as it is the latest.
        _ALL_RELEASE_TAGS="$(git -C "$DAEMON_DIR" tag --list 'v[0-9]*' --sort=-v:refname)" || _ALL_RELEASE_TAGS=""
        TARGET_VERSION="${_ALL_RELEASE_TAGS%%$'\n'*}"
        if [ -z "$TARGET_VERSION" ]; then
            _fail "No tags found. Specify a version explicitly."
        fi
    fi

    # Normalise version: prepend 'v' if missing
    if [[ -n "$TARGET_VERSION" && ! "$TARGET_VERSION" =~ ^v ]]; then
        TARGET_VERSION="v${TARGET_VERSION}"
    fi
    TARGET_DISPLAY="$TARGET_VERSION"
    TARGET_SEMVER="$TARGET_VERSION"
fi

# --verify --quiet answers "does this name a commit?" by exit status alone and
# keeps stderr open for anything else git has to say; stdout is only the sha.
git -C "$DAEMON_DIR" rev-parse --verify --quiet "${TARGET_VERSION}^{commit}" > /dev/null || \
    _fail "Version $TARGET_VERSION not found"
if [ "$_BRANCH_INSTALL" = "true" ]; then
    echo ""
    echo "=========================================================================="
    echo "  WARNING: NON-RELEASE INSTALL (guarded branch install)"
    echo "  Tracking ref : $_TRACK_REF @ $_TARGET_SHORT"
    echo "  Install stamp: $TARGET_DISPLAY"
    echo "  Reason       : $_TRACK_REASON"
    echo "  This is not a release. No rollback guarantee, no upgrade-guide coverage"
    echo "  until the release that contains it ships. status and every new session"
    echo "  will flag this install until it is reinstalled from a release tag."
    echo "=========================================================================="
    echo ""
    _ok "Target: $TARGET_DISPLAY"
else
    _ok "Target version: $TARGET_VERSION"
fi

# --unattended refusals that need the resolved target. They run before
# anything is checked out, so a refusal leaves the clone exactly as it was.
# The attempt record is how an unattended run that ended badly is remembered:
# the same version is never tried unattended again (the daemon's version check
# reads these records too).
_ATTEMPT_DIR="$DAEMON_DIR/untracked/auto-upgrade"
_ATTEMPT_FILE="$_ATTEMPT_DIR/${TARGET_VERSION}.state"
_SEMVER_RE='^v?[0-9]+\.[0-9]+\.[0-9]+$'
if [ "$_UNATTENDED" = "true" ]; then
    if [[ ! "$TARGET_VERSION" =~ $_SEMVER_RE ]]; then
        _needs_human "the target $TARGET_DISPLAY is not a plain X.Y.Z release"
    fi
    # What earlier runs left behind comes first: it names the real reason.
    # `-L` as well as `-e`: `-e` follows a symlink, so a dangling or looping one
    # at either path would otherwise read as absent and fail open.
    if { [ -e "$_ATTEMPT_DIR" ] || [ -L "$_ATTEMPT_DIR" ]; } && [ ! -d "$_ATTEMPT_DIR" ]; then
        _needs_human "$_ATTEMPT_DIR is not a directory, so no halt file or attempt record can be written there; a person must check the install"
    fi
    if [ -e "$_ATTEMPT_DIR/halted" ] || [ -L "$_ATTEMPT_DIR/halted" ]; then
        _needs_human "an earlier unattended rollback failed and left $_ATTEMPT_DIR/halted; a person must check the install and remove that file"
    fi
    if [ -e "$_ATTEMPT_FILE" ] || [ -L "$_ATTEMPT_FILE" ]; then
        _needs_human "an earlier unattended attempt to reach $TARGET_VERSION ended badly (record: $_ATTEMPT_FILE)"
    fi
    if [[ ! "$_CLONE_VERSION" =~ $_SEMVER_RE ]]; then
        _needs_human "the installed clone's version (${_CLONE_VERSION:-unknown}) cannot be read, so the size of the jump cannot be judged"
    fi
    if _version_lt "${TARGET_VERSION#v}" "${_CLONE_VERSION#v}"; then
        _fail "--unattended never downgrades: $TARGET_VERSION is older than the installed $_CLONE_VERSION, refusing."
    fi
    if ! _version_lt "${_CLONE_VERSION#v}" "${TARGET_VERSION#v}"; then
        _fail "--unattended installs only a strictly newer release: $TARGET_VERSION is the installed $_CLONE_VERSION, refusing."
    fi
    _FROM_MAJOR="${_CLONE_VERSION#v}"
    _FROM_MAJOR="${_FROM_MAJOR%%.*}"
    _TARGET_MAJOR="${TARGET_VERSION#v}"
    _TARGET_MAJOR="${_TARGET_MAJOR%%.*}"
    if [ "$_TARGET_MAJOR" -gt "$_FROM_MAJOR" ]; then
        _needs_human "$_CLONE_VERSION -> $TARGET_VERSION is a MAJOR version bump"
    fi
    # Only a target whose Layer 2 enforces the unattended rules may be installed
    # unattended. Read from the object database, before the checkout.
    _TARGET_LAYER2="$(git -C "$DAEMON_DIR" show "$TARGET_VERSION:scripts/upgrade_version.sh" 2>&1)" \
        || _needs_human "the target's upgrade script cannot be read ($TARGET_VERSION)"
    if ! grep -qx 'readonly LAYER2_SUPPORTS_UNATTENDED=1' <<< "$_TARGET_LAYER2"; then
        _needs_human "$TARGET_VERSION predates --unattended, so its upgrade script cannot enforce the unattended rules"
    fi
fi

# _write_attempt_record <status> <detail> - remember an unattended attempt that
# did not succeed. Atomic (temp file, then rename); the directory is under the
# clone's gitignored untracked/, which Layer 2's snapshot restore never touches.
_write_attempt_record() {
    local _status="$1" _detail="${2//[$'\r\n']/ }" _tmp
    mkdir -p "$_ATTEMPT_DIR" || return 1
    _tmp="$_ATTEMPT_FILE.tmp.$$"
    printf 'status=%s\ntarget=%s\nfrom=%s\ndetail=%s\n' \
        "$_status" "${TARGET_VERSION#v}" "${FROM_VERSION#v}" "$_detail" > "$_tmp" || return 1
    mv -f "$_tmp" "$_ATTEMPT_FILE"
}

# _clear_attempt_records - after a success, forget the records for every version
# up to and including the one just reached.
_clear_attempt_records() {
    local _record _name
    [[ "$TARGET_VERSION" =~ $_SEMVER_RE ]] || return 0
    for _record in "$_ATTEMPT_DIR"/v*.state; do
        [ -f "$_record" ] || continue
        _name="$(basename "$_record" .state)"
        [[ "$_name" =~ $_SEMVER_RE ]] || continue
        if ! _version_lt "${TARGET_VERSION#v}" "${_name#v}"; then
            rm -f "$_record"
        fi
    done
}

# Step 6: Land the daemon dir on the target version FIRST (before Layer 2).
#
# The two modes get DIFFERENT commands because $DAEMON_DIR means two very
# different things (see Step 3).
#
# CLIENT INSTALL -- $DAEMON_DIR is <project>/.claude/hooks-daemon, an upstream
# dependency this project's own guidance declares off-limits ("Do NOT edit
# anything inside .claude/hooks-daemon/; changes will be overwritten on the
# next upgrade"). Local drift there is never precious. A plain
# `git checkout <tag>` disagrees and treats it as precious: it ABORTS when a
# tracked file was modified locally, and again when an untracked file would be
# overwritten by the tag. Either abort strands the client on an old daemon with
# no self-service recovery. `reset --hard` writes the tag's tree
# unconditionally and has neither failure mode.
#
# This supersedes a hand-rolled deletion of a stray untracked uv.lock that used
# to sit here (Plan 00109 Phase 2.3, itself migrated from Plan 00104 Issue #3).
# That was one filename, fixed by name, because that one file had been observed
# blocking checkout -- every other stray file with the same shape still
# stranded the client. The forced reset covers all of them, so the special case
# is now dead code rather than a safety net.
#
# A self-install, where the repository is the developer's own, never gets here: it is refused
# above, before anything changes.
#
# Pinned by tests/integration/test_upgrade_sh_forced_checkout.py, which
# extracts the client invocation from this file and runs it against dirty
# fixtures -- reverting to a plain checkout fails those tests.
# Plan 00376 Task 1.2: the commit this checkout moves away from. Layer 2's
# pre-deploy gate can stop the upgrade before anything is deployed and put
# the daemon dir back on the INSTALLED version; this ref is its last resort
# when neither the venv stamp nor HOOKS-DAEMON.md names one. Handed over in
# the Step 8 handoff file, never in the environment.
_PREVIOUS_REF="$(git -C "$DAEMON_DIR" rev-parse HEAD)"

_info "Checking out $TARGET_DISPLAY..."
git -C "$DAEMON_DIR" reset --hard --quiet "$TARGET_VERSION"
_ok "Checked out $TARGET_DISPLAY"

# Step 7: Clean up nested install artifacts
# When daemon repo has .claude/ in git (self-install dogfooding), normal installs
# can end up with runtime artifacts at the wrong path:
#   .claude/hooks-daemon/.claude/hooks-daemon/untracked/ (socket, pid, log files)
# This is a nested install artifact, not a legitimate directory.
NESTED_INSTALL="$DAEMON_DIR/.claude/hooks-daemon"
if [ -d "$NESTED_INSTALL" ]; then
    _warn "Cleaning up nested install artifacts: $NESTED_INSTALL"
    rm -rf "$NESTED_INSTALL"
    _ok "Nested install artifacts removed"
fi

# Step 8: Delegate to Layer 2 (now available after checkout)
#
# Plan 00109 Phase 1.3: invoke Layer 2 as a child process (NOT exec), capture
# its exit code, and on success emit a sentinel-wrapped UPGRADE_METADATA
# block on stdout. The block is the contract between this script and the
# project agent that follows up with an atomic `hooks daemon upgrade` commit.
LAYER2_SCRIPT="$DAEMON_DIR/scripts/upgrade_version.sh"

if [ ! -f "$LAYER2_SCRIPT" ]; then
    _fail "Layer 2 upgrader not found at: $LAYER2_SCRIPT
Target version $TARGET_DISPLAY does not include the upgrade system.
Use a fresh install instead: see CLAUDE/LLM-INSTALL.md"
fi

_info "Delegating to version-specific upgrader..."
# Plan 00376 review MAJOR 4: the handoff to Layer 2 is a one-shot file in a
# private directory this run creates, holding this shell's PID and the
# previous ref, passed by PATH. Layer 2 believes it only when its parent
# wrote it, and deletes it on reading, so an exported variable naming some
# other file hands nothing over. Only then does Layer 2 read UPGRADE_FLAGS.
_HANDOFF_DIR="$(mktemp -d "${TMPDIR:-/tmp}/hooks_daemon_upgrade_handoff_XXXXXX")"
HOOKS_DAEMON_UPGRADE_HANDOFF="$_HANDOFF_DIR/handoff"
(umask 077 && printf '%s %s\n' "$$" "$_PREVIOUS_REF" > "$HOOKS_DAEMON_UPGRADE_HANDOFF")
export HOOKS_DAEMON_UPGRADE_HANDOFF
# GitHub #977: where Layer 2 records a failed relay binary step before it exits 4
# (see _RELAY_STEP_FAILED_MARK). In the private directory, so the EXIT trap removes it.
HOOKS_DAEMON_RELAY_STATUS_FILE="$_HANDOFF_DIR/relay-status"
export HOOKS_DAEMON_RELAY_STATUS_FILE
# review2 MAJOR 1 (residual): `bash "$LAYER2_SCRIPT"` used to resolve `bash`
# from the caller's own PATH, so a caller able to plant a fake `bash` ahead
# of the real one controlled what interpreted Layer 2 before its own
# `_sanitise_layer2_env` ever got to run. review3 MAJOR 2: PATH was only
# half of it -- BASH_ENV/ENV run inside Layer 2 before that function gets a
# say, and no importing shell can strip an exported function (BASH_FUNC_*)
# from what it hands a child; the name it lands under is not predictable
# enough to `env -u` it away. `env_sanitise.sh` (sourced from the
# CHECKED-OUT target -- it is always present by this point, the same tree
# $LAYER2_SCRIPT itself is read from) resolves both `bash` and `env` from a
# fixed, root-owned, non-group/world-writable system location, the same
# trust check the gate subprocess already used; launching through `env -i`
# with an explicit allowlist means nothing not on that list reaches Layer 2
# at all. A target predating this file (a downgrade below the release that
# introduced it) has no such resolver to fall back on, so a bare `bash` from
# the caller's PATH is used there -- the same behaviour this replaces, not a
# new gap.
_LAYER2_BASH="bash"
_LAYER2_LAUNCH=("$_LAYER2_BASH")
_ENV_SANITISE_SH="$DAEMON_DIR/scripts/install/env_sanitise.sh"
if [ -f "$_ENV_SANITISE_SH" ]; then
    # shellcheck source=install/env_sanitise.sh
    source "$_ENV_SANITISE_SH"
    if _trusted_bash="$(_gate_tool bash)"; then
        _LAYER2_BASH="$_trusted_bash"
    else
        _fail "No trusted bash found in a fixed system location (\$GATE_SAFE_PATH). The upgrade never launches Layer 2 on a bash an environment variable or the caller's PATH names; install bash in one of those locations (or link one there)."
    fi
    if _trusted_env="$(_gate_tool env)"; then
        # DATA the rest of the upgrade legitimately needs (building a venv,
        # running uv, deploying files) -- never a variable that steers what
        # code runs or which tools answer for it. Only what is explicitly
        # listed here survives `env -i`; everything else, including
        # BASH_ENV/ENV and any BASH_FUNC_*, does not. Each group says why it
        # is kept. The steering members (HOOKS_DAEMON_PYTHON,
        # HOOKS_DAEMON_VENV_PATH, HOME, TMPDIR, HOSTNAME, the handover names,
        # UV index/config, proxies, CA bundles) are the human's to set per
        # run, never an agent's.
        _LAYER2_ENV_ALLOWLIST=(
            "PATH=$(_gate_trusted_path)"
            "HOOKS_DAEMON_UPGRADE_HANDOFF=$HOOKS_DAEMON_UPGRADE_HANDOFF"
            "HOOKS_DAEMON_RELAY_STATUS_FILE=$HOOKS_DAEMON_RELAY_STATUS_FILE"
            "UPGRADE_FLAGS=$UPGRADE_FLAGS"
        )
        _LAYER2_KEPT_NAMES=(
            # The session: where files go, the locale, who is running it.
            HOME LANG LC_ALL LC_CTYPE TMPDIR USER LOGNAME TERM NO_COLOR
            # Reaching the package index at all behind a proxy or private CA.
            HTTP_PROXY HTTPS_PROXY NO_PROXY http_proxy https_proxy no_proxy
            SSL_CERT_FILE REQUESTS_CA_BUNDLE CURL_CA_BUNDLE XDG_CACHE_HOME
            # Where pipx puts uv (default ~/.local/bin), searched by Layer 2's
            # uv lookup like the other fixed locations.
            PIPX_BIN_DIR
            # This script's own handover (Steps 3b-3d): the pre-checkout
            # version and the old default config/settings baselines.
            HOOKS_DAEMON_UPGRADE_PREVIOUS_VERSION
            HOOKS_DAEMON_OLD_DEFAULT_CONFIG HOOKS_DAEMON_OLD_DEFAULT_PID
            HOOKS_DAEMON_OLD_DEFAULT_SETTINGS
            # Operator overrides for the daemon's interpreter and venv. Layer 2
            # resolves the INSTALLED version with both unset, so neither feeds
            # the gate; daemon control keeps honouring them.
            HOOKS_DAEMON_PYTHON HOOKS_DAEMON_VENV_PATH
            # The guarded branch install (Plan 00291), re-validated above and
            # gated with --include-unreleased.
            HOOKS_DAEMON_UNSAFE_TRACK_REF HOOKS_DAEMON_UNSAFE_TRACK_REF_BECAUSE
            # venv build and lock tuning, and whether CI builds a venv at all.
            HOOKS_DAEMON_VENV_BUILD_TIMEOUT HOOKS_DAEMON_VENV_PROBE_TIMEOUT
            HOOKS_DAEMON_VENV_LOCK_TIMEOUT HOOKS_DAEMON_VENV_LOCK_STALE_SECONDS
            HOOKS_DAEMON_VENV_LOCK_HEARTBEAT_SECONDS HOOKS_DAEMON_VENV_LOCK_BACKEND
            HOOKS_DAEMON_SKIP_VENV_BOOTSTRAP CI VERBOSE
            # The daemon Layer 2 restarts reads these for its socket and PID
            # paths and its logging: without them it listens where the hooks
            # never look.
            HOSTNAME XDG_RUNTIME_DIR HOOKS_DAEMON_ROOT_DIR HOOKS_DAEMON_MODE
            CLAUDE_HOOKS_SOCKET_PATH CLAUDE_HOOKS_PID_PATH
            HOOKS_DAEMON_EVENTS_DIR HOOKS_DAEMON_LOG_LEVEL
            HOOKS_DAEMON_INPUT_VALIDATION HOOKS_DAEMON_VALIDATION_STRICT
        )
        # Dropped on purpose: HOOKS_DAEMON_UPGRADE_SECOND_PASS,
        # HOOKS_DAEMON_COMPAT_CHECK_DONE and HOOKS_DAEMON_VENV_LOCK_INHERITED
        # are Layer 2's own internal state, which a caller must never preset;
        # HOOKS_DAEMON_DOCKERENV_PATH/_CONTAINERENV_PATH are test seams; PIP_*
        # has no reader (the venv is built by `uv`, which reads UV_* only).
        for _allow_name in "${_LAYER2_KEPT_NAMES[@]}"; do
            if [ -n "${!_allow_name+x}" ]; then
                _LAYER2_ENV_ALLOWLIST+=("$_allow_name=${!_allow_name}")
            fi
        done
        # uv's own settings (link mode, cache, index for a private mirror).
        # UV_PYTHON is inert: Layer 2 always passes --python.
        for _allow_name in "${!UV_@}"; do
            _LAYER2_ENV_ALLOWLIST+=("$_allow_name=${!_allow_name}")
        done
        _LAYER2_LAUNCH=("$_trusted_env" -i "${_LAYER2_ENV_ALLOWLIST[@]}" "$_LAYER2_BASH")
    else
        _fail "No trusted env found in a fixed system location (\$GATE_SAFE_PATH). The upgrade never launches Layer 2 through a caller-named env; install env in one of those locations (or link one there)."
    fi
else
    _LAYER2_LAUNCH=("$_LAYER2_BASH")
fi
# Non-zero = abort without emitting metadata, with Layer 2's own exit code:
# the pre-deploy gate's stop codes tell the caller WHY it stopped. Captured
# with `||`, not inside `if !`, where $? is the negation's status (always 0).
export UPGRADE_FLAGS
# Plan 00493: Layer 2 writes `hooks-daemon.yaml.backup-<timestamp>`; the summary
# below needs THIS run's backup, so remember which ones exist beforehand.
_PRE_UPGRADE_BACKUPS=""
for _prior_backup in "$PROJECT_ROOT"/.claude/hooks-daemon.yaml.backup-*; do
    if [ -f "$_prior_backup" ]; then
        _PRE_UPGRADE_BACKUPS="${_PRE_UPGRADE_BACKUPS}${_prior_backup}"$'\n'
    fi
done
LAYER2_EXIT=0
_LAYER2_ARGS=("$PROJECT_ROOT" "$DAEMON_DIR" "$TARGET_VERSION")
if [ -n "$UV_OVERRIDE" ]; then
    _LAYER2_ARGS+=(--uv "$UV_OVERRIDE")
fi
# Layer 2 runs as the lock's writer: it holds the lock for as long as it lives,
# so neither a signal to this process nor its outright death frees the lock
# under a running Layer 2.
_upgrade_lock_run_writer "${_LAYER2_LAUNCH[@]}" "$LAYER2_SCRIPT" "${_LAYER2_ARGS[@]}" || LAYER2_EXIT=$?
# A marked exit 4 is an upgrade that happened with a failed relay binary step
# (GitHub #977): nothing was rolled back, so it is not a failed attempt. Layer 1
# carries on (records cleared, metadata emitted) and ends with the same 4.
_LAYER1_FINAL_EXIT=0
if [ "$LAYER2_EXIT" -eq "$_RELAY_STEP_FAILED_EXIT" ] \
    && [ -f "$HOOKS_DAEMON_RELAY_STATUS_FILE" ] \
    && [ "$(< "$HOOKS_DAEMON_RELAY_STATUS_FILE")" = "$_RELAY_STEP_FAILED_MARK" ]; then
    _LAYER1_FINAL_EXIT="$LAYER2_EXIT"
    LAYER2_EXIT=0
fi
if [ "$LAYER2_EXIT" -ne 0 ]; then
    # Exit 0 is success; 3 is the reading stop (a person confirms and re-runs);
    # 75 is a held lock. Anything else an unattended run ends with is
    # remembered, so it is not tried again.
    if [ "$_UNATTENDED" = "true" ] && [ "$LAYER2_EXIT" -ne 3 ] && [ "$LAYER2_EXIT" -ne "$_LOCK_HELD_EXIT" ]; then
        if [ "$LAYER2_EXIT" -eq "$_NEEDS_HUMAN_EXIT" ]; then
            _write_attempt_record "needs-human" "the upgrade script stopped for a person (exit 5)"
        else
            _write_attempt_record "failed" "the upgrade script ended with exit $LAYER2_EXIT and was rolled back or left for a person"
        fi
    fi
    _upgrade_lock_release
    exit "$LAYER2_EXIT"
fi
_clear_attempt_records

# ------------------------------------------------------------
# Emit UPGRADE_METADATA (Plan 00109 Decision 2)
#
# Format: sentinel-wrapped key=value block on stdout. Every required field
# is present; values may be empty for modified_files and config_diff_summary
# on idempotent upgrades. Parsed by the project agent — see
# src/claude_code_hooks_daemon/skills/hooks-daemon/upgrade.md.
# ------------------------------------------------------------

# Resolve the daemon's venv python (fingerprint-keyed; first match wins).
# Plan 00124: the venv is keyed WITH the project-path slug
# (venv-{slug}-py{MM}-{hash}), so the slug precedes the py3 marker. Glob for
# the embedded py3 fingerprint rather than a leading 'venv-py' so both slugged
# and legacy slug-less names match.
#
# canonical-resolver-exempt: metadata emission runs at the tail of an upgrade
# while DAEMON_DIR is on an arbitrary checked-out target tag; it must stay
# dependency-light and non-fatal (no paths.py spawn) — a best-effort glob is
# intentional here, matching the pre-Plan-00124 behaviour that used a bare
# 'venv-py*' glob for the same reason.
#
# The glob hit is only recorded when venv_python_usable (scripts/lib/resolve_venv.sh)
# accepts it: the resolver later trusts this metadata, so it must never name a
# venv whose bin/python no longer runs the major.minor its pyvenv.cfg records.
# The library is sourced non-fatally from the daemon dir, else beside this
# script; with no gate available nothing is recorded rather than an unverified path.
for _gate_lib in "$DAEMON_DIR/scripts/lib/resolve_venv.sh" \
    "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/resolve_venv.sh"; do
    if [ -f "$_gate_lib" ]; then
        # shellcheck source=lib/resolve_venv.sh
        if ! . "$_gate_lib" > /dev/null; then
            _info "Could not load $_gate_lib; trying the next venv gate location"
        fi
    fi
    if declare -F venv_python_usable > /dev/null; then
        break
    fi
done
_metadata_venv_python=""
if declare -F venv_python_usable > /dev/null; then
    for _candidate in "$DAEMON_DIR"/untracked/venv-*py3*/bin/python; do
        if venv_python_usable "$_candidate"; then
            _metadata_venv_python="$_candidate"
            break
        fi
    done
fi

_metadata_python_version=""
_metadata_python_path=""
_metadata_venv_path=""
if [ -n "$_metadata_venv_python" ]; then
    if _pv_out="$("$_metadata_venv_python" -c 'import sys; print(".".join(str(x) for x in sys.version_info[:3]))' 2>/dev/null)"; then
        _metadata_python_version="$_pv_out"
    fi
    _metadata_python_path="$_metadata_venv_python"
    _metadata_venv_path="$(dirname "$(dirname "$_metadata_venv_python")")"
fi

# Host: prefer $HOSTNAME (set by container runtimes and test fixtures), fall
# back to hostname(1) for bare-metal hosts that don't export it.
_metadata_host="${HOSTNAME:-}"
if [ -z "$_metadata_host" ]; then
    if _hn_out="$(hostname 2>/dev/null)"; then
        _metadata_host="$_hn_out"
    else
        _metadata_host="unknown"
    fi
fi

# modified_files: comma-separated paths, relative to $PROJECT_ROOT, that THIS
# upgrade created, modified or deleted (both sides of a rename): dirty now and
# either clean before Step 1b's snapshot or with different content since. A
# file another agent left uncommitted is never listed. Empty when the snapshot
# could not be taken (a warning said so) or the upgrade changed nothing.
_metadata_modified_files=""
if [ "$_PRE_UPGRADE_DIRTY_TAKEN" = "true" ]; then
    if _changed_out="$(_upgrade_changed_paths "$PROJECT_ROOT" "$_PRE_UPGRADE_DIRTY")"; then
        _metadata_modified_files="$_changed_out"
    else
        _warn "Could not list the files this upgrade changed; modified_files is empty, so name them yourself"
    fi
fi

# Newest hooks-daemon.yaml.backup-<timestamp> that this run created (the
# timestamp format sorts lexically, so the glob's last match is the newest).
# Empty when this run wrote none.
_find_new_config_backup() {
    local _found="" _candidate
    for _candidate in "$PROJECT_ROOT"/.claude/hooks-daemon.yaml.backup-*; do
        if [ -f "$_candidate" ] && ! printf '%s' "$_PRE_UPGRADE_BACKUPS" | grep -qxF -- "$_candidate"; then
            _found="$_candidate"
        fi
    done
    printf '%s' "$_found"
}

# config_diff_summary: human-readable summary of hooks-daemon.yaml changes.
# Layer 2's installer writes hooks-daemon.yaml.backup-<timestamp> before
# applying config migration (scripts/install/config_preserve.sh backup_config).
# No new backup = the file was not touched this run. The summary can still not
# say "no config changes" when the effective handler set changed (below).
_metadata_config_summary="no config changes"
_metadata_config_file="$PROJECT_ROOT/.claude/hooks-daemon.yaml"
_metadata_config_backup="$(_find_new_config_backup)"
if [ -n "$_metadata_config_backup" ] && [ -f "$_metadata_config_file" ]; then
    # Capture diff output via `if cmd=$(...); then`. diff returns 0 when
    # files are identical, 1 when they differ. awk counts diff markers and
    # always exits 0 (even with zero matches via END {print c+0}).
    if _diff_text="$(diff "$_metadata_config_backup" "$_metadata_config_file" 2>/dev/null)"; then
        : # files identical — keep "no config changes"
    else
        _diff_count="$(printf '%s\n' "$_diff_text" | awk '/^[<>]/ {c++} END {print c+0}')"
        _metadata_config_summary="${_diff_count} lines changed"
    fi

    # Plan 00362: name the handler keys the merge moved to a pseudo-event, so
    # a relocation is recorded in the summary rather than hidden inside a line
    # count. The audit compares the backup with the written config. It exits
    # 1 when stale keys REMAIN, which is not a failure here — the JSON is
    # still complete — so the rc is recorded and only rc 2 (error) skips.
    if [ -n "$_metadata_venv_python" ]; then
        _audit_rc=0
        _audit_json=""
        if _audit_json="$("$_metadata_venv_python" -m claude_code_hooks_daemon.daemon.cli \
            audit-handler-keys \
            --config "$_metadata_config_file" \
            --migrated-from "$_metadata_config_backup" \
            --format json)"; then
            _audit_rc=0
        else
            _audit_rc=$?
        fi
        if [ "$_audit_rc" -ne 2 ] && [ -n "$_audit_json" ]; then
            _moved_out=""
            if _moved_out="$(printf '%s' "$_audit_json" | "$_metadata_venv_python" -c "
import json, sys
data = json.loads(sys.stdin.read())
print('; '.join(m['summary'] for m in data.get('applied_migrations', [])))
")"; then
                if [ -n "$_moved_out" ]; then
                    _metadata_config_summary="${_metadata_config_summary}; moved: ${_moved_out}"
                fi
            else
                _warn "Could not read the handler-key audit output; summary omits moved keys."
            fi
        fi
    fi
fi

# ------------------------------------------------------------
# Project-doc reconciliation summary (truth-changes)
# ------------------------------------------------------------
# Run `check-truth-changes` and surface the result with a prominent header
# so an agent running the bare script (not following upgrade.md step 4)
# still SEES that project docs may need reconciling. Printed to stdout
# BEFORE the UPGRADE_METADATA sentinel so it never pollutes the
# machine-parsed block.
#
# FROM_VERSION/TARGET_SEMVER both carry a leading `v`; the CLI's
# _parse_version does NOT strip it, so we pass the `#v`-stripped values.
# TARGET_SEMVER rather than TARGET_VERSION: for a branch install the latter
# is a commit, and the range wants the release the branch is heading for.
# A branch install's CLI includes the UNRELEASED manifests by itself, from
# its own install stamp (Plan 00291 Task 2.3).
#
# Both summaries need a FROM side. Without one (a fresh clone whose committed
# docs carry no stamp) the range cannot be formed, so say so once instead of
# letting each command fail on an empty --from.
if [ -z "$FROM_VERSION" ]; then
    _warn "Previous version unknown, so the truth-changes and config-options summaries are skipped. Re-run them with --from <your previous version> --to ${TARGET_SEMVER#v} once you know it."
fi
if [ -z "$FROM_VERSION" ]; then
    _metadata_venv_python=""
fi
if [ -n "$_metadata_venv_python" ]; then
    # check-truth-changes exits 1 when changes exist (normal!), 0 when none,
    # 2 on error. `set -euo pipefail` is active, so capture rc via the
    # `if cmd; then ... else _rc=$?` idiom: the command substitution runs
    # inside the `if` condition where a non-zero exit does NOT trip errexit,
    # and we record the exact rc in the else branch.
    _truth_rc=0
    # Plan 00329: the command writes its full report under the project's
    # untracked/ and prints a bounded summary, so this block stays small
    # however wide the span; --project-root pins where the files go.
    if _truth_out="$("$_metadata_venv_python" -m claude_code_hooks_daemon.daemon.cli \
        check-truth-changes \
        --from "${FROM_VERSION#v}" \
        --to "${TARGET_SEMVER#v}" \
        --project-root "$PROJECT_ROOT" 2>&1)"; then
        _truth_rc=0
    else
        _truth_rc=$?
    fi
    # A target older than the offload does not know --project-root (exit 2):
    # ask it the pre-offload way rather than report the summary unavailable.
    if [ "$_truth_rc" -eq 2 ]; then
        if _truth_out="$("$_metadata_venv_python" -m claude_code_hooks_daemon.daemon.cli \
            check-truth-changes \
            --from "${FROM_VERSION#v}" \
            --to "${TARGET_VERSION#v}" 2>&1)"; then
            _truth_rc=0
        else
            _truth_rc=$?
        fi
    fi

    if [ "$_truth_rc" -eq 1 ]; then
        echo ""
        _info "${_BOLD}Project-doc reconciliation needed${_NC}"
        echo "$_truth_out"
        _info "Reconcile your project's own docs per upgrade.md step 4."
        _info "Re-run manually: \"$_metadata_venv_python\" -m claude_code_hooks_daemon.daemon.cli check-truth-changes --from ${FROM_VERSION#v} --to ${TARGET_SEMVER#v} --project-root \"$PROJECT_ROOT\""
    elif [ "$_truth_rc" -eq 0 ]; then
        _ok "Project-doc reconciliation: no changes needed for this upgrade."
    else
        _warn "Project-doc reconciliation summary unavailable (check-truth-changes exit $_truth_rc; older target?)."
    fi
fi

# ------------------------------------------------------------
# Newly-available / recommended config options (config-changes)
# ------------------------------------------------------------
# Mirror of the truth-changes block above (Plan 00133). Surfaces dormant opt-in
# features and default flips for the crossed range so a feature never ships
# silently dormant — even when the agent runs the bare script instead of
# following upgrade.md step 5. Printed to stdout BEFORE the UPGRADE_METADATA
# sentinel so it never pollutes the machine-parsed block. Config path is passed
# explicitly so resolution does not depend on cwd.
if [ -n "$_metadata_venv_python" ]; then
    # check-config-migrations exits 1 when there are suggestions (normal!),
    # 0 when none, 2 on error. Same `if cmd; then ... else _rc=$?` idiom as
    # above so `set -euo pipefail` does not trip on the expected non-zero rc.
    _cfg_rc=0
    if _cfg_out="$("$_metadata_venv_python" -m claude_code_hooks_daemon.daemon.cli \
        check-config-migrations \
        --from "${FROM_VERSION#v}" \
        --to "${TARGET_SEMVER#v}" \
        --config "$PROJECT_ROOT/.claude/hooks-daemon.yaml" \
        --project-root "$PROJECT_ROOT" 2>&1)"; then
        _cfg_rc=0
    else
        _cfg_rc=$?
    fi
    if [ "$_cfg_rc" -eq 2 ]; then
        if _cfg_out="$("$_metadata_venv_python" -m claude_code_hooks_daemon.daemon.cli \
            check-config-migrations \
            --from "${FROM_VERSION#v}" \
            --to "${TARGET_VERSION#v}" \
            --config "$PROJECT_ROOT/.claude/hooks-daemon.yaml" 2>&1)"; then
            _cfg_rc=0
        else
            _cfg_rc=$?
        fi
    fi

    if [ "$_cfg_rc" -eq 1 ]; then
        echo ""
        _info "${_BOLD}Newly-available / recommended config options${_NC}"
        echo "$_cfg_out"
        _info "Review per upgrade.md step 5. Enabling is your choice; the only edit the upgrade makes to your config is restoring the opt-in handlers that ran before (reported below)."
        _info "Re-run manually: \"$_metadata_venv_python\" -m claude_code_hooks_daemon.daemon.cli check-config-migrations --from ${FROM_VERSION#v} --to ${TARGET_SEMVER#v} --project-root \"$PROJECT_ROOT\""
    elif [ "$_cfg_rc" -eq 0 ]; then
        _ok "Config options: nothing new to enable for this upgrade."
    else
        _warn "Config-options summary unavailable (check-config-migrations exit $_cfg_rc; older target?)."
    fi
fi

# ------------------------------------------------------------
# Version change and effective handler set (Plan 00493)
# ------------------------------------------------------------
# A rule change can switch handlers off while the config file stays byte
# identical, so neither the file diff above nor a manifest entry can say so.
# check-effective-handlers resolves THIS project's config under the old and the
# new version's rules and names every handler that stops or starts running.
# Exit 1 = changes (normal!), 0 none, 2 error or an older target, 3 the config
# is not valid YAML (reported as a config error, never as a handler change).
echo ""
_info "${_BOLD}Daemon version: ${FROM_VERSION:-unknown} -> ${TARGET_DISPLAY}${_NC}"
_metadata_handler_changes=""
if [ -n "$_metadata_venv_python" ]; then
    _run_effective_handlers() {
        "$_metadata_venv_python" -m claude_code_hooks_daemon.daemon.cli \
            check-effective-handlers \
            --from "${FROM_VERSION#v}" \
            --to "${TARGET_SEMVER#v}" \
            --config "$_metadata_config_file" "$@" 2>&1
    }
    # --apply restores the handlers that ran before (N360, owner ruling C6). A
    # target that predates the flag rejects it with exit 2; run again without
    # it so the report is not lost.
    _eff_rc=0
    if _eff_out="$(_run_effective_handlers --apply)"; then
        _eff_rc=0
    else
        _eff_rc=$?
    fi
    if [ "$_eff_rc" -eq 2 ]; then
        if _eff_out="$(_run_effective_handlers)"; then
            _eff_rc=0
        else
            _eff_rc=$?
        fi
    fi

    # N445: a Layer 2 that has the restore step ran it before it deployed and
    # restarted, and left its report in the handoff directory. The call above
    # then finds only what that restore left, so the report is merged in and
    # the restore is not counted as an edit made after the restart.
    _eff_restored_here=0
    if [ "$_eff_rc" -eq 1 ] && printf '%s\n' "$_eff_out" | grep -q 'handler(s) RESTORED'; then
        _eff_restored_here=1
    fi
    _eff_early=""
    _eff_early_file="${_HANDOFF_DIR:-}/restored-handlers"
    if [ -n "${_HANDOFF_DIR:-}" ] && [ -f "$_eff_early_file" ] && [ ! -L "$_eff_early_file" ] && [ -O "$_eff_early_file" ]; then
        _eff_early="$(cat "$_eff_early_file")"
    fi
    if [ -n "$_eff_early" ] && { [ "$_eff_rc" -eq 0 ] || [ "$_eff_rc" -eq 1 ]; }; then
        if [ "$_eff_rc" -eq 1 ]; then
            _eff_out="${_eff_early}"$'\n'"${_eff_out}"
        else
            _eff_out="$_eff_early"
        fi
        _eff_rc=1
    fi

    if [ "$_eff_rc" -eq 1 ]; then
        echo ""
        _warn "${_BOLD}HANDLERS THAT CHANGE STATE WITH THIS UPGRADE${_NC}"
        echo "$_eff_out"
        _metadata_handler_changes="$(printf '%s\n' "$_eff_out" | awk '
            /handler\(s\) RESTORED/ {kind = "restored"}
            /handler\(s\) STOP/ {kind = "stops"}
            /handler\(s\) START/ {kind = "starts"}
            /^  - handlers\./ {printf "%s%s:%s", sep, kind, $2; sep = ","}')"
        _info "Commit message: hooks daemon ${FROM_VERSION#v} -> ${TARGET_SEMVER#v}, and name the handlers above that were restored, stop or start running."
        if [ "$_eff_restored_here" -eq 1 ]; then
            _warn "${_BOLD}RESTART THE DAEMON${_NC} for the restored handlers to take effect: this step edited ${_metadata_config_file} after the daemon was restarted, so the running daemon and its generated guidance still have them off."
            if [ "$_metadata_config_summary" = "no config changes" ]; then
                _metadata_config_summary="config file edited by the upgrade: opt-in handlers restored with enabled: true; restart the daemon to apply"
            else
                _metadata_config_summary="${_metadata_config_summary}; opt-in handlers restored with enabled: true (restart the daemon to apply)"
            fi
        elif [ -n "$_eff_early" ]; then
            _info "The restored handlers were written to ${_metadata_config_file} before the daemon was restarted, so the running daemon already has them on."
            if [ "$_metadata_config_summary" = "no config changes" ]; then
                _metadata_config_summary="config file edited by the upgrade: opt-in handlers restored with enabled: true before the daemon restarted"
            else
                _metadata_config_summary="${_metadata_config_summary}; opt-in handlers restored with enabled: true before the daemon restarted"
            fi
        elif [ "$_metadata_config_summary" = "no config changes" ]; then
            _metadata_config_summary="config file unchanged, but the effective handler set changed"
        else
            _metadata_config_summary="${_metadata_config_summary}; the effective handler set changed"
        fi
    elif [ "$_eff_rc" -eq 0 ]; then
        _ok "Effective handler set: unchanged by this upgrade."
    elif [ "$_eff_rc" -eq 3 ]; then
        _warn "${_BOLD}CONFIG ERROR${_NC}: ${_metadata_config_file} is not a valid YAML mapping, so the effective handler set could not be compared."
        echo "$_eff_out"
        _info "Fix the YAML (the daemon cannot load this config either), then re-run the upgrade or 'check-effective-handlers'."
    else
        _warn "Effective handler summary unavailable (check-effective-handlers exit $_eff_rc; older target?)."
    fi
fi

# ------------------------------------------------------------
# Post-upgrade tasks (Plan 00376 Task 4.3)
# ------------------------------------------------------------
# A third mirror of the two blocks above, and the post-upgrade tasks' runner
# (Plan 00376 Task 4.1): acting on the project is the agent's job, so this
# reports every task the upgrade crossed, with the call sites each task's
# detection finds, and upgrade.md step 6 carries them out. A branch install's
# CLI includes the UNRELEASED tasks by itself, from its own install stamp.
if [ -n "$_metadata_venv_python" ]; then
    # Exit 1 means tasks exist (normal!), 0 none, 2 on error or an older
    # target that has no such command; same idiom as above.
    _tasks_rc=0
    if _tasks_out="$("$_metadata_venv_python" -m claude_code_hooks_daemon.daemon.cli \
        check-post-upgrade-tasks \
        --from "${FROM_VERSION#v}" \
        --to "${TARGET_SEMVER#v}" \
        --project-root "$PROJECT_ROOT" 2>&1)"; then
        _tasks_rc=0
    else
        _tasks_rc=$?
    fi

    if [ "$_tasks_rc" -eq 1 ]; then
        echo ""
        _info "${_BOLD}Post-upgrade tasks to carry out${_NC}"
        echo "$_tasks_out"
        _info "Carry out every task per upgrade.md step 6 before reporting the upgrade done."
        _info "Re-run manually: \"$_metadata_venv_python\" -m claude_code_hooks_daemon.daemon.cli check-post-upgrade-tasks --from ${FROM_VERSION#v} --to ${TARGET_SEMVER#v} --project-root \"$PROJECT_ROOT\""
    elif [ "$_tasks_rc" -eq 0 ]; then
        _ok "Post-upgrade tasks: none for this upgrade."
    else
        _warn "Post-upgrade task list unavailable (check-post-upgrade-tasks exit $_tasks_rc; older target?)."
    fi
fi

# ------------------------------------------------------------
# Worktree seed config drift (Plan 00267)
# ------------------------------------------------------------
# Another mirror of the blocks above. Unlike them this is NOT version-gated:
# the daemon's shipped default for seed entries is necessarily empty, so no
# manifest can tell a project which of ITS git-ignored local files a fresh
# worktree ought to carry. The answer comes from scanning the repository, which
# is why the same command an operator runs by hand runs here — one scan, one
# implementation. Reports only; the daemon never edits the config.
if [ -n "$_metadata_venv_python" ]; then
    _seed_rc=0
    if _seed_out="$("$_metadata_venv_python" -m claude_code_hooks_daemon.daemon.cli \
        check-worktree-seed \
        --project-root "$PROJECT_ROOT" \
        --config "$PROJECT_ROOT/.claude/hooks-daemon.yaml" 2>&1)"; then
        _seed_rc=0
    else
        _seed_rc=$?
    fi

    if [ "$_seed_rc" -eq 1 ]; then
        echo ""
        _info "${_BOLD}Worktree seed config${_NC}"
        echo "$_seed_out"
        _info "Re-run manually: \"$_metadata_venv_python\" -m claude_code_hooks_daemon.daemon.cli check-worktree-seed"
    elif [ "$_seed_rc" -eq 0 ]; then
        _ok "Worktree seed config: up to date."
    else
        _warn "Worktree seed summary unavailable (check-worktree-seed exit $_seed_rc; older target?)."
    fi
fi

# Emit the sentinel-wrapped block. Leading newline ensures the open sentinel
# starts on its own line even if Layer 2's last output had no trailing \n.
printf '\n<<<UPGRADE_METADATA\n'
printf 'from_version=%s\n' "$FROM_VERSION"
printf 'to_version=%s\n' "$TARGET_DISPLAY"
printf 'python_version=%s\n' "$_metadata_python_version"
printf 'python_path=%s\n' "$_metadata_python_path"
printf 'venv_path=%s\n' "$_metadata_venv_path"
printf 'host=%s\n' "$_metadata_host"
printf 'daemon_dir=%s\n' "$DAEMON_DIR"
printf 'project_root=%s\n' "$PROJECT_ROOT"
printf 'modified_files=%s\n' "$_metadata_modified_files"
printf 'config_diff_summary=%s\n' "$_metadata_config_summary"
printf 'handler_changes=%s\n' "$_metadata_handler_changes"
printf 'UPGRADE_METADATA>>>\n'

# The version the running daemon serves (GitHub #870): the last thing printed, so a
# reader of only the end of the output knows whether the upgrade is live. `status`
# compares what the daemon has loaded with what is installed.
if [ -n "$_metadata_python_path" ]; then
    _running_status=""
    if ! _running_status="$("$_metadata_python_path" -m claude_code_hooks_daemon.daemon.cli \
        --project-root "$PROJECT_ROOT" status 2>&1)"; then
        : # Not running, or not healthy: the text below says which.
    fi
    _running_warning=""
    _running_version=""
    while IFS= read -r _running_line; do
        case "$_running_line" in
            "WARNING: the running daemon has loaded version"* | "WARNING: the version the running daemon"*)
                _running_warning="${_running_line#WARNING: }"
                ;;
            "Version: v"*) _running_version="${_running_line#Version: }" ;;
        esac
    done <<< "$_running_status"
    if [ -n "$_running_warning" ]; then
        _warn "The upgrade is installed but not live: $_running_warning"
    elif [ -n "$_running_version" ]; then
        _ok "The running daemon serves $_running_version."
    elif [[ "$_running_status" == *"Daemon: RUNNING"* ]]; then
        _info "The installed release does not say which version the running daemon serves. To be sure: $DAEMON_DIR/bin/hooks-daemon restart"
    else
        _warn "The daemon is not running, so $TARGET_DISPLAY is not serving yet. Start it: $DAEMON_DIR/bin/hooks-daemon restart"
    fi
fi

# 0, or 4 when Layer 2's relay binary step failed (GitHub #977).
exit "$_LAYER1_FINAL_EXIT"
