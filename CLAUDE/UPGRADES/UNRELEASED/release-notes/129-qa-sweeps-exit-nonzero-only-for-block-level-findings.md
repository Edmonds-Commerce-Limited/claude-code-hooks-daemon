# Callout: plan-qa and docs-qa exit 1 only when a block-level finding exists

**Plan**: 00474
**Audience**: everyone

`bin/hooks-daemon plan-qa` and `bin/hooks-daemon docs-qa` (every mode: `--sweep`, `--check-staged`, `--lint`) used to exit 1 on any finding, so a tree reporting "0 block, 4 advise" failed a script exactly like a tree with real drift. They now exit 0 when the run is clean or has only advise-level findings, and 1 only when at least one block-level finding exists. Exit 2 (operational error) is unchanged. The printed report and the `--json` payload still carry every finding and its severity. If you gate a script on these commands and want advice to fail it too, read the `--json` output and test for a non-empty list.
