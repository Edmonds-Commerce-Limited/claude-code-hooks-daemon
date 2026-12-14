# Callout: an active-wip ledger holds a branch open on every cleanup route

**Plan**: 00665
**Audience**: operators

`hooks-daemon active-wip list | add <branch> --reason ... | clear <branch>` keeps a named branch open on purpose.
The ledger is one shared record in the ref `refs/hooks-daemon/active-wip`, pushed to the remote and fetched back, so
a branch that is live in one checkout is protected from a cleanup run in another. A ledgered branch is meant to be
kept by every cleanup route, whatever proof a delete brings; `core.active_wip.ledger_refusal(repo, branch)` is the
one check those routes call. It refuses a ledgered branch, and it fails closed: when the ledger cannot be fetched
the last local copy is read, marked possibly stale, and every branch is refused.

Every write fetches, applies the change, then pushes with a lease on the remote value it fetched (never a bare
force), retrying on a lost race, so an entry from another seat is not lost. A failed push is reported with the
command that retries it, and the local entry stands.

The ref is pushed to the hosting service, so the seat label and reason are as public as the repository. `add` says
so, and limits the reason to one short neutral line of at most 120 characters. The seat defaults to the git
`user.name` of the clone and can be set with `--seat`.

This release adds the ledger and the command. Wiring `ledger_refusal` into the delete routes, the pool count
against `branches.wip.cap`, and the release-branch entry follow separately.
