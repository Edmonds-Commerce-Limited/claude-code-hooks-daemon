# Callout: an edit that only moves lines can be refused now

**Plan**: 00672

**Audience**: everyone who has the guard for protected files enabled.

An edit of a shell script that only moves or removes lines is no longer let pass when a line that
reads files loses what ran in front of it: a change of the folder, a value it is given, the match
whose parts it uses, or the block it stood in. The same holds for a line that uses the last word or
the status of the command in front, when a check or a print is put in between, and inside a text
that the script hands to a shell. The folder the script changes to need not hold a protected file.

Moves that leave each read what it had are allowed as before: a check or a print that passes a
read, a block that only checks and prints, a plain value that no line behind it needs, plain values
that change places, whole functions in another order, a new indent.

Known gap: when a file read into the script links two names with each other, the guard takes them
for two.

Leave the lines in front of a read in their order and in their block, or put the new line behind it.
