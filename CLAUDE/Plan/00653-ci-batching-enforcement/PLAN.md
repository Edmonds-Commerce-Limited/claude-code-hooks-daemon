# Plan 00653: ci batching enforcement

**Status**: In Progress
**Created**: 2026-12-09
**Owner**: dev
**Priority**: Medium
**Recommended Executor**: Sonnet
**Execution Strategy**: Single-Threaded

## Overview

Owner request (hooks-daemon questions room): dogfood a project handler that
enforces the batched CI shape of [CLAUDE/QA.md](../../QA.md) ("The Batched
Integration Gate"), and promote it to a library handler if it proves itself.

On 2026-12-09 the coordinator opened one pull request per ticket (#588 to #613)
and then pushed fixes onto them, so every ticket cost one or more full CI runs.
QA.md already said to batch; nothing enforced it. Batch #615 is the corrected
shape. The evidence is in [EVIDENCE.md](EVIDENCE.md).

## Goals

- Deny `gh pr create` for a branch outside `batch/*` and `release/*` while another
  non-release pull request to main has CI queued or running, naming the open batch.
- Advise on a `git push` to a branch with an open pull request to main.
- A logged `# ci-urgent: <reason>` escape hatch for a genuine hotfix.
- Fail open when `gh` is unreachable; no `gh` call unless the command text matches.

## Non-Goals

- Blocking pushes: a push is advised only.
- Changing the CI workflows or their concurrency settings.
- Shipping it as a library handler in this plan (see Promotion Criteria).

## Tasks

### Phase 1: Evidence and handler

- [x] ✅ **Task 1.1**: Measure the day's per-PR CI load from `gh pr list` and `gh run list` (EVIDENCE.md)
- [x] ✅ **Task 1.2**: Tests first: `.claude/project-handlers/pre_tool_use/test_ci_batching_guard.py`
- [x] ✅ **Task 1.3**: Handler `ci_batching_guard.py` (rule `R-CI-BATCH-PR-CREATE`, priority 61), reusing `simple_commands`, `peel_command_wrappers`, `make_gh_runner`, `cached_gh`, `is_acceptable_reason` and `unknown_verdict_allow`
- [x] ✅ **Task 1.4**: Note it in `.claude/hooks-daemon.yaml` (project handlers are enabled by the master switch)

### Phase 1b: Close the gaps against the owner rules

Gap list: [JOURNAL/2026-12-12/043659Z-decision-16558b.md](JOURNAL/2026-12-12/043659Z-decision-16558b.md). Lands after v3.80.0.

- [x] ✅ **Task 1.5**: A project-level strictness setting, `mode:` in `ci_batching_guard.settings.yaml` beside the handler: `conditional` (the default, today's deny while another pull request's CI is busy) or `unconditional` (deny every pull request to main from outside `batch/*` and `release/*`, with no `gh` call). It changes only on the owner's ruling.
- [x] ✅ **Task 1.6**: Docs state the rule as a paraphrase, cited "owner rule, 2026-12-09", and state the strictness: owner ruling 2026-12-16, `conditional` (the default) with `unconditional` available. [QA.md](../../QA.md) holds the canonical text; [AgentTeam.md](../../AgentTeam.md) points to it.
- [x] ✅ **Task 1.7**: A reproducible counting recipe for the promotion criteria, with a second measurement ([EVIDENCE.md](EVIDENCE.md)).
- [ ] ⬜ **Task 1.10** (follow-up, review nit at 08d7bd759): the docs-tier diff reads the local branch ref, so a head that exists only on the remote, or a local ref behind it, is judged as before or on stale paths. Read `origin/<head>` when the local ref is missing or behind.
- [ ] ⬜ **Task 1.8** (follow-up, coordinator ruling): check "local QA on the ticket branch" when a ticket is merged into `batch/*`, for example by requiring a passing targeted `llm_qa.py` record for the ticket's head.
- [x] ✅ **Task 1.9**: Independent review, then a pull request titled "DO NOT MERGE until after v3.80.0" (#674). Four review rounds:
  - The first three requested changes, each fixed test-first at 9423a35e3, 57024a174 and d47222fa6: a create allowed when a push lookup failed first, attached flags, `--repo`/`GH_REPO`, compound commands, the urgent escape after a heredoc, and unplaced directories.
  - The fourth approved at d47222fa6. Its suggestions were applied at 76012d9e6: a word-boundary pre-filter, unplaced creates judged in the hook's directory, and the known limits written into the docstring.
  - Following a later coordinator ruling, an invalid settings file fails open to the default `conditional` mode with a visible warning, and only QUEUED, IN_PROGRESS and PENDING checks count as busy.
  - Fifth review requested changes at ed0f24b3b: a plan-only or docs-only pull request is now allowed in both modes, judged by the workflow's own docs-tier classifier (an unreadable diff is judged as before); a check QUEUED for over an hour no longer counts as busy. The one-letter `ci-urgent` reason is a follow-up issue on the shared helper.

### Phase 2: Dogfood

- [ ] ⬜ **Task 2.1**: Restart the daemon on main after merge and confirm the handler loads
- [ ] ⬜ **Task 2.2**: Record denies, advisories, `CI-URGENT` and `UNKNOWN-VERDICT ci_batching_guard` log lines over the next releases
- [ ] ⬜ **Task 2.3**: Decide promotion against the criteria below

## Promotion Criteria

Promote to a library handler only when, over the next three releases:

- CI runs per merged ticket fall to about one per batch (baseline below: about 1.8 QA runs per PR plus one main push run per merge).
- Every deny was a true positive: no deny on a batch, release or legitimately parallel pull request; any false positive is fixed and covered by a test first.
- `ci-urgent` is used rarely and each use names a real hotfix.
- `gh` fail-open stays rare (`UNKNOWN-VERDICT` lines) and the handler adds no measurable hot-path cost to ordinary Bash calls.
- The branch prefixes, base branch and busy-check states become config options, since another project names its batch and release branches differently.

## Success Criteria

- [x] Project-handler tests, ruff, black and mypy pass on the new files
- [ ] Promotion decision recorded with the dogfood evidence
- [ ] Any library-handler follow-up ships through the pending-release holding area like other unreleased work

## Delivery & Milestones

- Handler and plan: this branch's commit
