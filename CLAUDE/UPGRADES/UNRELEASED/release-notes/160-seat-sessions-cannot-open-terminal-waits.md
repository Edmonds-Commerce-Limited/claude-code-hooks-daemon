# Callout: a session holding a teamchat seat can no longer open a dialog nobody watches

**Plan**: none (GitHub #843)
**Audience**: operators

While a teamchat seat is connected, `AskUserQuestion` is denied in every `ask_user_question_blocker` mode (a justified `ASKING BECAUSE:` question included), and two new handlers deny `EnterPlanMode`/`ExitPlanMode` (`seat_terminal_wait_guard`, PreToolUse) and every permission prompt (`seat_permission_prompt_guard`, PermissionRequest, after `auto_approve_reads`). Nobody watches a seat's terminal, so such a dialog locked the seat (one sat about three hours). The deny names the route that reaches a human without blocking: `teamchat ask-human` for a coordinator seat, `teamchat say --to-coordinator` for a worker seat, the dispatcher for a sub-agent. A session with no team is untouched, and a probe that gives no answer keeps the denial only for a session that already resolved a seat. Rule `R-SEAT-TERMINAL-WAIT`. Set `enabled: false` on a handler to opt out. MCP elicitation is not covered (its event cannot carry a refusal) and Bash commands that wait on a terminal arrive with #844.
