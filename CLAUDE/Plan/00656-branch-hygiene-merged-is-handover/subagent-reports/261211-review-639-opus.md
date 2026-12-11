# Review: PR #639 (head 66017505) - branch hygiene, merged is handed over

Reviewer: opus code-reviewer, read-only. Focus: correctness and data loss.
Verdict: REQUEST CHANGES (two blocking findings, both reproduced).

Probe: `261211-review-639-probe.py` beside this report (run from the worktree root:
`PYTHONPATH=src /workspace/.venv/bin/python <probe> <scratch dir>`). Output at head:

    handed: [('feat-a', 'refs/remotes/origin/feat-b'), ('fresh-agent', 'refs/remotes/origin/main')]
    removed: HandoverRemoval(local=('feat-a', 'fresh-agent'), remote=(), worktrees=(.../wt,), kept=())
    remote refs holding feat-a work: NONE
    local refs holding feat-a work: NONE
    after fetch --prune, refs holding it: NONE
    fresh worktree still exists: False

## Blocking

### B1. Local delete trusts a stale remote-tracking holder: unpushed work is destroyed (Confidence 95)

Location: `src/claude_code_hooks_daemon/core/branch_handover.py:165` (holder chosen from
`for-each-ref --contains` over `refs/remotes/<remote>/*`) and `:238` (`delete_branches(...,
targets=[handover.holder], content_tier=False)` with no `remote=`, so no live listing).
`branch_hygiene_runner.py:99` never fetches either.

The remote copy is safe: `delete_remote_branches` runs `prove_remote_merged`, which proves only
against the remote default and lines and re-checks the live tips of the name AND its anchors by
`ls-remote`, then deletes under a lease. The LOCAL delete has no such check. Its only evidence is
the local remote-tracking ref of the holder, which can be hours stale.

Failing scenario (reproduced): local-only `feat-a` (never pushed) sits inside a teammate's
`origin/feat-b`. Someone deletes or force-pushes (rebases) `feat-b` on the remote; this clone has
not fetched. The next prompt's background run deletes local `feat-a` against the stale
`refs/remotes/origin/feat-b`. The next `git fetch --prune` drops the tracking ref, and the commits
are left on no ref, local or remote (reflog/dangling only, then gc). The same applies when the
name's own remote copy was already deleted upstream: its remote tip is also stale.

Fix: before each local delete, verify the holder live: `ls-remote` the holder (one batched call)
and require its live tip to equal the tracking tip that was used for `--contains` (or to contain
the local tip after a fetch of it); refuse otherwise. Simplest equivalent: pass
`remote=config.remote` and make the classification fail when the holder's live tip differs, or
fetch `--prune` the remote at the start of the run and re-list. Add a test with a holder deleted
and force-pushed on the remote by a second clone.

### B2. A branch with no commits yet, and its clean worktree, is removed under a live agent (Confidence 90)

Location: `branch_handover.py:158-172` (no "ahead of its fork point" requirement) and `:228-236`
(worktree removed when clean).

Failing scenario (reproduced): an agent runs `git worktree add -b fresh-agent <path> main` (or the
harness's isolated dispatch does) and has not committed yet. Its tip equals `origin/main`, so R1
calls it handed over; within the 10-minute throttle the run removes the clean worktree and the
branch. The agent's cwd vanishes and its next edit or commit fails, or it recreates files outside
any checkout. The same hits a branch just pushed to open a PR before the first commit, and the
remote copy too when the default proof accepts it. Nothing is lost on disk because the tree was
clean, but this deletes active work places, which is exactly the "running agent" case R4 says
git must decide; git does decide here, and decides wrongly, because a tip equal to the holder's
is a NEW branch as often as a merged one.

Fix: require the branch to have carried work: its tip must not equal the holder's tip at the
time of creation, or more simply, skip a branch whose tip is reachable from the default AND whose
reflog shows no commit of its own (`git reflog show <branch>` has only the "branch: Created from"
entry), and skip any worktree whose HEAD reflog or index mtime is younger than the run interval.
Add a test: fresh worktree at the default tip survives the run.

## Important

### I1. Remote half of R1 is narrower than the PR claims, and its refusals are silent (Confidence 85)

Location: `branch_handover.py:211` and `HandoverRemoval.summary` (`:70`), which ignores `kept`.

`delete_remote_branches` proves against the remote default and integration lines only, so a remote
copy held only by another feature branch (twin tips, chain A in B) is refused and kept; the local
copy is deleted. That is safe, but the PR body says such branches are removed "local and remote"
and marks blocker #10 Closed. The `kept` reasons are computed and dropped: nobody learns why
`origin/twin-a` stayed. Fix: either correct the PR body and release note (#10 closed for the local
copy only) or report `kept` count in the one line; add a test for a feature-held remote copy.

### I2. Worktree removed before the local proof re-runs (Confidence 75)

Location: `branch_handover.py:233` precedes `:238`. If `delete_branches` then refuses (the tip moved,
an agent committed between the scan and the delete), the branch stays but its worktree is gone.
The tree was clean so nothing is lost, but an agent working in it loses its place. Fix: classify
first (`delete_branches(..., dry_run=True)`), remove the worktree only on acceptance, then delete.

## Suggestions

- Concurrency: `HygieneRunner` keys runs by `str(repo)` (`branch_hygiene_runner.py` `kick`). If a
  daemon resolves a linked worktree as its project root, two runs on one repository can overlap.
  Ref deletes are lease- or proof-guarded, so this is noise, not loss; key by
  `git rev-parse --git-common-dir` to make it one run per repository.
- R3 thresholds differ by one: `branch_creation.py:1253` `open_over_cap` uses `>` while the existing
  `over_cap` uses `>=`; the new-work refusal (`branch_creation_guard.py:200`) also uses `>`. Consistent
  with "over the cap" but worth one boundary test each (count == cap allows dispatch and creation
  of dormant/merged pools).
- `branch_creation_guard.py:212` stores `_new_work_lines` on the handler instance between
  `matches` and `handle`, and counts the open pool on every Agent/Task call; fine if the daemon
  dispatches serially, otherwise a shared-state race.

## Checked and fine

- Twin tips and chains: greedy order plus "survivors = common - removing" never names a holder
  removed in the same run; a dropped candidate only makes the run more conservative.
- Default unknown: `sweep_handed_over` returns nothing when `origin/HEAD` is unresolved, and
  `prove_remote_merged` refuses on a mismatch. Default, protected, exempt and integration lines
  are filtered by `policy_refusal(refuse_lines=True)` and again by `protected_names` in the delete.
- Remote delete is re-checked against the live tip (ls-remote of name and anchors) and leased.
- The runner acts only on `ProjectContext.project_root()` (or the explicit override), never cwd.
- R3 does not weaken an over-cap refusal: the WIP-cap creation block and parked cap are unchanged;
  dormant and merged pool refusals now require the open pool over cap, as R3 specifies.
- R4 removes the stop-gate hand-over; this tightens (more stops refused), it weakens nothing.

