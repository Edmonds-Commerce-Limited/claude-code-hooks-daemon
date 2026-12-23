# Plan 00671: where every delete route re-runs its holder check live

The invariant (DESIGN.md): a saved record may save time or cause a refusal; it never by
itself allows a delete. This note lists every route that can delete a branch and where the
deciding holder's check runs live. Line numbers are at the tip of `fix/00671-resumable-batch`
in `src/claude_code_hooks_daemon/`.

## The one place a record is read

All records are read in `core/branch_delete_decision.py::_search_holders` (`:1577`). In that
function:

- Admission is applied live: `names` (`:1603`) keeps a holder only when its LIVE `ls-remote`
  tip equals its tracking ref, is not the branch, not `HEAD`, and not a name of the batch.
- A record can only skip a holder whose recorded covered set, over every commit this run
  looks at, is empty (`:1664`), or order a covering holder first (`:1654`). Neither can add
  to a proof.
- The only `_Held` (proof) return (`:1702`) follows `_cherry` at `:1675`, run against the
  commit the record is keyed on (`target`, `:1674`), in this run. So every holder a
  superseded proof rests on is checked live, under the live admission filter, in the run
  that decides the delete.
- Ancestry proofs (`_holder`, `_decide_one` `:699`) and the default proof never read a
  record.

**No route deletes on a record without that live re-run. No must-fix was found.**
`tests/unit/core/test_branch_delete_decision_differential_1039.py` shows warm and cold
delete sets are equal in six scenarios.

## Routes

Every route reaches the search only through `decide_deletions` (`:441`). `_superseded` is
called from three sites, each of which catches `PlainNotMerged` (`_decide_one` `:826`,
`_held_labels` `:982`, `_batch_holder` `:1742`), so no caller of `decide_deletions` can see
the exception (`tests/unit/core/test_branch_delete_decision_race_and_reach_1039.py` checks
this structurally, and runs a lone plain-not-merged branch through cleanup, handover and
`delete_branches`).

| Route                                                                      | Decision call (file:line)                                                                                               | Live proof step                                                                                                                             | PlainNotMerged                                                        |
| -------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------- |
| `delete-branch` local (and `branch-reject request`, sub-agent-stop filing) | `daemon/branch_safety.py:1217` (`_local_decision`)                                                                      | `_search_holders` `:1675`, live admission `:1603`                                                                                           | caught inside `decide_deletions`; refused with the not-merged wording |
| `delete-branch --remote-only` and remote cleanup                           | `core/branch_cleanup.py:2071`; `core/remote_branch_proof.py:488`                                                        | same; the delete is leased on the proven tip (`push_leased_deletes`, `branch_cleanup.py:2007`, `:2319`), and the remote tip is re-read live | same                                                                  |
| Cleanup (`clean_sweep`, `delete_if_merged`, bulk apply)                    | `core/branch_cleanup.py:1081` via `decide_local_batch` (`:1022`, `:1217`, `:1461`, `:1633`, `:2026`)                    | same; the batch is decided again over the branches that passed                                                                              | same                                                                  |
| `branch-sweep` (SessionStart)                                              | `core/branch_cleanup.py:1022` (`delete_command`), builds an advice line only; the sweep itself never calls the decision | none needed: nothing is deleted                                                                                                             | same                                                                  |
| Handover                                                                   | `core/branch_handover.py:290`, `:381` (`_decide_local_batch`), `:547`, `:581`                                           | same                                                                                                                                        | same; an unproven branch is simply absent from the passing set        |
| Worktree reaper                                                            | `core/worktree_reaping.py:366`, `:484`, `:1410`                                                                         | same, one branch per call                                                                                                                   | same                                                                  |
| Park                                                                       | `core/branch_park.py:1309`                                                                                              | same                                                                                                                                        | same                                                                  |

Not a reader and outside the design: the owner-approved delete
(`core/branch_approved_delete.py:308`, `push_leased_deletes`), which rests on an owner's
approval and never on a record, and the no-value vote route (`core/branch_reject_remote.py:663`).

## Findings folded in

- A holder moving between the run's snapshot and its check: the check now runs against the
  snapshot sha the record is keyed on, not the ref name (`:1674`), so a record is never
  filed under a tip it was not run at.
