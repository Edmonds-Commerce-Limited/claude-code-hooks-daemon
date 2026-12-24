# Whole-reap follow-ups handoff (Plan 00665 Task 3.2a)

Commits on `fix/3.80.18-done-worktree-reap`: the Test commit (16de4b253), then the Fix commit (ef28fde33).

Done: items 1 to 5 and the F1 item 6.

- Open files: `OpenFiles` / `collect_open_files` / `open_files_fn` seam in `core/whole_worktree_reap.py`; `cmd_worktree_reap(open_files_fn=)`.
- One proof ref: fetched once, `rev-parse`d once to a SHA, judged against that SHA, named in the REAPED line as `proved against <ref> <sha>`.
- Submodule refusal names the path (index gitlink, else the modules entry).
- `count_reapable` is a dry count with no fetch and no moves; `HygieneRunner(reapable=)` and `run_summary(reapable=)` name `bin/hooks-daemon worktree-reap --reap --whole`.
- Help text states the 14-day pin lifetime; the release note has one bullet.
- Handler skips the scratch step and the kick for `is_synthetic_event`.

Left or to check:

- The reds were written together with the fix and committed afterwards, so the Test commit was not run red on its own.
- `count_reapable` uses `own_worktree_fn = repo`, so the checkout the hygiene runs from is never counted.
- The count runs in the background hygiene job, once per interval, with a 5s walk budget.
