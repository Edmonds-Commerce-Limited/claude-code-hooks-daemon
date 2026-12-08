# Three-vote removal, no bundles, time-boxed parking (Plan 00637 Phase 4)

Owner decision, hooks-daemon questions room, 2026-12-08 (verbatim in the plan
JOURNAL `decision` entry of that day). This document holds the design and the
decision record for Phase 4; [PLAN.md](PLAN.md) holds the tasks.

## The rule in one paragraph

Every branch ends COMPLETED (merged) or REMOVED. Removal is decided by votes,
never by a human copy-pasting a command. Vote 1 is the requesting thread's
recorded intention to delete, with its reasons. Vote 2 is an Opus-or-above
defender asked to argue for keeping the branch, primed with vote 1's reasons.
If vote 2 concedes, the branch is deleted, local and remote, on any seat, in
any PR state. If vote 2 argues keep, vote 3 (an Opus-or-above decider given
both) settles it, finally. KEEP means "this work has value: complete and merge
it", tracked as real work. Parking is a bounded pause; when it runs out the
branch goes to completion or to the vote. A branch held up by something real
is BLOCKED, naming the blocker, which is not parking.

## What exists today (the code this changes)

- `core/branch_reject.py`: request, inventory, single reviewer verdict
  (`no-value` | `keep`), `admit_request` (keep history, rate window,
  `MAX_UNRESOLVED_REVIEWS`), `write_bundle` / `bundle_problems` /
  `restore_commands`, the ledger, tier `rejected-bundled`.
- `core/branch_reject_remote.py`: the remote variant; `coordinator_seat` gate;
  open/merged/unknown PR refuses; unresolved review threads refuse.
- `daemon/branch_safety.py`: `delete-branch` consumes the approval and the bundle.
- `handlers/pre_tool_use/branch_reject_dispatch_gate.py`: prompt digest and
  Opus-or-above family check for the reviewer dispatch.
- `core/branch_park.py`: park record and trailer; `park_covers_tip`; an
  unmoved park past `branches.parked.max_age_days` is STALE but a re-park with
  a NEW reason renews it without limit (`_refuse_same_reason` only refuses the
  same reason).
- `admit_request` also closes the route after two keep verdicts for the same
  work (`len(related) >= 2`), with no exit.
- Human-directed text: `admit_request` ("a human must decide"),
  `branch_creation_guard` and `core/branch_creation.py` ("the human deletes
  them themselves", "a human confirmed it").

## Decisions and rationale

**D1. Vote 1 is a recorded statement, not an assertion that deletes.**
`branch-reject request` requires the requester's reasons (a file or flag;
empty refuses). They are stored on the request and quoted, sanitised by the
existing `_REFUSED_CATEGORIES` rule and length-capped, into vote 2's prompt.
Rationale: the owner said "the intention to remove is already implicit"; making
it explicit gives the defender something concrete to answer and the report
something to show. Vote 1 alone never deletes ("your own assertion never
counts" stays true).

**D2. Vote 2 is adversarial: it defends the branch.** The reviewer's brief
changes from "judge value" to "make the strongest case for keeping this work,
against these reasons". Its verdict is `keep` (with the argument and the items
it rests on) or `concede`. Opus-or-above is enforced by the existing dispatch
gate; the prompt stays daemon-composed and digest-bound. Rationale: the owner's
"reasons to keep" pass. A defender that cannot find a case is stronger evidence
of no value than a neutral judge agreeing with the requester.

**D3. Agreement deletes outright.** A `concede` on the reviewed tip lets
`delete-branch` remove the branch with no further step: any seat (the
`coordinator_seat` gate is dropped), local and remote (leased on the reviewed
tip), any PR state (an open PR is closed with a comment citing the votes before
the remote delete). Rationale: "if these 2 agree it can be deleted then just
delete, no further action required". The seat gate existed to stand in for
human judgement; the votes now are that judgement.

**D4. Vote 3 decides when vote 2 says keep, and is final.** A separate
Opus-or-above decider (different agent id from vote 2, the existing
independence check) is given the inventory, vote 1's reasons and vote 2's
argument and answers `remove` or `complete`. Its answer is single-use, bound to
the tip, and final for that work (same tip or `same_work`; a `complete`
stays final until its completion record lapses, D7). Rationale: the owner's "third and final vote".
Finality stops re-rolling the vote until a desired answer appears, which the
existing "a keep is final for that tip" rule already guards.

**D5. Unresolved review threads force vote 3.** A branch with unresolved PR
review threads goes to the vote instead of being refused; the threads are
quoted to votes 2 and 3 as evidence, and vote 3 is required even on a
concession. Owner ruling (JOURNAL 2026-12-08 154411Z, "YES clean up dont leave
landmines"). The rate window stays a pacing brake only: past `refuse_after` a
deletion both votes agreed on is DEFERRED, never refused and never routed to a
human, and the message names when the window reopens; the agreed verdict stays
valid for that tip until then. `two_reviewer_after` no longer adds a vote: the
owner's rule is that agreement deletes with no further step. Designer choice,
for the owner to overturn: keeping the pacing brake at all.

**D6. Unresolved reviews never escalate to a human.** A vote that ends with no
verdict (failed, killed, withdrawn) is re-dispatched by the requesting thread
(the daemon cannot dispatch agents; `branch-reject status` tells the thread
what to dispatch next). Past `MAX_UNRESOLVED_REVIEWS` for a vote, the next
vote is dispatched on what exists (a vote 2 with no answer counts as keep, so
vote 3 runs); vote 3 failing `MAX_UNRESOLVED_REVIEWS` times leaves the branch
in the open pool as unfinished work, named by the creation guard, never asked
of a human. Rationale: "a human must decide what happens to it" is exactly the
copy-paste duty the owner removed.

**D7. KEEP creates tracked completion work that must end.** Only a vote-3
`complete` writes a completion record (a vote-2 keep is not final; it only
triggers vote 3). The record uses the `branch-keep` machinery with the date
rule of Plan 00641 and must cite a plan task or a GitHub issue; until the
citation exists the creation guard names the branch as "kept, no completion
work". A kept branch counts in the open pool throughout. While the record is
live, vote 3's `complete` is final for the same WORK (the existing `same_work`
relation: name, tip or a shared unique commit), not only the tip, so an empty
or trivial commit earns no new vote. The record ends when the branch merges.
Its date can be extended once by the Plan 00641 rule. When the (extended) date
passes unmerged, whether or not the branch moved, finality lapses: the branch
goes back to the vote with the overdue record quoted as evidence (vote 2
primed with "kept on <date>, not completed"). An overdue keep is forced, not
advised: the stop guard BLOCKS a stop by a session that owns or touched the
branch until it is merged or a `branch-reject request` is lodged, and the
creation guard names it. Rationale: "keep does not mean leave it hanging around ... MUST be
either COMPLETED or REMOVED". The requesting thread files the work, not the
daemon, because only the thread knows where the work belongs and the
issue-filing guards apply to it.

The existing `admit_request` rule "two keep verdicts close the route for this
work" is removed: under three votes it is a permanent removal lock with no
exit, the landmine the owner ruled out. Finality per work (D4, D7) and the lapse
above replace it.

**D8. No recovery bundles.** `write_bundle`, `bundle_problems`,
`restore_commands`, the bundle field of the ledger and the `bundle_dir` config
key are removed; tier `rejected-bundled` becomes `rejected-voted`. Plan 00620's
"two independent facts" becomes vote 2 (plus vote 3 where required) and the
tip-bound verdict. Rationale: "no bundle saving - this is just sprawl by
another name". The remaining safety is (i) the votes themselves, an
adversarial Opus+ defender and an Opus+ decider; (ii) the tip-bound lease, so
nothing committed after the vote is deleted; (iii) the tracked ledger line and
the daily report line per deletion: branch, tip SHA, each vote's id, model and
answer, and the reasons. The tip SHA stays fetchable wherever else it lives
until garbage collection; the daemon keeps no copy. Bundles already on disk
under the old `bundle_dir` are left for the upgrade note to name as deletable;
the daemon stops reading them.

**D9. Parking is time-boxed per piece of work.** The park clock runs from the
FIRST park of the same work (the existing `same_work` relation: name, tip or a
shared unique commit), not from the latest park. A re-park with a new reason
is allowed only while that total is inside `branches.parked.max_age_days`.
Past it, `branch-park` refuses, the branch counts in the open pool (not the
parked pool), and the sweep, creation guard and stop guard name exactly two
routes: resume and complete it, or `branch-reject request`. The stop guard
BLOCKS a stop by a session that owns or touched the branch while an expired
park is unaddressed (other sessions see it named, not blocked, so one stale
park cannot stall the whole repository); the creation guard counts it toward
the cap. Rationale:
"when this time limit runs out the work MUST be either COMPLETED or REMOVED";
today's new-reason renewal is an unbounded silent re-park.

**D10. BLOCKED is a separate state that names its blocker.** `branch-block <branch> --on <ref>` records a blocker that the daemon can resolve: a GitHub
issue or PR, a plan number, or another branch. A free-text or unresolvable
blocker refuses. A blocked branch has its own pool line, does not run the park
clock, and returns to open work (with the park clock where it left off) when
the blocker resolves (issue/PR closed, plan terminal, branch merged). A branch
blocker must itself be open work (not parked, not blocked), so no chain or
cycle of blocks escapes the park clock. Rationale:
"if the work is genuinely on stop or blocked then that is a separate
situation". Requiring a checkable blocker stops BLOCKED becoming parking with a
different label.

**D11. The human is never asked to delete a branch.** No message in the branch
removal, park, block or creation paths tells a human to delete, confirm or
approve; Plan 00634's `human_approval_check` does not count a voted deletion
as an act needing a cite. Rationale: the owner's "just not workable ... I just
get given commands to copy paste".

## Interaction with other plans

- Plan 00629: revised (its PLAN-v1 relied on the bundle as the recovery copy).
- Plan 00634: no-value deletion through the voted route leaves its scope.
- Plan 00571 / 00619: pools and ladder unchanged except the new blocked pool
  line and the park-clock rule (D9).
- Plan 00641: its keep date rule is reused for the completion record (D7).
