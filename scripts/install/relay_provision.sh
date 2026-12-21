#!/bin/bash
#
# relay_provision.sh - Put the relay binary in place at install/upgrade (Plan 00529)
#
# One shared step for install_version.sh (Step 7b) and upgrade_version.sh (the
# idempotent fast path and Step 14c). It runs the relay_deploy CLI, which reads
# daemon.transport from the project config:
#
#   exit 0  relay disabled (nothing done) or binary provisioned
#   exit 3  relay enabled but NOT provisioned; a banner on stdout names the
#           binary path, every reason and the fix
#   other   the CLI itself failed; treated as not provisioned
#
# A failure WARNS and never aborts the install/upgrade: the relay is a
# performance path, and the forwarder's bash transport still enforces every
# rule (Plan 00529 Task 2 report, section 3). To keep the warning impossible to
# miss, the banner is kept in RELAY_PROVISION_BANNER and the caller ends with
# exit_on_relay_step_failure, which prints it again and exits 4 (GitHub #977).
#
# After provisioning, the forwarders are regenerated for the transport config:
# on a fresh install they were deployed before the config existed, and on an
# upgrade the config merge that may enable the relay runs after the hooks
# were deployed.
#
# Usage:
#   source "$INSTALL_LIB_DIR/relay_provision.sh"
#   provision_relay_binary "$VENV_PYTHON" "$DAEMON_DIR" "$PROJECT_ROOT" "$VERSION_TAG"
#   ...
#   exit_on_relay_step_failure    # exits 4 when the relay step failed
#   exit 0
#

# Ensure output.sh is loaded
if [ -z "${OUTPUT_SH_LOADED+x}" ]; then
    INSTALL_LIB_DIR="$(dirname "${BASH_SOURCE[0]}")"
    # shellcheck source=output.sh
    source "$INSTALL_LIB_DIR/output.sh"
fi

# Ensure regenerate_forwarders_for_transport is available
if ! declare -F regenerate_forwarders_for_transport > /dev/null; then
    # shellcheck source=hooks_deploy.sh
    source "$(dirname "${BASH_SOURCE[0]}")/hooks_deploy.sh"
fi

#: Exit code of the relay_deploy CLI for "relay enabled but not provisioned".
#: Mirrors RELAY_PROVISION_FAILED_EXIT_CODE in install/relay_deploy.py.
RELAY_PROVISION_FAILED_EXIT_CODE=3

#: Exit code of an install or upgrade run whose relay step failed. Mirrors
#: RELAY_STEP_FAILED_EXIT_CODE in provision.sh and _RELAY_STEP_FAILED_EXIT in
#: scripts/upgrade.sh (Layer 1 takes it as an upgrade that happened).
RELAY_STEP_FAILED_EXIT_CODE=4
#: What a failed relay step writes to $HOOKS_DAEMON_RELAY_STATUS_FILE, when Layer 1 names
#: one, so Layer 1 can tell this exit 4 from an older release's (v3.68.0 and v3.69.0 exit 4
#: when the gate stops for approval). Mirrors _RELAY_STEP_FAILED_MARK in scripts/upgrade.sh.
RELAY_STEP_FAILED_MARK=relay-step-failed

#: 1 once a provisioning attempt in this run has failed, else 0.
RELAY_PROVISION_FAILED=0
#: The failure text to repeat at the end of the run.
RELAY_PROVISION_BANNER=""

#
# _relay_old_binary_serves() - Does a binary already in place still work?
#
# An untagged relay_deploy --check judges usability only (exit 0 = usable). Used
# after a failed step to say whether hooks still run on the older relay.
#
# Args: $1 venv_python, $2 daemon_dir, $3 project_root
#
_relay_old_binary_serves() {
    "$1" -m claude_code_hooks_daemon.install.relay_deploy --check \
        --daemon-dir "$2" --project-root "$3" > /dev/null
}

#
# provision_relay_binary() - Provision the relay binary, then regenerate forwarders
#
# Args:
#   $1 - venv_python: Path to the daemon's venv Python
#   $2 - daemon_dir: Path to the daemon installation directory
#   $3 - project_root: Path to project root
#   $4 - version_tag: Release tag the downloaded asset must match (e.g. vX.Y.Z)
#
# Sets:
#   RELAY_PROVISION_FAILED, RELAY_PROVISION_BANNER
#
# Returns:
#   0 always; a failure is recorded in RELAY_PROVISION_FAILED and printed loudly.
#
provision_relay_binary() {
    local venv_python="$1"
    local daemon_dir="$2"
    local project_root="$3"
    local version_tag="$4"

    local output
    local rc=0
    output="$("$venv_python" -m claude_code_hooks_daemon.install.relay_deploy \
        --daemon-dir "$daemon_dir" \
        --project-root "$project_root" \
        --version-tag "$version_tag" 2>&1)" || rc=$?

    if [ "$rc" -eq 0 ]; then
        printf '%s\n' "$output"
        print_success "Relay binary step complete"
    elif [ "$rc" -eq "$RELAY_PROVISION_FAILED_EXIT_CODE" ]; then
        RELAY_PROVISION_FAILED=1
        RELAY_PROVISION_BANNER="$output"
        printf '%s\n' "$RELAY_PROVISION_BANNER"
        # The CLI's own banner already says whether the older binary serves.
        if _relay_old_binary_serves "$venv_python" "$daemon_dir" "$project_root"; then
            print_warning "Relay binary NOT updated; the older one still serves (continuing; see the banner above, repeated at the end)"
        else
            print_warning "Relay binary NOT provisioned (continuing; see the banner above, repeated at the end)"
        fi
    else
        RELAY_PROVISION_FAILED=1
        # stdout and stderr were captured together above, so an empty $output
        # means the step really printed nothing: say so, and name the command
        # that reproduces it, rather than leaving the banner with no reason.
        if [ -z "$output" ]; then
            local rerun
            rerun="$(printf '%q -m claude_code_hooks_daemon.install.relay_deploy --daemon-dir %q --project-root %q --version-tag %q' \
                "$venv_python" "$daemon_dir" "$project_root" "$version_tag")"
            output="(the step printed nothing on stdout or stderr)
Rerun it to see more: $rerun"
        fi
        local title fix
        if _relay_old_binary_serves "$venv_python" "$daemon_dir" "$project_root"; then
            title="WARNING: RELAY BINARY NOT UPDATED (the older binary in place still serves hooks)"
            fix="Fix the error above, then update it with: bash .claude/provision.sh"
        else
            title="WARNING: RELAY BINARY NOT PROVISIONED"
            fix="Fix the error above, then run: $daemon_dir/bin/hooks-daemon transport on"
        fi
        RELAY_PROVISION_BANNER="$(printf '%s\n%s\n%s\n%s' \
            "$title" \
            "The relay binary provisioning step itself failed (exit $rc). Its output (stdout and stderr):" \
            "$output" \
            "$fix")"
        printf '%s\n' "$RELAY_PROVISION_BANNER"
        print_warning "Relay provisioning step failed with exit $rc (continuing; repeated at the end)"
    fi

    regenerate_forwarders_for_transport "$project_root" "$project_root/.claude/hooks" "$venv_python"
    return 0
}

#
# report_relay_provision_failure() - Repeat the failure banner, if any
#
# Call just before the script's final exit so the warning is the last thing
# printed. Prints nothing when provisioning succeeded or was disabled.
#
# Returns:
#   0 always
#
report_relay_provision_failure() {
    if [ "$RELAY_PROVISION_FAILED" -ne 1 ]; then
        return 0
    fi
    echo ""
    echo "Repeated from the relay binary step earlier in this run:"
    printf '%s\n' "$RELAY_PROVISION_BANNER"
    echo ""
    return 0
}

#
# exit_on_relay_step_failure() - End an install or upgrade run non-zero if the relay step failed
#
# Call just before the script's own successful exit. Repeats any failure banner,
# then EXITS the script with RELAY_STEP_FAILED_EXIT_CODE when the relay step
# failed, after writing RELAY_STEP_FAILED_MARK to $HOOKS_DAEMON_RELAY_STATUS_FILE
# when the upgrade's Layer 1 names that file. Everything else in the run was done; the non-zero exit is how an
# automated caller learns the relay is unprovisioned (GitHub #977), the same
# signal provision.sh gives.
#
# Returns:
#   0 when the relay step succeeded or was disabled. Returning rather than
#   always exiting keeps shellcheck from reading the caller's EXIT-trap-only
#   functions as unreachable (SC2317, ledger 00474 N547).
#
exit_on_relay_step_failure() {
    report_relay_provision_failure
    if [ "$RELAY_PROVISION_FAILED" -eq 1 ]; then
        if [ -n "${HOOKS_DAEMON_RELAY_STATUS_FILE:-}" ] \
            && ! printf '%s\n' "$RELAY_STEP_FAILED_MARK" > "$HOOKS_DAEMON_RELAY_STATUS_FILE"; then
            print_warning "Could not record the failed relay step in $HOOKS_DAEMON_RELAY_STATUS_FILE: the upgrade script will report this run as failed although it completed"
        fi
        echo "Everything else in this run is done; it exits $RELAY_STEP_FAILED_EXIT_CODE because the relay binary step failed."
        exit "$RELAY_STEP_FAILED_EXIT_CODE"
    fi
    return 0
}
