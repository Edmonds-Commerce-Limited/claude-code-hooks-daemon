#!/bin/bash
#
# rollback.sh - State snapshot and rollback functionality
#
# Provides comprehensive state snapshots for upgrade rollback.
# Captures: code (git ref), config, hooks, settings, gitignore, venv state.
#
# Usage:
#   source "$(dirname "$0")/install/rollback.sh"
#   create_state_snapshot "$PROJECT_ROOT" "$DAEMON_DIR" "$INSTALL_MODE"
#   restore_state_snapshot "$PROJECT_ROOT" "$DAEMON_DIR" "$SNAPSHOT_ID"
#

# Ensure output.sh is loaded
if [ -z "${OUTPUT_SH_LOADED+x}" ]; then
    INSTALL_LIB_DIR="$(dirname "${BASH_SOURCE[0]}")"
    source "$INSTALL_LIB_DIR/output.sh"
fi

# Ensure replace_file.sh is loaded
if ! declare -F restore_file_whole > /dev/null; then
    # shellcheck source=replace_file.sh
    source "$(dirname "${BASH_SOURCE[0]}")/replace_file.sh"
fi

# Ensure the SSOT venv resolver is loaded. Snapshot metadata captures the
# venv Python version, which requires finding the actual venv (fingerprint-
# keyed or legacy) rather than hardcoding the pre-v3.7.0 path.
if ! declare -F resolve_existing_venv_python > /dev/null; then
    _rb_helper_dir="$(dirname "${BASH_SOURCE[0]}")"
    if [ -f "$_rb_helper_dir/venv_resolver.sh" ]; then
        # shellcheck source=venv_resolver.sh
        source "$_rb_helper_dir/venv_resolver.sh"
    fi
    unset _rb_helper_dir
fi

# Ensure portable_time.sh (_hp_timestamp, Plan 00466 N30) is loaded.
if ! declare -F _hp_timestamp > /dev/null; then
    _rb_lib_dir="$(dirname "${BASH_SOURCE[0]}")"
    # shellcheck source=../lib/portable_time.sh
    source "${_rb_lib_dir%/install}/lib/portable_time.sh"
    unset _rb_lib_dir
fi

# Ensure the interpreter gate (venv_python_usable, Plan 00555) is loaded: the
# snapshot must not run an interpreter whose version has drifted from its venv.
if ! declare -F venv_python_usable > /dev/null; then
    _rb_lib_dir="$(dirname "${BASH_SOURCE[0]}")"
    if [ -f "${_rb_lib_dir%/install}/lib/resolve_venv.sh" ]; then
        # shellcheck source=../lib/resolve_venv.sh
        source "${_rb_lib_dir%/install}/lib/resolve_venv.sh"
    fi
    unset _rb_lib_dir
fi

# _rb_cfg_python_version <venv_dir>
#
# Echoes the full version (e.g. 3.11.2) pyvenv.cfg records, from its
# version_info (uv) or version (stdlib venv) line; echoes nothing and returns 1
# when the file or such a line is absent.
_rb_cfg_python_version() {
    local cfg="${1}/pyvenv.cfg" line
    local version_re='^(version_info|version)[[:space:]]*=[[:space:]]*([0-9][^[:space:]]*)'
    [ -f "$cfg" ] || return 1
    while IFS= read -r line || [ -n "$line" ]; do
        if [[ "$line" =~ $version_re ]]; then
            printf '%s\n' "${BASH_REMATCH[2]}"
            return 0
        fi
    done < "$cfg"
    return 1
}

# Snapshot directory structure
readonly SNAPSHOT_BASE_DIR="untracked/upgrade-snapshots"

#
# get_snapshot_dir() - Get snapshot base directory for install mode
#
# Args:
#   $1 - daemon_dir: Path to daemon installation directory
#
# Returns:
#   Prints snapshot directory path to stdout
#
get_snapshot_dir() {
    local daemon_dir="$1"

    if [ -z "$daemon_dir" ]; then
        return 1
    fi

    echo "$daemon_dir/$SNAPSHOT_BASE_DIR"
}

#
# _list_hook_scripts() - Print the scripts of a hooks folder, each followed by a NUL
#
# The last item is "listed", printed only when find could read everything: a loop reads
# the list to its end either way, and would take a part of it for all.
#
# Args:
#   $1 - hooks_dir: Path of the folder
#
_list_hook_scripts() {
    find "$1" -maxdepth 1 \( -type f -o -type l \) -print0 && printf 'listed\0'
}

#
# _drop_incomplete_snapshot() - Remove a snapshot that could not be completed
#
# What is left of it would look like a state to return to.
#
# Args:
#   $1 - snapshot_dir: Path of the snapshot
#
_drop_incomplete_snapshot() {
    local snapshot_dir="$1"
    print_error "The state snapshot could not be written (the cause is above): $snapshot_dir"
    if ! rm -rf "$snapshot_dir"; then
        print_warning "What was written of it is still there"
    fi
}

#
# create_state_snapshot() - Create comprehensive state snapshot
#
# Captures complete state for rollback:
# - Git ref (current version)
# - Config file (.claude/hooks-daemon.yaml)
# - Settings file (.claude/settings.json)
# - Hook scripts (.claude/hooks/*)
# - Init script (.claude/init.sh)
# - Root .gitignore (daemon entry only)
# - Venv metadata (python version, package list)
#
# Args:
#   $1 - project_root: Path to project root
#   $2 - daemon_dir: Path to daemon installation directory
#   $3 - install_mode: "self-install" or "normal"
#
# Returns:
#   Prints snapshot ID to stdout
#   Exit code 0 on success, 1 on failure
#
create_state_snapshot() {
    local project_root="$1"
    local daemon_dir="$2"
    local install_mode="$3"

    if [ -z "$project_root" ] || [ -z "$daemon_dir" ]; then
        print_error "create_state_snapshot: project_root and daemon_dir required"
        return 1
    fi

    local snapshot_base
    snapshot_base=$(get_snapshot_dir "$daemon_dir")

    # Create snapshot ID (timestamp)
    local snapshot_id
    if ! snapshot_id=$(_hp_timestamp '%Y%m%d_%H%M%S'); then
        print_error "create_state_snapshot: cannot determine a snapshot ID (see stderr above)"
        return 1
    fi
    local snapshot_dir="$snapshot_base/$snapshot_id"

    # Capture git ref (current version). `-e`, not `-d`: a daemon dir that is a
    # linked worktree or submodule stores .git as a FILE. A repository git cannot
    # read has no ref to return to, so it gets no snapshot (GitHub #1175).
    local git_ref="unknown"
    if [ -e "$daemon_dir/.git" ] && ! git_ref=$(git -C "$daemon_dir" rev-parse --verify 'HEAD^{commit}'); then
        print_error "create_state_snapshot: git could not name the commit of $daemon_dir (see stderr above)"
        return 1
    fi

    print_info "Creating state snapshot: $snapshot_id"

    # Create snapshot directory. Each write below is checked by itself: `set -e` does
    # not act in a function whose result the caller tests.
    if ! mkdir -p "$snapshot_dir"; then
        _drop_incomplete_snapshot "$snapshot_dir"
        return 1
    fi

    # Create manifest
    local manifest="$snapshot_dir/manifest.json"

    # Capture venv metadata. Use the shared resolver so fingerprint-keyed
    # venvs are picked up (install_mode doesn't affect layout — daemon_dir
    # is already the right base in both modes).
    # No resolver sourced => no interpreter to record, so python_version stays
    # "unknown". This used to fall back to the RETIRED pre-v3.7.0 layout, which
    # exists on no install since venvs became fingerprint-keyed — the `-f` test
    # below always failed, so the outcome was identical while the manifest's
    # error path named a path that was never there (Plan 00193).
    local python_version="unknown"
    local venv_python=""
    if declare -F resolve_existing_venv_python > /dev/null; then
        venv_python="$(resolve_existing_venv_python "$daemon_dir")"
    fi

    # A venv whose interpreter drifted still gets a record -- it is the one a
    # rollback most needs -- but the drifted interpreter is never run: the
    # version comes from the venv's pyvenv.cfg, marked as drifted.
    local venv_usable="no"
    if [ -n "$venv_python" ] && declare -F venv_python_usable > /dev/null; then
        if venv_python_usable "$venv_python"; then
            venv_usable="yes"
            python_version=$("$venv_python" --version 2>&1 | awk '{print $2}')
        else
            local cfg_version
            if cfg_version="$(_rb_cfg_python_version "$(dirname "$(dirname "$venv_python")")")"; then
                python_version="$cfg_version (interpreter drifted)"
            else
                python_version="unknown (interpreter drifted)"
            fi
        fi
    fi

    # Write manifest
    local manifest_timestamp
    if ! manifest_timestamp=$(_hp_timestamp '%Y-%m-%dT%H:%M:%SZ' --utc); then
        print_error "create_state_snapshot: cannot determine a manifest timestamp (see stderr above)"
        _drop_incomplete_snapshot "$snapshot_dir"
        return 1
    fi
    if ! cat > "$manifest" <<EOF
{
  "snapshot_id": "$snapshot_id",
  "timestamp": "$manifest_timestamp",
  "project_root": "$project_root",
  "daemon_dir": "$daemon_dir",
  "install_mode": "$install_mode",
  "git_ref": "$git_ref",
  "python_version": "$python_version",
  "files": []
}
EOF
    then
        _drop_incomplete_snapshot "$snapshot_dir"
        return 1
    fi

    # Helper function to backup file
    backup_file() {
        local source="$1"
        local relative_path="$2"

        if [ ! -f "$source" ] && [ ! -L "$source" ]; then
            print_verbose "Skipping (not found): $relative_path"
            return 0
        fi

        local dest="$snapshot_dir/files/$relative_path"
        local dest_dir
        dest_dir=$(dirname "$dest")

        if ! mkdir -p "$dest_dir" || ! cp -P "$source" "$dest"; then
            print_error "Could not back up: $relative_path"
            _drop_incomplete_snapshot "$snapshot_dir"
            return 1
        fi
        print_verbose "Backed up: $relative_path"
    }

    # Backup config
    backup_file "$project_root/.claude/hooks-daemon.yaml" "config/hooks-daemon.yaml" || return 1

    # Backup settings.json
    backup_file "$project_root/.claude/settings.json" "config/settings.json" || return 1

    # Backup init.sh
    backup_file "$project_root/.claude/init.sh" "init/init.sh" || return 1

    # Backup hook scripts
    if [ -d "$project_root/.claude/hooks" ]; then
        local hook_file listed=no
        while IFS= read -r -d '' hook_file; do
            if [ "$hook_file" = "listed" ]; then listed=yes; break; fi
            backup_file "$hook_file" "hooks/$(basename "$hook_file")" || return 1
        done < <(_list_hook_scripts "$project_root/.claude/hooks")
        if [ "$listed" != "yes" ]; then
            print_error "Could not list the hook scripts in $project_root/.claude/hooks"
            _drop_incomplete_snapshot "$snapshot_dir"
            return 1
        fi
    fi

    # Backup root .gitignore (extract daemon-specific entries).
    # grep-no-match (exit 1) is a legitimate outcome here — the user's
    # .gitignore may not contain our pattern yet. `if` wrapper preserves
    # set -e safety; an empty output file is acceptable.
    if [ -f "$project_root/.gitignore" ]; then
        if [ "$install_mode" = "self-install" ]; then
            if grep -F "/untracked/" "$project_root/.gitignore" > "$snapshot_dir/files/gitignore/root.gitignore" 2>/dev/null; then :; fi
        else
            if grep -F ".claude/hooks-daemon" "$project_root/.gitignore" > "$snapshot_dir/files/gitignore/root.gitignore" 2>/dev/null; then :; fi
        fi
    fi

    # Backup venv package list — best-effort. If pip freeze fails (broken venv
    # during upgrade rollback), we still want the snapshot to complete with the
    # rest of the files; requirements.txt will just be empty. A drifted venv is
    # skipped for the same reason: its pip would not run against its own packages.
    if [ "$venv_usable" = "yes" ]; then
        local venv_pip
        venv_pip="$(dirname "$venv_python")/pip"
        if [ -f "$venv_pip" ]; then
            if "$venv_pip" freeze > "$snapshot_dir/files/venv/requirements.txt" 2>/dev/null; then :; fi
        fi
    fi

    print_success "State snapshot created: $snapshot_id"
    echo "$snapshot_id"
    return 0
}

#
# restore_state_snapshot() - Restore state from snapshot
#
# Atomically restores state from snapshot:
# 1. Git checkout to snapshot ref
# 2. Restore config files
# 3. Restore hook scripts
# 4. Restore init.sh
# 5. Recreate venv (if needed)
#
# Args:
#   $1 - project_root: Path to project root
#   $2 - daemon_dir: Path to daemon installation directory
#   $3 - snapshot_id: Snapshot ID to restore
#   $4 - install_mode: "self-install" or "normal"
#
# Returns:
#   Exit code 0 on success, 1 on failure
#
restore_state_snapshot() {
    local project_root="$1"
    local daemon_dir="$2"
    local snapshot_id="$3"
    local install_mode="$4"

    if [ -z "$project_root" ] || [ -z "$daemon_dir" ] || [ -z "$snapshot_id" ]; then
        print_error "restore_state_snapshot: project_root, daemon_dir, and snapshot_id required"
        return 1
    fi

    local snapshot_base
    snapshot_base=$(get_snapshot_dir "$daemon_dir")
    local snapshot_dir="$snapshot_base/$snapshot_id"

    if [ ! -d "$snapshot_dir" ]; then
        print_error "Snapshot not found: $snapshot_id"
        return 1
    fi

    print_info "Restoring state from snapshot: $snapshot_id"

    # Read manifest
    local manifest="$snapshot_dir/manifest.json"
    if [ ! -f "$manifest" ]; then
        print_error "Snapshot manifest not found: $manifest"
        return 1
    fi

    # Extract git ref from manifest (simple grep since we control the format)
    local git_ref
    git_ref=$(grep '"git_ref"' "$manifest" | sed 's/.*": "\(.*\)".*/\1/')

    # Restore git ref (checkout to previous version)
    if [ -e "$daemon_dir/.git" ] && [ "$git_ref" != "unknown" ]; then
        print_info "Checking out git ref: $git_ref"
        if ! git -C "$daemon_dir" checkout "$git_ref" 2>/dev/null; then
            print_error "Failed to checkout git ref: $git_ref"
            return 1
        fi
        print_success "Git checkout complete"
    fi

    # Restore config
    if [ -f "$snapshot_dir/files/config/hooks-daemon.yaml" ]; then
        if ! cp "$snapshot_dir/files/config/hooks-daemon.yaml" "$project_root/.claude/hooks-daemon.yaml"; then
            print_error "Could not restore hooks-daemon.yaml"
            return 1
        fi
        print_verbose "Restored: hooks-daemon.yaml"
    fi

    # Restore settings.json
    if [ -f "$snapshot_dir/files/config/settings.json" ]; then
        if ! cp "$snapshot_dir/files/config/settings.json" "$project_root/.claude/settings.json"; then
            print_error "Could not restore settings.json"
            return 1
        fi
        print_verbose "Restored: settings.json"
    fi

    # Restore init.sh
    if [ -f "$snapshot_dir/files/init/init.sh" ]; then
        if ! restore_file_whole "$snapshot_dir/files/init/init.sh" "$project_root/.claude/init.sh"; then
            print_error "Could not restore init.sh"
            return 1
        fi
        print_verbose "Restored: init.sh"
    fi

    # Restore hook scripts
    if [ -d "$snapshot_dir/files/hooks" ]; then
        local hook_file listed=no
        while IFS= read -r -d '' hook_file; do
            if [ "$hook_file" = "listed" ]; then listed=yes; break; fi
            local hook_name
            hook_name=$(basename "$hook_file")
            if ! restore_file_whole "$hook_file" "$project_root/.claude/hooks/$hook_name"; then
                print_error "Could not restore hooks/$hook_name"
                return 1
            fi
            print_verbose "Restored: hooks/$hook_name"
        done < <(_list_hook_scripts "$snapshot_dir/files/hooks")
        if [ "$listed" != "yes" ]; then
            print_error "Could not list the hook scripts in $snapshot_dir/files/hooks"
            return 1
        fi
    fi

    print_success "State restored from snapshot: $snapshot_id"
    print_warning "Venv may need to be recreated - run upgrade script or install dependencies"

    return 0
}

#
# list_snapshots() - List available snapshots
#
# Args:
#   $1 - daemon_dir: Path to daemon installation directory
#
# Returns:
#   Prints snapshot list to stdout
#   Exit code 0 on success
#
list_snapshots() {
    local daemon_dir="$1"

    if [ -z "$daemon_dir" ]; then
        print_error "list_snapshots: daemon_dir required"
        return 1
    fi

    local snapshot_base
    snapshot_base=$(get_snapshot_dir "$daemon_dir")

    if [ ! -d "$snapshot_base" ]; then
        print_info "No snapshots found (directory does not exist)"
        return 0
    fi

    local snapshots
    snapshots=$(find "$snapshot_base" -mindepth 1 -maxdepth 1 -type d | sort -r)

    if [ -z "$snapshots" ]; then
        print_info "No snapshots found"
        return 0
    fi

    print_info "Available snapshots:"
    local snapshot_dir
    while IFS= read -r snapshot_dir; do
        local snapshot_id
        snapshot_id=$(basename "$snapshot_dir")

        local manifest="$snapshot_dir/manifest.json"
        if [ -f "$manifest" ]; then
            local timestamp
            timestamp=$(grep '"timestamp"' "$manifest" | sed 's/.*": "\(.*\)".*/\1/' || echo "unknown")
            local git_ref
            git_ref=$(grep '"git_ref"' "$manifest" | sed 's/.*": "\(.*\)".*/\1/' | cut -c1-8 || echo "unknown")

            echo "  $snapshot_id - $timestamp (git: $git_ref)"
        else
            echo "  $snapshot_id - (manifest missing)"
        fi
    done <<< "$snapshots"

    return 0
}

#
# cleanup_old_snapshots() - Remove old snapshots
#
# Keeps the N most recent snapshots, removes older ones.
#
# Args:
#   $1 - daemon_dir: Path to daemon installation directory
#   $2 - keep_count (optional, default: 3)
#        Number of snapshots to keep
#
# Returns:
#   Exit code 0 on success
#
cleanup_old_snapshots() {
    local daemon_dir="$1"
    local keep_count="${2:-3}"

    if [ -z "$daemon_dir" ]; then
        print_error "cleanup_old_snapshots: daemon_dir required"
        return 1
    fi

    local snapshot_base
    snapshot_base=$(get_snapshot_dir "$daemon_dir")

    if [ ! -d "$snapshot_base" ]; then
        print_verbose "No snapshot directory to clean up"
        return 0
    fi

    # Names only, and only names create_state_snapshot gives: a path may hold spaces,
    # line breaks and glob characters, and the removal below must never see a part of one.
    local -a snapshot_ids=()
    local entry
    while IFS= read -r -d '' entry; do
        entry="${entry##*/}"
        if [[ "$entry" =~ ^[0-9]{8}_[0-9]{6}$ ]]; then
            snapshot_ids+=("$entry")
        fi
    done < <(find "$snapshot_base" -mindepth 1 -maxdepth 1 -type d -print0)

    local snapshot_count=${#snapshot_ids[@]}
    if [ "$snapshot_count" -eq 0 ]; then
        print_verbose "No snapshots to clean up"
        return 0
    fi

    if [ "$snapshot_count" -le "$keep_count" ]; then
        print_verbose "Only $snapshot_count snapshots, keeping all (threshold: $keep_count)"
        return 0
    fi

    local to_remove=$((snapshot_count - keep_count))
    print_info "Removing $to_remove old snapshot(s), keeping $keep_count most recent"

    local removed_count=0
    local snapshot_index=0

    local snapshot_id snapshot_dir
    while IFS= read -r snapshot_id; do
        snapshot_index=$((snapshot_index + 1))

        # Skip the first keep_count snapshots
        if [ $snapshot_index -le "$keep_count" ]; then
            continue
        fi

        snapshot_dir="$snapshot_base/$snapshot_id"
        rm -rf "$snapshot_dir"
        print_verbose "Removed snapshot: $snapshot_id"
        removed_count=$((removed_count + 1))
    done < <(printf '%s\n' "${snapshot_ids[@]}" | sort -r)

    print_success "Removed $removed_count old snapshot(s)"
    return 0
}

#
# get_latest_snapshot() - Get ID of most recent snapshot
#
# Args:
#   $1 - daemon_dir: Path to daemon installation directory
#
# Returns:
#   Prints snapshot ID to stdout
#   Exit code 0 if snapshot found, 1 if none exist
#
get_latest_snapshot() {
    local daemon_dir="$1"

    if [ -z "$daemon_dir" ]; then
        return 1
    fi

    local snapshot_base
    snapshot_base=$(get_snapshot_dir "$daemon_dir")

    if [ ! -d "$snapshot_base" ]; then
        return 1
    fi

    local latest
    latest=$(find "$snapshot_base" -mindepth 1 -maxdepth 1 -type d | sort -r | head -1)

    if [ -z "$latest" ]; then
        return 1
    fi

    basename "$latest"
    return 0
}
