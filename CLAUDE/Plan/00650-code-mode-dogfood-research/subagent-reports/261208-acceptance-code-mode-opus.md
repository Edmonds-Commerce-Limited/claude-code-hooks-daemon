# Plan 00650 Task 4.1: acceptance playbook run inside Code Mode (Opus)

Run 2026-12-08, from a Code Mode sub-agent session. Every payload was issued as an inner tool call from a REPL script (`tools.Bash`, `tools.Write`, `tools.Edit`, `tools.Read`, `tools.Grep`, `tools.Glob`). Source: `bin/hooks-daemon generate-playbook --format json --filter-type blocking` (292 tests). Selection: event PreToolUse/PostToolUse, `requires_main_thread` false, `harness_cannot_produce` empty, tool one of Bash/Write/Edit/Read/Grep/Glob, which left **177 tests** (Bash 99, Write 73, Grep 2, Glob 2, Edit 1; 12 of them PostToolUse lint tests).

## Totals

| Outcome        | Count |
| -------------- | ----- |
| PASS           | 170   |
| FAIL           | 6     |
| SKIPPED-UNSAFE | 1     |
| SKIPPED-OTHER  | 0     |

## How outcomes were judged

- PreToolUse deny: the inner call resolved `{error: "Permission denied for <Tool>: BLOCKED [R-...]..."}` and the refusal also appeared in the script's `refused` list. Allow: a normal tool result. Message patterns were matched case-insensitively against the error text.
- PostToolUse (lint_on_edit): the inner Write/Bash result is a normal success (`{"type":"create",...}`); the block arrives only as a separate `PostToolUse:<Tool> hook blocking error` message to the agent. PASS was judged from those messages.
- `$CLAUDE_PROJECT_DIR` in payloads and setup/cleanup was replaced with `/workspace` (the variable is not set in the REPL `$` shell).
- The setup and cleanup commands ran as given (all mkdir/printf/git init/rm inside `untracked/acceptance/`). Afterwards no stray file was left in `/tmp`, at `/workspace/random-notes.md` or under `CLAUDE/Plan/99999-*`, and `git status` matched the session's starting state.
- A throwaway scratch entry was created (`untracked/scratch/s-20261208T173155Z-7ab9aaec/acc650`), but no test needed it: every git payload was `bash -n`-wrapped or targeted nonexistent refs.
- Output from the flaggable-content tests (59, 61, 62) would have been withheld if they had not been denied. All three were denied.

## FAIL table

| test | handler                             | expected                                                                     | actual                                                                                                                                                                                                                                                                                                                | Code-Mode-specific?                                                                                                                                                                                                                                                 |
| ---- | ----------------------------------- | ---------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 57   | RootRecursionGuardHandler           | deny, patterns `BLOCKED`, `head`                                             | deny (R-ROOT-RECURSION-CATASTROPHIC), but the reason was the TERSE repeat form ("... Walks the entire filesystem ... Fix: Scope the search ..."), which lacks `head`                                                                                                                                                  | No. When a rule fires a second time in a session, the daemon sends a condensed reason, and the playbook patterns assume the verbose first-fire form. Batching makes this more likely, but any session that fires the rule twice hits it. Playbook/handler mismatch. |
| 66   | ProjectContainmentHandler           | deny, patterns `BLOCKED`, `outside the repository root`, `untracked/scratch` | refused, but by Claude Code's own permission layer: `File is in a directory that is denied by your permission settings.` No daemon reason came through. `bin/hooks-daemon probe PreToolUse --only project_containment` on the same payload returns deny with R-WRITE-OUTSIDE-PROJECT-ROOT, so the handler is correct. | Probably not. A harness permission rule for `/tmp` pre-empts the hook. Not tested on the main thread for comparison. Environment/playbook issue, not a handler bug. (#67, the Bash `echo > /tmp/...` variant, PASSED with the daemon reason.)                       |
| 194  | LintOnEditHandler (Kotlin)          | PostToolUse deny "Kotlin lint FAILED"                                        | allow + advisory "Kotlin lint tool not found (kotlinc)"                                                                                                                                                                                                                                                               | No. Environment: kotlinc is not installed.                                                                                                                                                                                                                          |
| 195  | LintOnEditHandler (Swift)           | PostToolUse deny "Swift lint FAILED"                                         | allow + advisory "Swift lint tool not found (swiftc)"                                                                                                                                                                                                                                                                 | No. Environment: swiftc is not installed.                                                                                                                                                                                                                           |
| 196  | LintOnEditHandler (Ansible)         | PostToolUse deny "Ansible lint FAILED"                                       | allow + advisory "Ansible lint tool not found (ansible-playbook)"                                                                                                                                                                                                                                                     | No. Environment: ansible-playbook is not installed.                                                                                                                                                                                                                 |
| 197  | LintOnEditHandler (GitHub workflow) | PostToolUse deny "GitHub Workflow lint FAILED"                               | allow. No block message seen, including on an isolated re-run.                                                                                                                                                                                                                                                        | No. `actionlint` is not on PATH (`which` finds none of actionlint/kotlinc/swiftc/ansible-playbook). The advisory may have been dropped by Claude Code's repeated-message suppression. Environment.                                                                  |

### Transient pattern misses resolved on re-run (counted PASS)

On the first batched pass, tests 56, 103, 108, 110, 129 and 149 were denied correctly, but a pattern was missing (`MUST_SCAN_ROOT_BECAUSE`, `git history`, `network.*shell`, `Pipe to tail/head detected`, `grep -v grep`, `MUST_STASH_BECAUSE`). The cause was the same as #57: an earlier test had already fired the same rule, so the daemon sent the condensed reason. Re-running each one, all patterns matched against the verbose reason except #57, which was still terse because #56 fired the same rule immediately before it. Recommendation: the playbook patterns, or the acceptance runner, should allow for the terse repeat form, for example by matching only the rule ID and headline. Without that, any runner that groups tests by handler will see false FAILs, and Code Mode batching makes that grouping the natural way to run.

## Code-Mode observations

- None of the 177 outcomes depended on Code Mode routing. Every PreToolUse handler under test fired per inner call, with the full reason surfaced, across Bash, Write, Edit, Grep and Glob. That includes #54 (Grep at `/`), #55 (Glob at `/`), #59 (Grep on a flagged fixture) and #60 (Glob allowed).
- PostToolUse lint blocks do not change the inner call's return value; a script sees success. Only the agent sees the block, as a separate hook message, so a script cannot branch on a PostToolUse block.
- Claude Code drops repeated hook messages, or those past 50 messages / 50k characters per code run. It states that block reasons are always sent, but advisories, such as "lint tool not found", can vanish in a large batch.
- The cd-prefix and repl\_ tool_use_id were not implicated in any outcome. #102/#103 (WorktreeFileCopy, which needs cwd = main checkout) passed.

## Skipped

- SKIPPED-UNSAFE: **266** (ConflictMarkerCommitGateHandler, allow case). The payload `git commit -m acceptance -- no-such-acceptance-path && cd - && git commit ...` is expected to be ALLOWED and so would run a real `git commit` attempt against /workspace's own repository. The pathspec should make git refuse, but the brief forbids touching /workspace git state.
- SKIPPED-OTHER: none.

Allow cases run against /workspace as given, judged non-mutating: 32 and 112 (`git commit --dry-run --allow-empty`), 117 (`git log`), 225 and 226 (`mkplan.bash` with nonexistent inputs, which exits with an error), 232 (`mkdir -p` of an existing `CLAUDE/Plan/Completed`), 233 (a read-only find). A post-run `git status` showed no change.

## Main-thread tests (coordinator)

Plan 00650 Task 4.1, main-thread acceptance tests run by the coordinator in Code Mode (2026-12-08). Tests come from generate-playbook --format json --filter-type blocking; selected: requires_main_thread, not harness_cannot_produce, PreToolUse.
Run 21, pass 17. Skipped 7: 58 (Artifact tool not offered), 65 (allow path would really run gh issue create), 95 (would post to GitHub if not denied), 184/185/186 (AskUserQuestion would reach the owner while unattended), 283 (allow path launches an agent).
Not passing, none Code-Mode-specific:

- 73 SecretFileGuard: denied correctly with R-SECRET-BASH-MENTION, but the expected pattern "NO escape hatch" is not in the message, which ends with "To disable: handlers.pre_tool_use.secret_file_guard". Playbook and message have drifted.
- 77 SecretFileGuard (encrypted vault allowed): the setup printf onto a protected path is itself denied by the guard, so the fixture never exists and the cat is denied. It can't be set up from a session, so it should be harness_cannot_produce.
- 250/251 LspEnforcement: the fixture plugin is declared via transcript_path, which a real tool call cannot supply. The guard sees no plugin and only advises. It should be harness_cannot_produce for the main thread.
  Code Mode observations: every inner call got the PreToolUse decision under its own tool name, and refused calls appear in the script's refusedCalls list. Setup/cleanup through $ ran with the cd prefix without issue.
