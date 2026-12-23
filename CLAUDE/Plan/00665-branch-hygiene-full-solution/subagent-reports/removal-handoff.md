# Removal group handoff (scratch-TTL design section 7)

Worktree: `.claude/worktrees/agent-ad72981c1f5d21689-c5e3fda0`, branch `fix/3.80.18-done-worktree-reap`.
Map of modules and cut edges: `/workspace/untracked/agent-reports/auto/261223-133959-Explore-ab33371809118df24.md`.

## Done (committed)

- `56e91c07b` Test: reds. `tests/unit/core/test_scratch_machinery_removed.py` (removed modules list, new homes
  `core/disposal_events.py` with `EVENTS_FILE_NAME`/`append_event`, and `SessionError`/`check_session_id`
  in `core/scratch_ttl.py`, removed ids), `tests/unit/config/test_scratch_obsolete_keys.py`,
  `tests/unit/daemon/test_scratch_verbs_removed.py` (parser refuses the verbs; `housekeeping --run`, `RUN_FLAG`,
  `RUNNABLE_STEP_NAMES`, `SCRATCH_SWEEP_APPLY_STEP` gone).
- `dc32db54f` Remove: the three handlers (modules, tests, HandlerID, Priority, init_config, RuleID, example config,
  HANDLER_REFERENCE.md) and the three names added to `RETIRED_HANDLERS` (handlers.py). Handler tests that named them
  were fixed (hot-path tests now use `ScratchUnownedEntryHandler`).

## Still red on purpose (the reds of the next steps)

`test_scratch_obsolete_keys.py` key cases, the module and verb reds. Other failures seen in the unit/config +
utils run, to recheck at the end: `test_pin_check::test_this_projects_own_config_is_inside_the_current_surface`
(repo yaml still has `auto_apply`; probably pre-existing, yaml is not mine to edit), `test_shipped_config_surface`
(regenerate with `scripts/release/write_config_surface.py` once models change), `test_temp_names` and
`test_worktree_removal_callers_scan` (both name `core/scratch_*`/disposal modules; recheck after the removal).

## Remaining, in order

01. Config models (`config/models.py` ~2932-3155): delete `ScratchThresholdConfig`, `ScratchProjectDirectoriesCapConfig`,
    `ScratchCapsConfig`, `ScratchArchiveConfig`, `ScratchKeepConfig`, `ScratchFilingConfig`. `ScratchConfig` keeps
    `untracked_ttl`, `untracked_default_ttl`, `sweep`. The other keys become obsolete (no reader survives: `max_ttl_hours`,
    `max_lifetime_hours`, `min_age_minutes`, `hold_*`, `background_record_max_age_hours`, `finished_quiet_seconds`,
    `archive`, `keep`, `filing`, `caps`), plus `scratch.sweep.max_listed` (only scratch_sweep read it; reference_repos has its own).
    Add a before-validator on both models that drops them and warns once per dotted key (message contains
    `scratch.<key> ` and "obsolete"); keep the existing `auto_apply` text and `_OBSOLETE_KEYS_WARNED` set unchanged.
    Add REVIEWED_COERCIONS entries in `config/surface.py` (next to the `ScratchSweepConfig` one), remove
    `validate_lifetimes`, regenerate `config_surfaces/current.json`.
02. CLI (`daemon/cli.py`): delete `cmd_scratch_sweep` and its helpers (~7212-7500), `run_scratch_sweep_apply_step`,
    `cmd_scratch_inventory_refresh`/`start_scratch_inventory_refresh` (~7608-7660), `cmd_scratch_retire` and helpers
    (~7806-8160), the parsers (~16877-16991 scratch-sweep family and inventory-refresh; the `scratch retire` parser
    ~17028-17086) and the top imports at 83-96. `housekeeping`: drop `--run` (parser ~16181, `_housekeeping_run_refusal`,
    the run branch in `cmd_housekeeping`), the `scratch-sweep` and `scratch-sweep-apply` steps, `RUN_FLAG`,
    `RUNNABLE_STEP_NAMES`, `SCRATCH_SWEEP_APPLY_STEP` in `daemon/housekeeping.py`. Fix help text at ~16186.
    Tests to delete: `tests/unit/daemon/test_cli_scratch_*` except `test_cli_scratch_new_ttl.py`,
    `test_cli_housekeeping_scratch_apply.py`; trim `tests/unit/daemon/test_housekeeping.py`,
    `tests/unit/test_scratch_deletion_wording.py` (delete).
03. `merged_worktree_disposal` replacement: its surviving non-disposal parts move to a new module (suggest
    `core/merged_proof.py`): `default_merged_commit_proof`, `default_merged_proof` (plus `_NOT_A_SYMBOLIC_REF`) and
    `live_refusal`. Callers: `branch_park.py:1299`, `idle_agent_worktrees.py:99`, `branch_delete_decision.py:389`,
    `branch_cleanup.py` (539, 1276, 1343, 1444, 1618, 1861, 1949, 1963), `daemon/cli.py:12612` (worktree-reap).
    Everything else in the module is disposal and goes: `dispose_leftovers`, `merged_leftovers_disposable`,
    `non_scratch_blocker`, `scratch_keeper`, `project_scratch_config`, `builtin_regenerable`. Then in `branch_cleanup`:
    drop `_dispose_merged_leftovers`, the `dispose_first` branch (~1968-1973, `worktree_verdict_of(..., scratch)`
    parameter), `_dispose_or_keep` (~1343-1380), `blockers_line`'s scratch/builtin_regenerable ordering; in
    `worktree_verdict` drop `dispose_first`; in cli `worktree-reap` drop the dispose seam, so a worktree held only by
    leftovers is left for `worktree-reap --reap --whole` (the hygiene line already names it via `count_reapable`).
    Delete tests: `tests/unit/core/test_merged_disposal_*`, `test_merged_worktree_disposal.py`,
    `test_removal_gate_keeps_all_but_expired_scratch.py`, `tests/unit/daemon/test_cli_worktree_reap_disposes_leftovers.py`,
    `test_cli_worktree_reap_builtin_regenerable.py`, `test_cli_worktree_reap_ignored_content.py`; update
    `test_cli_worktree_reap_landed_proofs.py`, `test_branch_sweep_worktree_proof.py`, `test_live_default_rewound.py`,
    `test_worktree_reap_conceded.py`, `test_error_hiding_none_answers.py`, `test_worktree_removal_callers_scan.py`.
04. Splits: `scratch_deletion` -> new `core/disposal_events.py` (`EVENTS_FILE_NAME`, `append_event`; importers
    `scratch_ttl_runner:24`, `branch_hygiene_runner:44`, `branch_cleanup`, `cli`); `scratch_session` ->
    `SessionError`, `check_session_id` into `scratch_ttl.py` (importer `handlers/session_start/scratch_sweep.py:31`);
    `scratch_apply.project_config` -> replace the one live user `pre_push_guard.py:300` with `Config.load_or_default`
    via `Config.project_config_path` (models ~4575) or move the 10-line function into `config/models.py`.
05. Delete the REMOVE modules in `test_scratch_machinery_removed.py` with their tests under `tests/unit/core/`
    (names `test_scratch_*` listed by `ls tests/unit/core | grep scratch`, except keep `test_scratch_ttl*.py`,
    `test_scratch_worktree_release*.py`, and trim `test_scratch_liveness*.py`, `test_scratch_archive_facts.py`,
    `test_scratch_walk.py`). `untracked_roots.py:37` imports `HOLD_DIR_NAME` from `scratch_hold_store`: inline the
    constant or drop its use. `idle_housekeeping_advisor.py:122` reads `scratch_inventory`: drop that line's source
    (section 8.11 keeps a count line as information only; counting top-level entries of the four folders is enough).
06. UNSURE verdicts (decision 2): `scratch_liveness` STAYS trimmed to `read_background_records`, `BackgroundRecords`,
    `read_process_cwds`, `ProcessCwdReading`, `checkout_owner_uids`, `process_start_ticks`, `PID_KEY`,
    `PID_START_KEY`, `RECORDED_AT_KEY` and what they call (remove `entry_liveness`, `session_hold_reasons`,
    `command_names_path`, `LivenessInputs` etc. when nothing outside uses them). `scratch_archive_facts` STAYS trimmed to
    `entry_holders`/`EntryHolders`/`liveness_unknown`. `scratch_walk` STAYS trimmed to `WalkBudget`.
    `scratch_archive_claim`, `scratch_archive_remove`, `scratch_clock` become REMOVE (only disposal/archive used them).
    Find unreachable leftovers with a grep per function name after the deletions.
07. SessionStart handler `handlers/session_start/scratch_sweep.py`: cut `_start_refresh`, `_caps_config`, `_held_share`,
    `_problem_lines` and the inventory/hold/caps lines (imports at 25, 48-50, 105, 149-158, 199-200, 243, 281); keep the
    session dir, TTL runner, sighting, announcement. Update its tests (`tests/unit/handlers/session_start/test_scratch_sweep*.py`,
    and `tests/unit/config/test_project_config_path.py` line ~108 uses `scratch_sweep._caps_config`).
08. Docs and guidance naming removed verbs/handlers/rule ids (grep docs/, CLAUDE/, src/, .claude/skills; skip JOURNAL,
    Completed plans, `CLAUDE/Plan/00668-*`, UPGRADES/v3 history, RELEASES). `utils/scratch_dir_creation.py` docstring
    still says R-SCRATCH-CAP. `CLAUDE.md` handler block regenerates via `regenerate-docs` (run it). The `.claude/HOOKS-DAEMON.md`
    likewise.
09. Upgrade note: one bullet in `CLAUDE/UPGRADES/UNRELEASED/release-notes/scratch-by-declared-time-limit.md` listing
    the verbs (`scratch-sweep` and its restore/keep/held/restore-held/purge-archives/status, `scratch-inventory-refresh`,
    `scratch retire`, `housekeeping --run`), handlers (three), rule ids, and config keys; says obsolete keys load with a
    warning. Keep `tests/unit/install/test_scratch_ttl_release_note.py` green.
10. Final checks: `mypy --strict src/claude_code_hooks_daemon`, `python -c "import claude_code_hooks_daemon.daemon.cli"`,
    unit dirs core/handlers/daemon/config/install/utils and tests/integration one at a time (first full run of
    `tests/unit/config tests/unit/utils` plus some integration took 11 minutes; run in background).

## Decisions made

- Handler removal uses `RETIRED_HANDLERS` (silent at startup, named by `audit-handler-keys` / `config-validate`); that
  is the existing tolerance mechanism, so no new warning path for handlers.
- `housekeeping --run` is removed whole (the only runnable step goes), not kept with an empty set.
