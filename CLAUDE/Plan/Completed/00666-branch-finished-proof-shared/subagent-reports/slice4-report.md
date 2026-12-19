# Slice 4 report: the unstarted grace covers an allow-empty-only branch

Venv: `untracked/scratch/v313` (in the worktree). Targeted pytest, ruff, black and mypy only.

## Cause (confirmed)

Three things stopped the unstarted grace from holding a young `--allow-empty` branch:

1. `branch_reflog.judge_unstarted` counted the reflog `commit:` entry of the empty commit as work.
2. `branch_inventory._unstarted_verdict` required the REAL tip to sit at a target tip. An empty-topped branch sits one
   commit above it, so the check returned before any age was judged.
3. The pass's one reflog read names only branches ancestry lists as merged. An empty-topped branch is not in that list,
   so its reflog was missing from the batch and the age fell back to "now" or to unreadable.

## Fix

- `branch_reflog.empty_started_base(repo, tip, target_tips)`: the one shared helper. It returns the target tip the branch
  rests on when every commit beyond it is an empty-tree commit (`branch_park.empty_top_run`). It returns None for a tip
  AT a target tip, for a content commit, and when git cannot answer.
- `judge_unstarted` / `judge_branch` / `unstarted_names` take `empty_base`. The `commit:` entries are ignored only when
  the oldest reflog entry is `branch: Created from` AND its sha equals that base. A branch cut earlier, with real work
  that a target now holds plus empty commits on top, is therefore still read as merged. A first version without this
  check wrongly held those young branches; the finished-matrix, squash-era and creation-empty-top tests caught it.
  `CREATED_SUBJECT` moved from `branch_creation` to `branch_reflog` (one definition).
- Consumers: `branch_inventory._unstarted_verdict` (reads the branch's own reflog when the batch lacks it),
  `live_agent_work.default_sources.unstarted` (the sweep live check), and `branch_creation._empty_topped_refnames` via
  `_young_empty_started` (the creation guard and preflight pools).

## Tests

- `tests/unit/core/test_branch_empty_top_protections.py`: the `xfail(strict=True)` is gone. The sweep tests now publish
  main to a bare origin so the sweep can prove a deletion. Passing tests:
  - A young, unledgered allow-empty-only branch is not offered by the sweep (dry run and apply). It is not in the MERGED
    pool and is in OPEN.
  - Preflight fix lines count one merged branch, not two, and do not name it.
  - The same branch aged 48 hours IS offered: the sweep offers it, it is in the MERGED pool, and preflight counts two.
  - A young branch with a real content commit stays OPEN and is not offered.
  - The ledgered and parked-pool tests are unchanged and pass.
- Targeted run of `tests/unit/core -k "branch or unstarted or live or reflog or cleanup or preflight or creation or empty"`:
  4169 passed, 12 failed. All 12 failures also fail on a detached checkout of the previous HEAD (compared by test id), in
  `test_automatic_routes_owner_model`, `test_delete_routes_owner_model` and `test_live_default_rewound`. Some of those
  vary between runs. No failure is new.
- ruff, black and mypy are clean on the five touched files.

## Release note

`CLAUDE/UPGRADES/UNRELEASED/release-notes/007-*.md` now says the unstarted grace covers unledgered allow-empty branches.
