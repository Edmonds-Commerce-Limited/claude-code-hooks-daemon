# Callout: a listing handed to a command is judged

**Plan**: 00672

**Audience**: everyone who has the guard for protected files enabled.

The guard for protected files also judges the names a listing hands to a command, where it can tell
which names these are, as it judges a file pattern in the same place. So such a command is now
refused in a folder that holds a protected file; name the files you want instead. A listing that is
only printed, counted or kept as text is not affected.
