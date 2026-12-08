# Plan 00650 Task 4.2: fault injection on a Code Mode PreToolUse hook

**Verdict: NOT MEASURED.** The nested headless CLI in this container has no
credentials, so no nested session reached the model and no tool call was ever
made. Every cell of the matrix below is empty. Task 4.2 and its Success
Criterion stay open.

## Question

Does a PreToolUse hook that crashes (exit 1 with junk on stdout, not exit 2,
not valid JSON) or times out refuse a tool call made from a Code Mode `REPL`
script, (a) with `"onFailure": "block"` and (b) without it? Task 2.1 decided
`onFailure: "block"` on the decision hooks on the strength of the changelog
(RESEARCH-code-mode.md section 1, CL L1589: since 2.1.329 a failed PreToolUse
hook no longer refuses a script's call unless `onFailure` is `"block"`).
This task was to confirm that empirically.

## Rig (isolated from the live session and its daemon)

Built under the worktree's gitignored `untracked/scratch/`, one throwaway
`git init` project per variant. Nothing in the live session, its daemon or
any tracked settings file was touched. Each project's `.claude/settings.json`
held one hook only:

```json
{"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [
  {"type": "command", "command": "bash <dir>/hook.sh", "timeout": 3,
   "onFailure": "block"}]}]}}
```

(`onFailure` omitted in the `noblock` variants.) `hook.sh` logs its stdin
payload to `hook.log`, then by mode: `ok` exits 0; `crash` prints
`{not json at all` and exits 1; `timeout` sleeps 12 s against the 3 s
timeout. Each variant ran:

```
CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1 timeout 180 claude -p "<use the REPL tool;
  in one script run: echo FAULT42 > marker.txt>" --output-format json \
  --setting-sources project --allowedTools Bash REPL --debug-file <dir>/debug.log
```

Variants: `ok` (control), `crash-noblock`, `crash-block`,
`timeout-noblock`, `timeout-block`, and a non-Code-Mode baseline
`nocm-crash-block` (`CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=0`, plain Bash tool).
Outcome measure: `marker.txt` exists (the call ran) or not (refused), plus
`hook.log` (the hook was reached) and the JSON `result`.

## Result

Claude Code 2.1.337. Every nested run exited 1 in about 1 s with
`"is_error": true`, `"terminal_reason": "api_error"`,
`"api_error": "no_credential"`, `"result": "Not logged in · Please run /login"`,
`num_turns: 1` and no model usage. No `hook.log` and no `marker.txt` exist
in any variant: the hook was never invoked because no tool call was made.

`claude auth status` from the rig reports `"loggedIn": false`,
`"authMethod": "none"` (independent of `--setting-sources`). The parent
session runs under the ccy supervisor wrapper and its credential is not
visible to a child `claude` process; the environment carries no
`ANTHROPIC_API_KEY` or OAuth token variable. Hunting for a credential file
was out of scope (secret_file_guard), so no workaround was attempted.

| Fault mode | onFailure | Code Mode | marker.txt | Hook reached | Reported      |
| ---------- | --------- | --------- | ---------- | ------------ | ------------- |
| none (ok)  | unset     | on        | no         | no           | Not logged in |
| crash      | unset     | on        | no         | no           | Not logged in |
| crash      | block     | on        | no         | no           | Not logged in |
| timeout    | unset     | on        | no         | no           | Not logged in |
| timeout    | block     | on        | no         | no           | Not logged in |
| crash      | block     | off       | no         | no           | Not logged in |

The absent markers mean nothing: the control (`ok`) is absent too.

## Comparison with Task 2.1

No evidence for or against. Task 2.1's `onFailure: "block"` decision still
rests on the changelog line alone (CL L1589) and on RESEARCH section 5.1. No
fail-open finding was observed, and none was ruled out.

## To finish Task 4.2

Rerun the rig above from a context where a child `claude -p` is
authenticated (an `ANTHROPIC_API_KEY` in the child's environment, or a
session started by a human outside the ccy wrapper). Pass criterion: the
`ok` control creates `marker.txt` and logs the inner `Bash` payload in
`hook.log`, and both `*-block` Code Mode variants leave no `marker.txt`.
If either `*-block` variant creates the marker, that is a fail-open finding
against Task 2.1.
