# Callout: A quote in a shell comment opens no string

**Plan**: 00672

**Audience**: client projects

**An apostrophe in a shell comment no longer changes how the secret file guard reads the lines after it (issue #842).** After a comment such as `# the case's own stage`, a harmless string with `[^,]*` in it was refused, and a `cat [^,]*` was let through. The same goes for a double quote, a backtick and an open bracket in a comment, in a script and in a Bash command.

**A value written as `$'...'` is read like one in plain quotes.** A pattern in it is text while the script only prints or compares the value. An escaped quote inside does not end the string.

A protected name written out in a comment is refused as before.
