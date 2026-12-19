# Callout: Code Mode REPL scripts are judged for protected paths

**Plan**: none (GitHub #913)
**Audience**: operators

In Code Mode, the REPL's own file API reads a file with no `Read` event, so `secret_file_guard` and `quarantine_artefact_read_guard` never saw those reads. Both guards now judge the script itself, on `PreToolUse:REPL`, before it runs:

- `secret_file_guard` denies a script that names a protected path literally, under R-SECRET-READ, the rule a `Read` of that path gets. The deny names the matched word and its line.
- `quarantine_artefact_read_guard` (where enabled) denies a main-thread script that names a DETAIL artefact literally. A subagent's script is not judged by its text, because the quarantine subagent writes its own artefact from one.

A path the script builds at run time is not in its text and is not judged. With `CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1` set, `secret_file_hygiene_checker` says so at the start of every new session.

The script's own `Bash`, `Read`, `Write` and `Edit` calls are judged as before.
