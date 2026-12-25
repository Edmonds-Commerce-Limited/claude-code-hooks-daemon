# Callout: a version range may start with v

**Plan**: 00672
**Audience**: operators

**`--from v3.80.4 --to v3.80.5` is read like `--from 3.80.4 --to 3.80.5`, and the report names each version with one `v` (issue #873).** This holds for `check-config-migrations`, `check-effective-handlers`, `check-truth-changes`, `check-post-upgrade-tasks` and `release-notes`. The JSON output of these commands gives both versions without the `v`.
