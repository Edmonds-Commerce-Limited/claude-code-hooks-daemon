# Callout: a branch made inside a nested clone no longer counts against the project's branch pool

**Issue**: #614
**Audience**: operators

Addresses #614. A repository cloned inside the project tree (an ignored `vendor/` checkout, a scratch clone) is a
separate repository, but `branch_creation_guard` judged a `git checkout -b` or `git switch -c` run there against the
project's own branch pool, so a full pool refused branch work in an unrelated repository.

- The guard compares git's common directory for the command's directory with the project's. A branch created in a
  directory of another repository is not judged against the project's pool, and an isolated dispatch from inside
  one counts against the project's pool from the project root.
- It fails closed: a directory whose repository cannot be read still counts as the project's, and nothing in the
  change makes the daemon act on the other repository.
- To keep long-lived archive branches out of the pool in the project itself, list them in
  `branches.exempt` (for example `branches.exempt: ["archive/*"]`, available since v3.72.0), or keep them as
  non-branch refs under `refs/archive/*`, which `branches.holder_namespaces` already reads as a holder.
