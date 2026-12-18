## 22:51 · action · — — The go-gating units built, reviewed and handed over

All six units that gate go were built, reviewed and handed to the release seat, on 13 December 2026.

- Default flip (`branches.cleanup_after_merge.mode: act`): merged as 82827351b.
- D2 (the automatic prune spares a gone registration whose HEAD or HEAD-reflog commits no ref holds): merged as 87f09713a. Review took two rounds, because the first fix missed the reflog.
- D1+D3 (merge-and-delete exempts only an open PR at its live tip, under one shared remote budget; gh api delete routes refuse a GH_REPO/GH_HOST prefix): merged as 56177a85f. Review took three rounds; the later rounds made the slow-failure and moved-tip cases deny within the hook deadline.
- Discovery-footprint regression: my own A7 merge (5c77cbeef) added a module-level import to the stop gate, which loaded branch_reject during handler discovery. Fixed by a late import, merged as b8dadc825.
- A7 fixture (it runs each refusal's printed fix lines against a repo with a bare remote): merged as 5eeb10878. The fixture found that every printed vote line lacked the required `--reasons`, fixed with one shared constant.
- A3(b) (local deletes refuse an unmerged agent branch with a remote copy; the sweep names remote agent orphans): handed over at dedd17663. A run after the release merge caught a plain lowercase delete being over-refused for non-agent branches, in a test file the earlier runs did not cover. Fixed and re-approved.

Lesson: a targeted run selected by folder missed `tests/unit/handlers/test_destructive_git.py`, which sits outside `pre_tool_use/`. Select destructive_git tests by keyword across `tests/unit`.

Niggles filed: N985 (one broken reflog spares every gone registration), N986 (command guards read a quoted-heredoc message body as a command), N987 (the agent plain-delete check ignores a `-C` target).

Next: when A3(b) lands, a fresh reviewer re-checks the D1, D2 and D3 paths on the new tip, then I report to the coordinator.
