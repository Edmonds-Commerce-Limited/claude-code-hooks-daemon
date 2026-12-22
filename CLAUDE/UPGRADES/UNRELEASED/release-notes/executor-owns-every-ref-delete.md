# Callout: every proven ref delete goes through the one branch-delete executor (GitHub #1035)

**Plan**: none (design hardening)
**Audience**: maintainers

The orphan remote-tracking ref removal added in v3.80.14 (#1025) ran its own `update-ref` and `symbolic-ref` deletes, repeating the executor's protections, and the v3.80.14 review found one of them missing (`--no-deref`). It now calls the executor's new `delete_proven_ref`: a plain ref goes by compare-and-swap on its proven tip with `--no-deref`, and a symbolic ref by `symbolic-ref --delete`. A branch, or anything that is not a full `refs/<kind>/<name>`, is refused there. The call-site scan no longer lists an exception for the orphan removal, so the executor is the only module that runs a ref delete, apart from the worktree-create handler's undo of a branch it has just made. Behaviour is unchanged for operators.
