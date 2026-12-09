# Plan 00629 critique of v1

Review of [PLAN-v1.md](PLAN-v1.md), prompted by the owner's 2026-12-08 ruling
(hooks-daemon questions room): "no bundle saving - this is just sprawl by
another name", and the three-vote removal decision recorded in
[Plan 00637 THREE-VOTE-REMOVAL.md](../Completed/00637-coordinator-no-value-remote-branch-retire/THREE-VOTE-REMOVAL.md)
(decision D8).

## What v1 got wrong now

- v1's replacement advice says the reject route's verified bundle IS the
  recovery copy. Plan 00637 Phase 4 removes bundles from the route, so that
  advice would point at something that no longer exists.
- v1 frames worthless work as leaving "through `branch-reject request` /
  `delete-branch`, whose bundle is the recovery copy". The route is now a
  three-vote decision with no copy kept at all.

## What stands

- The goal: `recovery_copy_advisory` must stop advising
  `refs/archive/<name>` (00620 RULINGS Q6; archive refs sprawl).
- Advice-only scope: no guard verdict changes; the remote archive proof keeps
  recognising existing `refs/archive/` refs.

## Revision

[PLAN.md](PLAN.md) keeps v1's goal and tasks but changes the advice text: no
recovery copy is kept by anyone; work with value is completed and merged
(parking is a bounded pause, BLOCKED names its blocker); work with no value
leaves through the three-vote route, whose record is the ledger and daily
report line. The wording depends on Plan 00637 Phase 4 landing first.
