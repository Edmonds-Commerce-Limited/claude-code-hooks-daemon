# Claude Code changelog review for daemon v3.80.5

## Range

- FROM 2.1.351 (exclusive, last reviewed_through of v3.80.4), TO 2.1.352 (inclusive).
- Changelog copy: remote-docs/code.claude.com/docs/en/changelog.md, fetched_at 2026-12-18T16:12:20.271851+00:00. It reaches 2.1.352. No gap.
- 2.1.352 is the only entry in range (the 2.1.351 entry is "Bug fixes and reliability improvements" and is FROM, excluded).
- Instruction-loading contract (contracts/claude-code-instructions/FACTS.json): no change in range touches CLAUDE.md discovery, imports, `.claude/rules/`, `paths` scoping, AGENTS.md, `claudeMdExcludes` or what survives `/compact`. No fact id is contradicted or extended.

## Findings

| Version | Quoted change                                                                                                                                                                                                                                                                                                           | Class     | Daemon side                                                                                                                                                   | Action                                                                                                                                         |
| ------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------- |
| 2.1.352 | "Changed `PostToolUse` hooks to see an empty success, with no output, for a command moved this way; `CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1` avoids this but turns off all background tasks" (line 66; context line 65: commands over a minute old move to the background on Bedrock, Vertex, Foundry or telemetry off) | no impact | src/claude_code_hooks_daemon/handlers/post_tool_use/git_hooks_executable_fixer.py:10,76 and budget_exhaustion_detector.py:76 scan Bash `tool_response` output | Both are advisory and fail open, so a backgrounded command gives them no signal. Nothing to change. Worth knowing when a handler seems silent. |
| 2.1.352 | "Fixed built-in tool calls being refused when a `PreToolUse` hook in managed settings returned `updatedInput` with a field the tool doesn't have" (line 136)                                                                                                                                                            | no impact | src/claude_code_hooks_daemon/core/hook_result.py:268,714 (daemon emits `updatedInput`, replacing the tool's whole input)                                      | The fix is in Claude Code. The daemon already emits whole-input replacements.                                                                  |
| 2.1.352 | "Added support in settings files for deny and ask rules on one parameter of an MCP tool, such as `mcp__github__create_pull_request(repo:acme*)`" (line 43)                                                                                                                                                              | no impact | No `mcp__` reference anywhere in src/ (grep, no match)                                                                                                        | The daemon has no MCP permission logic to duplicate.                                                                                           |
| 2.1.352 | "Fixed a subagent refusing to continue after Claude stopped it, because it was told you had rejected its command" (line 119) and "Fixed a stopped teammate still running its queued tool calls" (line 121)                                                                                                              | no impact | src/claude_code_hooks_daemon/core/branch_stop_gate.py:233 (Stop `background_tasks` handling)                                                                  | Behavioural fix only. The payload shape is unchanged.                                                                                          |
| 2.1.352 | "Fixed very long sessions' transcripts growing by gigabytes, and resuming slowly, because every compaction saved another list of all tool calls" (line 105)                                                                                                                                                             | no impact | No daemon reader of the transcript's per-compaction tool-call list was found                                                                                  | None.                                                                                                                                          |

The other 2.1.352 items (code-review, plugin, sandbox, OTEL, VS Code, web, Claude Tag, auth, rendering, Windows) do not touch a daemon-owned surface.

## Counts

- adopt 0
- redundant 0
- conflict 0
- no impact 5

## Proposed ledger titles

None. There is no adopt, redundant or conflict row.
