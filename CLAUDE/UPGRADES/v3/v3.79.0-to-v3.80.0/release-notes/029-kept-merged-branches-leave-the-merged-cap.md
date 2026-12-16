# Callout: a kept merged branch no longer counts against the merged cap

**Plan**: 00665
**Audience**: everyone

A merged branch kept with `branch-keep <name> --reason ...` used to count in the merged pool like any other, so a pool full of kept branches refused every new branch until a person cleared it at a terminal. A branch kept with a recorded reason, inside `branches.merged.max_age_days`, now leaves the merged cap count. This holds in the creation guard, `branch-preflight`, the pool banner and the `branch-sweep` pool counts. A keep that has lapsed counts again. Two branches at one tip count as one piece of work, so a twin with no keep keeps the pair counted.

The kept line of the `branch-sweep` report now names who kept the branch and when: `kept: <reason> (by <keeper> on <date>)`, with the date in UTC.
