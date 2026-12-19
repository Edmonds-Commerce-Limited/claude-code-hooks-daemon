# Plan 00663: Remote-delete agent routes (#605)

**Status**: Not Started
**Created**: 2026-12-12
**Owner**: dev
**Priority**: Medium
**GitHub Issue**: #605, #937, #814
**Recommended Executor**: Opus
**Execution Strategy**: Single-Threaded

## Overview

Owner rule, carried by #605: an agent may remove a branch that is merged. Today the guard allows a remote delete through `git push --delete` (also `-d` and `:<branch>`) when `prove_remote_merged` holds, or when `_surviving_holder` finds another remote-tracking ref holding the tip. Four shapes still have no agent route, so they fall to the owner:

1. `gh api -X DELETE …/git/refs/heads/<b>` (also `--method DELETE`). `destructive_git._deletes_a_ref_outside_git` reads it only as "names a deletion" and never runs the merged proof.
2. A tag holding the tip. `remote_branch_proof._surviving_holder` reads only `refs/remotes/<remote>/`.
3. An unmerged branch that never had a pull request. `branch_reject_remote` accepts only a pull request that closed unmerged with its head at the tip.
4. A branch in another repository, such as a nested clone. `branch-reject request --remote-only` and `delete-branch --remote-only` judge only the project's own repository.

Gap 3 of the issue (the advice text) is already met on main: `_remote_delete_note` names `delete-branch --remote-only` and the reject route before anything else. This plan only pins it with a test (Phase 5).

Held until after the v3.80.0 release (Plan 00662). .4 reviews this plan before any code.

## Goals

- Each delete shape gets the verdict the same branch gets through `git push --delete`: allowed on the same proof, refused with the same agent-route advice.
- A tag on the live remote that contains the tip counts as a surviving holder.
- An unmerged remote branch with no pull request, and one in a nested clone, can go to the reviewer vote. Nothing is removed without either a machine proof or the decider's verdict.

## Non-Goals

- No new delete without proof. Every relaxation reuses an existing proof or the existing vote.
- No tag deletes. Deleting a tag stays refused, as today.
- No `gh api` writes other than ref DELETEs, and no repositories reached only over the network that the project has no clone of.
- No change to `git push --force`, a `+` refspec, or any default-branch protection.

## Tasks

### Phase 1: `gh api` DELETE through the merged proof

- [ ] ⬜ **Task 1.1**: Tests first. Each of these is allowed when the branch is proven merged, and denied with the `_remote_delete_note` advice when it is not:

  - `gh api -X DELETE repos/<o>/<r>/git/refs/heads/<b>`;
  - the same with `-XDELETE`, with `--method DELETE`, and with `--method=DELETE`;
  - `repos/{owner}/{repo}/…` placeholders.

  These are denied whatever the proof says:

  - a `git/refs/tags/` path;
  - a default, exempt or protected branch;
  - a `<o>/<r>` that matches no remote URL of the repository the command runs in;
  - a command or process substitution;
  - a `--hostname` the remote does not name.

- [ ] ⬜ **Task 1.2**: Parse the ref path and resolve `<o>/<r>`, or the placeholders, to a remote of the directory the command runs in. Then feed the branch to the same `prove_remote_merged` call, with `also_deleting`, so it gets the same verdict as a push delete. Anything that cannot be resolved keeps today's deny, through `_unverified`.

- [ ] ⬜ **Task 1.3**: Check how `human_approval_check` reacts to this command shape once the guard allows it. A proven delete must not then be stopped by the approval handler, and an unproven one must not be allowed by it.

### Phase 2: A tag as a surviving holder

- [ ] ⬜ **Task 2.1**: Tests first.
  - An annotated tag and a lightweight tag on the remote that contain the tip make the branch deletable.
  - A tag that exists only locally does not.
  - A tag the same command deletes does not.
  - A tag whose live remote object differs from the local one does not.
- [ ] ⬜ **Task 2.2**: In `_surviving_holder`, list `refs/tags/` with `--contains` beside the remote-tracking refs. Confirm the chosen tag by `ls-remote --tags <remote> <tag>` (the peeled `^{}` object) before it counts, the way a remote-tracking holder is anchored.

### Phase 3: `branch-reject request --remote-only` with no pull request (owner review)

This phase loosens a delete guard, so it waits on the owner's coordinator-behaviour review before it is built. Phases 1, 2, 4 and 5 tighten or are neutral, and proceed after the release.

- [ ] ⬜ **Task 3.1**: Tests first.
  - A branch for which `gh` lists no pull request in any state goes to the vote.
  - An OPEN pull request still refuses.
  - A MERGED pull request still points at the merged proof.
  - A CLOSED pull request whose head differs from the tip still refuses.
  - A `gh` failure or timeout refuses and is never read as "no pull request".
- [ ] ⬜ **Task 3.2**: Add the no-pull-request state to `branch_reject_remote`. The reviewer and decider prompts state that no pull request exists, so the vote weighs the branch content alone.

### Phase 4: `--repo <path>` for a nested clone

- [ ] ⬜ **Task 4.1**: Tests first.
  - `branch-reject request <b> --remote-only --repo <path>` and `delete-branch --remote-only <b> --repo <path>` judge the clone at `<path>`: its remote, its default branch and its pull requests, for a GitHub remote.
  - A `<path>` outside the project, or one that is not a git work tree, is refused.
  - A record made for one repository never authorises a delete in another.
- [ ] ⬜ **Task 4.2**: Thread the repository through the reject store and the delete. Records are keyed by the repository's git common dir and remote URL as well as the branch name. Reuse the common-dir reading from #614 (Plan 00662 Task 3.6).
- [ ] ⬜ **Task 4.3** (#814): Tests first, then widen `--repo <path>` beyond remote-only deletes, for a clone **with no daemon install of its own**:
  - `delete-branch <b> --repo <path>` (local) and `branch-sweep --clean --apply --repo <path>` judge that clone with the caller's own guard rules and proofs, and need no `.claude` directory or venv in it.
  - `worktree-reap` and `delete-branch` run from a linked worktree of another repository judge that repository, not the main project.
  - Nothing the daemon writes (inventory caches, records) lands inside the foreign clone. Records live in the caller's own state, keyed as in Task 4.2.
- [ ] ⬜ **Task 4.4** (#814): A stand-alone clone under the project (not a worktree) whose branches are all proven merged or held on its remote, with a clean tree apart from regenerable ignored content, has a sanctioned removal route through the same proofs. Anything unproven is refused with the reject-vote route named.

### Phase 5: Advice pinned

- [ ] ⬜ **Task 5.1**: Add a test that every remote-delete deny names `delete-branch --remote-only` and `branch-reject request … --remote-only` before any line that asks a person. That covers the push, `gh api`, unverified and placement-problem paths. Gap 3 of #605 is then held by a test.

### Phase 6: Coordinator approval of a rhetorical removal, and a verified human yes (#937)

A branch removal sometimes needs a decision nobody seriously disputes: a leaked branch, or a merged branch that still blocks a pool. Today only a verified human can make it, so seats wait on an owner for a formality. The fedora-desktop owner asked for the coordinator to settle these (Q126, 19 Dec 14:54:41Z, verified human), verbatim:

> "I do think that the coordinator itself shoudl be able to approve this kind of stuff when it is fairly rhetorical"

The same path also refuses a real human approval: `delete-branch --approval` accepts only the exact reply `delete <branch>`, so a verified "yes" to a thread whose headline names the exact branch and tip is refused (#937, `_thread_tip` in `core/branch_approved_delete.py`).

Scope, as the hooks-daemon coordinator set it:

- The team coordinator may approve a **rhetorical** removal: a leaked branch, or a merged-but-blocking one.

- Each approval is recorded with the coordinator's own reason, and the restore line (`git push <remote> <sha>:refs/heads/<branch>` or the local equivalent) is printed at removal.

- It is **opt-in per project** in config, off by default.

- It never covers secrets, permissions, history rewrites or visibility changes.

- It never covers a branch with unmerged work that no independent vote has judged. The coordinator's approval replaces the human's word, never the merged proof or the three-vote route (Plan 00637).

- [ ] ⬜ **Task 6.1** (being built under #937 by the dc seat as a standalone fix; rebuild here only if that fix does not land): Tests first for #937. A verified human reply that agrees, to a questions-room thread whose headline names the exact remote, branch and full 40-hex tip, is accepted. Agreement is a closed list: the reply, trimmed and lowercased, must equal one accepted word ("yes", "approve", "approved", "go ahead"), and only under a headline in the canonical form `Delete <remote>/<branch> at <40-hex tip>`; a headline such as "Keep <remote>/<branch> at <tip>?" or an either/or question is refused for a bare agreement, and anything else is refused, including "yes but not yet", "yes?" and "go ahead with the other one". No natural-language judgement. These are refused too: a headline naming another remote, branch or tip; a short SHA in the headline; a verified human reply in another thread, even one naming the branch in its own text; a reply by anyone but a declared human; an answer teamchat cannot verify. Each refusal names what did not bind: the thread, the remote, the branch, the tip, the sender or the agreement. The exact `delete <branch>` reply keeps working as today.

- [ ] ⬜ **Task 6.2** (being built under #937 by the dc seat; this phase checks it landed): Change `_thread_tip` and its caller to take the remote, branch and full tip from the headline (the coordinator's words) as `teamchat verify` returns it, never from the delivery envelope, and the agreement from the human's verified reply, using the superset-tolerant verify parse from #906. The headline judged is the one in force when the human answered, never one edited afterwards. When that headline cannot be shown, refuse with a message asking for a fresh question.

- [ ] ⬜ **Task 6.3**: Tests first for the coordinator route. With the config key off, nothing changes. With it on, a removal is allowed on a verified coordinator-role answer naming the branch, the tip and a reason only when the branch is:

  - **leaked**: held only on the remote, with no local copy, no creator record (the branch-touch recorder's record that a session made the branch, the record the branch inventory's orphan check reads) and no open pull request. Task 6.3 also tests a remote-only branch that has a creator record, and refuses it; or
  - **merged but blocking**: proven merged by the shared delete decision (Plan 00666) and still counted in a pool.

  Refused even with the key on: unmerged work with no vote verdict, a default, protected or exempt branch, any tag, and any command that also rewrites history, changes visibility or touches permissions or secrets.

- [ ] ⬜ **Task 6.4**: Build the route in `human_approval_check` (Plan 00634) as a second approver kind, configured like Plan 00502's approver setting so the two designs stay one concept. The removal record carries the approver kind, the coordinator's handle, the cited id, the reason and the restore line, and `branch-removals.jsonl` keeps it.

- [ ] ⬜ **Task 6.5**: Docs. Name the key, the two rhetorical classes and every exclusion in the handler guidance and the branch hygiene guide, and say plainly that it is opt-in.

## Risks

Folded in from .4's plan review:

- **A tag the agent pushes itself.** With Phase 2 as first drafted, `git tag k <tip>; git push origin k; git push --delete origin <b>` would make any branch deletable. Nothing would be lost, but unmerged work would leave the branch pools for a tag namespace nobody sweeps. Mitigation: only a tag that a published GitHub release names counts, read live with `gh release view <tag>` (an answered "not found" or any `gh` failure means it doesn't count), and never a tag the same command creates or pushes. Pushing a version-shaped tag in an earlier command therefore vouches for nothing until a release is published for it, which only the release pipeline does. Phase 2 adds a test for each.

- **Other `gh api` ref-delete routes.** These include `gh api graphql` with a `deleteRef` mutation, an `X-HTTP-Method-Override: DELETE` header, a lowercase `--method delete`, a full `https://api.github.com/repos/…` URL, and `GH_REPO` or `GH_HOST` in the environment. Phase 1 proves that each one is either judged like the REST DELETE or denied. A route left unparsed is never allowed.

- **Ref-path decoding.** `heads/feat/x` and `heads/feat%2Fx` decode to the same branch before the proof runs. A path holding `..`, an empty segment or a trailing slash is refused, so the proof and the delete always name exactly the same ref.

- **Pull-request lookup.** The "no pull request" check lists with `--state all`, uses a limit above one page, and matches the head owner as well as the branch name. A fork's pull request with the same head name does not count. Phase 3 adds a test for it.

- **The delete runs in the nested clone.** `git -C <path> push --delete` and `cd <path> && …` are judged against that clone's remote and record, never the project's. Phase 4 adds a test for each spelling.

- **Time between proof and delete.** The gap between the proof and the remote delete is the same accepted residual as on the push route, and is recorded here so it isn't rediscovered.

- **A wrong repository match on `gh api`.** The command names owner and repo, not a directory. A loose match could prove a branch in one repository and delete it in another. Mitigation: match the remote URL exactly, with host, owner and repo normalised; refuse on no match or on several matches.

- **Tags are movable.** A tag can be moved or deleted later, after it vouched for a branch. Mitigation: the tag is confirmed live at judgment time, and a tag delete stays guarded. A forced tag move on the remote is outside the guard's view; record it as an accepted residual.

- **"No pull request" versus "`gh` could not answer".** Reading a failure as "none" would open the vote on a branch with an open pull request. Mitigation: only an answered empty list counts; every `GhError` refuses.

- **Cross-repository records.** A `--repo` record must never satisfy a delete in the project, or the reverse. Mitigation: the repository key is part of the record and of the lease check, with a test for each direction.

- **The coordinator approves its own seat's removal.** A coordinator could remove a branch its own team made on its own word. Mitigation: the route covers only the two rhetorical classes, both machine-checked, and every approval is journalled with its reason and restore line, so a wrong call is visible and reversible.

- **"Rhetorical" stretched.** A future change could widen the classes until unmerged work goes on a coordinator's word. Mitigation: Task 6.3's refusal tests pin the boundary, and the Success Criteria forbid changing them without an owner ruling.

- **Interaction with the approval handler.** Two handlers judge the same `gh api` command, and a mismatch shows as either an unexplained deny or an unintended allow. Mitigation: Task 1.3 tests the pair together.

## Success Criteria

- [ ] Every Phase 1 to 5 test passes; the destructive-git, remote-branch-proof and branch-reject suites pass unchanged.
- [ ] A merged branch deleted through `gh api` and through `git push --delete` gets the same verdict, shown by one parametrised test.
- [ ] No test that refuses a delete today is changed to allow one, except where a phase above names the case.
- [ ] .4 has reviewed this plan before Phase 1 starts, and the implementation before it merges.
- [ ] The change ships through the pending-release holding area `CLAUDE/UPGRADES/UNRELEASED/release-notes/`, with a callout naming the new routes.
- [ ] Phase 6 is off unless the project config turns it on, and with it on, unmerged work with no vote verdict is still refused (Task 6.3 tests).
- [ ] The Task 6.3 refusal tests are not changed to allow a case without a verified owner ruling.
- [ ] #937 gets an implementation summary once it is on main, and go-qa-ci's refused approval run is re-run with the same Q126 id.
- [ ] #605 gets an implementation summary and is closed once it is on main.

## Delivery & Milestones

- Plan drafted for #605, held for after v3.80.0.
- Phase 6 added for the coordinator-approval design and #937 (v3.80.8 group).
