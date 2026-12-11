# Callout: human_approval_check is disabled by default; coordinator notes point at the skill

**Plan**: 00000
**Audience**: operators

Non-plan work: an owner request relayed by the lts-ops coordinator. Ships in v3.80.0.

`human_approval_check` (R-HUMAN-APPROVAL-MISSING) now ships disabled: a coordinator seat is no longer asked for a cited human approval before a push, delete, world-writable chmod or merge into main, so an unattended coordinator is not human-gated. It stays off pending the owner's review of coordinator-level behaviours; its behaviour is otherwise unchanged. A project that wants it back sets `handlers.pre_tool_use.human_approval_check.enabled: true`.

The SessionStart notes for a coordinator seat (`coordinator_conduct`: "COORDINATOR CONDUCT" and "COORDINATOR RETURN", and `coordinator_board`: "COORDINATOR BOARD") no longer restate any rule. Each is now a one-line pointer at the `teamchat:coordinator` skill, which is the single source of truth for coordinator conduct. The handlers stay on and gate on the same seats; no new gating was added.
