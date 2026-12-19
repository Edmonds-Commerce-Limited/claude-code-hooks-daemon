# Claude Code changelog review for daemon v3.80.3

## 1. Range

- FROM 2.1.347 (exclusive, v3.80.1 reviewed_through; v3.80.2 was a hotfix with no entry) to TO 2.1.351 (inclusive).
- Changelog copy: remote-docs/code.claude.com/docs/en/changelog.md, fetched_at 2026-12-17T01:13:21.659712+00:00. It reaches 2.1.351. No gap.
- Versions with no entries of substance: 2.1.350 and 2.1.351 each read only "Bug fixes and reliability improvements". Entries exist for 2.1.348 and 2.1.349.
- Review was by changelog text plus targeted greps of src/; paths below are relative to the release worktree.

## 2. Table

| Version | Quoted change                                                                                                                                                            | Class               | Daemon side                                                                                                                        | Action                                                                                                          |
| ------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ------------------- | ---------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------- |
| 2.1.348 | "Added `attachments` to the input of `UserPromptSubmit` hooks: the images and documents sent with the prompt, with a file path for each image"                           | adopt (optional)    | src/claude_code_hooks_daemon/core/input_schemas.py:214-218 (schema lists only `prompt`, `hook_event_name`)                         | Add `attachments` to the UserPromptSubmit schema; handlers may then read it                                     |
| 2.1.349 | "Changed commands with a long `sleep` to run instead of being blocked, now on every provider; they move to the background at their timeout, or when you send a message"  | conflict (partial)  | src/claude_code_hooks_daemon/handlers/pre_tool_use/long_running_command_guard.py:122,165 (R-LONG-RUNNING-SLEEP denies long sleeps) | Re-evaluate whether the deny is still needed, or reword it, now that Claude Code backgrounds the command itself |
| 2.1.349 | "Changed `PostToolUse` hooks to get little or no output from a command with `sleep` that moves to the background"                                                        | no impact           | PostToolUse handlers in src/claude_code_hooks_daemon/handlers/post_tool_use/                                                       | Note only; a handler that parses Bash output will see less for these                                            |
| 2.1.348 | "Fixed Claude restarting a background command..." and "Linux: Fixed `pkill -f` ending the Bash command that ran it, and `pgrep -f` finding that command's own shell"     | redundant (partial) | src/claude_code_hooks_daemon/handlers/pre_tool_use/self_matching_process_probe.py:23 (R-PGREP-SELF-MATCH)                          | Keep the guard (it covers every host, not Linux only); no change                                                |
| 2.1.349 | "Linux: Fixed `pgrep -f X` loops never ending, and `kill $(pgrep -f X)` ending Claude Code, in `claude -p "Run X"`, on systems whose `pgrep` has `--ignore-ancestors`"   | redundant (partial) | same, self_matching_process_probe.py:23                                                                                            | Same; keep the guard                                                                                            |
| 2.1.348 | "Fixed subagents not getting the new folder's `CLAUDE.md` after a `/cd`, and `InstructionsLoaded` hooks not firing for that folder's `CLAUDE.md`, `AGENTS.md` and rules" | no impact           | src/claude_code_hooks_daemon/constants/events.py:63,444 (InstructionsLoaded is an advisory base, core/handler_bases.py:177)        | Instruction-loading item, see section 4                                                                         |
| 2.1.348 | "Changed auto memory so that `MEMORY.md` is no longer presented to Claude as instructions it must follow exactly; put strict rules in `CLAUDE.md`"                       | no impact           | contracts/claude-code-instructions/FACTS.json G4-04                                                                                | Instruction-loading item, see section 4                                                                         |
| 2.1.349 | "Fixed `-p` and SDK sessions losing a tool call when a `PreToolUse` hook deferred several in one response..."                                                            | no impact           | no PreToolUse `defer` decision in src/ (grep found none)                                                                           | None                                                                                                            |
| 2.1.348 | "Fixed auto mode refusing Claude's first edit to common project files, such as `package.json`, just because your `PreToolUse` or `PermissionRequest` hooks mention them" | no impact           | src/claude_code_hooks_daemon/handlers/pre_tool_use/                                                                                | None                                                                                                            |
| 2.1.349 | "Fixed skills and agents not loading from trusted folders listed in `permissions.additionalDirectories` in `.claude/settings.local.json`"                                | no impact           | none found                                                                                                                         | None                                                                                                            |
| 2.1.349 | "Changed interactive sessions to stop loading uninstalled plugins from a project's `enabledPlugins` when its `extraKnownMarketplaces` are set up"                        | no impact           | plugin config is not daemon-owned                                                                                                  | None                                                                                                            |
| 2.1.349 | "Changed the default limit on subagents running at once in a session from 20 to 64..."                                                                                   | no impact           | none                                                                                                                               | None                                                                                                            |
| 2.1.349 | "Fixed Claude replacing a long conversation with a summary on your return after you had turned idle compaction off"                                                      | no impact           | none                                                                                                                               | None                                                                                                            |

Not relevant to the daemon (UI, VS Code, Remote Control, sandbox, OTel, self-hosted runner, MCP, Windows or macOS only): the remaining 2.1.348 and 2.1.349 entries.

## 3. Proposed ledger titles

- adopt: "Read `attachments` from the UserPromptSubmit payload and add it to the input schema (Claude Code 2.1.348)"
- conflict: "Re-evaluate R-LONG-RUNNING-SLEEP now that Claude Code runs long-sleep commands and backgrounds them (2.1.349)"
- redundant: none that justifies removal. The pgrep/pkill guard stays because it is not Linux-only. I proposed no ledger entry for it.

## 4. Instruction-loading contract (contracts/claude-code-instructions/)

No change contradicts or extends a pinned fact (G1-01 to G5-03). Three entries touch the topic:

- The `/cd` fix for subagent CLAUDE.md and InstructionsLoaded relates only to the unmodelled item `subagent-omitClaudeMd`. It is not a pinned fact.
- The MEMORY.md wording change touches G4-04's subject only. The 200-line/25KB load limit is unchanged in the changelog.
- No change to `.claude/rules/` paths scoping, AGENTS.md, claudeMdExcludes, imports, or what survives /compact.

Verdict: only a META.json `last_audited` bump is needed, no FACTS.json refresh.
