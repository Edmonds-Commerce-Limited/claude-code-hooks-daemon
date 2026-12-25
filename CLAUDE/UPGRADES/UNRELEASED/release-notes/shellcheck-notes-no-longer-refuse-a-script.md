# Callout: notes of shellcheck no longer refuse a script

**Plan**: 00672
**Audience**: client projects

**`lint_on_edit` shows findings of the levels `info` and `style` and no longer refuses the write for them (issue #1081).** Warnings and errors are refused as before, also when a note stands beside them. The level `info` holds SC2086, the unquoted variable. A project that wants such notes refused sets its own command, `command_overrides.Shell.extended: "shellcheck -x -S style {file}"`: with a command of its own every finding of that command refuses.
