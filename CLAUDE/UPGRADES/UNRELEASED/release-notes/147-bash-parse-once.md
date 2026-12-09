# Callout: Bash commands are parsed once per hook call

**Plan**: 00652
**Audience**: operators

The guards that judge a Bash command now share one parse of it per hook call instead of each re-parsing the same
text: the daemon's CPU time for a typical Bash PreToolUse dropped from about 14 ms to 8 ms. Nothing is kept between
hook calls, and every verdict is unchanged.
