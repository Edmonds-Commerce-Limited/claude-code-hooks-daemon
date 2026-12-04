# Plan 00646: worktree hygiene and cross project introspection

**Status**: Complete
**Created**: 2026-12-03
**Completed**: 2026-12-04
**Owner**: dev
**Priority**: High
**Recommended Executor**: Opus
**Execution Strategy**: Sub-Agent Orchestration

## Overview

Niggle N805 ([ledger](../../00474-niggles-ledger-seventeen/NIGGLES.md)). The
owner's directives (relayed by the coordinator, verified human, 2026-12-03):
"Branch hygiene is critical - has value keep and merge, no value remove";
"like branch hygiene we need worktree hygiene. We cannot tolerate uncontrolled
sprawl"; "once we finally get branch hygiene working cleanly then worktree
hygiene can follow and we should start introspecting projects across all teams
now".

**Queue position**: AFTER branch hygiene works cleanly. The daemon seat's
order stays N798 ([Plan 00645](../../00645-config-never-ahead-of-expected-version/PLAN.md)),
the [Plan 00643](../../00643-coordinator-relayed-human-release-approval/PLAN.md)
re-scope, then [Plan 00625](../../00625-automatic-upgrade-standing-approval-and-upgrade-lock/PLAN.md)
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
   step), and `destructive_git` matches no `worktree prune` shape. Worse, the
   daemon itself tells agents to prune: `utils/stale_checkouts.py` marks any
   `prunable` record stale (line 246) and offers `git worktree prune` as its
   cleanup command (lines 279-280), which `idle_housekeeping_advisor` shows,
   and `core/worktree_reaping.py:529` names `git worktree prune` as the
   recovery step after an interrupted removal. [Plan 00519](../../00519-minimum-tool-versions-and-relative-worktrees/PLAN.md)
   would remove the cause with relative worktree links, but it is Blocked: git
   2.48 is needed. Plan 00519 measured 2.39.5 here on 2026-10-14; this
   container now runs 2.47.3, still below 2.48. This plan does not wait for
   it: it makes every judgement correct for absolute links.
2. **Worktree value, judged like branch value.** N774 (`worktree-reap` needs a
   typed confirmation at a terminal, and a scratch file named by a tracked line
   is held as REFERENCED) and N776 (merged branches' worktrees are kept because
   they hold the daemon's own runtime files under `untracked/`) leave merged
   worktrees that no agent can clear. Worktree hygiene needs the branch rule:
   has value, keep; no value, remove by a proof the machine checks.

Separately, the owner asks for **cross-project introspection now**: a read-only
report of branch and worktree state across all teams' projects, so sprawl is
visible before it is fixed. Phase 4 is not gated on Phases 2-3, but Task 4.2
depends on Phase 1's side model (Task 1.1), so Task 1.1 ships first.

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
- Changing who may reap beyond the owner's answer to Q1. This plan OWNS the
  fixes N774 and N776 propose (Task 2.3); their ledger entries point here.

## Tasks

One PR per task. Each code task is test-first: write the failing test, then
the code.

### Phase 1: Path-resolution model (prevent the wrong-side prune)

- [x] ✅ **Task 1.1**: `core/worktree_side.py`: classify each `git worktree list --porcelain` record as `live`, `foreign-side` (the recorded path does
  not exist here but its gitdir back-link names a root known to be the other
  side, for example `/workspace` from a host checkout) or `truly-gone`. Tests
  with a fixture repo whose links are rewritten to a foreign root.
- [x] ✅ **Task 1.2**: The `WorktreeRemove` handler and `worktree_create`
  undo stop running a bare `git worktree prune` while any record is
  `foreign-side`. `git worktree prune` has no per-path form, and `--expire`
  filters by age, so it cannot spare a live foreign-side record. The workable
  route: `git worktree lock --reason foreign-side <path>` on each foreign-side
  record before pruning, because prune skips locked worktrees (checked on git
  2.47.3: a locked record whose directory is missing survived `prune -v`
  while an unlocked one was removed; to confirm in the Task 1.2 test). The
  lock lives in the shared admin directory, so the other side also sees it:
  the task must decide when the lock is lifted and that a lock never blocks
  a removal the owning side needs. Tests: a foreign-side record survives a
  removal on the other side.
- [x] ✅ **Task 1.3**: A guard rule on `git worktree prune` (and
  `worktree remove` of a foreign-side path) when any record is `foreign-side`,
  naming the records and the safe route. Rule ID, `explain-rule` text,
  acceptance test.
- [x] ✅ **Task 1.4** (done: reap, evacuate, stale-checkouts/advisor, recovery text, branch-sweep and `--clean` read the side, never reap, count stale or prune a foreign-side or unverifiable record; release note 154): Every surface that judges or suggests pruning reads
  the side classification; a `foreign-side` record is reported "judge from
  the other side", not reaped, not counted as stale and never offered a
  prune: `worktree-reap` and `worktree_evacuate`; `utils/stale_checkouts.py`
  (stale marking at line 246, the `git worktree prune` suggestion at lines
  279-280) and `idle_housekeeping_advisor`, which shows it; and the
  interrupted-removal recovery step in `core/worktree_reaping.py:529`.
  `core/branch_sweep.py` never reads `prunable` or prunes; it only reports
  each branch's worktree path, and `branch-sweep --clean` removes a merged
  branch's worktree with `git worktree remove` (`core/branch_cleanup.py`).
  Tied to the side model, it labels a foreign-side path instead of listing a
  path missing here, and `--clean` skips that worktree with "judge from the
  other side" instead of surfacing git's refusal.

### Phase 2: Worktree value, judged like branches

- [x] ✅ **Task 2.1**: One worktree verdict (`keep: unmerged | unpushed | dirty | live-process | young`, `remove: lossless`, `human: <reason>`) built
  on the existing branch merge proof and reaper predicates, not a second
  copy. Tests per verdict. `core/worktree_verdict.py` (`judge_worktree`) is
  consumed by `worktree-reap` and the sweep (`branch_cleanup.worktree_verdict_of`);
  `reap_problems` structures the existing reap predicate; survey in
  `subagent-reports/261204-worktree-verdict-survey.md`; release note 158.
- [x] ✅ **Task 2.2**: Lossless removal re-reads the proof at removal time
  (tip, status, untracked set) and refuses on any change; the audit line names
  the proof. Tests: a write between proof and removal refuses
  (`tests/unit/core/test_worktree_proof.py`,
  `tests/unit/daemon/test_branch_sweep_worktree_proof.py`); release note 158.
- [x] ✅ **Task 2.3**: Fix N774 and N776 (this plan owns both): classify the
  daemon's own runtime files as regenerable (N776); archive scratch through
  the `scratch-sweep-apply` route instead of a typed confirmation, if the
  owner allows it (Q1), and decide whether a test-fixture line naming a
  scratch path keeps it referenced (N774). Merged worktrees then stop needing
  a human. Tests reproduce both ledger shapes.
  Follow-up (N832, release note 155): `worktree-reap --reap` gives the same
  machine consent to a worktree that passes every keep check and whose
  branch is judged started and merged (a never-committed branch inside the
  unstarted grace window, or a detached HEAD, is kept).
- [x] ✅ **Task 2.4**: Scratch that holds nothing in use is archived without a
  human step (investigation:
  `subagent-reports/261203-scratch-live-investigation-opus.md`). A background
  record holds until it is `scratch.background_record_max_age_hours` old, and
  past that only while its recorded pid still runs (an exited record's day-long
  hold is N838); commands are matched by whole
  path component, so a child path pins only that child; the inventory counts
  a session directory once; the maximum-lifetime backstop reads the
  filesystem birth time. Tests for each.
- [x] ✅ **Task 2.5** (follow-ups from the Task 2.4 reviews; release note 156: the
  report and `--apply` share one session-container judgement, the `..` rule
  is narrowed to the session path, and `scratch-sweep --apply` (not
  evacuation) shares one process-table read, except the fresh post-rename check):
  - The sweep report and `--apply` can disagree for the siblings of an entry
    that a live process names. Apply checks only the claimed name
    (`scratch_archive_apply.py` re-check, `itself=False`), and the sweep's
    session rule differs.
  - The `..` rule matches any `..` anywhere in a command line or
    environment, not only one next to the session path.
  - Apply re-scans `/proc` for every entry, so the cost is processes ×
    entries.
- [x] ✅ **Task 2.6**: A branch just created at the default tip is open work, not
  merged (N812): the inventory keeps it out of the merged pool and the clean
  sweep while its reflog shows no work and it is younger than
  `branches.unstarted_grace_hours` (default 24); the stop guard shares the reflog rule.
- [x] ✅ **Task 2.7**: Evacuation accepts a worktree whose scratch holds
  session directories, so the daemon clears a merged worktree whose only
  content is scratch with no human step (Q1 ruling; niggle N691). The
  same-named session directory is made in the main checkout first, each child
  is archived through the same gate and apply path as a root entry, and the
  emptied session directory is removed. A keep marker or a held child still
  keeps the worktree. Restore after the worktree is gone is tested.
- [x] ✅ **Task 2.8**: `branch-keep --lift <name> --reason` lifts a stale keep
  (N813): a lift is appended to the keep note (`Lifted-Reason/By/At`), and the
  newest event across the local and tracking refs decides (a lift wins a tie),
  so the branch is eligible for the proof-based `branch-sweep --clean` again.
  Exit 2 when the branch is not kept. Tests cover each ref combination.
- [x] ✅ **Task 2.9**: A merged worktree is no longer held for a day by its own
  fresh scratch (N824). Evacuation archives an entry held by its age alone
  once it has been quiet for `branches.evacuation_quiet_minutes` (default 60),
  and a REFERENCED entry, old or young, is archived as REFERENCED in a
  never-expiring archive; in-use, KEPT, PROTECTED
  and STUCK entries still hold, and the check is repeated before packing.
- [x] ✅ **Task 2.10**: A worktree session directory whose session id the main checkout already holds under another timestamp is evacuated INTO that directory (N825), not refused; a child name already there refuses naming both paths. Restore after the worktree is gone is tested.
- [x] ✅ **Task 2.11**: The creation guard, `branch-preflight` and the pool
  banner apply the inventory's unstarted-branch rule (N826): one shared reflog
  judgement, one batched `git log -g`, and a cross-check test of both readings.

### Phase 3: Worktree WIP visibility

- [x] ✅ **Task 3.1**: Session-start and stop-guard lines count worktrees by
  verdict (kept, removable, human, foreign-side), with the one command that
  clears each removable group. Tests (`test_worktree_verdict_counts.py`,
  `test_worktree_collect_verdicts.py`, the `TestWorktreeVerdictLines` classes in
  `test_branch_sweep.py` and `test_branch_stop_gate.py`); release note 158.

### Phase 4: Cross-project introspection (read-only)

- [x] ✅ **Task 4.1**: Design written in [DESIGN-census.md](DESIGN-census.md),
  signed off by the coordinator 2026-12-04 with the local-file change: discovered daemon installs under declared
  roots (Q2), seat scoping (Q3), what is read (`git worktree list`, branch
  pools, remote state already fetched; no fetch into another project), output
  shape and budget.
- [x] ✅ **Task 4.2** (depends on Task 1.1; release note 157): `hooks-daemon project-census`: for each project, run
  read-only git commands with that project as cwd, judge each worktree with
  Phase 1's side model from that project's own resolution, and print counts
  plus verdicts. Output goes to stdout or a gitignored file only; project
  names are shown locally and never written to anything tracked. Tests:
  no write syscall to another project (run against read-only fixture repos),
  a foreign-side project is not mis-judged.

### Phase 5: Release

- [x] ✅ **Task 5.1**: Pending-release holding area: a release note in
  `CLAUDE/UPGRADES/UNRELEASED/release-notes/` (the prune guard, the worktree
  verdicts, `project-census`) and a `config-changes` entry for any new option.
  Update `CLAUDE/Worktree.md`. Release notes 142 to 160 shipped with their
  tasks; `config-changes/v3.77.0.yaml` carries `branches.evacuation_quiet_minutes`,
  `scratch.background_record_max_age_hours`, `project_census`, and now
  `branches.unstarted_grace_hours`. `CLAUDE/Worktree.md` gains "Worktree
  Hygiene". The core worktree guidance stops offering a bare
  `git worktree prune` or `rm -rf` of a worktree, a prune surface Task 1.4
  missed (release note 162).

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
  only a human (today's N774 behaviour)? **Answered** (owner direction relayed by
  the coordinator, 2026-12-03): the daemon, for a branch proven merged, through
  `branch-sweep --clean --apply`; `worktree-reap --reap` keeps its typed phrase.
  (Superseded for merged branches by N832, release note 155: `--reap` gives
  the same machine consent to a worktree whose branch is judged started and
  merged.)
  A tracked test-fixture line naming a scratch path still marks it referenced,
  so that entry still keeps its worktree.
- **Q2**: Which project list does the census use: a hand-kept per-machine
  registry, or every daemon install found under declared roots?
  **Answered** (coordinator decision, 2026-12-04, reversible by the owner):
  every daemon install discovered under roots declared in config; no
  hand-kept registry.
- **Q3**: May the census show other teams' project names in a seat's output,
  or only in the human's own terminal? **Answered** (coordinator decision,
  2026-12-04, reversible by the owner): a teamchat seat sees only its own
  team's projects; the full cross-team census prints only in the human's own
  terminal (no seat). Nothing from one team reaches another team's seat.
- **Q4**: Is a `foreign-side` worktree ever removable from this side, or only
  from the side it resolves on? **Answered** (coordinator decision,
  2026-12-04, reversible by the owner): only the side that created it may
  remove it; today's deny stays. The census reports a stale foreign-side
  worktree naming the side that owns it.

## Success Criteria

- [x] A host-side `git worktree prune` over container-path worktrees is
  refused, with a test reproducing the shared-checkout shape; the daemon's
  own remove and undo paths never prune a foreign-side record (Tasks 1.2,
  1.3).
- [x] Every worktree gets one verdict; lossless ones are removed by a
  re-checked proof; unmerged, unpushed or dirty ones are kept and named
  (Tasks 2.1, 2.2).
- [x] The N774 and N776 shapes no longer need a human, or the owner's answer
  to Q1 is recorded and implemented (Task 2.3, Q1).
- [x] `project-census` reports every listed project read-only, judged from
  each project's own resolution, with no client name in anything committed
  (Task 4.2).
- [x] Every release-bound consequence (release note, any `config-changes`
  entry) is in the pending-release holding area `CLAUDE/UPGRADES/UNRELEASED/`
  (Task 5.1).
- [x] The Status of N805, N774 and N776 in the Plan 00474 ledger is updated to Fixed, with the
  delivering commits.

## Related plans

- [00519](../../00519-minimum-tool-versions-and-relative-worktrees/PLAN.md)
  (Blocked): relative links would remove the cause; this plan is correct
  without them.
- [00558](../00558-git-branch-hygiene-sweep/PLAN.md),
  [00594](../00594-branch-lifecycle-and-branch-tip-channel/PLAN.md):
  branch pools, merge proof, lifecycle; reused, not changed.
- [00349](../00349-agent-worktrees-accumulate-unreaped/PLAN.md),
  [00372](../00372-worktree-reap-two-defects/PLAN.md),
  [00380](../00380-worktree-reap-jammed-by-daemon-own-output/PLAN.md):
  `worktree-reap` and its safety predicates.
- [00352](../00352-agent-branches-outlive-their-worktrees/PLAN.md):
  branches whose worktree has gone.
- [00592](../00592-worktree-create-undo-releases-initializing-lock/PLAN.md):
  the create undo path Task 1.2 changes.
- Niggles N774, N776: owned by this plan, fixed in Task 2.3.

## Delivery & Milestones

- Plan written (this PR).
- Delivered through PRs 356 to 372 (each task's PR and release note are named
  in its task line); closed out by Task 5.1. Follow-up: N838 (a finished
  background command holds a merged worktree's scratch for a day).
