#!/bin/bash
#
# Record the daemon version a project expects in its config (Plan 00477).
#
# install and upgrade call this after the deploy, so the tracked
# .claude/hooks-daemon.yaml names the version .claude/provision.sh installs into
# a fresh checkout. The edit itself is install/expected_version.py.
#

# Its exit code when the version was not recorded AND the config sets a key the
# release still named there does not start with (EXIT_LEFT_AHEAD).
EXPECTED_VERSION_LEFT_AHEAD=3

#
# record_expected_version() - Write daemon.expected_version into the project config
#
# Args:
#   $1 - venv_python: The venv interpreter of the daemon just deployed
#   $2 - project_root: Path to the project root
#
# Returns:
#   Exit code 0 on success, 1 when the version was not recorded, 3 when the config
#   is also ahead of the release it still names
#
record_expected_version() {
    local venv_python="$1"
    local project_root="$2"

    if [ -z "$venv_python" ] || [ -z "$project_root" ]; then
        print_error "record_expected_version: venv_python and project_root required"
        return 1
    fi

    "$venv_python" -m claude_code_hooks_daemon.install.expected_version \
        --project-root "$project_root"
}

#
# record_expected_version_or_refuse() - The same, with the verdict on a failure
#
# A version that could not be recorded is a warning: provision falls back to the
# HOOKS-DAEMON.md header. It is an error when the config is left ahead of the
# release it still names, because no other checkout's daemon would start.
#
# Args:
#   $1, $2 - as record_expected_version
#
# Returns:
#   Exit code 0 to carry on, 1 when the deploy must not be left like this
#
record_expected_version_or_refuse() {
    local status=0
    record_expected_version "$1" "$2" || status=$?
    case "$status" in
        0) return 0 ;;
        "$EXPECTED_VERSION_LEFT_AHEAD")
            print_error "The config is ahead of the version it names, and daemon.expected_version could not be recorded (both named above). Correct .claude/hooks-daemon.yaml, then run this again."
            return 1
            ;;
        *)
            print_warning "Could not record daemon.expected_version (non-fatal; provision falls back to the HOOKS-DAEMON.md header)"
            return 0
            ;;
    esac
}
