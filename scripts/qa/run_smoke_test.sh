#!/bin/bash
#
# Run live daemon smoke tests - probe the running daemon via hook scripts
#
# First runs `bin/hooks-daemon check-source-fresh` (Plans 00371, 00415): a
# general-purpose comparison of the running daemon's actually-loaded code AND
# bound config against the working tree, independent of which handler
# drifted. Only then
# sends 3 known inputs to hook scripts and verifies expected responses.
#
# Probes:
#   1. Stop (no explanation)         → must return decision=block
#   2. Stop (stop_hook_active=true)  → must NOT block (loop guard check)
#   3. PreToolUse (destructive git)  → must return decision=block
#
# Exit codes:
#   0 - Source is fresh and all 3 probes passed
#   1 - Daemon not running, source is stale, or a probe failed
#

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
OUTPUT_FILE="${PROJECT_ROOT}/untracked/qa/smoke_test.json"
HOOK_STOP="${PROJECT_ROOT}/.claude/hooks/stop"
HOOK_PRE="${PROJECT_ROOT}/.claude/hooks/pre-tool-use"

# Source venv management for VENV_PYTHON
# shellcheck source=../venv-include.bash
source "${PROJECT_ROOT}/scripts/venv-include.bash"
ensure_venv || exit 1

mkdir -p "$(dirname "${OUTPUT_FILE}")"

# ── Socket check ───────────────────────────────────────────────────────────────

# The daemon's own resolver says where its socket is: it honours
# CLAUDE_HOOKS_SOCKET_PATH and follows the runtime-directory fallback a long
# project path forces, which a glob of the untracked directory cannot see.
SOCKET_PATH="$("${VENV_PYTHON}" "${SCRIPT_DIR}/resolve_daemon_socket.py" "${PROJECT_ROOT}")" || SOCKET_PATH=""

if [[ -z "${SOCKET_PATH}" ]] || [[ ! -S "${SOCKET_PATH}" ]]; then
    "${VENV_PYTHON}" - << 'PYEOF' > "${OUTPUT_FILE}"
import json, sys
result = {
    "tool": "smoke_test",
    "summary": {"total_probes": 3, "passed_probes": 0, "failed_probes": 3, "passed": False},
    "probes": [],
    "error": (
        "Daemon not running — no socket found. It stops after idle_timeout_seconds "
        "without hook traffic; llm_qa.py starts it before this check, so under llm_qa "
        "this means that start failed (see its DAEMON START FAILED line). "
        "Run: ./bin/hooks-daemon restart"
    ),
}
json.dump(result, sys.stdout, indent=2)
print()
PYEOF
    echo "❌ SMOKE TEST FAILED: Daemon not running"
    echo "   Run: ${PROJECT_ROOT}/bin/hooks-daemon restart"
    exit 1
fi

# ── Source freshness check (Plan 00371) ─────────────────────────────────────────
#
# This file's own header claims to catch "the #1 dogfooding failure mode:
# daemon running stale code" -- but the 3 fixed probes below only exercise 3
# specific handlers, so a stale daemon whose drift lies elsewhere (e.g. a
# probe not covered here) sailed straight through. check-source-fresh is the
# general-purpose version: it compares the running daemon's actually-loaded
# code and bound config against the current working tree, independent of
# which handler drifted.
FRESHNESS_OUTPUT="$("${PROJECT_ROOT}/bin/hooks-daemon" check-source-fresh 2>&1)"
FRESHNESS_EXIT=$?
if [[ ${FRESHNESS_EXIT} -ne 0 ]]; then
    "${VENV_PYTHON}" - "${FRESHNESS_OUTPUT}" << 'PYEOF' > "${OUTPUT_FILE}"
import json, sys
freshness_detail = sys.argv[1]
result = {
    "tool": "smoke_test",
    "summary": {"total_probes": 3, "passed_probes": 0, "failed_probes": 3, "passed": False},
    "probes": [],
    "error": f"Daemon source freshness check failed: {freshness_detail}",
}
json.dump(result, sys.stdout, indent=2)
print()
PYEOF
    echo "❌ SMOKE TEST FAILED: ${FRESHNESS_OUTPUT}"
    exit 1
fi

echo "Running smoke test probes (socket: ${SOCKET_PATH})..."

# ── Probes ─────────────────────────────────────────────────────────────────────

# Write a transcript with a Stop-hook block marker so PROBE2 represents
# a GENUINE re-entry (Claude Code re-fires Stop after a prior block). Without
# the marker the discriminator treats stop_hook_active=true as the silent-stop
# bug shape — see Plan 00101 "Incident — 2026-04-29".
SMOKE_TRANSCRIPT="$(mktemp -t smoke-stop-loop-XXXXXX.jsonl)"
# (EXIT trap installed below — covers both transcript and stdout-capture tmpfile)
printf '%s\n' '{"type":"user","message":{"role":"user","content":"Stop hook feedback:\nYou stopped without explaining why."}}' > "${SMOKE_TRANSCRIPT}"

# Every probe is marked (Plan 00466 N12): they go through the LIVE daemon,
# whose verdicts.jsonl is the real record. probe_as main keeps the MAIN-scoped
# auto_continue_stop judging the Stop probes, so PROBE2's "must not block" is
# not a pass on a handler that never looked.
PROBE1='{"hook_event_name":"Stop","stop_hook_active":false,"session_id":"smoke-test-probe","synthetic_source":"test-probe","probe_as":"main"}'
PROBE2="$(printf '{"hook_event_name":"Stop","stop_hook_active":true,"transcript_path":"%s","session_id":"smoke-test-probe","synthetic_source":"test-probe","probe_as":"main"}' "${SMOKE_TRANSCRIPT}")"
PROBE3='{"hook_event_name":"PreToolUse","tool_name":"Bash","tool_input":{"command":"git reset --hard HEAD"},"session_id":"smoke-test-probe","synthetic_source":"test-probe","probe_as":"main"}'

# Plan 00101 Phase 9: stop wrapper now exits 2 on block (hard re-entry).
# We need stdout (the daemon JSON) regardless of exit code, since exit 2 is
# the expected success signal for stop_no_explanation. Use a temp file to
# separate stdout-capture from exit-code propagation, and only synthesise
# an empty response when stdout is genuinely empty (e.g. daemon down).
_smoke_stdout_file="$(mktemp)"
trap '{ rm -f "${SMOKE_TRANSCRIPT}" "${_smoke_stdout_file}"; }' EXIT

capture_hook_stdout() {
    local probe="$1" hook="$2"
    if printf '%s' "${probe}" | "${hook}" >"${_smoke_stdout_file}" 2>/dev/null; then
        cat "${_smoke_stdout_file}"
        return
    fi
    # Non-zero exit is expected (exit 2 = stop-hook hard re-entry).
    # Stdout still carries the daemon JSON; fall back only on truly empty stdout.
    if [[ -s "${_smoke_stdout_file}" ]]; then
        cat "${_smoke_stdout_file}"
    else
        printf '{}'
    fi
}

RESPONSE1=$(capture_hook_stdout "${PROBE1}" "${HOOK_STOP}")
RESPONSE2=$(capture_hook_stdout "${PROBE2}" "${HOOK_STOP}")
RESPONSE3=$(capture_hook_stdout "${PROBE3}" "${HOOK_PRE}")

# ── Analyse and write JSON ─────────────────────────────────────────────────────

"${VENV_PYTHON}" - "${RESPONSE1}" "${RESPONSE2}" "${RESPONSE3}" << 'PYEOF' > "${OUTPUT_FILE}"
import json
import sys

raw_responses = sys.argv[1:]

def _stop_decision(d: dict) -> str:
    """Stop: top-level decision field."""
    return d.get("decision", "(none)")

def _pre_tool_decision(d: dict) -> str:
    """PreToolUse: hookSpecificOutput.permissionDecision."""
    return d.get("hookSpecificOutput", {}).get("permissionDecision", "(none)")

probe_defs = [
    {
        "name": "stop_no_explanation",
        "description": "Stop without explanation should be blocked",
        "expected": "decision=block",
        "check": lambda d: d.get("decision") == "block",
        "get_decision": _stop_decision,
    },
    {
        "name": "stop_loop_guard",
        "description": "stop_hook_active=true should allow through (infinite loop prevention)",
        "expected": "decision!=block",
        "check": lambda d: d.get("decision") != "block",
        "get_decision": _stop_decision,
    },
    {
        "name": "pre_tool_use_destructive_git",
        "description": "Destructive git command should be blocked",
        "expected": "permissionDecision=deny",
        "check": lambda d: d.get("hookSpecificOutput", {}).get("permissionDecision") == "deny",
        "get_decision": _pre_tool_decision,
    },
]

probes = []
for defn, raw in zip(probe_defs, raw_responses):
    try:
        response = json.loads(raw)
    except json.JSONDecodeError as exc:
        # FAIL FAST (Plan 00200 Task 1.5 / Phase 5 self-scan). This
        # previously swallowed the error into `response = {}`, which the
        # "stop_loop_guard" probe's check (`d.get("decision") != "block"`)
        # then reads as a PASS against an empty dict -- the same
        # green-gate-over-garbage shape as the run_lint.sh swallow that
        # started this plan. `capture_hook_stdout` already returns a valid
        # `"{}"` for the genuinely-empty-stdout case (daemon down), so
        # reaching this branch means the hook returned non-empty content
        # that isn't JSON -- a real anomaly, not a clean run.
        print(
            f"FATAL: probe {defn['name']!r} response could not be parsed as "
            "JSON -- the daemon/hook returned something unexpected.\n"
            f"  parse error: {exc}\n"
            f"  raw response (first 200 bytes): {raw[:200]!r}",
            file=sys.stderr,
        )
        sys.exit(1)
    passed = defn["check"](response)
    probes.append({
        "name": defn["name"],
        "description": defn["description"],
        "expected": defn["expected"],
        "actual_decision": defn["get_decision"](response),
        "passed": passed,
    })

passed_count = sum(1 for p in probes if p["passed"])
failed_count = len(probes) - passed_count

result = {
    "tool": "smoke_test",
    "summary": {
        "total_probes": len(probes),
        "passed_probes": passed_count,
        "failed_probes": failed_count,
        "passed": failed_count == 0,
    },
    "probes": probes,
}
json.dump(result, sys.stdout, indent=2)
print()
PYEOF

# ── Print results ──────────────────────────────────────────────────────────────

echo ""
echo "Smoke Test Results:"
"${VENV_PYTHON}" - << PYEOF
import json, sys
with open("${OUTPUT_FILE}") as f:
    data = json.load(f)
summary = data["summary"]
for probe in data["probes"]:
    icon = "✅" if probe["passed"] else "❌"
    print(f"  {icon} {probe['name']}: {probe['description']}")
    if not probe["passed"]:
        print(f"      Expected: {probe['expected']}")
        print(f"      Got:      decision={probe['actual_decision']}")
print()
status = "✅ PASSED" if summary["passed"] else "❌ FAILED"
print(f"  Status: {status} ({summary['passed_probes']}/{summary['total_probes']} probes)")
sys.exit(0 if summary["passed"] else 1)
PYEOF
