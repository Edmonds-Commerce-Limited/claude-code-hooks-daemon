# Callout: A new script is read before it runs

**Plan**: 00672

**Audience**: everyone

**The secret file guard warns when a command runs a shell script that git does not track and whose text names a protected file (issue #1084).** It is a warning and never a refusal, and it names the script and what was found in it.

A tracked script is not read. A new script that could not be judged gives no message, so ordinary runs stay quiet.
