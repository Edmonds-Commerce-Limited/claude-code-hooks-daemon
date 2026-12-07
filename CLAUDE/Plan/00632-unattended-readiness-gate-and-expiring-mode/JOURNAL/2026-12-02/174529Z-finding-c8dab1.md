## 17:45 · finding · — — Typed slash command not counted as human presence

Defect fixed out of band on branch `fix-human-presence-slash-command`: `utils/human_presence` (N274, the presence proof behind R-ASK-USER-QUESTION-UNJUSTIFIED) treated a human-typed slash command as machine traffic, because the record carries `<command-name>`/`<command-message>`, both in `skill_scan.constants.EXCLUDE_CONTENT_MARKERS`. Observed live: a human typed `/release` and the AskUserQuestion gate then reported no human prompt in the window.

Record shapes established from a real transcript (shapes only): the typed command is a `user` record with string content made only of `<command-message>`/`<command-name>`\[/`<command-args>`\] elements, `origin.kind: human`, no `isMeta`, no tool linkage. The expanded skill body follows as a separate `isMeta` array record. Local commands (`/compact`, `/exit`, `/goal`) carry `rowSource: local` and NO origin, and supervisor-typed ones land in that shape, so they stay rejected. A Skill-tool start is recorded `isMeta` with `sourceToolUseID`.

Rule now: the tag exemption applies only to content that is exclusively those elements with exactly one `<command-name>`, an explicit human origin, no `sourceToolUseID`/`sourceToolAssistantUUID`/`toolUseResult`, and a tag payload free of every other marker. Prose quoting the tags still fails. Only caller of `human_prompt_within` is `ask_user_question_blocker`; `session_modes.is_genuine_human_prompt` classifies UserPromptSubmit text (no tags) and is untouched.

Residual: a supervisor that types a bare slash command with no `🤖 [ccy-supervisor` marker in its args, and gets `origin.kind: human`, would read as a human. The 1 MB tail limit is unchanged (fail-closed).
