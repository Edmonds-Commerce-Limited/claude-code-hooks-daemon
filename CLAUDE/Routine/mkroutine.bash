#!/usr/bin/env bash
#
# mkroutine.bash — scaffold the next numbered Routine folder, in this script's
# own directory (conventionally CLAUDE/Routine/).
#
# Usage:
#   <routine-dir>/mkroutine.bash "descriptive-kebab-name"
#
# A Plan finishes; a Routine recurs. So a Routine folder holds a definition
# (ROUTINE.md) plus a RUNS/ directory of per-year append-only ledgers — one row
# per run — rather than a completion. See CLAUDE/Plan/00412's DESIGN.md.
#
# Why this mirrors mkplan.bash instead of sharing code with it:
#   mkplan.bash documents self-containment as a design property — it is
#   deployed standalone into client projects by the installer, so a sourced
#   library would break the thing that makes it deployable. The numbering
#   algorithm is therefore duplicated ON PURPOSE, and the cost is paid in
#   tests/unit/scripts/test_mkroutine_scaffolder.py, which pins the properties
#   the two must agree on so a fix applied to one and not the other fails.
#
# This script is NOT deployed to client projects. The Routine concept has no
# run CLI, no QA checks and no overdue assertion yet (Plan 00412 Tasks 2.3-2.5);
# shipping the scaffolder first would put half a feature in other people's
# repositories.
#
# What it does (fail-fast at every step):
#   1. Requires exactly one non-empty argument: the routine name.
#   2. Normalises + validates the name into a safe kebab slug starting with a
#      letter.
#   3. Takes an exclusive, portable lock on the routine dir so concurrent runs
#      cannot assign the same number.
#   4. Resolves the next number from the git-anchored counter
#      (`hooksdaemon.latestRoutineNumber`) — its OWN key, never the plan
#      counter — bootstrapping from a filesystem scan when it is unset.
#   5. Advances a counter that lags the disk; refuses on a number collision.
#   6. Creates <routine-dir>/NNNNN-name/ with ROUTINE.md and an empty RUNS/.
#   7. Advances the counter so the next routine reads counter + 1.

set -euo pipefail
# A git hook names its own repository in these, and they win over git -C.
unset GIT_DIR GIT_WORK_TREE GIT_COMMON_DIR GIT_INDEX_FILE

readonly COUNTER_KEY="hooksdaemon.latestRoutineNumber"
readonly NUMBER_WIDTH=5
readonly MAX_NAME_LENGTH=80
readonly LOCK_BASENAME=".mkroutine.lock"
readonly LOCK_MAX_ATTEMPTS=100
readonly LOCK_RETRY_SECONDS=0.1
readonly CONFIG_LOCK_MAX_ATTEMPTS=30
readonly CONFIG_LOCK_RETRY_SECONDS=0.1
readonly RUNS_DIR_BASENAME="RUNS"
readonly TEMPLATE_BASENAME="_TEMPLATE_.md"

# Populated once the lock is held, so the EXIT trap only ever removes a lock
# this process actually owns (never another runner's lock on a timeout-die).
lock_held=""
lock_owner_pid=""

# --- helpers ---------------------------------------------------------------

die() {
    printf 'mkroutine: error: %s\n' "$1" >&2
    exit 1
}

usage() {
    cat >&2 <<'USAGE'
Usage: mkroutine.bash "descriptive-kebab-name"

Creates the next sequentially-numbered Routine folder (in this script's own
directory, or $MKROUTINE_ROUTINE_DIR if set), scaffolds its ROUTINE.md and
creates an empty RUNS/ for its per-year run ledgers.

Arguments:
  name   Required. A single non-empty string describing the routine. It is
         normalised to a kebab-case slug and MUST start with a letter.
         Do NOT include a number prefix — the script assigns it.

Environment:
  MKROUTINE_ROUTINE_DIR   Optional. Absolute path to the routine dir.
                          Overrides self-location.

Examples:
  mkroutine.bash "backup-restore-drill"
  mkroutine.bash "Dependency audit"   # -> 000NN-Dependency-audit
USAGE
}

# Release the routine-dir lock. Only removes the lock if THIS process took it
# (lock_held set) and the file is still present — never another runner's lock.
release_lock() {
    # The EXIT trap can fire in a command-substitution subshell on some bash
    # builds; that subshell shares lock_held but is not the owner, and removing
    # the lock there would let a second runner in while the first still works.
    # BASHPID is the current process (bash 4+); $$ is the fallback where it is
    # unset, which keeps the old behaviour on bash 3.2.
    if [[ -n "$lock_held" && "${BASHPID:-$$}" == "$lock_owner_pid" && -f "$lock_held" ]]; then
        rm -f -- "$lock_held"
        trace "lock released: $lock_held"
    else
        trace "lock not released (held='$lock_held' owner='$lock_owner_pid')"
    fi
}

# Opt-in diagnostics: MKROUTINE_TRACE=1 writes timestamped lock and counter
# events to stderr, so a concurrency failure seen only on CI can be read back
# (Plan 00474 N568). Silent when unset.
trace() {
    if [[ -n "${MKROUTINE_TRACE:-}" ]]; then
        printf 'mkroutine-trace: %s pid=%s %s\n' "${EPOCHREALTIME:-$(date +%s)}" "${BASHPID:-$$}" "$1" >&2
    fi
}

# Create the lock file exclusively, holding $2 (the owner pid). Bash's
# noclobber redirect opens a missing file with O_CREAT|O_EXCL, so exactly one
# caller can succeed; set -C is scoped to the subshell. The external `mkdir`
# is NOT used: the uutils mkdir on Ubuntu 25.10+ let two runners both
# "create" one lock directory (Plan 00474 N568). A lock DIRECTORY left at the
# path by an older mkroutine makes the open fail too, so it is honoured as held.
create_lock_file() {
    (set -C && printf '%s\n' "$2" > "$1")
}

# Acquire an exclusive lock via an exclusive file create. Portable (Linux +
# macOS/BSD, no `flock` dependency) and silent: the create's stderr is
# captured into a variable, NOT discarded, and surfaced only if we time out.
acquire_lock() {
    local lock_file="$1"
    local attempts=0 err owner="${BASHPID:-$$}"
    trace "acquiring $lock_file"
    while ! err="$(create_lock_file "$lock_file" "$owner" 2>&1)"; do
        attempts=$((attempts + 1))
        trace "lock busy (attempt $attempts): $err"
        if (( attempts >= LOCK_MAX_ATTEMPTS )); then
            die "timed out acquiring routine lock '$lock_file' (concurrent run, or a stale lock — remove it if no other mkroutine is running). Last error: $err"
        fi
        sleep "$LOCK_RETRY_SECONDS"
    done
    lock_held="$lock_file"
    lock_owner_pid="$owner"
    trace "lock acquired after $attempts busy attempt(s)"
    # INT/TERM must EXIT (which runs the EXIT trap). A trap that only released
    # the lock would return into the critical section, unlocked, and let a
    # second runner allocate the same number (Plan 00474).
    trap release_lock EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
}

# Write the counter to the local git config. Git does not retry its own
# .git/config.lock, so any concurrent git process (another tool, an IDE, a
# parallel runner's git call) can make a single write fail. Retry ONLY that
# failure, briefly; any other git error is fatal at once. stderr is captured
# into a variable, never discarded.
write_counter() {
    local repo="$1" value="$2"
    local attempts=0 err
    while ! err="$(git -C "$repo" config --local "$COUNTER_KEY" "$value" 2>&1)"; do
        if [[ "$err" != *"could not lock config file"* ]]; then
            die "failed to write git counter $COUNTER_KEY: $err"
        fi
        attempts=$((attempts + 1))
        if (( attempts >= CONFIG_LOCK_MAX_ATTEMPTS )); then
            die "timed out waiting for the git config lock while writing $COUNTER_KEY (another git process holds config.lock, or it is stale -- remove it if no git is running). Last error: $err"
        fi
        sleep "$CONFIG_LOCK_RETRY_SECONDS"
    done
}

# Highest existing routine number on disk:
#   - direct numbered children of the routine dir   (NNNNN-name/)
#   - one level inside non-numbered subdirs         (Completed/NNNNN-name/)
# The second is what a naive top-level scan misses, and missing it is how an
# archived routine's number gets handed out a second time.
# Pattern requires a letter after the hyphen so date dirs (2026-06-19) are
# ignored. Dotfiles (e.g. the lock dir) are not matched by the unquoted globs.
filesystem_highest() {
    local routine_dir="$1"
    local highest=0 dir base num
    shopt -s nullglob
    for dir in "$routine_dir"/*/ "$routine_dir"/*/*/; do
        base="$(basename "$dir")"
        if [[ "$base" =~ ^([0-9]{1,5})-[a-zA-Z] ]]; then
            num=$((10#${BASH_REMATCH[1]}))
            if (( num > highest )); then
                highest=$num
            fi
        fi
    done
    shopt -u nullglob
    printf '%d' "$highest"
}

# --- argument handling -----------------------------------------------------

if [[ $# -eq 1 ]] && { [[ "$1" == "-h" ]] || [[ "$1" == "--help" ]]; }; then
    usage
    exit 0
fi

if [[ $# -ne 1 ]]; then
    usage
    die "expected exactly one argument (the routine name), got $#"
fi

raw_name="$1"

# Trim surrounding whitespace.
raw_name="${raw_name#"${raw_name%%[![:space:]]*}"}"
raw_name="${raw_name%"${raw_name##*[![:space:]]}"}"

if [[ -z "$raw_name" ]]; then
    die "routine name must be a non-empty string"
fi

# Normalise: whitespace -> hyphen, collapse repeats, trim stray hyphens.
name="${raw_name//[[:space:]]/-}"
while [[ "$name" == *--* ]]; do
    name="${name//--/-}"
done
name="${name#-}"
name="${name%-}"

if [[ -z "$name" ]]; then
    die "routine name normalised to empty — provide letters/digits"
fi

if (( ${#name} > MAX_NAME_LENGTH )); then
    die "routine name too long (${#name} chars, max ${MAX_NAME_LENGTH})"
fi

# Must start with a letter and contain only [A-Za-z0-9-]. Keeps the folder
# filesystem-safe and matches the NNNNN-[a-zA-Z] convention the scans rely on.
if [[ ! "$name" =~ ^[A-Za-z][A-Za-z0-9-]*$ ]]; then
    die "invalid routine name '$name' — must start with a letter and contain only letters, digits and hyphens (no number prefix, no path separators)"
fi

# --- locate the routine dir (override, else this script's own dir) ----------

if [[ -n "${MKROUTINE_ROUTINE_DIR:-}" ]]; then
    [[ -d "$MKROUTINE_ROUTINE_DIR" ]] || die "MKROUTINE_ROUTINE_DIR is set but not a directory: $MKROUTINE_ROUTINE_DIR"
    routine_dir="$(cd -P "$MKROUTINE_ROUTINE_DIR" && pwd)"
else
    # Resolve the real directory containing this script, following symlinks, so
    # routines land wherever the script physically lives — independent of CWD.
    source_path="${BASH_SOURCE[0]}"
    while [[ -L "$source_path" ]]; do
        link_dir="$(cd -P "$(dirname "$source_path")" && pwd)"
        source_path="$(readlink "$source_path")"
        [[ "$source_path" == /* ]] || source_path="$link_dir/$source_path"
    done
    routine_dir="$(cd -P "$(dirname "$source_path")" && pwd)"
fi

# The counter lives in the enclosing repo's git config — resolve it from the
# routine dir (not CWD) so the script works from anywhere, including nested
# repos.
if ! repo_root="$(git -C "$routine_dir" rev-parse --show-toplevel)"; then
    die "$routine_dir is not inside a git repository — cannot resolve the routine counter"
fi
# Git passes over a .git it cannot use and answers for the repository around it.
dir="$routine_dir"
while [[ "$dir" != "$repo_root" && "$dir" != "/" ]]; do
    if [[ -e "$dir/.git" || -L "$dir/.git" ]]; then
        die "git cannot use $dir/.git and answers for the repository around it, $repo_root — cannot resolve the routine counter. Repair or remove $dir/.git first"
    fi
    dir="$(dirname "$dir")"
done

routine_rel="${routine_dir#"$repo_root"/}"

# --- take the lock, then resolve + sanity-check the next number ------------

# Everything from here to the counter write is the critical section: a single
# exclusively-created lock file serialises concurrent runners so no two assign
# the same N.
acquire_lock "$routine_dir/$LOCK_BASENAME"

fs_highest="$(filesystem_highest "$routine_dir")"

if counter_raw="$(git -C "$repo_root" config --local --get "$COUNTER_KEY")"; then
    if [[ ! "$counter_raw" =~ ^[0-9]+$ ]]; then
        printf 'mkroutine: counter %s is non-numeric (%q); bootstrapping from filesystem (%s)\n' \
            "$COUNTER_KEY" "$counter_raw" "$fs_highest" >&2
        counter="$fs_highest"
    else
        counter=$((10#$counter_raw))
    fi
else
    printf 'mkroutine: counter %s unset; bootstrapping from filesystem high-water mark (%s)\n' \
        "$COUNTER_KEY" "$fs_highest" >&2
    counter="$fs_highest"
fi

# Drift guard: the counter is per clone, so a routine made in another clone
# leaves it behind the disk, and counter+1 would collide. The disk is the truth
# about which numbers are taken, so advance to it (the same rule mkplan.bash
# applies) and allocate the number after it. The counter is written back below.
if (( fs_highest > counter )); then
    printf 'mkroutine: counter (%s) is behind the highest routine on disk (%s); advancing it\n' \
        "$counter" "$fs_highest" >&2
    counter="$fs_highest"
fi

next=$((counter + 1))
printf -v padded '%0*d' "$NUMBER_WIDTH" "$next"
trace "routine_dir=$routine_dir fs_highest=$fs_highest counter=$counter next=$padded"

# Collision guard: nothing on disk may already carry this number (active or
# archived). filesystem_highest covers the common case; check the concrete
# number explicitly for a precise error.
shopt -s nullglob
existing=( "$routine_dir/$padded-"*/ "$routine_dir"/*/"$padded-"*/ )
shopt -u nullglob
if (( ${#existing[@]} > 0 )); then
    die "routine number $padded already exists on disk: ${existing[0]}"
fi

target="$routine_dir/$padded-$name"
if [[ -e "$target" ]]; then
    die "target folder already exists: $target"
fi

# --- create the folder + scaffold ROUTINE.md -------------------------------

if ! mkdir "$target"; then
    die "could not create routine folder '$target' (permissions, or a concurrent run won the race)"
fi

title="${name//-/ }"
created="$(date +%F)"
routine_file="$target/ROUTINE.md"

# Owner from git identity, with a portable fallback.
if ! owner="$(git -C "$repo_root" config user.name)" || [[ -z "$owner" ]]; then
    owner="Unknown"
fi

# Project-managed template, mirroring mkplan.bash: when the routine dir carries
# a tracked _TEMPLATE_.md, render it with pure-bash placeholder substitution.
# Without one, fall back to the built-in skeleton so the script stays
# self-contained.
template_file="$routine_dir/$TEMPLATE_BASENAME"
if [[ -f "$template_file" ]]; then
    if ! body="$(cat "$template_file")"; then
        die "could not read routine template '$template_file'"
    fi
    body="${body//\{\{ROUTINE_NUMBER\}\}/$padded}"
    body="${body//\{\{ROUTINE_TITLE\}\}/$title}"
    body="${body//\{\{CREATED_DATE\}\}/$created}"
    body="${body//\{\{OWNER\}\}/$owner}"
    printf '%s\n' "$body" > "$routine_file"
else
cat > "$routine_file" <<ROUTINE
# Routine $padded: $title

**Status**: Active
**Created**: $created
**Owner**: $owner
**Trigger**: <!-- schedule | session_start | release -->
**Period**: <!-- e.g. 30 days. Only for a schedule trigger. -->
**Grace**: <!-- e.g. 7 days. Omit to take a fifth of the period. -->

<!-- Leave the placeholders above until you have DECIDED. They parse as
     "not declared", which is honest and which the QA sweep reports; filling
     in a plausible cadence nobody chose would be silently wrong instead. -->

## Purpose

<!-- What recurring obligation this discharges, and what goes wrong if it
     stops happening. -->

## Scope

<!-- What each run covers. If runs can be full or delta, say which checks are
     delta-able and which are full-only: a delta run is structurally blind to
     a class of finding, which is what makes the periodic full run a
     compensating control rather than belt-and-braces. -->

## Procedure

<!-- The steps a run performs. Written for whoever executes it, including an
     agent that has never seen this routine before. -->

## What a run records

Every run appends one row to \`$RUNS_DIR_BASENAME/<year>.md\`, covering:

- the interval it covered, \`from -> to\` (a commit or tag at each end) —
  never a mutable "last run" pointer, so a gap between runs stays detectable;
- the outcome, including \`no findings\`, which is recorded as distinctly as a
  run that found something and is NOT the same as never having run;
- for a delta run, which checks it did NOT perform.

## Non-Goals

- <!-- what this routine will NOT do -->
ROUTINE
fi

# --- scaffold RUNS/ --------------------------------------------------------

# Created up front and left empty, deliberately: "the routine has never run"
# and "nobody ever made the runs directory" are different facts, and only the
# first is interesting. With RUNS/ always present, an empty one always means
# never ran.
runs_dir="$target/$RUNS_DIR_BASENAME"
if ! mkdir "$runs_dir"; then
    die "could not create runs folder '$runs_dir'"
fi

# --- advance the counter (only after a successful write) -------------------

# High-water-mark write: the lock guarantees `next` is monotonic, and max() is
# belt-and-braces against ever lowering the counter.
new_counter="$next"
if (( counter > new_counter )); then
    new_counter="$counter"
fi
write_counter "$repo_root" "$new_counter"
trace "counter written: $new_counter"

# Lock is released by the EXIT trap (release_lock).

# --- report ----------------------------------------------------------------

rel_target="${target#"$repo_root"/}"
cat >&2 <<DONE
mkroutine: created routine $padded
  folder:  $rel_target/
  routine: $rel_target/ROUTINE.md
  runs:    $rel_target/$RUNS_DIR_BASENAME/
  counter $COUNTER_KEY -> $new_counter

Next steps (not done automatically):
  - Fill in ROUTINE.md (purpose, scope, procedure, trigger).
  - Add a row to $routine_rel/README.md under "Active Routines".
DONE

printf '%s\n' "$target"
