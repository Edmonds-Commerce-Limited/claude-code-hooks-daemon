## 18:07 · decision · — — Research landed; onFailure scope and REPL for agents decided

Research landed (commit 6cc2781a8, [RESEARCH-code-mode.md](../../RESEARCH-code-mode.md)). The research agent left three questions; the coordinator settled the two that are engineering calls and left the preference to the owner.

- **`onFailure: "block"` scope (Task 2.1):** both PreToolUse and PermissionRequest. Both are decision hooks, and a guard daemon fails closed; a PermissionRequest that errors and lets the call through is the same regression as a PreToolUse one. Recovery when the forwarder cannot start at all: the human runs `! bin/hooks-daemon repair`. Task 1.2 must confirm a `!` command bypasses tool hooks in Code Mode before this is relied on.
- **`REPL` for agents with `tools:` lists (Task 3.2):** add it. The owner's goal is to dogfood Code Mode, and an agent without `REPL` never runs in it. Read-only reviewers with deliberately narrow tool lists are judged one by one in the PR.
- **Where the env var lives (Task 3.1):** the owner's preference, asked when Phase 3 starts. It is not needed before then.

Ordering: the owner asked that building waits until v3.77.1 ships. This plan's research and planning PR can merge before that; Phase 1.2 onwards starts after the release.
