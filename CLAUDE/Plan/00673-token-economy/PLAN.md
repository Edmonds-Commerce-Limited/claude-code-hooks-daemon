# Plan 00673: token economy

**Status**: Not Started
**Created**: 2026-12-29
**Owner**: dev
**Priority**: High
**Recommended Executor**: Opus
**Execution Strategy**: Single-Threaded

## Overview

The daemon wastes no tokens itself, and helps projects not to waste them. It is the next large piece after branch and scratch hygiene and the plans branch. Until then this plan holds the measurement only; nothing is built.

The first measurement shows where the text goes: a few notes, repeated unchanged, make up most of it. So the order is to measure with a command anyone can run, to say each thing once, and then to shorten what is loaded at every start.

## First measurement

One seat of this repository on v3.88.13, the last 200 MB of its transcript, 28 December 01:54Z to 29 December 10:31Z. Counted are the characters of text the daemon attached. Tokens are characters divided by 4, an estimate. Not all of it reached the model: Claude Code leaves out repeats inside one script.

| Where                 | How often    | Characters | Largest part                                                                                    |
| --------------------- | ------------ | ---------- | ----------------------------------------------------------------------------------------------- |
| Before tool calls     | 11,621 times | 2,962,573  | The note of the simulated orchestrator-only mode: 2,787,369, in every single one                |
| With a prompt         | 582 texts    | 308,337    | The three standing authorisations: 204,680, each 280 times                                      |
| Session start         | 35 starts    | 483,908    | Two thirds come from the team chat tool, not from the daemon; about 3,500 tokens for each start |
| The same, as a second | 35 starts    | 174,576    | The session start text once more, as a system message                                           |
| At a stop             | 120 texts    | 81,589     | The note on paused crons: 69,698, unchanged 91 times                                            |
| After a tool          | 117 texts    | 40,909     |                                                                                                 |

- The simulated note comes from a project handler of this repository (`.claude/project-handlers/pre_tool_use/orchestrator_simulate.py`). It costs our own seats only; no client has it. Without it the texts before tool calls are 175,204 characters in the same time, about 44,000 tokens. That is the figure to compare with a client.
- The generated block in `CLAUDE.md` is about 14,900 tokens at every start by the daemon's own count, over its own limit of 5,000.
- Refusals are few and short beside this. They were not measured exactly.

## Relationship to other plans

- [Plan 00668](../00668-branch-hook-noise-say-once-and-ledger/PLAN.md) (say a branch state once) becomes a part of this one.
- Plans 00116 and 00293 are done.

## Goals

- Any seat can measure what the daemon adds to a session, with the same command before and after a change.
- A note comes again only when its content changes.
- The generated block in `CLAUDE.md` stays within its own limit.
- A project learns where it spends tokens without need, from a measurement and not from a general reminder.

## Non-Goals

- No decision to refuse changes.
- Text that carries safety is not removed: it stays at least once in every session.
- No advice to projects before something is measured there.

## Tasks

### Phase 1: Measure

- [ ] ⬜ **Task 1.1**: A command that measures this for any seat: characters by event and by handler, how often, and how much of it is an unchanged repeat. Test: a made-up transcript with known sums.
- [ ] ⬜ **Task 1.2**: Measure a client seat too. The order of Phase 2 for clients follows from that measurement, not from ours.

### Phase 2: Say it once

A note comes again only when its content changes. In this order, by size on our own seats:

- [ ] ⬜ **Task 2.1**: The note of the simulated mode: record it, print nothing.
- [ ] ⬜ **Task 2.2**: The standing authorisations.
- [ ] ⬜ **Task 2.3**: The paused crons.
- [ ] ⬜ **Task 2.4**: The parts of the session start that did not change, and the second copy of its text.
- [ ] ⬜ **Task 2.5**: The general reminders to think.
- [ ] ⬜ **Task 2.6**: The branch states, by Plan 00668.

### Phase 3: What is loaded at every start

- [ ] ⬜ **Task 3.1**: The generated block in `CLAUDE.md` within its own limit.

### Phase 4: Refusals

- [ ] ⬜ **Task 4.1**: Short text first, detail behind the rule's id. No refusal gets weaker and none loses its fix.

### Phase 5: Projects

- [ ] ⬜ **Task 5.1**: Measure what wastes tokens in a project: long outputs, whole files read again, large instruction files.
- [ ] ⬜ **Task 5.2**: Advice from that measurement, given once.

## Success Criteria

- [ ] Characters per hour on the same seat, before and after, in figures, for one of our seats and one client seat.
- [ ] Every decision to refuse is the same before and after, shown by the unchanged tests of the guards.
- [ ] Text that carries safety is seen at least once in each session, shown by a test for each such text.
- [ ] Changelog and callout entries are in the pending-release holding area `CLAUDE/UPGRADES/UNRELEASED/`.

## Delivery & Milestones

- Nothing delivered yet.
