# Callout: a check may be added beside lines that stay

**Plan**: 00672

**Audience**: everyone who has the guard for protected files enabled.

An edit of a shell script that adds a check beside lines the script already holds is no longer
refused for those lines when the check is an `if` block, or calls a function of the script that only
prints. A line that reads, sets a value or starts another program is judged as before, and so is a
block that is put around a line the script already holds.

Newly refused beside such lines: a check that leaves a function or a loop which changes the folder,
and a check that goes on in the next line, when that line was in the script already.
