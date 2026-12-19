# Claude Code changelog review for v3.80.0 (2.1.337 to 2.1.341)

The release host runs Claude Code 2.1.341. The previous review reached 2.1.337 (v3.79.0's `reviewed_through`). The vendored changelog has no 2.1.338 entry, so the range is 2.1.339, 2.1.340 and 2.1.341.

The release seat did this review in its main thread. The branch pool was at its refusal point, which refuses every sub-agent dispatch, so the reviewer agent could not run.

## Classification

| Change                                                                                                       | Version         | Class            | Why                                                                                                                                     |
| ------------------------------------------------------------------------------------------------------------ | --------------- | ---------------- | --------------------------------------------------------------------------------------------------------------------------------------- |
| A warning about what will change for hooks that edit tool input after auto mode's built-in safety check ends | 2.1.339         | conflict (watch) | `bash_safe_mode` returns `updatedInput`. Once the check ends, an edited input may be judged differently in auto mode. Recorded as N963. |
| `CLAUDE.md` imports followed by a comma or period now load                                                   | 2.1.339         | no impact        | The daemon's generated docs write each import on its own line.                                                                          |
| Stop hooks no longer get an earlier turn's reply in `last_assistant_message`                                 | 2.1.339         | redundant        | The Stop handlers already read the transcript where the field can be stale. The fix only makes the field more reliable.                 |
| Auto mode no longer refuses actions that a hook changed                                                      | 2.1.340         | no impact        | This is a Claude Code fix, and no daemon code works around it.                                                                          |
| Code Mode no longer closes prompts early or stops on reads and edits over 20 s                               | 2.1.340         | no impact        | This is a Claude Code fix, and no daemon code works around it.                                                                          |
| Skills, commands and agents with frontmatter over 64 KB don't load                                           | 2.1.340         | no impact        | The daemon's skills and agents have frontmatter far under that size.                                                                    |
| SessionStart hook output reaches Claude after an earlier message is edited (desktop)                         | 2.1.340         | no impact        | This is a Claude Code fix, and no daemon code works around it.                                                                          |
| HTTP hooks behind a proxy, Windows paths and backslashes, and the self-hosted runner                         | 2.1.339–2.1.341 | no impact        | The daemon uses command hooks on Linux.                                                                                                 |
| Code Mode gains Remote Control, `/background` and `/fork`                                                    | 2.1.339         | no impact        | These are new features, and no daemon code depends on them.                                                                             |

**Counts:** 1 conflict (watch), 1 redundant, 7 no impact, 0 adopt.

## Instruction loading

Yes, there is an instruction-loading change. The memory page now words the size warning as a per-file limit (40,000 characters with a 200K context window), plus a combined limit. Fact G4-02 in `contracts/claude-code-instructions/FACTS.json` was re-anchored to the new text.

`META.json` was refreshed:

- `last_audited_claude_code_version` is 2.1.341;
- `fetch_date` is 2026-12-11;
- `docs_bytes` and `docs_sha256` are the new capture's.

The 40,000-character figure is not yet a fact of its own. It is recorded as N963's companion note for the next contract pass.
