# Callout: a check of a shell script may be repeated further up in its function

**Plan**: 00672

**Audience**: everyone who has the guard for protected files enabled.

An edit of a shell script that repeats a whole check further up in the same function is no longer
refused for the call the check makes. The copy has to be the same line by line, each of its branches
has to end by leaving, and nothing between the two places may change the folder or set a value that
is seen outside the function or used by the check.

**This rule refuses less than the release before.** Known gap, new with it: the guard does not know what the called function does.
