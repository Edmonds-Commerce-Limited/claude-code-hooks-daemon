# Callout: `issue-report` and `bug-report` name no session

**Plan**: 00672

**Audience**: everyone who files an issue with `hooks-daemon issue-report`

The Code Mode line of both reports held the first characters of a session id. A report is made
to be published, and nothing in it needs the session, so the line now only says whether Code Mode
was requested and when the daemon last saw the REPL tool. Nothing to do.
