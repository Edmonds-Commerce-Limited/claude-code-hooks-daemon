**Verdict: PASS.** I found no automatic path in 533b2fffb or 4e1f131b3 that can lose a commit existing nowhere else.

**GO-BLOCKING:** none.

**Tests:** `test_ref_names.py` and `test_ref_rewrite.py` at 4e1f131b3: 192 passed. A second run (`test_branch_cleanup_bulk.py`, `test_worktree_reap_live_default.py`, `test_remote_default_single_live_read.py`) was still running in the background when I wrote this, so I have no result for it. The worktree was clean at 4e1f131b3. No probe repo was created, so there is none to delete. No guard refused anything I needed. Two greps were refused as unplaceable `cd`/`git -C` path checks; I re-ran them with absolute paths and did not work around anything.

# Re-check 1, "no automatic loss": 533b2fffb + 4e1f131b3

## 1. Remote-tracking refs used as proof
- **Local delete** (`branch_delete_decision.py:388-393, 473, 507-531`): a tracking ref proves a merge only when it equals the live remote tip from ls-remote (`:207-224`). An unreadable remote refuses every delete. The executor deletes only at the proven tip, after a symref check and a checkout check (`branch_delete_exec.py`). A ref the remote no longer holds cannot be the proof.
- **A holder another work branch** (local scope only): the holder is live at delete time. A remote branch is deleted automatically only when the default, an integration line or `release/*` holds it (`:420-424`), and those lines are never deleted before the default holds them (`:102-108`). So the containment chain always ends in a line that survives.
- **Holder copies** (`holder_refs.py:52-75`, `fetch --prune`): the destination is a private namespace. Handover containment reads them only to judge "carried", never as delete proof (`branch_handover.py:152-183`).
- **Idle-agent reaper** (`idle_agent_worktrees.py:60-79`): requires the default to hold HEAD and the tracking default to equal the live tip, plus the reflog and per-worktree-ref checks. The branch itself is not deleted.

## 2. Forced fetch into a local branch
None. Every automatic fetch writes outside `refs/heads`:
- ledger, `active_wip.py:179`
- keep notes, `branch_keep.py:269`
- holder copies
- seed base into the default's tracking ref, `worktree_create_handler.py:462`
- plans-meta, non-forced, `plans_meta.py:301, 697`
- `fetch_all --no-prune`, `git_sync.py:378`

The local refs that are moved are compare-and-set: the ledger ref, `branch_park`, the plans-meta create with an empty old value, and the create-undo `update-ref -d` at `expected_tip`.

## 3. A failed git check read as safe
- `_ref_status` and `_run_batch` (`branch_cleanup.py:243-257, 1761, 1846-1857`) are correct.
- Every `--is-ancestor` that leads to a delete counts only exit 0 as yes: `branch_delete_decision.py:263`, `branch_safety.py:434`, `merged_worktree_disposal.py:612-616`, `ref_rewrite.py:397-401`. A false "no" only keeps the branch.
- Other unreadable answers all keep: `_Containment` gives no holders, `_on_default_chain` counts as on the chain, a failed reflog read is not carried, `_live_holders` holds nothing, `_locked` is True, `unique_commit_reason` gives a reason, `checked_out_refusal` refuses.
- `_gone_everywhere` (`branch_hygiene_runner.py:319-331`) reads a timeout as "gone", but it only drops a bookkeeping record. Nothing is deleted. NOT-BLOCKING, pre-existing.
- `branch_block.py:386` reads a failed tip read as "resolved". It is not a delete path.

## Fix 4e1f131b3
(a) The fix is correct. Exit 0 means a branch, exit 1 moves on to the tag check, and anything else raises. `_judge` turns that into `_Unresolved`, and line 461 turns it into a refusal. A failed tag check returns `branch`, and `_judge` then reads the real branch (`:385-389`). Since it already knows the branch is absent, that means a create, which is allowed. When the tag check succeeds, the result is None, which is also allowed. So a failed tag check allows nothing the success path does not: it cannot overwrite a branch. This is a typed-command guard, not an automatic path.

(b) Your sweep is confirmed. I checked `detached_head_commit_guard:256` (False reaches the authoring refusal at `:308-311`), `worktree_side:938`, `_head_branch:339-346` and `ref_rewrite:385-401`. One site to add, which is safe: `delete_local_branch` in `branch_delete_exec.py` refuses on any symbolic-ref exit other than 1.

## NOT-BLOCKING findings (pre-existing, same in 2df7c1dfc and release/3.80.0)
**N1.** `_remove_worktree` (`branch_cleanup.py:1273`) and `idle_agent_worktrees.py:113` call `unique_commit_reason` without `live_heads_fn`. In those calls a stale remote-tracking ref counts as a holder. The typed reap (`worktree_reaping.py:999`) does pass a live check.
- Repo state: the remote deletes or force-pushes branch X. The local tracking ref still holds commit C, and so does a worktree's reflog.
- An automatic sweep or reap removes the worktree, so only the stale ref holds C.
- A later pruning fetch then drops C: either the status-line `git fetch --quiet` (`git_branch.py:384`) under a user's `fetch.prune=true`, or a typed prune.
- Fix: pass `LiveReads` at both sites.

**N2.** In live mode, `_stale_tracking_refs` (`worktree_side.py:925-948`) excludes only `refs/remotes`. Holder copies under `refs/hooks-daemon/holders/*` still count as holders. That namespace is empty by default.
- Fix: add that prefix to the stale-ref check.

**N3.** `_gone_everywhere` reads a timeout as "gone" (it only drops a record).
- Fix: make the read three-state.
