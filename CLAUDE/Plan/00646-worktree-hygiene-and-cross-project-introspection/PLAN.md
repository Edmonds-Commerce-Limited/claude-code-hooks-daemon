# Plan 00646: worktree hygiene and cross project introspection

**Status**: Not Started
**Created**: 2026-12-03
**Owner**: dev
**Priority**: High
**Recommended Executor**: Opus
**Execution Strategy**: Sub-Agent Orchestration

## Overview

Niggle N805 ([ledger](../00474-niggles-ledger-seventeen/NIGGLES.md)). The
owner's directives (relayed by the coordinator, verified human, 2026-12-03):
"Branch hygiene is critical - has value keep and merge, no value remove";
"like branch hygiene we need worktree hygiene. We cannot tolerate uncontrolled
sprawl"; "once we finally get branch hygiene working cleanly then worktree
hygiene can follow and we should start introspecting projects across all teams
now".

**Queue position**: AFTER branch hygiene works cleanly. The daemon seat's
order stays N798 ([Plan 00645](../00645-config-never-ahead-of-expected-version/PLAN.md)),
the [Plan 00643](../00643-coordinator-relayed-human-release-approval/PLAN.md)
re-scope, then [Plan 00625](../00625-automatic-upgrade-standing-approval-and-upgrade-lock/PLAN.md)
Phase 9. This plan starts after those.

**What is new here.** Earlier plans made the reaper safe for one checkout seen
from one place (00349, 00372, 00380, 00352, 00592) and made BRANCHES a finite,
proven lifecycle (00558, 00594). Two gaps remain:

1. **Where a worktree path resolves.** A project checkout shared by a container
   and its host records worktree links under the container path
   (`/workspace/...`). Seen from the host, every such link points nowhere, so
   git marks LIVE worktrees `prunable`, and a `git worktree prune` run on the
   host drops their registrations (on one laptop it would have broken 15).
   Nothing in the daemon asks "from which side is this link valid?". The
   daemon's own `WorktreeRemove` handler runs `git worktree prune`
   unconditionally after a removal
   (`handlers/worktree_remove/worktree_remove_handler.py`, the "Prune last"
   step), and `destructive_git` matches no `worktree prune` shape, so an agent
   on the host can run it freely. [Plan 00519](../00519-minimum-tool-versions-and-relative-worktrees/PLAN.md)
   would remove the cause with relative worktree links, but it is Blocked: git
   2.48 is needed and this container runs 2.39.5. This plan does not wait for
   it: it makes every judgement correct for absolute links.
2. **Worktree value, judged like branch value.** N774 (`worktree-reap` needs a
   typed confirmation at a terminal, and a scratch file named by a tracked line
   is held as REFERENCED) and N776 (merged branches' worktrees are kept because
   they hold the daemon's own runtime files under `untracked/`) leave merged
   worktrees that no agent can clear. Worktree hygiene needs the branch rule:
   has value, keep; no value, remove by a proof the machine checks.

Separately, the owner asks for **cross-project introspection now**: a read-only
report of branch and worktree state across all teams' projects, so sprawl is
visible before it is fixed. That part (Phase 4) is not gated on Phases 1-3.

## Goals

- Every worktree is judged from the side its path resolves on. A link that
  resolves under another root (container vs host) is reported `foreign-side`,
  never `prunable`, and is never pruned or removed from the wrong side.
- A worktree with unmerged, unpushed or dirty work is kept and named. A
  lossless worktree is removed by a proof the daemon computes and re-checks at
  removal time, never by an agent's assertion.
- Removals that need a human stay human, with one clear command to run.
- A read-only `hooks-daemon project-census` report lists branch and worktree
  state for every registered project on the machine, judged from each
  project's own path resolution, with nothing written to any project.

## Non-Goals

- Relative worktree links and minimum tool versions: Plan 00519 owns them.
- Changing the branch pools, WIP cap, merge proof or branch-reject route:
  Plans 00558 and 00594 own them. This plan reuses their proofs.
- Deleting anything in another project, or any agent-run destructive git
  command (`worktree remove --force`, `branch -D`, `worktree prune` on a
  foreign-side link).
- Fixing N774's typed-confirmation rule or N776's runtime-file classification
  in place; Phase 2 consumes their fixes or decides them with the owner (see
  Owner Questions), it does not duplicate them.

## Tasks

One PR per task. Each code task is test-first: write the failing test, then
the code.

### Phase 1: Path-resolution model (prevent the wrong-side prune)

- [ ] ⬜ **Task 1.1**: `core/worktree_side.py`: classify each `git worktree list --porcelain` record as `live`, `foreign-side` (the recorded path does
  not exist here but its gitdir back-link names a root known to be the other
  side, for example `/workspace` from a host checkout) or `truly-gone`. Tests
  with a fixture repo whose links are rewritten to a foreign root.
- [ ] ⬜ **Task 1.2**: The `WorktreeRemove` handler and `worktree_create`
  undo stop running a bare `git worktree prune`; they prune only `truly-gone`
  records, one by one (`git worktree prune` has no per-path form, so use the
  `--expire` window or remove the single admin dir through git). Tests: a
  foreign-side record survives a removal on the other side.
- [ ] ⬜ **Task 1.3**: A guard rule on `git worktree prune` (and
  `worktree remove` of a foreign-side path) when any record is `foreign-side`,
  naming the records and the safe route. Rule ID, `explain-rule` text,
  acceptance test.
- [ ] ⬜ **Task 1.4**: `worktree-reap`, `branch-sweep` and `worktree_evacuate`
  read the side classification; a `foreign-side` record is reported "judge
  from the other side", not reaped and not counted as stale.

### Phase 2: Worktree value, judged like branches

- [ ] ⬜ **Task 2.1**: One worktree verdict (`keep: unmerged | unpushed | dirty | live-process | young`, `remove: lossless`, `human: <reason>`) built
  on the existing branch merge proof and reaper predicates, not a second
  copy. Tests per verdict.
- [ ] ⬜ **Task 2.2**: Lossless removal re-reads the proof at removal time
  (tip, status, untracked set) and refuses on any change; the audit line names
  the proof. Tests: a write between proof and removal refuses.
- [ ] ⬜ **Task 2.3**: Adopt the owner's answers on N774 and N776 (runtime
  files regenerable; scratch archived through the `scratch-sweep-apply`
  route) so merged worktrees stop needing a human. Tests reproduce both
  ledger shapes.

### Phase 3: Worktree WIP visibility

- [ ] ⬜ **Task 3.1**: Session-start and stop-guard lines count worktrees by
  verdict (kept, removable, human, foreign-side), with the one command that
  clears each removable group. Tests.

### Phase 4: Cross-project introspection (read-only)

- [ ] ⬜ **Task 4.1**: Design note `DESIGN-census.md`: where the project list
  comes from (a gitignored per-machine registry the user maintains, or
  discovered daemon installs under declared roots), what is read
  (`git worktree list`, branch pools, remote state already fetched; no fetch
  into another project), output shape. Owner sign-off before code.
- [ ] ⬜ **Task 4.2**: `hooks-daemon project-census`: for each project, run
  read-only git commands with that project as cwd, judge each worktree with
  Phase 1's side model from that project's own resolution, and print counts
  plus verdicts. Output goes to stdout or a gitignored file only; project
  names are shown locally and never written to anything tracked. Tests:
  no write syscall to another project (run against read-only fixture repos),
  a foreign-side project is not mis-judged.

### Phase 5: Release

- [ ] ⬜ **Task 5.1**: Pending-release holding area: a release note in
  `CLAUDE/UPGRADES/UNRELEASED/release-notes/` (the prune guard, the worktree
  verdicts, `project-census`) and a `config-changes` entry for any new option.
  Update `CLAUDE/Worktree.md`.

## Threats and Risks

- **Wrong-side prune or remove**: the defect this plan exists for. Mitigation:
  the side model is the first task, and every destructive path consumes it.
- **Proof race**: work written between proof and removal. Mitigation: re-read
  at removal (Task 2.2); refuse on change.
- **Agent self-clearing**: an agent asserting its own worktree is empty.
  Mitigation: the verdict is computed by the daemon; no flag accepts a claim.
- **Privacy**: the census reads client projects. Mitigation: no client names,
  paths, branch names or hashes in anything committed (plans, tests, release
  notes); fixtures are synthetic.
- **Write into another project**: Mitigation: read-only git only, no fetch,
  no lock files; tests assert no write.
- **Cost**: many projects on one machine. Mitigation: per-project time budget,
  partial output names what was skipped.

## Owner Questions

- **Q1**: Who may delete a worktree whose only content is untracked scratch:
  the daemon after archiving it through `scratch-sweep-apply` (restorable), or
  only a human (today's N774 behaviour)?
- **Q2**: Which project list does the census use: a hand-kept per-machine
  registry, or every daemon install found under declared roots?
- **Q3**: May the census show other teams' project names in a seat's output,
  or only in the human's own terminal?
- **Q4**: Is a `foreign-side` worktree ever removable from this side, or only
  from the side it resolves on?

## Success Criteria

- [ ] A host-side `git worktree prune` over container-path worktrees is
  refused, with a test reproducing the shared-checkout shape; the daemon's
  own remove and undo paths never prune a foreign-side record.
- [ ] Every worktree gets one verdict; lossless ones are removed by a
  re-checked proof; unmerged, unpushed or dirty ones are kept and named.
- [ ] The N774 and N776 shapes no longer need a human, or the owner's answer
  to Q1 is recorded and implemented.
- [ ] `project-census` reports every listed project read-only, judged from
  each project's own resolution, with no client name in anything committed.
- [ ] Every release-bound consequence (release note, any `config-changes`
  entry) is in the pending-release holding area `CLAUDE/UPGRADES/UNRELEASED/`.
- [ ] N805's Status in the Plan 00474 ledger is updated to Fixed, with the
  delivering commits.

## Related plans

- [00519](../00519-minimum-tool-versions-and-relative-worktrees/PLAN.md)
  (Blocked): relative links would remove the cause; this plan is correct
  without them.
- [00558](../Completed/00558-git-branch-hygiene-sweep/PLAN.md),
  [00594](../Completed/00594-branch-lifecycle-and-branch-tip-channel/PLAN.md):
  branch pools, merge proof, lifecycle; reused, not changed.
- [00349](../Completed/00349-agent-worktrees-accumulate-unreaped/PLAN.md),
  [00372](../Completed/00372-worktree-reap-two-defects/PLAN.md),
  [00380](../Completed/00380-worktree-reap-jammed-by-daemon-own-output/PLAN.md):
  `worktree-reap` and its safety predicates.
- [00352](../Completed/00352-agent-branches-outlive-their-worktrees/PLAN.md):
  branches whose worktree has gone.
- [00592](../Completed/00592-worktree-create-undo-releases-initializing-lock/PLAN.md):
  the create undo path Task 1.2 changes.
- Niggles N774, N776 (inputs to Phase 2).

## Delivery & Milestones

- Plan written (this PR).
