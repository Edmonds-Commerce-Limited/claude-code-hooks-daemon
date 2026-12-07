# Callout: the projected-time compaction trigger works straight after a daemon restart

**Plan**: 00479
**Audience**: operators

- **What was wrong.** The projected-time-to-limit trigger measures how fast a usage window is rising from recent readings held in memory. A daemon restart emptied them, so the trigger was blind for the first five minutes or more after every restart.
- **What changed.** The first time a status-line handler uses its rise meter after a start, the meter is seeded from the tail of `untracked/usage-history.jsonl`. Only lines for the current account (the same weekly reset time) inside the meter's 30-minute lookback count, and the usual rules still apply: a falling reading or a rise of more than 25 points restarts the window. Only the end of the file is read, once per meter, never on every render. A missing, torn or unreadable history seeds nothing and is logged, never raised.
- **Nothing to do.** No option.
