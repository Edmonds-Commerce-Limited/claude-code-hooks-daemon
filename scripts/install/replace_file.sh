#!/bin/bash
#
# replace_file.sh - Put a complete new file in the place of a deployed one
#
# Claude Code can start a hook at any moment of an upgrade, and bash reads a
# script while it runs it. A script that is truncated and written again is a
# syntax error for a call in that window (issue #1049), so the new content goes
# into a file beside it, which is then moved over the old one in one step.
# The Python half of the deployment does the same (install/replace_script.py).
#
# Usage:
#   source "$(dirname "$0")/install/replace_file.sh"
#   replace_file_with "$target" cat "$source"
#

#
# replace_file_with() - Replace a file with the output of a command
#
# An existing file keeps its mode, and its owner when root replaces it. A link
# is written through, so it stays a link.
#
# Args:
#   $1 - target: Path of the file to replace or create
#   $@ - the command that prints the new content, with its arguments
#
# Returns:
#   Exit code 0 on success; 1 when the command or a file operation failed, with
#   the old file left as it was
#
replace_file_with() {
    local target="$1"
    shift

    local staged
    staged="$(dirname "$target")/.$(basename "$target").$$.tmp"
    if [ -L "$target" ]; then
        # The file behind the link is written only once the new content is complete.
        if "$@" > "$staged" && cat "$staged" > "$target"; then
            rm -f "$staged"
            return 0
        fi
        rm -f "$staged"
        return 1
    fi
    # The copy carries the old file's mode and owner; its content is replaced next.
    if [ -f "$target" ] && ! cp -p "$target" "$staged"; then
        rm -f "$staged"
        return 1
    fi
    if "$@" > "$staged" && mv -f "$staged" "$target"; then
        return 0
    fi
    rm -f "$staged"
    return 1
}

#
# restore_file_whole() - Copy a saved file back over the present one
#
# A saved link is put back as a link, and a file that is missing is copied with
# the mode it was saved with.
#
# Args:
#   $1 - source: Path of the saved file
#   $2 - target: Path to put it back at
#
# Returns:
#   Exit code 0 on success, 1 on failure
#
restore_file_whole() {
    local source="$1"
    local target="$2"

    if [ -L "$source" ] || [ ! -f "$target" ]; then
        cp -P "$source" "$target" || return 1
        return 0
    fi
    replace_file_with "$target" cat "$source"
}
