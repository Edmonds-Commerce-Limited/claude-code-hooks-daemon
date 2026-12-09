## 09:00 · decision · — — Owner: no nested CLI; non-Code-Mode teammate seat; acceptance in both modes; bug reporter logs Code Mode

Owner direction, 2026-12-09 08:57Z, hooks-daemon questions room, from joseph (verified human):

"no nested CLI, what you need is a team mate instance that is running on non code mode. We will need to support both for now, which means acceptance has to run in both scenarios. If code mode is good then keeping you as primary on it makes sense, but you need a team mate running in "non code mode" which can do acceptance and can triage issues reported by non code mode sessions. You need to update your bug reporter so that code mode or not is clearly logged along with the other things"

Consequences for this plan:

- The nested-CLI fault-injection route for Task 4.2 is dropped, and the credential request to lts-ops is withdrawn.
- Both modes are supported for now: acceptance must run in Code Mode (Task 4.1, done) AND in non-Code-Mode.
- The coordinator seat stays in Code Mode. A teammate seat runs non-Code-Mode, for acceptance and for triaging non-Code-Mode reports. Because .claude/ccy/ccy.env defaults Code Mode on with ${CLAUDE_CODE_EXPERIMENTAL_CODE_MODE:-1}, that seat needs CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=0 in its host launch environment. lts-ops has been asked to launch it.
- The bug reporter must record whether the reporting session is in Code Mode.
