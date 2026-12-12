#!/usr/bin/env bash
# /release skill - prints the orchestration prompt. The procedure itself lives
# in CLAUDE/development/RELEASING.md and is not restated here.

set -euo pipefail

EXIT_USAGE=2
EXIT_REFUSED=3

# Arguments, in any order: a version or bump type, `accept-wip`, `hotfix`.
# Plan 00359: `accept-wip` is the ONLY way to proceed over in-flight work, and
# it has to be typed by the human on the invocation — silence never proceeds.
# Plan 00576: `hotfix` is typed by the human too, and it accepts the in-flight
# work by itself (the slate report still prints).
VERSION=""
WIP_MODE=""
RELEASE_MODE="standard"
# Plan 00643: `teamchat:<event-id>` is not a release argument. It names the
# teamchat route, and `release-authorise` prints it as the last token.
TEAMCHAT_EVENT=""
RELEASE_ARGS=()
for arg in "$@"; do
    case "${arg}" in
        teamchat:*) TEAMCHAT_EVENT="${arg#teamchat:}" ; continue ;;
        accept-wip) WIP_MODE="accept-wip" ;;
        hotfix) RELEASE_MODE="hotfix" ;;
        *) VERSION="${arg}" ;;
    esac
    RELEASE_ARGS+=("${arg}")
done

if [[ "${RELEASE_MODE}" == "hotfix" ]]; then
    case "${VERSION}" in
        major | minor)
            echo "/release hotfix is a patch bump; '${VERSION}' is not allowed with hotfix." >&2
            exit "${EXIT_USAGE}"
            ;;
        "") VERSION="patch" ;;
    esac
fi
VERSION="${VERSION:-auto}"

# Teamchat route (Plan 00643): `bin/hooks-daemon release-authorise` leaves
# untracked/release-authorisation.json at the MAIN checkout and prints an
# invocation ending in `teamchat:<event-id>`. Only that explicit token makes
# this script read the file: a plain terminal `/release` never touches it. The
# file authorises only when its event id is the token's, its args equal the
# args given here, and now lies within [sent_ms, valid_until_ms) -- the
# window is written by release-authorise, not restated here. It is moved aside
# once consumed so it can never authorise a second release.
#
# A token that does not authorise is REFUSED: one reason line on stderr, a
# non-zero exit and no prompt, so a printed line re-run after use starts
# nothing. The one exception is a resumed release (untracked/release-state.json
# exists): the token is ignored, the file left alone, and the prompt printed.
refuse() {
    echo "release refused: teamchat:${TEAMCHAT_EVENT} -- $1" >&2
    exit "${EXIT_REFUSED}"
}

AUTHORISED_BY="terminal"
if [[ -n "${TEAMCHAT_EVENT}" ]]; then
    AUTH_COMMON_DIR=""
    if ! AUTH_COMMON_DIR="$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null)"; then
        refuse "not inside a git repository, so no authorisation file can be found"
    fi
    MAIN_ROOT="$(dirname "${AUTH_COMMON_DIR}")"
    AUTH_FILE="${MAIN_ROOT}/untracked/release-authorisation.json"
    if [[ -e "${MAIN_ROOT}/untracked/release-state.json" ]]; then
        echo "teamchat:${TEAMCHAT_EVENT} ignored: a release is in flight (untracked/release-state.json exists); resuming it" >&2
    elif [[ ! -f "${AUTH_FILE}" ]]; then
        refuse "untracked/release-authorisation.json is missing (already used, or never written)"
    else
        # The daemon's own interpreter, through the canonical resolver; a bare
        # `python3` from PATH may be older than the project supports.
        # Resolved from the repository this skill lives in (the daemon's own),
        # not from the working directory, which may be another checkout.
        AUTH_PYTHON=""
        SKILL_REPO="$(realpath -- "$(dirname -- "${BASH_SOURCE[0]}")/../../..")"
        # shellcheck source=scripts/lib/resolve_venv.sh
        if ! source "${SKILL_REPO}/scripts/lib/resolve_venv.sh" \
            || ! AUTH_PYTHON="$(resolve_venv_python "${SKILL_REPO}")" \
            || [[ -z "${AUTH_PYTHON}" ]]; then
            refuse "the daemon's Python interpreter could not be resolved"
        fi
        VERDICT=""
        # The checker prints `ok` or `refuse:<one-line reason>`; any other
        # outcome (including a crash) refuses.
        if ! VERDICT="$("${AUTH_PYTHON}" -I -c '
import json, sys, time
try:
    with open(sys.argv[1], encoding="utf-8") as handle:
        state = json.load(handle)
    sent = state["sent_ms"]
    until = state["valid_until_ms"]
    for value in (sent, until):
        if not isinstance(value, int) or isinstance(value, bool):
            raise TypeError("a timestamp is not an integer")
    event_id = state["event_id"]
    args = state["args"]
except (OSError, ValueError, KeyError, TypeError) as exc:
    print("refuse:authorisation file unreadable (%s)" % str(exc).replace("\n", " "))
    sys.exit(0)
now = int(time.time() * 1000)
if not sent <= now < until:
    print("refuse:now is outside the authorisation validity window")
elif event_id != sys.argv[2]:
    print("refuse:the authorisation file is for another event")
elif args != sys.argv[3:]:
    print("refuse:the args differ from those the authorisation was written for")
else:
    print("ok")
' "${AUTH_FILE}" "${TEAMCHAT_EVENT}" ${RELEASE_ARGS[@]+"${RELEASE_ARGS[@]}"})"; then
            refuse "the authorisation checker failed to run"
        fi
        if [[ "${VERDICT}" != "ok" ]]; then
            refuse "${VERDICT#refuse:}"
        fi
        AUTHORISED_BY="teamchat:${TEAMCHAT_EVENT}"
        # #646: not consumed here. Stage 0's release-slate-check --consume uses it
        # up only when it passes, so a stopped attempt does not burn it.
    fi
fi

# #657: the route is recorded here, by the script, so Step 13 can compare the
# agent-written state file with it. Only a fresh start records (a resume keeps
# the record of the release it resumes; a refused token exits above). A run with
# no token never replaces a teamchat route whose approval is still pending: it
# carries that route on, so the Stage 0 consume cannot be dropped by re-running.
MAIN_ROOT_FOR_ROUTE=""
if ROUTE_COMMON_DIR="$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null)"; then
    MAIN_ROOT_FOR_ROUTE="$(dirname "${ROUTE_COMMON_DIR}")"
fi
if [[ -n "${MAIN_ROOT_FOR_ROUTE}" && ! -e "${MAIN_ROOT_FOR_ROUTE}/untracked/release-state.json" ]]; then
    ROUTE_FILE="${MAIN_ROOT_FOR_ROUTE}/untracked/release-route"
    PENDING_FILE="${MAIN_ROOT_FOR_ROUTE}/untracked/release-authorisation.json"
    if [[ "${AUTHORISED_BY}" == "terminal" && -f "${ROUTE_FILE}" && -f "${PENDING_FILE}" ]]; then
        RECORDED_ROUTE="$(head -n 1 "${ROUTE_FILE}")"
        if [[ "${RECORDED_ROUTE}" == teamchat:* ]] \
            && grep -qF -- "\"${RECORDED_ROUTE#teamchat:}\"" "${PENDING_FILE}"; then
            echo "${RECORDED_ROUTE} kept: its approval is still pending, so this release stays on it" >&2
            AUTHORISED_BY="${RECORDED_ROUTE}"
        fi
    fi
    mkdir -p "${MAIN_ROOT_FOR_ROUTE}/untracked"
    printf '%s\n' "${AUTHORISED_BY}" >"${ROUTE_FILE}"
fi

SLATE_ACCEPT_FLAG=""
if [[ "${WIP_MODE}" == "accept-wip" || "${RELEASE_MODE}" == "hotfix" ]]; then
    SLATE_ACCEPT_FLAG=" --accept"
fi
SLATE_CONSUME_FLAG=""
if [[ "${AUTHORISED_BY}" == teamchat:* ]]; then
    SLATE_CONSUME_FLAG=" --consume '${AUTHORISED_BY}'"
fi

cat <<PROMPT
# Release Orchestration for Version: ${VERSION}

**The procedure is CLAUDE/development/RELEASING.md. Read its "Pipeline
Overview", "The release state file" and "The Release Pull Request and the
Merge Freeze" now, then follow its numbered steps in order.** This prompt adds
only what depends on this invocation.

authorised_by: ${AUTHORISED_BY}

Record that exact value as the \`authorised_by\` field of the state file.

## Resuming?

If \`untracked/release-state.json\` exists, a release is already authorised and
in flight: do NOT run Stage 0 again and do not open a second pull request.
Resume from its \`last_completed_step\` per RELEASING.md "The release state
file".

## Stage 0: Slate-Clean Gate (RELEASING.md Step 1a) — before anything else

Run this yourself, in the main thread:

\`\`\`bash
bin/hooks-daemon release-slate-check${SLATE_CONSUME_FLAG}${SLATE_ACCEPT_FLAG}
\`\`\`

Read the exit code, not the prose:

- **0** — clean. Write the state file now (RELEASING.md, "The release state
  file"), then continue at Step 1b.
- **2** — something is in flight. **STOP HERE.** Show the human the report
  verbatim and end your turn with \`STOPPING BECAUSE: [awaiting-human] the
  release slate is not clean\`. Do NOT proceed, do NOT ask "shall I continue?".
  The human proceeds, if they choose to, by re-invoking
  \`/release ${VERSION} accept-wip\`.
- **1** — the check could not be made. **ABORT** the release. \`accept-wip\`
  does not rescue this.

## Then: RELEASING.md Steps 1b to 15

- Target version: **${VERSION}** (\`auto\` = the release agent proposes the
  bump from the commits since the last tag, RELEASING.md Step 2).
- The release branch is \`release/<version>\`; every preparation commit goes on
  it, never on \`main\`.
- There is NO local full QA run: the release pull request's CI is the gate
  (RELEASING.md Step 8). Targeted checks are fine.
- Spawn the release agent (\`.claude/agents/release-agent.md\`) with the Task
  tool for the preparation it owns; you orchestrate everything else.
- Acceptance testing (RELEASING.md Step 12) routes each test by the playbook's
  \`Requires Main Thread\` field and batches the rest by \`Recommended Model\`;
  invoke the \`acceptance-test\` skill for it.
- Update \`last_completed_step\` in the state file as each step completes.
PROMPT

if [[ "${RELEASE_MODE}" != "hotfix" ]]; then
    exit 0
fi

cat <<'HOTFIX'

## HOTFIX MODE — RELEASING.md "Hotfix fast path" overrides the steps above

This invocation is `/release ... hotfix`: a patch release on the hotfix fast
path. Read RELEASING.md "Hotfix fast path" now; where it differs from the
numbered steps, it wins. In outline:

- **Version**: an explicit X.Y.Z must be a patch bump of the last tag.
- **State file**: write `"mode": "hotfix"` alongside the usual fields, so a
  resumed session (and the `release_blocker` stop guard) follows this path.
- **Step 1a**: `--accept` is passed above; the slate report still prints and
  is shown to the human, the release does not stop on it.
- **Skipped**: Step 1H (Housekeeping phase) with its post-release Step 15.1,
  Step 1c (Claude Code changelog review), and the Step 7 Opus documentation
  review. The release agent writes
  a short changelog and release-notes entry; Step 6's UNRELEASED moves happen
  exactly as in a standard release.
- **Step 10**: review ONLY the hotfix commits: the range the human named, or
  the commits since the last tag the human lists. Findings outside that range
  are filed as plans, not fixed in this release.
- **Step 12**: Step 12.0's deterministic gates plus targeted acceptance tests
  for the handlers the hotfix changed; not the full playbook.
- **Kept unchanged**: the release pull request, the full `Release gate` CI run
  (Step 8c, whole test suite), the Step 8b start-up budget gate, the
  merge freeze, Steps 9 and 11, Step 13 CI verification and merge, tagging and
  publishing (Steps 14-15).
HOTFIX
