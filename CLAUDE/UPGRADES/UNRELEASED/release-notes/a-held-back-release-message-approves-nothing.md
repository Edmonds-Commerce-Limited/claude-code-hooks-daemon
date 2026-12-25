# Callout: A release message that is held back approves nothing

**Plan**: 00672

**Audience**: operators

**A `/release` line that the message quotes in a nested code block, holds back or hedges is refused (issue #1179).** This is the message a person posts in teamchat to approve a release, and the same goes for a standing grant.

- A code block ends only at the kind of line that opened it, so a command quoted inside a nested block does not count.
- `cannot`, and `dont`, `cant` and the like without the apostrophe, hold a release back as `don't` does.
- A line above the command that says `maybe`, `perhaps`, `might`, `could` or `should we` refuses it. So does one that starts with `if`, `once`, `when`, `unless` or `after` and ends with a colon or a comma, such as "Once CI is green:". Directly above the command such a line refuses it whatever it ends with, as "If CI passes" does.

A command on the first line of the message counts whatever stands below it, as before. The refusal names the line to send.
