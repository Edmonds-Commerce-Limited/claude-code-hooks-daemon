# Callout: a quoted pattern stays text when the rest of the command is judged piece by piece

**Plan**: 00672

**Audience**: everyone who reads a command's output into an array and then prints a count, as in
`mapfile -t more < <(git diff --name-only main)` followed by
`echo "ok: $(grep -c "^ *(PASS|ok)" <<< "$out")"`

The secret file guard cannot read a command with such an input in full, so it judges each
statement alone. It cut the second line inside the quoted grep pattern, and the command was
refused where a protected file, or a link to one, lies in the working folder (GitHub #1125).
The line is now judged as one statement, and its pattern as text. A file pattern outside
quotes is refused as before, before, behind and inside such a line.
