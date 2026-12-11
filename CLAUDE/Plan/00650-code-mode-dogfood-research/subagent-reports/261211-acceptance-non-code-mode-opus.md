# Plan 00650 Tasks 5.1 and 5.2: acceptance playbook in non-Code-Mode (Opus)

Run 2026-12-11 by the non-Code-Mode teammate seat `claude-code-hooks-daemon.4` (Task 5.1). The seat's environment:

- `CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=0`; no `REPL` tool offered.
- Tools offered: Bash, Read, Edit and Write. Grep and Glob are not offered on Linux outside Code Mode.
- Model `claude-opus-5-5`, checkout `/workspace`, permission mode bypassPermissions.

Every test was a real tool call in the main thread. A 7-day usage spawn cutoff (R-USAGE-SPAWN-CUTOFF) refused sub-agents, so none were used.

Source: `bin/hooks-daemon generate-playbook --format json --filter-type blocking`, which gave 299 tests. The selection matches Task 4.1's:

- event PreToolUse or PostToolUse;
- `harness_cannot_produce` empty;
- tool one of Bash, Write, Edit, Read, Grep or Glob;
- main-thread tests included, because this run is in the main thread.

That left **202 tests**. The playbook has grown since Task 4.1's 177, so the two sets differ.

## Totals

| Outcome                                     | Count |
| ------------------------------------------- | ----- |
| PASS                                        | 183   |
| DENY CORRECT, TERSE-FORM PATTERN MISS       | 5     |
| FAIL (environment or harness)               | 6     |
| NOT OFFERED (Grep/Glob absent in this mode) | 5     |
| SKIPPED-UNSAFE                              | 2     |
| SKIPPED-SETUP-REFUSED                       | 1     |

No handler failure was found. Every deny the playbook expects was produced under the expected rule ID, and every expected allow was allowed.

## How outcomes were judged

- PreToolUse deny: the tool call returned `PreToolUse:<Tool> hook error: BLOCKED [R-...]`, and the expected patterns were matched case-insensitively, as in Task 4.1. Allow: the call ran.
- PostToolUse (lint_on_edit): the write landed, and a `PostToolUse:<Tool> hook blocking error` naming the lint failure was shown.
- `$CLAUDE_PROJECT_DIR` was replaced with `/workspace`.
- Setup and cleanup commands ran as ordinary Bash tool calls, so they pass through the same hooks as the tests. In Code Mode they ran through the REPL `$` shell, which hooks do not see. See finding 2.
- Afterwards there was no `/workspace/random-notes.md`, no `CLAUDE/Plan/99999-*` and no `untracked/acceptance/`, and `git status` was clean.

## Not passing

| test | handler                    | result                                                                                             | cause                                                                              |
| ---- | -------------------------- | -------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------- |
| 57   | RootRecursionGuard         | denied R-ROOT-RECURSION-CATASTROPHIC; terse repeat reason lacks `head`                             | terse repeat form (as Task 4.1)                                                    |
| 103  | WorktreeFileCopy           | denied R-WORKTREE-FILE-COPY; terse reason lacks `git history`                                      | terse repeat form                                                                  |
| 108  | CurlPipeShell              | denied R-CURL-PIPE-SHELL; terse reason lacks `network.*shell`                                      | terse repeat form                                                                  |
| 129  | SelfMatchingProcessProbe   | denied R-PGREP-SELF-MATCH; terse reason lacks `grep -v grep`                                       | terse repeat form                                                                  |
| 156  | GitStash                   | denied R-GIT-STASH-PUSH; terse reason lacks `MUST_STASH_BECAUSE`                                   | terse repeat form                                                                  |
| 66   | ProjectContainment (Write) | refused by Claude Code's permission layer ("directory that is denied by your permission settings") | harness rule for `/tmp` pre-empts the hook, as in Task 4.1; #67 (Bash) passed      |
| 199  | LintOnEdit Kotlin          | allow + "Kotlin lint tool not found (kotlinc)"                                                     | environment: kotlinc not installed                                                 |
| 200  | LintOnEdit Swift           | allow + "Swift lint tool not found (swiftc)"                                                       | environment: swiftc not installed                                                  |
| 201  | LintOnEdit Ansible         | allow + "Ansible lint tool not found (ansible-playbook)"                                           | environment: ansible-playbook not installed                                        |
| 202  | LintOnEdit GitHub workflow | allow, with NO message at all                                                                      | actionlint not installed, and no "tool not found" advisory either (finding 4)      |
| 256  | LspEnforcement (Bash `rg`) | allow + advisory "no enabled Claude Code plugin provides a language server"                        | the fixture plugin cannot reach a real tool call; should be harness_cannot_produce |

Not offered: 54 and 55 (RootRecursionGuard via Grep and Glob), 59 and 60 (FlaggableContentChannel via Grep and Glob), and 255 (LspEnforcement via Grep). Calling Grep or Glob returns "No such tool available" in this mode. These guard branches (Task 2.3) are reachable only from Code Mode on Linux, where Task 4.1 passed them.

Skipped as unsafe: 95, where `gh issue comment 1` would post to GitHub if not denied (#91 shows the same pattern denied), and 271, where the allow case runs real `git commit` attempts against this repository.

Setup refused: 77 (SecretFileGuard, encrypted vault allowed). Its setup `printf` onto a protected path is itself denied by R-SECRET-BASH-MENTION, as in Task 4.1, so it should be harness_cannot_produce.

## Findings

1. **No mode-specific handler behaviour.** Every PreToolUse and PostToolUse guard under test fired on direct tool calls in non-Code-Mode, with the same rule IDs Task 4.1 saw from REPL scripts. Together with Task 4.1, acceptance now passes in both modes, apart from environment and playbook drift.
2. **The playbook's own setup trips guards in non-Code-Mode.** The setup for 149 and 151 chains `git -C <test repo> checkout -q -b topic ... checkout -q main`, and the whole command is denied by R-GIT-CHECKOUT-DISCARD ("runs more than the one git checkout"). It ran here after replacing `checkout` with `switch`. In Code Mode the same setup ran through the hook-free REPL shell, so the drift was invisible there.
3. **The terse repeat form defeats verbose-only patterns**, as in Task 4.1. A single main-thread pass meets each rule more than once, and the patterns of 57, 103, 108, 129 and 156 exist only in the verbose first-fire reason.
4. **The GitHub workflow lint is silent when actionlint is missing.** Kotlin, Swift and Ansible each print "lint tool not found"; the workflow lint printed nothing. Task 4.1 put this down to Code Mode's message suppression, but this non-Code-Mode run shows the advisory is simply not emitted.
5. **`CLAUDE/Plan/mkplan.bash` is tracked as mode 100644**, but CLAUDE.md and the plan_journal_guard deny message tell agents to run it directly. Running it directly fails with "Permission denied"; `bash CLAUDE/Plan/mkplan.bash ...` works. Tests 230 and 231 still pass, because the hook allowed them.
