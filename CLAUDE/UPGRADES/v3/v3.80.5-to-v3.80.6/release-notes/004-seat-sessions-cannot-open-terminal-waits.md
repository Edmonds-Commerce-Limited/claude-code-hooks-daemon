# Callout: a session holding a teamchat seat can no longer open a dialog nobody watches

**Plan**: none (GitHub #843)
**Audience**: operators

This is ON by default after upgrading. It acts only while a teamchat seat is connected; a session with no team behaves exactly as before. Nobody watches a seat's terminal, so a dialog there locked the seat (one sat about three hours). While a seat is connected the daemon now denies:

- `AskUserQuestion`, in every `ask_user_question_blocker` mode, a justified `ASKING BECAUSE:` question included (rule `R-SEAT-ASK-QUESTION`).
- `EnterPlanMode` (rule `R-SEAT-PLAN-MODE`, new handler `seat_terminal_wait_guard`). `ExitPlanMode` stays allowed so a seat already in plan mode can leave it.
- Every permission prompt (rule `R-SEAT-PERMISSION-PROMPT`, new handler `seat_permission_prompt_guard`, PermissionRequest, after `auto_approve_reads`).

Each deny names the route that reaches a human without blocking: `teamchat ask-human` for a coordinator seat, `teamchat say --to-coordinator` for a worker seat, the dispatcher for a sub-agent. A seat whose role cannot be read is told both routes. If the seat probe gives no answer, the denial is kept only for a session that already resolved a seat.

To opt out, add whichever of these you want to `.claude/hooks-daemon.yaml`. Each switch is independent:

```yaml
handlers:
  pre_tool_use:
    ask_user_question_blocker:
      options:
        deny_while_seat_connected: false   # AskUserQuestion keeps its mode's normal rules
    seat_terminal_wait_guard:
      enabled: false                       # EnterPlanMode allowed for a seat
  permission_request:
    seat_permission_prompt_guard:
      enabled: false                       # permission prompts reach the terminal for a seat
```

Out of scope: MCP elicitation (its event cannot carry a refusal), and Bash commands that wait on a terminal, which arrive with #844.
