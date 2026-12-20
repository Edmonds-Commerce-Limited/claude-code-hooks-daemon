# Plan 00662: v3.80.0 release, Sunday checklist

**Status**: Complete
**Created**: 2026-12-12
**Owner**: dev
**Priority**: High
**Recommended Executor**: Opus
**Execution Strategy**: Main thread (release seat)

## Overview

The v3.80.0 release prep (branch `release/3.80.0`, held at e60ded4ea) was cut from main ad433acb4 and parked by the owner's decision until Sunday 13 December 2026. A local rehearsal against main d177842cc rebased the three prep commits cleanly except for the niggle ledger, and found what the prep commit no longer covers: everything merged after it was cut.

This plan is the checklist the release seat works through on Sunday, after the batch has landed and main is green, before `release-authorise` consumes the standing grant. It lives on the release branch so it survives a context reset and ships with the release it describes.

## Goals

- The release ships notes, guide and config snapshot that cover every pull request merged up to the release cut.
- No niggle number on the release branch collides with one on any remote branch.

## Non-Goals

- Changing release behaviour, the grant grammar or any gate (N965 lands after Sunday).
- Publishing anything before Stage 0 passes.
- Merging the held pull requests #670, #671, #674, #681 and #682 (Dependabot; #682 bumps black, which can reformat code and fail the release branch's QA). The Plan 00664 guard branch (`plan/recursive-read-certain-roots`, seat .4) is held as well. They wait until v3.80.0 is out.

## Tasks

### Phase 1: Rebase and regenerate (before release-authorise)

- [x] ✅ **Task 1.1**: Fetch, then merge origin/main into `release/3.80.0` with `git merge --no-ff` (never local main, never a rebase: the branch is already pushed, and a rebase would need a force push). Expected conflicts: the Plan 00474 niggle ledger and its status index (keep main's entries; the release's Claude Code review niggle is N966, past N965, the highest on any remote branch on Saturday; renumber again if a remote branch has passed it), and `CLAUDE/Plan/README.md` (keep main's side and add only the 00662 row; drop the release branch's stale 00657 row, which main has archived). Saturday's rebase onto a599d4b94 resolved both; Sunday's rebase picks up only what merged since. The branch tip is backed up on origin as `refs/backup/release-3.80.0-sat` (moved fast-forward only with each release-branch commit, never with a `+` refspec; it equals the pushed `release/3.80.0` tip), a namespace branch hygiene does not read as a holder.
- [x] ✅ **Task 1.2**: Regenerate CHANGELOG `[3.80.0]` from every pull request merged since the last release, including at least #656, #659, #662, #663, #665 and #667, plus whatever lands before the cut (#664, #660, #668, #651 and any later ones). Rewrite the italic summary line to name them. Saturday: done for every pull request through #672; Sunday adds later merges (#651's #673 and #669 at least). The secret-file guard fix landed as #676 (merge 0cae2db25). Cite it in these neutral words only: "Fixed: tighten recursive-read root resolution in the secret-file guard (#676)", nothing more. #680 (merge fe3ef3778, merged-worktree disposal keeps a nested git repository, #679) also goes in.
- [x] ✅ **Task 1.3**: Move every callout still in `CLAUDE/UPGRADES/UNRELEASED/release-notes/` (007 to 010 at least: never commits CLAUDE.md, single-branch repository mode, scratch swept with branch hygiene, and any added later) into `CLAUDE/UPGRADES/v3/v3.79.0-to-v3.80.0/release-notes/`; cover them in the guide text and in `RELEASES/v3.80.0.md`; decide whether single-branch mode needs a post-upgrade task. Saturday: 007 to 010 moved and covered, with the config manifest gaining `scratch.sweep.auto_apply`, `scratch.finished_quiet_seconds`, `seed_from` and the deprecated `branches.home_commit`; single-branch mode needs no post-upgrade task, because it is opt-in and the default is unchanged.
- [x] ✅ **Task 1.4**: Regenerate the config surface with `scripts/release/write_config_surface.py --release 3.80.0`, so `config_surfaces/v3.80.0.json` equals `current.json` (Step 13 refuses otherwise once the stale-snapshot gate is merged). Before regenerating, run that gate's `check_release_surface` against the tree and see it refuse `surface-stale`; after, see it pass.
- [x] ✅ **Task 1.5**: Set the release date to Sunday's in the CHANGELOG heading and in `CLAUDE/UPGRADES/config-changes/v3.80.0.yaml`.
- [x] ✅ **Task 1.6**: Rerun the version-bump completeness and shipped-config-surface tests and the repo-hygiene selection on the rebased tree.

### Phase 2: Release

- [x] ✅ **Task 2.1** (done: v3.80.0 is tagged and published): `release-authorise` on the standing grant, then `invoke.sh` and Stage 0, then the full pipeline; the CHANGELOG review goes to seat .4 in its main thread. The grant is hooks-daemon teamchat event `$OnLG74_nfLU625hOozBKr82QGfJRCihThia4ldKSIyQ`: a verified human message in the questions room, "/release grant minor accept-wip until 2026-12-14T06:00Z", 1 use. Run `bin/hooks-daemon release-authorise --teamchat '$OnLG74_nfLU625hOozBKr82QGfJRCihThia4ldKSIyQ' --team hooks-daemon --args minor accept-wip` only at Sunday's Stage 0, then the `invoke.sh` line it prints, keeping its `teamchat:` token. Running `release-authorise` counts no use (only Stage 0 consumes one), but it writes the authorisation file, so it waits until Sunday. There is no check mode. On Saturday a read-only check through the module's own `parse_grant`, `_check_grant_scope` and `_grant_uses` showed: scope minor accept-wip accepted, inside the grant window, 0 of 1 uses spent.
- [x] ✅ **Task 2.2**: Report the tag and release URL to the coordinator.
- [x] ✅ **Task 2.3** (closed by the coordinator's ruling: the backup refs stay; every one is an ancestor of the default branch, holds nothing unmerged, takes no pool slot, and no guarded route deletes a `refs/backup/*` ref): Once v3.80.0 is tagged, remove the backup ref `refs/backup/release-3.80.0-sat` from origin so it doesn't linger. A remote ref delete is guarded, so if the guard refuses, report its exact message to the coordinator rather than working around it.

### Phase 3: Post-release landings

Review fixes to apply on each unit before it lands (.4's independent reviews; reports on the coordination repo's `evidence/secreview-664-r5`, under `reviews/post380/`):

- A and C: LGTM, no change.
- B: replace the stale N964 cites with N975 (`release_authorise.py` lines 75, 77, 235; `test_release_authorise.py` line 840); add `auto` to `_LINE_TO_SEND`; allow only 1 edit for targets of 4 letters or fewer, so `/release to` gets no `auto` hint.
- D: one advisory when detached worktrees could not be checked (unreadable reflog or spent budget); include prunable worktrees; tests for the unreadable, budget and prunable paths.
- E (blocking): add a release-note fragment under `CLAUDE/UPGRADES/UNRELEASED/release-notes/`; optionally test the unreadable-directory and linked-worktree paths and reuse `_is_foreign`. The #614 close carries a neutral comment: the nested clone is fixed by unit E; for `archive/*`, set `branches.exempt: ["archive/*"]` (present since v3.72.0) or use the non-branch `refs/archive/*` namespace. No new issue.
- Plan 00663: owner review, not approved. It waits for the owner's decisions D1 (Phase 3), D2 (holder tags) and D3 (gating), and must not land before them.

The backup stack `refs/backup/w651-stack` is split at its commit boundaries into one ref per unit, on origin and locally. A unit becomes a branch only when it is pushed, so nothing waits in a branch pool. Land the units in this order, each with `gh pr merge <n> --merge --match-head-commit <full sha>` once CI is green and .4 has reviewed it. Before each push, fetch, merge origin/main into the unit (never a rebase), renumber any niggle a remote branch has passed, and rerun the unit's tests.

Closure check: every unit's backup ref below, and `refs/backup/w651-stack`, is an ancestor of the default branch with no unmerged patch (`git cherry`), so every unit has landed.

- [x] ✅ **Task 3.1**: Unit A: name the closest valid line when a `/release` argument is refused (N964). Ref `refs/backup/post380-a-n964-closest-line` (b777d6cf5). Run `git branch n964-closest-line refs/backup/post380-a-n964-closest-line`, push it, and open the pull request.
- [x] ✅ **Task 3.2**: Unit B: "auto" means no bump, and a symbol after the arguments is refused (N975, N976), with the N974 to N976 ledger records. Ref `refs/backup/post380-b-n975-n976-auto-symbol` (abebbbc1d), which builds on unit A. Branch and push it after unit A merges; its pull request then shows only its own commits.
- [x] ✅ **Task 3.3**: Unit C: the N977 ledger record (detached-HEAD commits held by no ref). Ref `refs/backup/post380-c-n977-record` (d2f2afb30, the stack's tip), which builds on unit B and also carries N978 (should `refs/backup/*` count toward a branch pool). N977 already cites #678; before pushing, add the unit D pull request number to it.
- [x] ✅ **Task 3.4**: Unit D: the stop guard names a detached worktree whose commits only its HEAD reflog holds (#677, the stop-guard half). Ref `refs/backup/n977-stop-guard` (53aea4bd4), based on main, independent of A to C, so it can go up beside unit A. Its pull request says "Addresses #677". Once it merges, close #677 with a summary.
- [x] ✅ **Task 3.6**: Unit E: the branch pools judge only this project's repository, so a branch made in a nested clone of another repository is not refused (#614). Ref `refs/backup/post380-e-n614-nested-clone` (5337513bf), based on main and independent of A to D. Its pull request says "Addresses #614"; once it merges, close #614 with a summary. The #679 fix (pull request #680) is not a unit here: it may land before the freeze.
- [x] ✅ **Task 3.7** (its backup ref is an ancestor of the default branch): Plan 00663 (#605 remote-delete agent routes) is held as `refs/backup/post380-plan-00663-n605`. Phase 3 of it is marked owner review, and .4 reviewed the plan; fold that review into its Risks before landing. Check that no other branch took plan number 00663 first.
- [x] ✅ **Task 3.8** (handed on: the coordinator gave the four closes to the release seat, after the v3.80.10 batch merges; each issue was filed by this project, so it closes on merge, and #677 is closed only once its worktree-reap half is confirmed fixed as well): After the release, post a summary comment and close each of: #608 (steps 1 to 5 merged; the nested-repository disposal residual became #679); #677 (once unit D merges); #614 (once unit E merges); #679 (once its fix, pull request #680, is on main). The comments go out only after the tag.
- [x] ✅ **Task 3.5** (closed by the coordinator's ruling: the backup refs stay, as for Task 2.3): As soon as a unit's pull request is open (its branch now holds the work), delete that unit's backup ref from origin and locally; delete `refs/backup/w651-stack` once units A to C are all up. These are remote ref deletes, which are guarded; if the guard refuses one, report its exact message to the coordinator.

## Success Criteria

- [x] CHANGELOG `[3.80.0]` lists every pull request merged before the cut.
- [x] The pending-release holding area `CLAUDE/UPGRADES/UNRELEASED/release-notes/` holds no callout after the move (README only).
- [x] `config_surfaces/v3.80.0.json` is byte-identical to `current.json` at tag time.
- [x] No niggle number on the pushed release branch exists on another remote branch.

## Delivery & Milestones

- Rehearsal 1 against main d177842cc: conflicts in the niggle ledger only; gaps recorded as Tasks 1.2 to 1.5.
