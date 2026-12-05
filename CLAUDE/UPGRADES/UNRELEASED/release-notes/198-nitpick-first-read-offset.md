# Callout: the first nitpick read after a daemon restart no longer parses the whole transcript

**Plan**: 00648
**Audience**: operators

After a restart the nitpick audit forgot how far it had read, so its first run
in each session parsed the entire transcript and then threw away every record
written before the daemon started. On a 228 MB transcript that peaked at about
233 MB and left the daemon about 77 MB larger for good. The first read now
scans the transcript backwards, a small chunk at a time, to the first record
written at or after the daemon start, and parses only from there. A session
that began after the daemon started is still audited from its first message,
and records without a timestamp are still audited. Concurrent triggers for one
session no longer read the same transcript twice.
