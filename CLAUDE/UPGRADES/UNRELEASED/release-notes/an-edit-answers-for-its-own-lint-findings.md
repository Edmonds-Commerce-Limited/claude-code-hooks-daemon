# Callout: an edit is denied only for the lint findings it brings in

**Plan**: 00672
**Audience**: everyone

**`lint_on_edit` no longer denies an `Edit` for `shellcheck` or `ruff` findings that were in the file before it** (issue #1095). Until now an edit of one line of a long script was denied with every finding the script already had.

The text before the edit is linted too. A finding is old when the same rule said the same about an equal line there, wherever that line stands now. If all are old the edit is allowed and they are listed as an advisory. Otherwise the denial names the new ones first.

A file that does not parse is still denied. So is one with a finding that shows only when the linter reads the file where it lies, for example because of a settings file beside it: the text before the edit cannot be checked for that. So is a finding in a file made with `Write` or by a command, or found by any other linter, and one from a `command_overrides` command that sets its own output format.
