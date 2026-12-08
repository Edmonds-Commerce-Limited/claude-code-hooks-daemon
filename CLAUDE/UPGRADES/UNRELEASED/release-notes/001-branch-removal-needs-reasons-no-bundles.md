# Callout: branch removal records the requester's reasons and writes no recovery bundle

**Plan**: 00637
**Audience**: operators

`hooks-daemon branch-reject request <name> [--remote-only]` now requires `--reasons '<why the branch should be deleted>'` (the requester's own statement; empty, over 1000 characters or
containing a control character is refused). The reasons are stored on the request and carried
into the ledger line and the `branch-reject report` line. The no-value route no longer writes
or verifies a recovery bundle: the tier a removal reports is now `rejected-voted` (was
`rejected-bundled`), the ledger lines carry `reasons` instead of the bundle path, hash and
restore commands, and the config key `branches.reject.bundle_dir` is removed (delete it from
`.claude/hooks-daemon.yaml`; bundles already on disk under `untracked/branch-rejects` are no
longer read and can be deleted). Removal is justified by the votes, the tip-bound lease and the
ledger line, not by a recovery copy.
