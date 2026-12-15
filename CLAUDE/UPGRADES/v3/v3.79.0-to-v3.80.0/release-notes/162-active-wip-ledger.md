# Callout: an active-wip ledger holds a branch open on every cleanup route

**Plan**: 00665
**Audience**: operators

`hooks-daemon active-wip list | add <branch> --reason ... | clear <branch>` keeps a named branch open on purpose.
The ledger is one shared record in the ref `refs/hooks-daemon/active-wip`, pushed to the remote and fetched back, so
a branch that is live in one checkout is protected from a cleanup run in another. A ledgered branch is meant to be
kept by every cleanup route until it is merged by ancestry (a real merge, after it gained commits), and then its
entry is cleared; a branch that was only fast-forwarded or synced to the default is kept.
`core.active_wip.ledger_refusal(repo, branch)` is the
one check those routes call. It refuses a ledgered branch, and it fails closed: when the ledger cannot be fetched
the last local copy is read, marked possibly stale, and every branch is refused.

Every write fetches, applies the change, then pushes with a lease on the remote value it fetched (never a bare
force), retrying on a lost race, so an entry from another seat is not lost. A failed push is reported with the
command that retries it, and the local entry stands.

The ref is pushed to the hosting service, so the seat label and reason are as public as the repository. `add` says
so, and limits the reason to one short neutral line of at most 120 characters. The seat defaults to the git
`user.name` of the clone and can be set with `--seat`.

This release adds the ledger and the command, and wires `ledger_refusal` into the delete routes.

Ledgered branches count against `branches.wip.cap`. The creation guard counts each ledgered branch once: one already
counted as open work is not added again, and a ledgered name with no local or remote branch still counts as held
wip. The guard reads the last local copy of the ledger; a ledger that cannot be read at all leaves the held count unknown, so the guard refuses the creation (fail closed) and names the reason.
`branch-preflight` prints `active wip: N (of cap M)` (with `(possibly stale)` when its fetch failed) and carries the
same figures under `active_wip` in its `--json`. The `/release` procedure ledgers `release/<version>` (seat
`release`, reason `release in progress`) when it cuts the branch; a failed ledger write is reported, not fatal. The
sweep, the stop guard, the census and the preflight report one open-pool number, which includes the ledger.

An entry is cleared when its branch is proven merged into the default: the sweep, the cleanup after a merge and the
single-branch delete clear it before judging the branch, and `/release` clears `release/<version>` after the merge. A
failure to clear is reported and never blocks anything. An entry also clears itself, and only, when its branch's live
remote tip is contained in the live default (`branches.default`, `auto` meaning the remote's `HEAD` branch). An entry
whose branch is gone here and on the remote is NOT cleared, because another clone may hold the branch unpushed and the
ledger is shared by design: it is reported by `branch-preflight` and keeps counting until someone runs
`hooks-daemon active-wip clear <branch>`. `branch-preflight` and `branch-sweep` list stale entries (branch gone, or
merged) and count the refs under `refs/hooks-daemon/` other than the ledger, report only; a ledgered branch is
counted once, in the open pool.

On the default config an unmerged `release/<version>` counts as open work after its authorised creation, until it is
merged into the default. A local copy of a reserved name that already exists on the remote (`develop` tracking
`origin/develop`) is not new work and is not ledgered.

A branch an agent is allowed to create under a protected, line or exempt name is ledgered by the creation guard with the
fixed reason `created under a reserved name`, so it counts against the cap and is never a cleanup candidate; a
release-authorised `release/<version>` is not ledgered twice, and a failed ledger write refuses the creation.

## Owner-set opt-outs

These are settings the project owner makes in `.claude/hooks-daemon.yaml`. They are not agent overrides: an agent
does not set them to get past a refusal, and none of them is offered in a block message.

- `branches.wip.mode`, `branches.parked.mode`, `branches.merged.mode`, `branches.dormancy.mode`,
  `branches.stop_guard.mode` and `branches.evacuation.mode`: `block` (default), `warn` or `off`.
- `branches.duplicates.mode`: `warn` (default) or `off`.
- `branches.force_removal.mode`: `block` (default) or `off`. `off` stops the lossless-removal proof from gating
  `worktree remove --force` only. A typed `branch -D` stays refused whatever this is set to.
- `branches.cleanup_after_merge.mode`: `act` (default), `advise` or `off`.
