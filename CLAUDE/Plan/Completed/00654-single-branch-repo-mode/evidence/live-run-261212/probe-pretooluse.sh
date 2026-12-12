#!/usr/bin/env bash
# Feeds Bash PreToolUse hook inputs to the FIXTURE daemon (judgement only, nothing executed).
# Usage: probe-pretooluse.sh <output-file> <command>...
set -euo pipefail
out="$1"
shift
project=/workspace/untracked/dummy-client-repo
cd "$project"
for c in "$@"; do
    input=$(jq -nc --arg c "$c" --arg cwd "$project" '{hook_event_name:"PreToolUse",session_id:"live00654-probe-session",transcript_path:"/dev/null",cwd:$cwd,permission_mode:"bypassPermissions",tool_name:"Bash",tool_input:{command:$c,description:"probe"},tool_use_id:"probe"}')
    {
        echo "=== $c"
        rc=0
        printf '%s' "$input" | HOSTNAME=dummy-client-repo timeout 30 .claude/hooks/pre-tool-use || rc=$?
        echo
        echo "exit=$rc"
    } >>"$out" 2>&1
done
