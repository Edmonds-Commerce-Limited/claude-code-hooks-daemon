# Callout: a star in a shell comment is no longer read as every file of the folder

**Plan**: 00672
**Audience**: client projects

**The secret guard no longer refuses a shell script or a Bash command because a comment in it holds a wildcard, such as a bullet list written with stars or `2 * 3` (issue #1163).** It happened as soon as one protected file lay in the working directory, because the star was read as every file there. A shell expands nothing in a comment.

**Still refused:** a protected name written out in a comment, and a wildcard in text that only looks like a comment, such as a line that starts with `#` inside a quoted string or a heredoc. Comments in Makefiles and CI workflow files are judged as before.
