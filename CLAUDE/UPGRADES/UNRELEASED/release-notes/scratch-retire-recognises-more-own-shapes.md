# Callout: `scratch retire` and the sweep stop counting finished background commands as users (GitHub #1017)

**Plan**: none (GitHub #1017)
**Audience**: operators

A command run with `run_in_background` is recorded by the background tracker. With no pid to watch, its record held every scratch entry it named for `scratch.background_record_max_age_hours` (24 hours by default), long after it ended, so `scratch retire` refused a finished clone as "in use [LIVE]". Two changes:

- **A finished task stops holding.** Claude Code ends each background task's output file with `[exited with code N]`. A record whose task file shows that marker as its last line now holds nothing. This reads Claude Code's task-output layout, which is undocumented. Any doubt keeps the 24-hour hold, so a layout change only brings back the old behaviour: a missing, unreadable, unparsable or ambiguous file, a record without its session or task id, or a last line that is not the marker. A process still running, holding a file open, or working inside the entry holds it whatever the marker says. `scratch.finished_quiet_seconds` is unchanged and stays unset by default.
- **The retire knows more shapes of its own command.** A retire's own background record no longer holds the entry it retires when it is written with a quoted wrapper path, a quoted `NAME=value` before it, a global option before `scratch` (`--project-root <dir>`), a subshell `( … )` or a brace group `{ …; }`. Its other words are still read: an option value, an assignment, a redirection, or a `$(…)` substitution that points into an entry still holds that entry.
