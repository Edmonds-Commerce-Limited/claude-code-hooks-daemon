#!/usr/bin/env bash
# /release skill - prints the orchestration prompt. The procedure itself lives
# in CLAUDE/development/RELEASING.md and is not restated here.

set -euo pipefail

EXIT_USAGE=2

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
# this script read the file: a plain terminal `/release` never touches it, and
# neither does a resumed release (untracked/release-state.json exists). The
# file authorises only when its event id is the token's, its args equal the
# args given here, and now lies within [sent_ms, valid_until_ms) -- the
# window is written by release-authorise, not restated here. It is moved aside
# once consumed so it can never authorise a second release.
AUTHORISED_BY="terminal"
AUTH_COMMON_DIR=""
if ! AUTH_COMMON_DIR="$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null)"; then
    AUTH_COMMON_DIR=""
fi
if [[ -n "${TEAMCHAT_EVENT}" && -n "${AUTH_COMMON_DIR}" ]]; then
    MAIN_ROOT="$(dirname "${AUTH_COMMON_DIR}")"
    AUTH_FILE="${MAIN_ROOT}/untracked/release-authorisation.json"
    if [[ -f "${AUTH_FILE}" && ! -e "${MAIN_ROOT}/untracked/release-state.json" ]]; then
        AUTH_EVENT=""
        # An unreadable or malformed file simply does not authorise: the
        # script prints nothing and the invocation stays `terminal`.
        if ! AUTH_EVENT="$(python3 -I -c '
import json, sys, time
try:
    with open(sys.argv[1], encoding="utf-8") as handle:
        state = json.load(handle)
    sent = state["sent_ms"]
    until = state["valid_until_ms"]
    for value in (sent, until):
        if not isinstance(value, int) or isinstance(value, bool):
            raise TypeError("a timestamp is not an integer")
    now = int(time.time() * 1000)
    if (
        sent <= now < until
        and state["event_id"] == sys.argv[2]
        and state["args"] == sys.argv[3:]
    ):
        print(state["event_id"])
except (OSError, ValueError, KeyError, TypeError) as exc:
    print("authorisation file ignored: %s" % exc, file=sys.stderr)
' "${AUTH_FILE}" "${TEAMCHAT_EVENT}" ${RELEASE_ARGS[@]+"${RELEASE_ARGS[@]}"})"; then
            AUTH_EVENT=""
        fi
        if [[ -n "${AUTH_EVENT}" ]]; then
            AUTHORISED_BY="teamchat:${AUTH_EVENT}"
            mv -- "${AUTH_FILE}" "${AUTH_FILE%.json}.used.json"
        fi
    fi
fi

SLATE_ACCEPT_FLAG=""
if [[ "${WIP_MODE}" == "accept-wip" || "${RELEASE_MODE}" == "hotfix" ]]; then
    SLATE_ACCEPT_FLAG="--accept"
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
bin/hooks-daemon release-slate-check ${SLATE_ACCEPT_FLAG}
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
