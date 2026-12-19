# Plan 00667: branch reject prompt earlier reviews once

**Status**: Complete (2026-12-19)
**Created**: 2026-12-19
**Owner**: dev
**Priority**: Medium
**Recommended Executor**: Opus
**Execution Strategy**: Single-Threaded
**GitHub Issue**: #880
**Branch**: fix/880-reject-prompt-once

## Overview

`branch-reject request` composes the defender (vote 2) prompt in `core/branch_reject.compose_prompt`. Its
"An earlier review judged this work worth keeping" section is built in `request_votes` by joining the reasons of
every keep record on the same work (`related_keeps`, matched by name, tip or a shared commit). In a stack of
branches, each later branch shares commits with every earlier one, so it inherits every earlier keep record. Each
record repeats the reasons for the shared commits, so the same text appears once per earlier vote.

Downstream (lts-infra.2, #880) the defender prompts were 12, 18, 22 and 29 KB for four branches of one stack, with
the same keep text up to four times. The dispatch gate requires the prompt byte for byte, and three dispatches were
refused over one changed phrase.

## Goals

- Each earlier review is named once by reference: its verdict id, branch, tip and date.
- Each distinct reason is quoted once. A review whose reasons are all already quoted is listed by reference only.
- The earlier-review section has a stated size bound. Reasons past the bound are counted and pointed to their keep
  record, never silently dropped.

## Non-Goals

- No change to which keep records count as the same work (`same_work`, RULINGS.md Q5).
- No change to the decider (vote 3) prompt, which carries the vote-2 verdict, not keep history.

## Tasks

### Phase 1: RED

- [x] ✅ **Task 1.1**: Tests from the lts-infra.2 shape: four keep records over one stack, each repeating the earlier
  reasons. Each reason appears exactly once, each review is named once, and the prompt grows by far less than
  each record's full text per branch.
- [x] ✅ **Task 1.2**: A test that the section stays under its bound and names the count and keep records of reasons
  past it.

### Phase 2: GREEN

- [x] ✅ **Task 2.1**: `compose_prompt` takes the related keep records, renders them oldest first by reference, and
  quotes each distinct reason once, within the bound.

### Phase 3: Ship

- [x] ✅ **Task 3.1**: Release-note callout in the pending-release holding area.
- [x] ✅ **Task 3.2**: PR, independent review, PR CI green, merge.

## Success Criteria

- [x] In the four-branch stack case, every earlier reason appears exactly once in each prompt.
- [x] The earlier-review section never exceeds its stated bound.
- [x] The release-bound change is recorded as a callout in the pending-release holding area
  (`CLAUDE/UPGRADES/UNRELEASED/release-notes/008-branch-reject-prompt-carries-each-earlier-review-once.md`).

## Delivery & Milestones

- Plan filed.
- PR #915 (3eef88907): each earlier review named once, each distinct reason quoted once, bounded at 4000 characters.
- Review round 1 (b8780a268): the budget fills one reason at a time, newest review first, with long reasons clipped.
  Unquoted reasons stand ("Doubt means keep"), because the git-only defender cannot read a keep file.
- Review round 2 (02cf4dab2): a reason belongs to the newest review that gave it, and the "quoted" claim is checked
  against what was printed. The independent review then approved.
- Merged: PR #915, merge commit 4dd6dce26. #880 is client-reported, so it stays open awaiting the v3.80.7 re-run.
