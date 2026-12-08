## 19:10 · finding · — — Task 4.1 acceptance in Code Mode

Task 4.1: the acceptance playbook was run in a Code Mode session of this repo. 170/177 sub-agent tests and 17/21 main-thread tests pass. Every failure is environmental or playbook drift; none is specific to Code Mode. Report: subagent-reports/261208-acceptance-code-mode-opus.md (main-thread results appended).

Findings (RESEARCH-code-mode.md 3.3):

1. A PostToolUse block (for example lint_on_edit) does not change what the inner call returns to the script; the call looks successful and only the separate hook message carries the block.
2. Claude Code drops repeated hook messages, and any past 50 messages or 50,000 characters in one script run, so advisories can be lost in large batches; block reasons and stops are always sent.
3. Shell .cwd() on a $ call moves the session's primary working directory (already recorded in 3.3).

Niggles filed in Plan 00474: N915-N919.
