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

- `ba5afe0ae` Step 01 DONE: config models. The six models and the lifetime/hold/background fields are gone; one
  `_drop_obsolete_keys` helper warns once per dotted key (`scratch.<key> ... obsolete`), used by `ScratchConfig`
  (`_ignore_obsolete_keys`) and `ScratchSweepConfig` (`max_listed`, plus the old `auto_apply` text). REVIEWED_COERCIONS
  entry added, `validate_lifetimes` removed, `current.json` regenerated. FORCED EXTRA (was step 07): the SessionStart
  `scratch_sweep` handler lost its inventory report, caps, hold share, refresh and its verifier mixin (it is a plain
  `SessionStartHandlerBase`); its `test_scratch_sweep_report/_must_do` tests and `session_start/conftest.py` were
  deleted. Step 07 therefore only has `tests/unit/config/test_project_config_path.py` (~108, `_caps_config`) left to check.
  `test_scratch_obsolete_keys.py` fully passes. `test_pin_check::..own_config..` still fails ONLY because the repo yaml
  carries `auto_apply` (the surface omits it; a human must edit the yaml).

- `1b7513da3` Step 02 DONE: CLI verbs and `housekeeping --run` removed; `test_scratch_verbs_removed.py` passes.
  `cli.py` still imports `project_config as _project_config` from `scratch_apply` (used at `_settings_merge_project_config`,
  ~line 5065): step 04 must re-point it together with `pre_push_guard.py`.

- Step 03 STARTED, uncommitted-then-committed: `core/merged_proof.py` (`default_merged_commit_proof`, `default_merged_proof`,
  `_NOT_A_SYMBOLIC_REF`, `live_refusal`, copied verbatim) and `tests/unit/core/test_merged_proof.py` (10 pass). NOT yet done:
  re-pointing the callers, deleting the disposal parts of `merged_worktree_disposal.py` (then the file), the
  `branch_cleanup` / `worktree_verdict` / cli `worktree-reap` seams and the test deletions/updates listed in step 03.
  Until the callers are re-pointed `merged_worktree_disposal.py` still holds duplicates of these four functions.

- `7dea8c22a` Step 03 DONE. `merged_worktree_disposal.py` deleted; callers use `core/merged_proof.py`.
  `branch_cleanup.dispose_proven_leftovers` became `keep_for_leftovers` (no deletion: blockers -> kept, branch released);
  callers `idle_agent_worktrees`, `branch_handover`. `_dispose_merged_leftovers`, `_owned_now`, `blockers_line`'s scratch
  argument and ordering, `worktree_verdict_of`'s scratch argument, `WorktreeFacts.disposable`, `WorktreeVerdict.dispose_first`,
  `facts_for_state(disposable_fn)` and the cli worktree-reap dispose seam (with its `asked`/`reread`) are gone.
  `WorktreeFacts.unstarted` is now never read by `judge_worktree` (callers still pass it): drop it in a later cleanup.
  Deleted tests: `test_merged_disposal_*` (4), `test_merged_worktree_disposal.py`,
  `test_worktree_verdict_disposal.py`, `test_scratch_hold.py` and `test_scratch_hold_apply.py` (step 05 would have, they imported
  the removed `scratch_keeper`), the three `test_cli_worktree_reap_*` disposal tests. Updated: landed_proofs, branch_sweep_worktree_proof
  (now a scratch-keeps-it test), live_default_rewound, worktree_reap_conceded, error_hiding_none_answers, release_kept_branch,
  removal_callers_scan (disposal exemption dropped). Known red NOT from this step:
  `test_worktree_removal_callers_scan::test_each_removal_site_sits_in_a_function_that_calls_the_gate` names
  `core/whole_worktree_reap.py::_reap` and `::_reap_gone` (its logic is not to be changed in this group; needs a ruling).

- `a4cdbb982` Step 04 DONE. `core/disposal_events.py` (+ `test_disposal_events.py`), `SessionError`/`check_session_id` in
  `scratch_ttl.py`, `Config.load_project` in `config/models.py` (the fail-closed `project_config`; tests in
  `test_project_config_path.py`). Importers re-pointed: scratch_ttl_runner, branch_hygiene_runner, handlers scratch_sweep,
  pre_push_guard, cli. Nothing outside `core/scratch_*` imports `scratch_deletion`, `scratch_session` or `scratch_apply` now.

- `f91cb65fc` Surface item DONE (yaml untouched). Models declare `OBSOLETE_KEYS` (ClassVar) on `ScratchConfig`,
  `ScratchSweepConfig` (`auto_apply`, `max_listed`) and `BranchesConfig` (`evacuation_quiet_minutes`); the surface walker records
  `obsolete_keys` on the model node (no format bump: additive, absent in older releases); `pin_check` and `surface_keys` judge
  such a key IGNORED, an unknown one still FATAL/UNKNOWN. `current.json` regenerated.
  `test_this_projects_own_config_is_inside_the_current_surface` passes. Tests: `tests/unit/config/test_surface_obsolete_keys.py`.

Correction to step 03's test list: `test_removal_gate_keeps_all_but_expired_scratch.py` is NOT deleted. It is the helper module
of `test_worktree_daemon_runtime*.py`, and its gate tests never used the disposal, so it is kept as
`test_removal_gate_keeps_leftovers.py` (108 tests with the two importers pass).

## State after 03, 04 and the surface item

mypy --strict: 14 errors, all in step-05 dead modules (`scratch_apply` 7, `scratch_caps` 2, `scratch_hold_store` 2,
`scratch_inventory` 1, `scratch_sweep` 2). Red on purpose: `test_scratch_machinery_removed.py` module-existence cases (step 05).
Still red for step 07: `test_project_config_path::TestHandlerCallSitesHonourYml::test_scratch_sweep_caps` (uses the removed
`_caps_config`; delete it).

## Notes found while doing 01-02 (for 05-10)

- `scratch_caps.py`, `scratch_inventory.py` import the deleted `ScratchCapsConfig`/`ScratchThresholdConfig`, and
  `scratch_apply.py` / `scratch_hold_store.py` read removed config fields: they are broken-on-import dead code until step 05
  deletes them (nothing live imports them now except `idle_housekeeping_advisor.py:122`, which is step 05's cut).
- Not in the original plan, add to step 08: `handlers/user_prompt_submit/standing_authorisations.py` still carries the
  `scratch-expired-cleanup` authorisation whose text names `housekeeping --run scratch-sweep-apply` (lines ~96-175, 219-225,
  334, 631) and tests in `tests/unit/handlers/user_prompt_submit/test_standing_authorisations.py` (145-168);
  `idle_housekeeping_advisor.py:126,444` names `scratch-sweep`; `tests/unit/docs_qa/test_scratch_paths_name_a_ttl_folder.py:143`
  asserts the release-note callout mentions `scratch-sweep-apply` (a release note, leave).
- `cli.py` still imports/uses `merged_worktree_disposal` at ~11694 (worktree-reap) and `scratch_deletion.EVENTS_FILE_NAME`.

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

## Steps 05 to 09 DONE (committed)

- `b9752b482` steps 05 and 07: REMOVE modules and tests deleted; scratch_liveness, scratch_archive_facts, scratch_walk trimmed;
  untracked_roots names `scratch-held` by literal; idle housekeeping report counts the ttl-folder entries.
- `a189c55b0` source text and the scratch-expired-cleanup authorisation (kept by name, rm route); two unused timeouts dropped.
- `6a44f0709` step 08 docs, skills, example config, QA corpus, DESIGN fixes, Routine 00004 retired; step 09 upgrade-note bullet.
- mypy --strict whole package clean; cli imports; ruff clean.

## Left (step 10)

Unit dirs core, daemon, handlers, config not run to the end (core was running when stopped). Not done: `regenerate-docs`
(CLAUDE.md block and .claude/HOOKS-DAEMON.md still list the three removed handlers). Known red:
`test_scratch_paths_name_a_ttl_folder` flags `core/whole_worktree_reap.py:474` (`ttl-24h,` trailing comma).
