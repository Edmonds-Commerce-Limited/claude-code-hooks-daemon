# Callout: A row of `eval` words no longer makes a command slow to judge

**Plan**: 00672

**Audience**: everyone

**A command that starts with many `eval` words is judged in a time that grows evenly with its length** (issue #1077). The guards that look for the files a command reads looked into the rest of the text again for each of them.

What such a command is allowed to do has not changed.
