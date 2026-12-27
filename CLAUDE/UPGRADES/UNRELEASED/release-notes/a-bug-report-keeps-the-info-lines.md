# Callout: `bug-report` shows the last INFO lines beside the last lines of all levels

**Plan**: 00672

**Audience**: everyone who reads a report made with `hooks-daemon bug-report`

Debug lines fill the last 100 log entries within seconds of a busy session, so a warning from
a minute earlier was not in the report. A second section, "Recent Logs from INFO upwards", now
shows the last 100 entries without them. Long values and session ids are left out of both.
Nothing to do.
