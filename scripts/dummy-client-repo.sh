#!/bin/bash
#
# dummy-client-repo.sh — provision a throwaway CLIENT-mode install for testing.
#
# WHY THIS EXISTS
# ---------------
# This repository dogfoods itself in SELF-INSTALL mode: source runs from
# /workspace/src, the venv lives at untracked/venv-*, and there is no
# .claude/hooks-daemon/scripts/ or .claude/skills/hooks-daemon/.
#
# A real client project is laid out completely differently: the daemon is a
# clone under .claude/hooks-daemon/, the venv lives under THAT directory, and
# the skill wrappers are deployed to .claude/skills/hooks-daemon/scripts/.
#
# Bugs therefore hide in the gap. Anything that resolves a path, an interpreter,
# a wrapper or a deployed asset can pass every self-install test and still be
# broken for every actual user. Verifying only in self-install mode is not
# verification.
#
# This script builds a genuine client-mode project at
# untracked/dummy-client-repo/ by driving the PRODUCTION installer
# (scripts/install_version.sh). It never synthesises install state: the
# v3.10.0 SEV-1 escaped precisely because a gate faked state instead of
# running the real chain, so faking it here would rebuild the same blind spot.
#
# USAGE
#   scripts/dummy-client-repo.sh create     # build fresh (destroys any existing)
#   scripts/dummy-client-repo.sh status     # show layout + daemon state
#   scripts/dummy-client-repo.sh cli ARGS   # run the daemon CLI inside it
#   scripts/dummy-client-repo.sh python     # print its resolved interpreter
#   scripts/dummy-client-repo.sh destroy    # stop daemon, remove worktree + dir
#
# The dummy daemon is isolated from the dogfood daemon by a dedicated HOSTNAME,
# so its socket/pid/log files never collide.

set -euo pipefail
# A git hook names its own repository in these, and they win over git -C.
unset GIT_DIR GIT_WORK_TREE GIT_COMMON_DIR GIT_INDEX_FILE

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

DUMMY_ROOT="$REPO_ROOT/untracked/dummy-client-repo"
DUMMY_DAEMON_DIR="$DUMMY_ROOT/.claude/hooks-daemon"
# The offline remote of `create --bare-remote`, beside (not inside) the client.
DUMMY_REMOTE_DIR="$REPO_ROOT/untracked/dummy-client-repo-remote.git"
INSTALL_VERSION_SH="$REPO_ROOT/scripts/install_version.sh"

# Dedicated hostname suffix — keeps daemon-{suffix}.{sock,pid,log} for the
# dummy install distinct from the dogfood daemon's runtime files.
DUMMY_HOSTNAME="dummy-client-repo"

# Placeholder remote: config validation checks only that origin EXISTS; the
# URL is never contacted, so this keeps provisioning network-free.
PLACEHOLDER_REMOTE="https://example.invalid/dummy-client.git"

info() { printf '  %s\n' "$*"; }
step() { printf '\n▶ %s\n' "$*"; }
fail() {
    printf '\n❌ %s\n' "$*" >&2
    exit 1
}

# --- helpers ---------------------------------------------------------------

# Resolve the venv interpreter the installer created inside the dummy daemon
# dir. Prints the path on stdout; returns non-zero when absent so callers can
# decide what to do (we never swallow that signal).
#
# Delegates to the CANONICAL resolver rather than globbing untracked/venv-*
# itself — that glob has exactly one owner (Plan 00104 Decision 7), and a
# second copy here would drift from it the moment the layout changes.
resolve_dummy_python() {
    local lib="$REPO_ROOT/scripts/lib/resolve_venv.sh"
    if [ ! -f "$lib" ]; then
        echo "❌ canonical venv resolver missing at $lib" >&2
        return 1
    fi
    # shellcheck disable=SC1090  # path is computed at runtime from REPO_ROOT
    source "$lib"
    resolve_venv_python "$DUMMY_DAEMON_DIR"
}

# Stop the dummy daemon if a working interpreter is present. Cleanup must not
# abort teardown, so a stop failure is reported and teardown continues — but it
# is never silenced.
stop_dummy_daemon() {
    local py
    if ! py="$(resolve_dummy_python)"; then
        info "no venv interpreter found — nothing to stop"
        return 0
    fi
    # --project-root is MANDATORY, not decorative. The CLI resolves the daemon
    # it manages (socket/PID/log) from the project root derived from the CURRENT
    # WORKING DIRECTORY — the interpreter's own location does not select it. Run
    # from the dogfood repo without this flag, the stop resolved /workspace,
    # found no dummy PID file, printed "Daemon not running" and exited 0. The
    # teardown believed it and deleted the tree around a live daemon.
    if HOSTNAME="$DUMMY_HOSTNAME" "$py" -m claude_code_hooks_daemon.daemon.cli \
        --project-root "$DUMMY_ROOT" stop; then
        info "dummy daemon stopped"
    else
        info "WARNING: dummy daemon stop reported an error (continuing teardown)"
    fi
}

# _surviving_dummy_daemons — pids still running out of the dummy venv.
#
# Matches the dummy repo's own venv path, which is unique to this fixture, so it
# can never match the dogfood daemon or another project's. pgrep exits 1 when
# nothing matches, which is a normal outcome here rather than an error, so it is
# translated into empty output explicitly instead of being suppressed.
_surviving_dummy_daemons() {
    local found
    if found="$(pgrep -f "${DUMMY_DAEMON_DIR}/untracked/venv-")"; then
        printf '%s\n' "$found"
    else
        printf ''
    fi
}

# _is_dummy_daemon_pid PID — does PID run out of the dummy venv, right now?
#
# pgrep's answer is a moment old by the time a survivor is signalled, and its
# pid may have been reused since, so the command line is read again here,
# immediately before the signal. A pid with no process fails the check.
_is_dummy_daemon_pid() {
    local args
    if ! args="$(ps -o args= -p "$1")"; then
        return 1
    fi
    case "$args" in
        *"${DUMMY_DAEMON_DIR}/untracked/venv-"*) return 0 ;;
    esac
    return 1
}

# verify_dummy_daemon_stopped — post-condition for teardown.
#
# A stop that TARGETS the wrong project exits 0 while the real daemon lives on,
# so "stop succeeded" is not evidence the daemon is gone. Reap any survivor
# rather than deleting its directory out from under it.
#
# Each survivor's pid is proven by its command line, which names the dummy's
# own venv. Its process GROUP is not: a daemon does not lead its group (the
# double fork leaves the session leader's id on it), so the group could be
# init's or ours, and only the proven pid is signalled (Plan 00466 N59).
verify_dummy_daemon_stopped() {
    local survivors pid
    survivors="$(_surviving_dummy_daemons)"
    if [ -z "$survivors" ]; then
        return 0
    fi

    info "WARNING: daemon still alive after stop (pids: $(echo "$survivors" | tr '\n' ' '))"
    for pid in $survivors; do
        if [ "$pid" -le 1 ] || [ "$pid" -eq "$$" ]; then
            info "WARNING: refusing to signal pid $pid"
        elif ! _is_dummy_daemon_pid "$pid"; then
            info "pid $pid no longer runs out of the dummy venv; not signalling it"
        elif ! kill -TERM "$pid"; then
            info "WARNING: could not signal pid $pid"
        fi
    done
    sleep 1

    survivors="$(_surviving_dummy_daemons)"
    if [ -n "$survivors" ]; then
        fail "dummy daemon survived teardown (pids: $(echo "$survivors" | tr '\n' ' ')) — refusing to delete its directory and orphan it"
    fi
    info "surviving daemon reaped"
}

# release_tag_of SOURCE — the release tag HEAD of SOURCE would carry: "v" plus
# the [project].version of its committed pyproject.toml. The blob is read whole
# before parsing, so no reader closes git's pipe early under pipefail.
release_tag_of() {
    local pyproject version
    pyproject="$(git -C "$1" show HEAD:pyproject.toml)" || fail "no pyproject.toml at HEAD of $1"
    version="$(awk -F'"' '/^version[[:space:]]*=/ {print $2; exit}' <<< "$pyproject")"
    [ -n "$version" ] || fail "no [project].version at HEAD of $1"
    printf 'v%s\n' "$version"
}

# seed_bare_remote SOURCE BARE — create the offline remote of the bare-remote
# mode: a new bare repository at BARE holding SOURCE's HEAD as main, tagged with
# its release tag. The bare FETCHES from SOURCE by path, so nothing runs in, is
# written to, or is configured in SOURCE (no remote, no push, no hook), and the
# bare names no remote at all, so the real origin is never reachable from it.
seed_bare_remote() {
    local source="$1" bare="$2" tag
    [ ! -e "$bare" ] || fail "refusing to seed: $bare already exists"
    tag="$(release_tag_of "$source")"
    git init -q --bare "$bare"
    git -C "$bare" fetch -q --no-tags "$source" "+HEAD:refs/heads/main"
    # update-ref, not `git tag`: a lightweight tag that the caller's tag.*
    # config (a signing or annotation default) cannot turn into a prompt.
    git -C "$bare" update-ref "refs/tags/$tag" refs/heads/main
    git -C "$bare" symbolic-ref HEAD refs/heads/main
    info "bare remote at $bare (main + $tag)"
}

# clone_daemon_from_bare BARE DAEMON_DIR TAG — make DAEMON_DIR a plain clone of
# the local bare repository BARE, detached on TAG, as a release install leaves
# it. BARE must be an absolute path to a bare repository: a URL of any scheme
# (file:// included) or a relative path is refused before anything is created,
# so the clone's origin, which upgrade.sh fetches from, can only be that path.
# No --shared/--reference: the clone owns its objects.
clone_daemon_from_bare() {
    local bare="$1" daemon_dir="$2" tag="$3"
    if [ "${bare#/}" = "$bare" ]; then
        fail "refusing to clone: remote '$bare' is not an absolute local path"
    fi
    [ "$(git -C "$bare" rev-parse --is-bare-repository)" = "true" ] \
        || fail "refusing to clone: $bare is not a bare repository"
    git clone -q --no-hardlinks --no-checkout "$bare" "$daemon_dir"
    git -C "$daemon_dir" checkout -q --detach "$tag"
    info "daemon dir is a clone of $bare at $tag"
}

# remove_daemon_dir REPO DAEMON_DIR — remove the fixture's daemon dir by what is
# ON DISK, not by the mode the last create was asked for: a linked worktree (its
# git dir is not its common dir) is removed through REPO's git so that its
# registration goes too; a clone is deleted outright.
remove_daemon_dir() {
    local repo="$1" daemon_dir="$2" git_dir common_dir
    if [ ! -e "$daemon_dir" ]; then
        return 0
    fi
    if git_dir="$(git -C "$daemon_dir" rev-parse --path-format=absolute --git-dir)" \
        && common_dir="$(git -C "$daemon_dir" rev-parse --path-format=absolute --git-common-dir)" \
        && [ "$git_dir" != "$common_dir" ] \
        && git -C "$repo" worktree remove --force "$daemon_dir"; then
        info "worktree removed"
        return 0
    fi
    # A clone, a half-made directory, or a worktree git could not remove: delete
    # it, then drop any registration a broken worktree left in REPO.
    rm -rf "$daemon_dir"
    git -C "$repo" worktree prune
    info "daemon dir removed"
}

# --- commands --------------------------------------------------------------

cmd_destroy() {
    step "Destroying dummy client repo"
    if [ ! -d "$DUMMY_ROOT" ]; then
        info "nothing to destroy ($DUMMY_ROOT does not exist)"
        return 0
    fi
    stop_dummy_daemon
    # Before deleting anything: prove the daemon is actually gone. A stop that
    # resolved the wrong project exits 0 while the daemon lives on, and deleting
    # the tree then orphans it — with teardown still reporting success.
    verify_dummy_daemon_stopped
    remove_daemon_dir "$REPO_ROOT" "$DUMMY_DAEMON_DIR"
    rm -rf "$DUMMY_ROOT"
    info "removed $DUMMY_ROOT"
}

cmd_create() {
    local mode="worktree"
    case "${1:-}" in
        "") ;;
        --bare-remote) mode="bare-remote" ;;
        *) fail "create: unknown option '$1' (only --bare-remote)" ;;
    esac
    [ -f "$INSTALL_VERSION_SH" ] || fail "installer missing at $INSTALL_VERSION_SH"
    command -v uv > /dev/null || fail "uv is required to bootstrap the client venv"

    cmd_destroy
    if [ -e "$DUMMY_REMOTE_DIR" ]; then
        rm -rf "$DUMMY_REMOTE_DIR"
        info "removed $DUMMY_REMOTE_DIR"
    fi

    step "Creating client-mode project skeleton"
    # install_version.sh Step 1 requires BOTH .claude/ and .git/ to already
    # exist at the project root — the installer populates their contents but
    # does not bootstrap the directories themselves. A real client has them
    # because install.sh runs from an existing git project.
    mkdir -p "$DUMMY_ROOT/.claude"
    git -C "$DUMMY_ROOT" init -q
    git -C "$DUMMY_ROOT" remote add origin "$PLACEHOLDER_REMOTE"
    info "git repo + .claude/ created at $DUMMY_ROOT"

    step "Cloning daemon into .claude/hooks-daemon (mirrors Layer 1 install)"
    if [ "$mode" = "bare-remote" ]; then
        # Plan 00594 Task 5.1: the daemon dir is a real clone of a LOCAL bare
        # remote seeded from HEAD and tagged as a release, so upgrade.sh in this
        # fixture fetches from that bare and never from this repository's
        # origin or the network. The tracked branch and its moves are made in
        # the bare (see prove-branch-channel), never in this repository.
        local tag
        tag="$(release_tag_of "$REPO_ROOT")"
        seed_bare_remote "$REPO_ROOT" "$DUMMY_REMOTE_DIR"
        clone_daemon_from_bare "$DUMMY_REMOTE_DIR" "$DUMMY_DAEMON_DIR" "$tag"
    else
        # A detached worktree at HEAD gives the installer the exact tree under
        # test without a network clone. It shares this repository's config and
        # origin, so an upgrade.sh run in it fetches from the real origin: use
        # --bare-remote for anything that upgrades. ClientInstallValidator
        # hard-codes this path.
        git -C "$REPO_ROOT" worktree add --detach "$DUMMY_DAEMON_DIR" HEAD
        info "worktree at $DUMMY_DAEMON_DIR"
    fi

    step "Running the PRODUCTION installer (scripts/install_version.sh)"
    # CI=true short-circuits ensure_venv into a no-op that yields an empty
    # capture and aborts the install; drop it so the real venv-bootstrap path
    # runs. NO_COLOR keeps installer output parseable. Exit 4 is an install that
    # completed with the relay binary not provisioned (GitHub #977): an
    # unreleased tree has no published relay asset, and hooks then run on the
    # bash transport, which this dummy repo is fine with.
    local install_rc=0
    (
        cd "$DUMMY_ROOT"
        unset CI
        unset HOOKS_DAEMON_SKIP_VENV_BOOTSTRAP
        NO_COLOR=1 HOSTNAME="$DUMMY_HOSTNAME" \
            bash "$INSTALL_VERSION_SH" "$DUMMY_ROOT" "$DUMMY_DAEMON_DIR"
    ) || install_rc=$?
    if [ "$install_rc" -eq 4 ]; then
        info "install_version.sh exited 4: installed, relay binary not provisioned (hooks use the bash transport)"
    elif [ "$install_rc" -ne 0 ]; then
        fail "install_version.sh failed (exit $install_rc) — the dummy client repo is NOT usable"
    fi

    step "Verifying the install produced a client-mode layout"
    local py
    py="$(resolve_dummy_python)" || fail "installer produced no venv under $DUMMY_DAEMON_DIR/untracked/"
    info "interpreter: $py"

    local wrapper="$DUMMY_ROOT/.claude/skills/hooks-daemon/scripts/daemon-cli.sh"
    if [ -f "$wrapper" ]; then
        info "skill wrapper deployed: $wrapper"
    else
        info "WARNING: skill wrapper NOT deployed at $wrapper"
    fi

    step "Verifying the daemon this install started is actually RUNNING"
    # FAIL FAST: an install that leaves no running daemon is not a usable
    # fixture, and silently handing one back would let a broken install path
    # masquerade as a passing provision. The CLI exits non-zero when the
    # daemon is down, so capture the code explicitly rather than discarding it.
    local status_output
    local status_rc=0
    status_output="$(cd "$DUMMY_ROOT" && HOSTNAME="$DUMMY_HOSTNAME" "$py" \
        -m claude_code_hooks_daemon.daemon.cli status)" || status_rc=$?
    if [ "$status_rc" -ne 0 ]; then
        printf '%s\n' "$status_output" >&2
        fail "daemon status query exited $status_rc — fixture unusable"
    fi
    if printf '%s' "$status_output" | grep -q 'RUNNING'; then
        info "daemon RUNNING"
    else
        printf '%s\n' "$status_output" >&2
        fail "install completed but the daemon is not RUNNING — fixture unusable"
    fi

    step "Dummy client repo ready"
    cmd_status
}

cmd_status() {
    if [ ! -d "$DUMMY_ROOT" ]; then
        info "not provisioned — run: scripts/dummy-client-repo.sh create"
        return 0
    fi
    info "root:        $DUMMY_ROOT"
    info "daemon dir:  $DUMMY_DAEMON_DIR"
    local py
    if py="$(resolve_dummy_python)"; then
        info "interpreter: $py"
        info "hostname:    $DUMMY_HOSTNAME"
        printf '\n'
        # cd is REQUIRED: the daemon CLI derives socket/pid/log paths from the
        # CWD's project root. Querying from the repo root resolves the
        # SELF-INSTALL paths instead and misreports the dummy daemon as down.
        cd "$DUMMY_ROOT"
        HOSTNAME="$DUMMY_HOSTNAME" "$py" -m claude_code_hooks_daemon.daemon.cli status
    else
        info "interpreter: NONE (install incomplete — re-run 'create')"
    fi
}

cmd_python() {
    local py
    py="$(resolve_dummy_python)" || fail "no dummy venv — run: scripts/dummy-client-repo.sh create"
    printf '%s\n' "$py"
}

cmd_cli() {
    local py
    py="$(resolve_dummy_python)" || fail "no dummy venv — run: scripts/dummy-client-repo.sh create"
    cd "$DUMMY_ROOT"
    HOSTNAME="$DUMMY_HOSTNAME" "$py" -m claude_code_hooks_daemon.daemon.cli "$@"
}

usage() {
    cat << 'EOF'
Usage: scripts/dummy-client-repo.sh <command> [args]

Commands:
  create      Build a fresh client-mode install at untracked/dummy-client-repo
              (destroys any existing one first). Drives the real installer.
  status      Show layout and dummy-daemon status.
  cli ARGS    Run the daemon CLI inside the dummy client repo.
  python      Print the dummy repo's resolved interpreter path.
  destroy     Stop the dummy daemon, remove the worktree and the directory.

Why: this repo runs in SELF-INSTALL mode, whose layout differs from every real
client install. Path/interpreter/wrapper/asset bugs pass self-install tests and
still break every user. Verify in BOTH modes.
EOF
}

main() {
    local command="${1:-}"
    if [ $# -gt 0 ]; then
        shift
    fi
    case "$command" in
        create) cmd_create "$@" ;;
        status) cmd_status ;;
        destroy) cmd_destroy ;;
        python) cmd_python ;;
        cli) cmd_cli "$@" ;;
        "" | -h | --help | help) usage ;;
        *)
            printf 'Unknown command: %s\n\n' "$command" >&2
            usage >&2
            exit 1
            ;;
    esac
}

main "$@"
