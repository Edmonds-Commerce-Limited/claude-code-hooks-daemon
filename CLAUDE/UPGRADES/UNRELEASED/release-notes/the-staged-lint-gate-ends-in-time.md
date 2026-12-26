# Callout: The staged lint gate ends in time, and names what it did not check

**Plan**: 00672
**Issue**: #1067

**Audience**: everyone

All staged files of one commit now share 5 seconds in `staged_lint_gate`, or less when the other guards have used up the time. A file the time ran out on is named as not checked and does not hold the commit back; so far only the log said so. In block mode a failure found before that still denies the commit. Nothing to do.
