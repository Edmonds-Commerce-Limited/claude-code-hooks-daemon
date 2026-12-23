# Callout: a STUCK scratch entry is named, and one large entry no longer starves the rest

**Plan**: 00671
**Audience**: operators

A scratch entry marked STUCK was not judged on this run, and it is never removed. The daemon's automatic scratch pass now caps how much of its time budget one entry may spend, so a large entry can no longer use the whole budget and leave the entries after it unjudged. An entry that reaches the cap stays STUCK, the hygiene line names it, and the pass moves on. `bin/hooks-daemon scratch-sweep` (the CLI sweep) walks and clears these entries: its time budget is larger than the daemon pass's, and `--budget-seconds` raises it. While a large entry stays STUCK, entries that hold git data are cleared only by the CLI sweep, not by the daemon pass.
