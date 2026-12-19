# Callout: Code Mode REPL scripts are judged for protected paths

**Plan**: none (GitHub #913)
**Audience**: operators

In Code Mode, the REPL's own file API reads a file with no `Read` event, so `secret_file_guard` and `quarantine_artefact_read_guard` never saw those reads. Both guards now judge the script itself, on `PreToolUse:REPL`, before it runs:

- `secret_file_guard` denies a script that names a protected path literally, under R-SECRET-READ, the rule a `Read` of that path gets. String escapes are decoded first. The deny names the matched word and its line.
- `quarantine_artefact_read_guard` (where enabled) denies a script whose read call (`file(...)`, `readFileSync(...)`) names a DETAIL artefact, in any context. `write()`/`edit()` stay allowed, so the quarantine subagent still writes its own artefact. A main-thread script naming one anywhere is denied too.

The script's own Bash calls (the `$` tag) and `tools.*(...)` calls are left out of that scan: each fires its own PreToolUse and is judged there as before, so running `hooks-daemon secret-meta <path>` from a script works as it does in Bash.

A path computed at run time (variables, function results) is not in the script's text and is not judged. With `CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1` set, `secret_file_hygiene_checker` says so at the start of every new session.
