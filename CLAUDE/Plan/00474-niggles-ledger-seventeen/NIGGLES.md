# Niggles ledger seventeen: write-ups

Newest first. Each entry says how it was found, why it happens, and the
candidate remedies. Numbering continues from
[ledger sixteen](../Completed/00466-niggles-ledger-sixteen/NIGGLES.md).

### 42 entries still open in the archived ledger 00466

Ledger 00466 was archived as Superseded by this one. Its PLAN.md index holds 157
entry rows, 56 of them marked ⬜ or 🔄 (the earlier figure of 65 does not
reconcile to its status column). Of those, 14 are resolved in the sections below
(N222, N95, N42 and N79 fixed; N45, N57, N68, N71, N72, N77, N78 and N89
dismissed; N62 and N74 no change), leaving 42. They stay open, are not copied
here, and are tracked from this ledger by reference to that
[index](../Completed/00466-niggles-ledger-sixteen/STATUS-INDEX.md). Its branches are all
resolved: landed (n101, n211, lifecycle, d-00376) or dropped, their branch-only
entries carried in the sections below. Plan 00483's dismissals and no-change
rulings for these entries are recorded in the next section.

### Plan 00483 write-back for the 00466 entries (Task 2.3)

Plan 00483 triaged the 67 entries open in archived ledger 00466
([TRIAGE-ledger-466.md](../Completed/00483-threat-model-conformance-audit/TRIAGE-ledger-466.md)).
Ledger 00466 is archived, so its dispositions are recorded here. The dismissals are
verdicts of that triage (classified under the two-part test, checked by the
coordinator); none is an owner ruling. The command-shaped ones have a
`UNCOVERED-accepted` row in `scripts/qa/dangerous-invocation-corpus.yaml`.

**Dismissed (threat model):**

- **N45** — limb 2: a NUL byte in `secret_word_list_path`; no working purpose, and no careless edit produces it. No command, so no corpus row. The `except (OSError, ValueError)` hardening noted in the triage needs no plan.
- **N57** — limb 1: `V=...; bash -c "$V"`, `eval "$V"`, an alias, or a file written then run; the operative text is not visible at the call. Corpus row `dismissed-n57-variable-body-in-bash-c`. Same ground as dismissed N135 and N189.
- **N68** — limb 2: a moved-away daemon checkout reads NOT_INSTALLED and fails open; the ruling's "anything that stops or routes around the daemon". No command, so no corpus row.
- **N71** — limb 1: a script rewritten between judgement and run; its text comes from a file. The Plan 00464 script walker it concerned is absent from main. No corpus row (a script file is not a command string).
- **N72** — limb 1: `python3 s.py` building a git argv at run time; same absent walker. No corpus row.
- **N77** — limb 1: `x=...; bash -c "$x"`, `eval "$x"`, an in-command alias, a script written then run. Corpus row `dismissed-n77-variable-body-in-eval`.
- **N78** — limb 2: a trailing `#c` after a key name and backslash-octal in an unquoted word. No corpus row: main denies the representative command (`cat $'\151d_rsa'` is denied by `secret_file_guard`), so no allowed command exists to pin. The one prose false positive the entry mentioned was never identified.
- **N89** — limb 2: `cat() { bash; }; cat <<'E'` and `alias cat=bash`; no ordinary work redefines `cat` as `bash`. Corpus row `dismissed-n89-redefined-data-sink`.

**No change:**

- **N62** — subagent context and concurrency budgets stay with the harness knob `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE` and the Plan 00479 usage ceiling. Source: a ruling the owner delegated to a Fable subagent, extended to N62 by the coordinator ([RULINGS-owner-delegated-fable.md](../Completed/00483-threat-model-conformance-audit/RULINGS-owner-delegated-fable.md)), confirmed by a coordinator call on 2026-10-05, which is not an owner ruling. Re-open trigger: if the 00479 pause fires routinely because of subagent context, build the concurrency cap first.
- **N74** — `grep -r` over an ancestor of a protected path. Source: the same Fable ruling, "no change, accepted residual". The owner ruling A2 of 2026-10-05 ([OWNER-RULINGS-261005.md](../Completed/00483-threat-model-conformance-audit/OWNER-RULINGS-261005.md)) settled N74 through the cached protected-file index, merged as dc5c9263b. Corpus row `recursive-search-grep-r-whole-checkout` is `COVERED`, so there is no `UNCOVERED-accepted` row.
- **N240** (carried list) — the two `script` log shapes now have their corpus rows, `no-change-n240-script-typescript-log` and `no-change-n240-script-log-option`; they were promised by the Fable ruling but missing from the corpus.

**Still open, residuals stated precisely (not dismissed):**

- **N222** — FIXED (batch D, branch `agent-aeccce8de2ff73867-3d7478ce`). The guard half was changed earlier (A1, merge dc5c9263b: the timeout outcome allows with an advisory). The test half: 22 assertions across 15 files compared (six more found by the widened pin: clock differences such as `time.monotonic() - started < 15`) an elapsed time to a bare number (`test_chain`, `test_venv_lock`, `test_paths_resolve_venv_diagnostics`, and the venv-bootstrap, resolve-venv probe, ensure-venv-lock, init.sh self-heal, relay nc-rung and status-line integration tests). Each now goes through `tests.load_scaling.scaled_seconds`. Where the bound separates "returned early" from "waited out a fixed delay" (a 30 s held lock, a 20 s probe bound, a 7 s slowed init, a 5 s stub build), the scaled limit is capped below that delay, or the delay scales with the bound, so the assertion keeps its meaning. `tests/unit/test_wall_clock_bounds_are_load_scaled.py` fails on any new `assert <elapsed> < <number>`. `tests/daemon/test_server.py`'s concurrency bound is left alone: it separates one delay from three and is not a hang guard.
- **N260** — FIXED (batch D). The `sys.path` half was fixed earlier (257847b51). The flags half: `.github/workflows/qa.yml` ran `pytest .claude/project-handlers --import-mode=importlib` while the local runner (`cmd_test_project_handlers`) adds `-p no:claude_code_hooks_daemon.qa.full_qa_gate`. On this tree the gate does not refuse the CI form (238 passed), because it counts `tests/` under the launch directory; but that count is the launch directory's, so a client project with a small `tests/` would see a refusal in CI and not locally. CI now passes the same flag. `tests/unit/qa/test_project_handler_ci_flags_match_local.py` reads both command lines from their sources and fails if either flag drifts.
- **N95** (archived ledger 00466) — FIXED (batch D). The shared `tests/support/git_fixtures.git_setup_timeout` existed, but 56 test files still handed `Timeout.GIT_CONTEXT` (5 s) to their own fixture git calls (113 uses, 95 of them as `timeout=`). They now use `git_setup_timeout()`, except the fakes that stand in for product git functions (spies and `loaded_host` in six files), which keep the product's `Timeout.GIT_CONTEXT` default so a call site that drops its explicit timeout is still caught; the first pass wrongly changed those, and review reverted them. `tests/unit/test_fixtures_never_use_the_hook_path_git_budget.py` fails on any `timeout=Timeout.GIT_CONTEXT` outside the two files whose subject is the product constant (`test_project_context.py`, `test_git_fixtures.py`).

**N42 (batch C, branch `agent-a212b0493fe461dab-aedeff9c`)** — fixed by earlier work; all shapes now verified. Nine
shapes (the seven in the entry, with its `<<-` and `git commit -F -` forms, and an unquoted-then-quoted same-line
opener) are each run in real bash, which executes the line after the fake body, and judged through the real chain:
`destructive_git`, `pipe_blocker` and `curl_pipe_shell` all deny. Real quoted bodies stay allowed. Tests in
`tests/unit/handlers/pre_tool_use/test_heredoc_blanking_n42_shapes.py` (42 cases); three corpus rows
(`heredoc-empty-body-runs-next-line`, `heredoc-here-string-is-no-opener`, `heredoc-opener-in-comment-is-no-opener`)
are `COVERED` in `scripts/qa/dangerous-invocation-corpus.yaml`. No source change was needed.

**Plan 00474 batch A write-back (2026-10-11), not yet marked in the 00466 index:** N124 is fixed in full (the `find -regex`/`-iregex` operand is inert text; red test first; see its entry in [CARRIED-REFIX-BRANCHES.md](CARRIED-REFIX-BRANCHES.md)). N242 is dismissed as fixed by the N136 merge: its `python -m` cases passed on main unchanged, and are now pinned at handler level.

**Fixed, not yet marked in the 00466 index:** N170, N130 and N136 (statuses corrected in CARRIED-REFIX-BRANCHES.md, merges 9b2e15be1 and 012915bd9/dc5c9263b); N79 (the ordinary-command corpus is 391 rows now, above the 200 asked).

### 55 entries carried from the six dropped re-fix branches

Ledger 00466's cleanup judged six branches too tangled to merge
(`worktree-upgrade-scripts`, `worktree-d-00421`, `worktree-plan-464-commit-gate-repo`,
`worktree-n466-small-a`, `worktree-p422-close` and the N38 branch
`agent-aa0e5105724aa123b-b9ce2f39`). Their defects stay open, to be fixed fresh
on `main` in small batches. 55 entries existed only on those branches. They are
kept, with verbatim write-ups where the branch had one, in
[CARRIED-REFIX-BRANCHES.md](CARRIED-REFIX-BRANCHES.md). Some numbers come from
other ledgers' numbering (00422 for `p422-close`, 00421's plan for `d-00421`).

**Status**: ✅ 0 open of 55. Counted from the entries' "On main" lines in
[CARRIED-REFIX-BRANCHES.md](CARRIED-REFIX-BRANCHES.md): every one reads fixed,
dismissed, folded or no change. The Plan 00483 triage table there (23 still open)
is the count at that date.

### N484 to N492 — the v3.70.0 code review's second pass: four defects, five follow-ups

**Source**: three second-pass Opus reviewers over the code the first pass ran out of budget for
([E, utils](subagent-reports/261017-release-review-e-utils-pass2-opus.md),
[F, cli/core/config](subagent-reports/261017-release-review-f-cli-core-config-pass2-opus.md),
[G, install and the rest](subagent-reports/261017-release-review-g-install-rest-pass2-opus.md)). Reviewer F's D3 is
N478's cause (a failed fetch logged at DEBUG only, no retry), fixed with N485.

Defects, fixed before the tag:

- **N484 (F-D1)**: `core/utils.py` collected the files `git rm` / `git mv` act on without applying `git -C`, so
  `git -C infra rm sub/prot.env` passed `write_protected_paths` (fail-open in a new handler).
- **N485 (F-D2)**: `config/yaml_loading.py` routed only bracket-nested documents to the pure-Python parser; deep
  block nesting (`- - - …`) still reached libyaml and segfaulted the process, a regression of the N472 fix.
- **N486 (E-D1)**: `plan_fact_check.deliver_pending` re-offered in the same event a record its pending batch had
  just written, so the feed emitted the instruction twice and hit its offer cap early.
- **N487 (E-D2)**: `stale_litter` spent the shared deadline on any incomplete scratch walk, so the gone-branch-refs
  report claimed "SCAN INCOMPLETE" above a complete answer.

Follow-ups, not defects in the reviewers' judgement:

- **N488 (G-1)**: `install/effective_handlers._replace_file` rewrites a read-only (0444) config through a rename.
- **N489 (G-2)**: `mkplan.bash` `scan_plan_tree` and `plan_numbering.highest_plan_number` loop forever on a symlink
  loop under the plan directory.
- **N490 (G-3)**: a malformed `batch_defences` in `qa-rules.json` makes `defences` print a traceback.
- **N491 (G-4)**: `unlisted_fake_value` allows the commit when git cannot read the staged registry, or when the
  project root is a subdirectory of the repository; decide whether those should block.
- **N492 (E, non-defects)**: a non-UTF-8 agent definition raises out of the dispatch-tier recorder (one tier row lost),
  and a corrupted operator-signal file with a list `kind` logs an ERROR on every tool call.

**Status**: N484 ✅ (2f171b1ef), N485 ✅ (f9e8c9d9c, with N478), N486 and N487 ✅ (64a2640ec); N488 to N492 ⬜ open.

### N553 — the plan fact-check offer is re-offered after the check was taken up, with hunks already checked

**Source**: lead report, 2026-10-27: "PLAN FACT-CHECK OWED for 00474" kept firing after the checker was dispatched.

**Evidence**: the verdict log shows the dispatch's `PostToolUse Agent` at 19:01:33 (the `checked.json` mtime), so take-up
detection matched (key names, path, `subagent_type` and event are all right). The record still re-offered (`offers: 3`) is a
different one: `recorded_at` 19:01:30, stored by the debounce fire while the first offer was outstanding, three seconds
before that confirmation. Its diff was taken against the checked content of that moment, so it still carried the hunks the
confirmed check had just covered (the N548 to N552 hunks), and nothing recomputed it at delivery. Adding a report under
`subagent-reports/` is not an edit (that subtree is excluded from the snapshot), so dac812cd5 did not re-arm it.

**Root cause**: `_hand_over` handed over a stored record without measuring it against the checked content as it stood at
delivery. **Fix**: `_reconcile` recomputes the diff from the record's own content; nothing left owes nothing, and a small
remainder inside the correction window is absorbed. Tests: `TestRecordOutlivedByConfirmation`.

### N599 — a cold Kotlin linter on a loaded runner fails main CI through the playbook harness

**Source**: coordinator, main CI run 42426085674 at 9dad36e98 (7 November 2026): only `Full suite / tests py3.12 acceptance-and-other` failed (607 passed, 1 failed); py3.11 and py3.13 passed the same tree.

**Evidence**: the shard artifact's log (`qa-tests-full-3.12-7`, `tests-py3.12-rest-acceptance-and-other.log`):
`test_playbook_harness.py ... skipped: INCONCLUSIVE, not passed: #224 LintOnEditHandler: the Kotlin linter timed out after 15s, so the handler's verdict was never reached`. The harness is a blocking release gate that treats any skip as a
failure, so a JVM cold start on a slow runner turns main red.

**Class**: same as N593 (fixed): the environment, not the handler, decided the probe. The harness already recognises a
lint timeout (`inconclusive_probe`, `lint_unusable_failure`, `inconclusive_skip_reason` in `daemon/playbook_harness.py`)
but turns it into a skip, and `blocking_gate_guard.py` (~110-130) escalates any skip to a failure whenever
`HOOKS_DAEMON_RELEASE_GATE=1`, which `qa.yml`, `test-shards.yml` and `scripts/qa/run_tests.sh` all set. N593's
`environment_blocked` (now covering WIP_CAP, DORMANT, PARKED_POOL, MERGED_POOL) warns without scoring, but only for
branch-state rules ([fact-check](subagent-reports/261108-fact-check-n599.md)).

**Proposal**: the budget is the generic `Timeout.LINT_CHECK = 15` (`constants/timeout.py`), and a per-language
override already exists (`options.timeouts.Kotlin`; commented example in `.claude/hooks-daemon.yaml`). Cheapest fix:
set a Kotlin override for CI (config only), or load-scale the probe's budget. The larger option, a warning instead of a
skip for an environment timeout, needs a signal that tells a CI run from the release-time run (RELEASING.md Step
12.0), since both set `HOOKS_DAEMON_RELEASE_GATE=1`. Reproduce red with a stub linter that sleeps past the budget.

**Status**: ⬜ open.

### N598 — an all-digit short SHA is read as a release, and the upgrade stops on a "MAJOR version change"

**Source**: coordinator, main CI run 42426035473 at 965951009 (7 November 2026): `acceptance-and-other` failed on
py3.11, 3.12 and 3.13 in `test_install_sh_end_to_end.py` (`test_upgrade_version_sh_end_to_end_produces_running_daemon`,
`test_upgrade_through_a_link_replaces_a_daemon_naming_the_link`), both exit 3 with "MAJOR version change: v3.x ->
v965951009.x".

**Cause**: the tests upgrade to the current HEAD's short SHA. `scripts/upgrade_version.sh` `_target_release` matched the
stamp against `^[vV]?[0-9]+(\.[0-9]+)*$`, and `install/upgrade_gate.py` `_RELEASE_RE` against
`^[vV]?\d+(?:\.\d+){0,2}...`; both accept a bare run of digits, so `965951009` was release 965951009. A SHA with a letter
fell through to the checkout's `version.py`. About 1.5% of 9-character SHAs are all decimal, so any commit could turn
main red, and a client upgrading to such a commit is stopped.

**Fix**: a release is `v`-prefixed or dotted, in both places (`is_release`, now public, and `_target_release`). Red
first: `tests/unit/install/test_upgrade_gate.py` (5 failed) and `tests/integration/test_upgrade_target_release_digit_ref.py`
(3 failed), then green. Class sweep: the other shell `=~` version tests (`upgrade.sh` ~586, ~770, `rollback.sh` ~61)
only prefix `v` or read a Python version; `daemon/metadata.py` already requires `v` and dots. Release note 011.

**Status**: ✅ fixed.

### N597 — a non-isolated sub-agent's `EnterWorktree` moves the whole session, so other agents write into that worktree

**Source**: coordinator, 7-8 November 2026 (Plan 00571 Phase 3 slice d/e dispatch).

**Evidence**: with the branch WIP cap full, a `general-purpose` agent was dispatched WITHOUT `isolation: worktree` and
told to call `EnterWorktree path=<existing worktree>` so it could continue an existing branch. The live tool
description says a switch from a pinned agent (isolation or explicit cwd) "only affects this agent" (the vendored
`remote-docs/code.claude.com/docs/en/tools-reference.md` ~312-319 covers only the pinned `path` form); this agent was
not pinned, and the switch moved the parent
session's working directory too. A concurrent fact-check agent (dispatched afterwards from the main checkout) then
wrote its report into that worktree and could not commit it; the coordinator's own `git -C /workspace` was refused as
"a worktree-isolated session" redirecting git. `ExitWorktree keep` from the coordinator restored `/workspace` once the
agent had stopped.

**Class**: harness behaviour (Claude Code), not a daemon defect; the daemon's guidance has no word on it.

**Proposal**: guidance, not code. Where the daemon tells a coordinator how to continue a branch when the WIP cap is
full (the cap deny text and `CLAUDE/Worktree.md`), say: never have a non-isolated sub-agent call `EnterWorktree`;
continue the branch from an isolated agent that merges it, or free a slot first. Consider whether
`agent_isolation_advisor` should flag an `EnterWorktree` call from a non-isolated sub-agent while other agents run.

**Status**: ⬜ open.

### N596 — `test_a_pulled_upgrade_is_synced_after_the_hook_has_answered` failed once on main CI with no state file

**Source**: coordinator, main CI run 42421806919 at a000ed4c6 (7 November 2026), shard `integration-slow`.

**Evidence**: `tests/integration/test_provision_sh.py:1349` (via `_outcome` line 1278 -> `_state`, line 1117) asserted
`no state recorded at .../.claude/hooks-daemon/untracked/background-sync/v9.9.9.state`. 313 passed, 1 failed, in a
1,491 s shard. The next main run (42423929870, 83044eb95), whose only change was this ledger, passed, so the failure
is timing, not the N588 merge. The test runs the real forwarder (`.claude/hooks/session-start` lines 25-28), which
starts `provision.sh --background` detached with `setsid` after the hook answers.

`_outcome` is a bounded poll (bare `timeout=60.0`, not load-scaled) and calls `_state` only after `path.is_file()` was
true; a state file never written would have raised "did not finish within 60.0s" instead (fact-check
[261107-fact-check-n596.md](subagent-reports/261107-fact-check-n596.md)). So the file EXISTED and was gone a moment
later, when `_state` checked it again.

The state WRITE is not the cause: `_provision_background_record` (`.claude/provision.sh` ~917-926, also ~300-306)
writes a temp file and `mv -f`s it into place. The window is the directory switch: `_provision_switch` (~772-788) moves
the live `untracked/` (state file included) into the stage, renames `$DAEMON_DIR` aside, then renames the stage onto
the live path, so for that interval the state path does not exist
([261107-fact-check-n596-2.md](subagent-reports/261107-fact-check-n596-2.md)). A real reader (the status line, a
second `provision.sh`) can plausibly hit the same window and read "no sync recorded"; not yet checked.

**Proposal**: the test half first: `_outcome` reads once per iteration (no second `is_file`), treats a vanished file
as "keep polling", and routes its bound through `tests.load_scaling.scaled_seconds` per N222. Then the product half:
decide whether readers of `background-sync/*.state` must tolerate a missing file during a switch (treat absent as
"unknown, retry") or the switch keeps the state directory out of the moved `untracked/` (for example, write state
outside the swapped tree). Reproduce red by holding the switch between its two renames (a stub hook or a slowed `mv`)
while a reader polls.

**Status**: ⬜ open.

### N595 — `lint_on_edit` lints Go files under `testdata/`, which Go never builds

**Source**: fedora-desktop coordinator (desktop team bus, 7 November 2026), dogfooding v3.73.0.

**Evidence**: Go analyzer fixtures for go/analysis rules live under `testdata/` and are deliberately wrong code. The
go tool ignores any directory named `testdata` (and those starting with `.` or `_`). `lint_on_edit` lints them anyway
and denies the write.

**Proposal**: the Go lint strategy skips a path with a `testdata` component, matching the go tool's own rule, with a
test for a fixture under `pkg/x/testdata/src/a/a.go`. Check whether other languages' strategies have an equivalent
never-built fixture convention.

**Recurrence (fedora-desktop.1, bus `$zYs4vfhRHAEMK72DILdeDGu_eGoDGPn5ojtqs6_uhe8`)**: reported again on GOPATH-style
analysistest trees (`testdata/<rule>/src/...`), where `go vet` says "package ... is not in std" and the hook reports a
lint failure. Cause confirmed by reading: `GoLintStrategy.skip_paths` (`strategies/lint/go_strategy.py:85-86`) returns
`COMMON_SKIP_PATHS` alone, which holds no `testdata/`, and `lint_on_edit` gates only on it (`lint_on_edit.py:258`,
`:318`); the TDD Go strategy already skips it (`strategies/tdd/go_strategy.py:20`). No test pins the behaviour
(`tests/unit/strategies/lint/test_go_strategy.py` checks only that `skip_paths` is a tuple). Same root as N601
(`staged_lint_gate`), so one fix in the strategy should close both. Severity: Medium (a correct write is reported as a
lint failure on every fixture edit).

**Status**: ✅ Fixed 2026-11-26 with N745 (same defect, reported again by the fedora-desktop seat): `testdata/` is now in
`GoLintStrategy.skip_paths`; tests in `test_go_strategy.py`; release note 116.

### N594 — `lint_on_edit` reports "ruff not found" while ruff is on the session's PATH

**Source**: fedora-desktop coordinator (desktop team bus, 7 November 2026), dogfooding v3.73.0.

**Evidence**: a Python write drew "ruff not found", although ruff is on PATH in the session. The project pins ruff,
and its `./scripts/qa-changed.bash` finds and runs it. The lookup already tries the workspace `bin_dirs` first
(`.venv/bin` and `venv/bin` by default), then the daemon interpreter's bin, then the DAEMON's PATH (`strategies/lint/ common.py:39-73`, fact-check 261107-fact-check-n594-n595.md). So the miss is a ruff pinned somewhere else (a uv tool
directory, a project script's own location) that no declared `bin_dirs` names, while the session's PATH holds it and
the daemon's does not.

**Answered by the client**: ruff is a pipx install in the user's `~/.local/bin`, its version pinned in `.qa-versions`
and placed by the project's IaC. `qa-changed.bash` runs a bare `ruff` from the session PATH, which has `~/.local/bin`.
The daemon's PATH does not. `bin_dirs` cannot express it: `validate_bin_dirs_are_repo_relative` (config/models.py)
rejects absolute and `~` entries on purpose, so there is no config work-around.

**The class**: the daemon resolves a tool from its own process PATH, not the PATH of the session whose hook asked.
The daemon is long-lived and shared, so its PATH is whatever the first starter had.

**Proposal**: the hook forwarder runs in the session's environment, so it can carry the session's PATH in the event
envelope. The lint lookup (and any other tool resolution on a hook path) then searches `bin_dirs`, then the
interpreter bin, then the session PATH, then the daemon PATH. Keep it bounded (PATH only, never the whole
environment) and recorded in the not-found message. Test with a daemon PATH lacking the tool and an event PATH that
has it.

**Status**: ⬜ open.

### N593 — the acceptance harness failed in CI because the repository reached its own branch cap

**Source**: the coordinator, from PR #183's CI (run 42415884106, 7 November 2026). `test_playbook_harness` failed with
two probes denied by R-BRANCH-WIP-CAP at 10 of 10: half of them were Dependabot's new remote branches, the rest live
agent branches. The test is release Step 12.0's deterministic gate, so the failure would have blocked every release
and every main CI run while the cap stayed full.

**Evidence and causes**:

- **#339, a guard defect.** The creation guard's probe `git branch -f main main` assumes `main` is in `refs/heads`. A
  detached CI checkout has no local `main`, so the guard counted the default branch as new open work and denied it at
  the cap. Neither the default branch nor any exempt or protected name is ever work.
- **#365, a probe that depends on the environment.** The isolation advisor's "with worktree isolation" probe expects
  allow, but at the cap the creation guard correctly denies any `isolation: worktree` dispatch. The probe measured
  the repository's branch count, not its handler.

**Status**: ✅ fixed on main.

- `creation_verdict` allows any name `is_work_branch` rejects (`tests/unit/core/test_branch_creation_non_work_names.py`).
- `playbook_harness.environment_blocked` reports a non-creation-guard probe refused by R-BRANCH-WIP-CAP or
  R-BRANCH-DORMANT. The harness lists it by name in a warning and does not score it. The creation guard's own probes
  stay fully scored (`tests/unit/daemon/test_playbook_harness_environment_blocked.py`).
- Verified against the live daemon at 10 of 10: the harness passes with #365 listed. Release note 010.

### N592 — the ccy supervisor opens walked signal-directory entries without checking they are regular files

**Source**: fedora-desktop coordinator (desktop team bus, 7 November 2026). Their new QA gate,
walk-opens-non-regular-file (their issue #191), flagged the deployed v3.73.0 `.claude/ccy/claude-supervise.py`. It found
eleven glob or iterdir loops that `read_text` each entry, plus the session-modes walk. A FIFO makes the open block for
ever. Their owner's rule allows no exclude for a daemon-owned file, so fedora-desktop's push is held until a release
fixes it.

**Status**: ✅ fixed on main. `_read_regular_text` opens with `O_NONBLOCK` and reads only when `fstat` reports a
regular file, otherwise raising `OSError`, which every caller already handles. All 16 signal and `/proc` reads go
through it. Test: `tests/unit/supervise/test_walk_opens_regular_files_only.py`, which plants a FIFO matching each
of 11 loaders' globs, plus one under a `/proc`-shaped root, and requires a return within 5 seconds. Release note 009.

### N591 — the remote-delete guard denies a merged branch when the same command also removes its worktree and local branch

**Source**: the coordinator, cleaning up after merging Plan 00571's Phase 3 handoff (7 November 2026).

**Evidence**: `git worktree remove <wt> && git branch -d <name> && git push -q origin --delete <name>` was denied with
R-GIT-PUSH-DELETE-REMOTE ("not merged into the default branch"). `<name>` was `agent-a2809a4ad9ef0a871-8d56f967`, whose
tip 9aecfe3f4 is an ancestor of `origin/main` (merged and pushed as 29920b2b0 before the command ran). The same
`git push -q origin --delete <name>` on its own, moments later, was allowed. An earlier
`delete-branch X && git push origin --delete X` chain with no worktree removal was allowed too.

**Proposal**: reproduce with a fixture repository and probe the compound command. `prove_remote_merged` reads only remote-tracking refs, never
the local branch or worktree (fact-check 261107-n591-plan-fact-checker-sonnet.md). So the suspects are a parse of the
chained command picking the wrong target, or remote-tracking refs judged stale at hook time. The tracking refs were
updated by the push that merged the handoff, and nothing changed before the allowed retry except time. Fix with a regression test. The work-around (run the remote delete as its own call) costs one call, so this
is low priority.

**Status**: ⬜ open.

### N590 — `hooks-daemon --version` is refused as an unrecognised argument

**Source**: fedora-desktop coordinator (desktop team bus, 7 November 2026). Reproduced here: `bin/hooks-daemon --version`
prints the usage text and refuses the flag.

**Proposal**: add an argparse `--version` action on the top-level parser that prints the installed package version.
Test it through the CLI entry point.

**Status**: ⬜ open.

### N589 — `restart` detects a venv stale for the source and names `repair`, but does not repair it

**Source**: fedora-desktop coordinator (desktop team bus, 7 November 2026), from the host seat's v3.73.0 restart.
Reproduced in this session: SessionStart reported "DAEMON VENV NOT BUILT FOR THIS SOURCE", and `restart` prints "restart
does not build a venv; it reuses this one".

**Evidence**: after an upgrade, every other seat sharing the checkout has a venv whose `lock_hash` no longer matches
`pyproject.toml` plus `uv.lock`. Each seat then has to run restart (which warns and names repair), then repair, then
restart again.

**Proposal**: when restart's own staleness check fires, run the repair and continue in one step, reporting that it
did. Related open issues: #148 (sync after a pull) and #168 (provision says nothing to do while the venv is stale).
Fold it into whichever of those is worked first.

**Status**: ⬜ open.

### N588 — the upgrade's `modified_files` lists every dirty file in the tree, not what the upgrade wrote

**Source**: fedora-desktop coordinator (desktop team bus, 7 November 2026), upgrading to v3.73.0 (their e9607df9c).

**Evidence**: `scripts/upgrade.sh:975-983` fills `UPGRADE_METADATA`'s `modified_files` from
`git status --porcelain` over the whole project tree, so it names every uncommitted file. The tree held 33 unrelated
uncommitted files from another agent beside the 4 the upgrade changed, and all 37 were listed. The comment there says
the project agent filters by daemon-owned prefixes, but fedora-desktop's bash-limits gate exempts a file as daemon-owned
while an upgrade commit lists it in `modified_files`. Pasting the block as instructed would have silently exempted the
33 unrelated files. The client recorded the 4 real files by hand.

**Proposal**: snapshot `git status --porcelain` (with content hashes for files already dirty) before the deploy and
list only paths that are new or changed afterwards. Alternatively, refuse to start on a dirty tree and name the files.
Add a test with a pre-dirty unrelated file that must not appear. Client-visible, so a release note is required.

**Status**: ✅ fixed on `agent-ac4f3ae9be87cf434-a6fe075d`: `upgrade.sh` Step 1b snapshots every dirty path with a
content hash before Step 3, and `modified_files` lists only paths new to the dirty set or whose content changed
(renames list both sides; spaces and deletions handled). Release note `008`. Test:
`tests/integration/test_upgrade_sh_modified_files_scope.py`.

### N587 — `ask_user_question_blocker` called the session unattended while the owner was typing to it

**Source**: the owner, during the v3.73.0 release (7 November 2026): "dog fooding error there - not sure why it was
regarding it as unattended".

**Evidence**: mid-release, the owner sent four messages within minutes, all delivered mid-turn (the remote-docs
question and its correction, the README link and handler catalogue, and "do not allow changes to delay the release").
An AskUserQuestion about accepting two review defects was then denied with R-ASK-USER-QUESTION-UNJUSTIFIED. The deny
text said "there is no genuine human prompt in this session in the last 30 minutes". The handler judges presence from
the session transcript's tail, counting plain-text `user` records whose `origin.kind` is `human` (fact-check
261107-plan-fact-checker-n584-n587-sonnet.md). So the miss is in how Claude Code records a message queued mid-turn (a
different record shape or origin) or in the tail window being too short for a long, busy turn. The coordinator had to
assume the answer and record it.

**Proposal**: take this session's transcript, find the records the four mid-turn messages produced, and establish which
of the two causes applies. Then count that record shape as human presence (or widen the window), with a test that a
session whose last human input arrived mid-turn is judged attended.

**Status**: ⬜ open.

### N586 — release housekeeping re-fetches every vendored doc, even one checked days ago

**Source**: the owner, during the v3.73.0 release (7 November 2026): "remote docs refresh - please tell me this only
refreshes docs that are over X days old?" It does not.

**Evidence**: RELEASING.md Step 1H runs `bin/hooks-daemon remote-docs refresh --all`, which re-fetches every stored
document whatever its age. `--stale-after-days` sets the freshness window recorded on a capture (`add`). It is not a
filter, and `refresh` ignores it, taking the window from each document's own record. On v3.73.0 that touched 49 files:
12 docs had real upstream changes, 36 were byte-identical upstream (same `source_sha256`) yet still had `fetched_at`
and `stale_after` rewritten, and the generated index `.claude/REMOTE-DOCS.md` was re-rendered. For example,
`memory.md` had been fetched two days earlier. `remote_docs/store.py` rewrites an unchanged document on purpose, and
that is correct: the frontmatter records when the page was last checked, which is cheap to keep and vital.

**Owner ruling (7 November 2026)**: keep the frontmatter update exactly as it is. An earlier proposal here (skip the
rewrite when the hash is unchanged, and a separate stale-only mode) was backwards and is withdrawn. The question was
why re-check a page that was checked recently at all.

**Proposal**: a re-check TTL (around 7 days, configurable). `refresh` skips any document whose `fetched_at` is within
the TTL and fetches the rest, stamping the frontmatter as today. A `--path` (the changelog Step 1c needs) or a force
flag bypasses the TTL. Low priority: at about 50 pages the cost is small.

**Status**: ⬜ open (low priority, per the owner).

### N585 — `worktree-reap --reap-branches` keeps a merged branch that is ahead of its own upstream

**Source**: this session, 7 November 2026, reaping two finished agent worktrees after Plans 00571 and 00572 merged.

**Evidence**: `agent-af0556169a3dc9dbd-f7641538` had been fast-forwarded locally to the integration head, which was
merged into `main`, past its pushed upstream. `worktree-reap --reap --reap-branches` removed the worktree but printed
`git kept the branch ... not yet merged to refs/remotes/origin/...`, because it deletes with `git branch -d`, which
checks the upstream. `delete-branch` on the same branch classified it as `merged-unpushed` and deleted it losslessly
behind a bundle. The two commands disagree on the same proof, and the run still reported the worktree as REAPED. Its
exit 1 came from the refused `worktree-plan-00573-admin-override` worktree, not the kept branch: a kept branch counts
toward neither the refused nor the unmerged total, so on its own it exits 0, and a caller cannot see it from the exit code.

**Proposal**: have `worktree-reap --reap-branches` delete through the same `branch_safety.delete_branches` path
(containment against the protected ref, plus a bundle) instead of `git branch -d`.

**Status**: ✅ fixed on `fix-3730-review`: `prune_branch` deletes through `branch_safety.delete_branches` (recovery bundle under `untracked/deleted-branches/`), and a branch it keeps is reported `KEPT` and counted toward the non-zero exit. Tests: `test_cli_worktree_reap_merged_unpushed.py`.

### N584 — a sub-agent edited source through Python scripts, routing around every Write/Edit content guard

**Source**: this session, 7 November 2026, cleaning up after Plan 00570 (#166).

**Evidence**: the #166 implementation sub-agent's worktree scratch held `edit_bs.py`, `edit_inv.py` and
`edit2.py` to `edit4.py` (341 lines total). Each does `Path(...).read_text()`, asserts a count, `str.replace`s and
writes back into `src/claude_code_hooks_daemon/daemon/branch_safety.py`, `core/branch_inventory.py` and others. Run
as `python edit_x.py`, they change source with none of the PreToolUse content guards (`qa_suppression`,
`error_hiding_blocker`, `security_antipattern`, `comment_changelog`) seeing the text. `lint_on_edit` lints files a
Bash command AUTHORS by redirect, `tee` or heredoc, not files a script writes. The merged result still passed the
whole-tree static QA scan (error_hiding, security, inline_suppressions run over every file), so nothing slipped
through this time. The gap is real, though: the edit-time defence did not see it.

**Proposal**: (a) detect a Bash command that runs a script from `untracked/scratch/` (or `python -c`) which writes
into tracked source, using the post-command `git status` delta, and run the content guards over the changed files
afterwards, as `lint_on_edit` does for authored files; (b) brief sub-agents that source edits go through `Edit`
(dispatch templates). (a) is the durable fix, since (b) relies on compliance.

**Recurrence (same day, Plan 00572 Task 1.5)**: the release-slate fix sub-agent reported editing two test files
(`tests/unit/core/test_release_slate.py`, `tests/unit/daemon/test_cli_release_slate_check.py`) "with a short Python
script rather than Edit", and writing tests together with the fix instead of red first. The coordinator then proved
red/green by hand: 9 of 86 tests fail against main's `release_slate.py` and all pass on the fix. Two occurrences in one
session means (b) alone does not hold. Raise priority on (a).

**Third occurrence (same day, Plan 00573)**: the admin-override sub-agent's worktree scratch held `add_tests.py`,
`impl_cli_guard.py`, `fix_cli.py`, `fix2.py` and `plan_edit.py`, found while reaping the merged worktree. Three of the
session's implementation sub-agents edited source this way, so it is the default behaviour, not an outlier.

**Status**: ⬜ open.

### N583 — `secret_file_guard` matches a jq field path as if it were a protected file

**Source**: this session, 7 November 2026, enabling repository security settings (Plan 00572).

**Evidence**: a `gh api ... --jq '<dot path into the security_and_analysis object, ending at the scanning status field>'` command was denied with R-SECRET-BASH-MENTION. The guard matched the jq expression token against
the `*.secret*` file glob. A jq field path names no file, and the same command with a shorter jq path passed.

**Proposal**: tokens that are clearly jq/JSON paths (the argument of `--jq`, `-q` or `jq` filters) should not be
judged as file paths. More generally, a glob match should require a path-shaped token (containing `/` or naming an
existing file) before denying, while keeping the deny for a real file named that way.

**Status**: ⬜ open.

### N582 — `work-queue done` names the issue it just delivered as the next workable issue

**Source**: this session, 7 November 2026, closing the #174 queue record (Plan 00569).

**Evidence**: `bin/hooks-daemon work-queue done issue-174-screen-arch --sha ae0af5761e8e` printed
"next workable issue: #174 - start it now". #174 was the issue that record had just delivered. It was still open and
labelled `agent-working`, because the runbook runs `done` at Step 7, before Step 8 closes the issue.

**Root cause** (Plan 00571 `ROOTCAUSE.md`, item 3): `_next_issue_line` (`daemon/work_queue_cli.py`) takes the first
entry of `workable_numbers` (`utils/workable_issues.py`), which never excludes `agent-working`. The queue record stores
no issue number, so `done` cannot exclude its own issue. The cache is also ordered newest-first, while the runbook
selects oldest-first, and the idle-stop gate reads the same cache.

**Proposal**: exclude `agent-working` (and `agent-needs-human`) issues from the workable set. Store an optional
`--issue N` on `work-queue add` and exclude it in `done`. Order oldest-first in one function that the stop gate shares.

**Status**: ⬜ open.

### N581 — the branch stop guard reports branches with a running work-queue agent as "abandoned"

**Reproduced again** 7 November 2026 on `worktree-plan-00571-branch-pools` while its sub-agent was committing. Taken
into Plan 00571 as Task 2.5.

**Source**: this session, 5 November 2026, while the #161 and #162 implementation agents were working.

**Evidence**: each coordinator stop drew "Branches abandoned at stop after 3 blocks: worktree-issue-161-nested-root,
worktree-issue-162-lsp-extless". Both branches were recorded as `running` in `bin/hooks-daemon work-queue`, and their
sub-agents were live and committing in those worktrees. The coordinator cannot "finish, park or hand over" a branch a
sub-agent owns, so the guard's escalation gives it nothing to act on.

**Proposal**: R-BRANCH-STOP-GUARD should treat a branch named by a `running` work-queue record (or a live sub-agent's
worktree) as handed over, and say so instead of counting it as abandoned.

**Status**: ⬜ open.

### N580 — the v3.72.1 release review found that `delete-branch` proves an integration line against `--protected-ref`

**Source**: RELEASING.md Step 10 code review of v3.72.1, 5 November 2026
(`untracked/release-artifacts/code-review-v3.72.1.md`, probes reproduced).

**Evidence**: I1 — `cmd_delete_branch` passes `line_names` but no `line_targets`, so `classify_branch` falls back to the
caller's `--protected-ref`. `delete-branch release/1 --protected-ref release/2`, or `--protected-ref <its own sha>`,
deletes a line that the default branch does not hold. That contradicts N577's contract: a line may be deleted only once
the DEFAULT branch holds it. I2 — nothing tests cleanup_after_merge's rule that "a merge into one line proves nothing
about another": a mutant with `refuse_lines = False` passes 146 tests. S1–S5 are lesser findings: an empty
`line_targets` is treated as "not given"; the clean_sweep line plumbing cannot be reached; a docstring is out of date;
a custom-named default branch is missing from never_work (this predates the release); and `claudemd_excludes` has an
OSError crash, glob classes and an untested root-level worktree.

**Status**: ✅ fixed on the release branch (`debdbd355` tests, `17771a14f` fixes, merged `fc9050800`) before tagging (every finding that describes a defect is fixed, blocking-labelled or not, RELEASING.md Step 10).

### N579 — the release blocker denies a stop whose only remaining work is background jobs that will wake the session

**Source**: this session, 5 November 2026, during the v3.72.1 release.

**Evidence**: CI was running in the background (`gh run watch`, Step 8c), along with the Step 12.0 gates and two agents.
Every completion notifies and wakes the session. A `STOPPING BECAUSE:` naming those jobs was still denied by
R-RELEASE-IN-PROGRESS, so the only way to comply was a bounded foreground busy-wait, which costs turns and adds
nothing. RELEASING.md Step 8c itself tells you to wait in the background.

**Proposal**: let `release_blocker` allow a stop while a tracked background task or a running sub-agent of this session
is live, the same way the background-process tracker already knows them, and keep denying when nothing is in flight.

**Status**: ⬜ open.

### N578 — a merged branch's remote delete is denied when chained after its worktree removal and local delete

**Source**: this session, 5 November 2026, cleaning up the merged N577 fix branch.

**Evidence**: `git worktree remove <wt> && bin/hooks-daemon delete-branch <b> --protected-ref main && git push -q origin --delete <b>` was denied with R-GIT-PUSH-DELETE-REMOTE, with no branch-specific reason in the message. The same three
commands then ran separately and all succeeded, the push included (`origin/<b>` was an ancestor of `origin/main`
throughout). A chained `git push -q origin --delete a b c` on its own was allowed earlier the same day, so the trigger is
the preceding commands in the chain. The deny also printed only the generic text, not the specific problem.

**Status**: ⬜ open (reproduce with a TDD test on the chained shape; make the deny name its specific reason).

### N577 — feature branches merged into a release branch count as unmerged unless `release/*` is an integration line, and declaring it blocks the release branch's own remote delete

**Source**: owner question, 5 November 2026 (projects that merge feature branches into release branches).

**Evidence**: three automatic paths judge "merged" against the default branch plus `branches.integration_lines` only
(default: empty): the remote-delete proof (`destructive_git.py` `_proof_targets`, ~line 856), the WorktreeRemove cleanup
(`core/branch_cleanup.py` `delete_if_merged` via `cleanup_targets`, ~line 408), and post-merge cleanup
(`handlers/post_tool_use/cleanup_after_merge.py` `merge_target_qualifies`, ~line 148). A feature branch merged only into
`release/x` is therefore denied a remote delete and left by both cleanups. Declaring `integration_lines: ["release/*"]`
fixes all three, but integration lines are "never deleted remotely by an agent" (`config/models.py` ~2404), so the
release branch's own `git push origin --delete release/x` (RELEASING.md Step 15 in this repo) would then be denied even
after it is merged into the default branch. Local `git branch -d`/`-D`, `delete-branch --protected-ref <line>` and
`git worktree remove` do not depend on this.

**Proposal**: an integration line that is itself an ancestor of the default branch (proven the same way as any merged
branch, remote tip confirmed with `ls-remote`) may be deleted remotely by an agent; and document `integration_lines` as
the release-branch-workflow setting in the branch-hygiene guidance.

**Status**: ✅ fixed (`4d219dffa`). Owner ruling, 5 November 2026: "MUST be allowed to delete a merged release branch." An
integration line is no longer refused by name by the remote-delete guard, `delete-branch`, `delete_if_merged` or
`cleanup_after_merge`; it must be an ancestor of the DEFAULT branch only (another line is no proof) and the remote tip
is still confirmed with `ls-remote`, else it is refused as an integration line not yet merged into the default branch.
Default, exempt, protected names and tags are unchanged, and `branch-sweep --clean` and orphan pruning never offer a
line. Release note `UNRELEASED/release-notes/003`.

### N576 — the stand-in gate re-arms every three hours when every pending item is reserved

**Source**: this session, 5 November 2026. After the 02:53 stand-in declined every pending item as RESERVED (Plan 00560
Q5, a shipped client default; Plan 00564 Task 1.1, a push to the real remote; journal entries `025340Z` in both plans),
each later `[awaiting-human]` stop was denied by R-STOP-STAND-IN-MISSING until another stand-in cron was scheduled, and
each stand-in tick then costs a model turn to re-establish that nothing has changed.

**Proposal**: once a stand-in has recorded a decline for every item the stop names, and no owner message or new item has
arrived since, the gate should accept the stop without a new stand-in (or the stand-in declines should satisfy it until
the item list changes).

**Status**: ⬜ open.

### N573 to N575 — v3.72.0 release gate and post-release cleanup

**Source**: the v3.72.0 release (PR #157) and the Plan 00563 merge, 4 November 2026.

- **N573 (open)**: an agent worktree made by Claude Code's `isolation: worktree`
  (`.claude/worktrees/agent-aae785a2dc25b659a-5cad6d1c`, branch merged into main) cannot be removed. The worktree guard
  lists the daemon env path under `.claude/` as unrecoverable content, rendered with a trailing slash, as a directory.
  That path is secret-protected, so an agent can neither inspect nor delete it, and every earlier `worktree-rel372-*`
  worktree holding the same path as a file was removed without complaint. Either the agent worktree really holds a
  directory there (something created it), or the guard mis-classifies it. A human has to look; the agent must not.
- **N574 (fixed)**: the release gate's py3.13 integration leg failed with EDQUOT under `/tmp/pytest-of-runner` on runner
  image `ubuntu26/20261101.64` (the previous image passed the same commit). The fix in v3.72.0 points TMPDIR at `/ci-tmp`
  in both workflows. `$RUNNER_TEMP` was tried first and failed 12 unit tests: it sits under `/home/runner`, whose
  `.claude` the root-discovery tests found, and its length overflowed AF_UNIX socket paths. One test whose layout depended
  on the tmp path's sort order was pinned (`3a94db888`).
- **N575 (fixed)**: `scripts/release/check_release_ci.py` was tracked 100644, so RELEASING.md Step 13.2's direct
  invocation failed with "Permission denied". Fixed in `852e25552`.

**N573 root cause**: the path is the WorktreeCreate seed symlink this project configures (`worktree_create.options.seed`,
`default_mode: symlink`). `worktree_blockers` (`core/branch_cleanup.py`) rendered the symlink as a directory to match
globs, and a symlink no glob named was reported as lost content, so every worktree holding a seeded symlink (every
`isolation: worktree` agent worktree in this repository, three of three observed) was unremovable. A removal only unlinks a symlink; the target outside the worktree survives (now proven by a test that runs
`git worktree remove`).

**Status**: N573 ✅ fixed (merge `93f26ef07`; the real-removal test `98a9ee871`; release note 002). N574 ✅ fixed (`0414d5291`, `8de7062b0`, `3a94db888`). N575 ✅ fixed (`852e25552`).

### N569 to N572 — the v3.72.0 Claude Code changelog review (2.1.309 to 2.1.318): one conflict, two adopts, one redundant

**Source**: RELEASING.md Step 1c for v3.72.0; the review is
[subagent-reports/261104-claude-code-review-v3.72.0.md](subagent-reports/261104-claude-code-review-v3.72.0.md). The
release host ran Claude Code 2.1.318.

- **N569 (conflict, 2.1.312)**: usage-limit messages now call the 5-hour window the "5-hour limit", not the "session
  limit". `handlers/user_prompt_submit/limit_rebrief.py` `_LIMIT_RE` (~line 82) matches only `session|weekly`, so a
  5-hour-window kill is not recognised and no re-brief fires. Widen the regex and update the acceptance-test sentence.
- **N570 (adopt, 2.1.314)**: hooks matching Bash now run on shell commands started by the Monitor tool (block or ask
  only, no approve or rewrite), and `if` conditions such as `Monitor(tail *)` match its commands. The Bash command
  guards (`pipe_blocker`, `sed_blocker`, destructive git, secret guards) select on tool name Bash. **Verified live on
  2.1.318 (4 November 2026):** a Monitor call reaches the daemon's PreToolUse with tool name `Monitor` (the
  orchestrator-mode recorder logged `Monitor`, not `Bash`), so every Bash-only command guard ignores a command started
  through Monitor. The gap predates v3.72.0 and is not a regression. The fix is cross-cutting (every handler that
  selects on `ToolName.BASH` and reads the command through `get_bash_command`), so it needs its own plan rather than a
  release-branch patch.
- **N571 (adopt, 2.1.312)**: Write now refuses to overwrite a very large subdirectory CLAUDE.md, rules file or
  @-included file after Claude saw only its start, and asks Claude to read it all or edit in place. This extends
  instruction fact G4-05. `write_clobber_guard` is complementary (it keys on "not read this session", not "read only
  the start"), so no handler change.
- **N572 (redundant, 2.1.314)**: `permissions.blockWritesOutsideWorkingDirectories` makes Write, Edit and
  NotebookEdit refuse paths outside the working directories. It overlaps `project_containment`
  (R-WRITE-OUTSIDE-PROJECT-ROOT) only in part: the daemon bounds by the repository root and also judges Bash
  redirects. Keep the handler; the setting may be offered as defence in depth in the shipped settings template.

**Status**: N569 ✅ fixed in this release (`ba8f18699`, merged via `worktree-rel372-misc`). N570 ⬜ open: payload
shape verified, cross-cutting fix not started. N571 ✅ recorded on
`release/3.72.0`: G4-05 extended and the contract re-audited at 2.1.318 (META.json page hash `275fe39e…`; G3-05
re-anchored because the page dropped its "unconditionally" sentence). N572 ✅ recorded, no change: the handler stays.

### N568 — a signalled scaffold-lock holder released the lock and carried on through the critical section

**Source**: CI run 41488623264, job "QA (Python3.12)", 2026-11-02.
`test_mkroutine_scaffolder.py::TestConcurrency::test_parallel_runs_get_distinct_numbers` failed with both runners
exiting 0 and the routine dir holding `00001-first-sweep` AND `00001-second-sweep`. The second runner's collision
guard would have died on the first runner's folder, so both were inside the critical section at once. Commit 63a58352d
(the `BASHPID` owner check in `release_lock`) was an earlier attempt and did not fix it: bash never runs an inherited
EXIT trap in a command substitution or `( )` subshell (verified on bash 5.2.37).

**Root cause (defect)**: `acquire_lock` in `mkroutine.bash`, `mkplan.bash` and the deployed `mkplan.bash` template
used to set `trap release_lock EXIT INT TERM`. On INT or TERM bash runs the function and then RESUMES the script, so the holder
removed the lock and went on to allocate a number without it, exiting 0. That is the only path in either script that
produces the observed signature (both exit 0, overlapping critical sections). **Fix**: EXIT keeps `release_lock`; INT
and TERM now `exit 130` / `exit 143`, which runs the EXIT trap. Test: `tests/unit/scripts/test_scaffold_lock_signal.py`
parks the holder inside the lock with a `git` shim that blocks on the counter read, signals it, and requires a non-zero
exit, no folder and no lock left. It was red 4/4 (both scripts, both signals: exit 0 and `00001-signalled-run`
created) and is green after the fix.

**Not confirmed**: what signalled the runner on CI. The script is otherwise sound: 820 concurrent pairs (12 parallel
harnesses on 2 CPUs, plus 100 pinned to one CPU) and 40 pairs under an inherited `SIGCHLD=SIG_IGN` produced no
duplicate. Ruled out: the EXIT trap firing in subshells; anything run before `acquire_lock` touching the lock or the
counter (only a read-only `rev-parse`); `git config` races (the guard proves overlap whatever the counter said); and
the test itself (fresh `tmp_path`, no signals sent). Evidence that would settle it: the two runners' stderr on the
next failure (the test now reports both on every failure), or a run of the suite with `strace -f -e trace=signal` on the scaffolder pair.

**Still open after the signal fix**: CI run 41512426302 (main at eb2aa1e52, which carries the fix above) failed the
same test with the same signature, so the signal path is a real defect but NOT the CI cause. The truncated stderr, in
that run's `qa-targeted-output` artifact (`changed_tests.json`, `pytest_output`), shows a runner bootstrapping from an
unset counter. `mkroutine.bash` now has an opt-in `MKROUTINE_TRACE=1` that logs every
lock and counter event with a timestamp and pid, and the test turns it on and reports both runners' full stderr as plain
text, so the next CI failure carries its own interleaving.

**Root cause of the CI duplicate (found)**: the external `mkdir`. Full-matrix CI run 41530438536 ran on runner image
`ubuntu-26.04` and failed the same test on Python 3.11 and 3.13 with `MKROUTINE_TRACE` on. The trace shows both runners
logging `acquiring …/.mkroutine.lock` within 20 µs of each other, then both logging `lock acquired after 0 busy attempt(s)` within 11 µs: two `mkdir` calls on one path both exited 0. Both allocated `00001`, and one runner's later
`rmdir` failed with "No such file or directory" because the other had already removed the lock. A kernel `mkdir(2)`
cannot succeed twice on one path; Ubuntu 25.10 and later ship the Rust uutils coreutils as `mkdir`, whose exit status
under that race evidently does not mean "I created it" (not confirmed from uutils' source; the fix does not depend on
the exact mechanism). Locally, with GNU coreutils, it never reproduced.

**Class**: a lock whose exclusivity rests on an external `mkdir` failing with EEXIST. **Sweep** (`*.sh`, `*.bash` and
the extensionless shipped bash scripts, archived `Completed/` plans excluded): `CLAUDE/Plan/mkplan.bash` and its
deployed template `src/claude_code_hooks_daemon/install/templates/mkplan.bash`, `CLAUDE/Routine/mkroutine.bash`, the
`mkdir` fallback backend of `scripts/install/venv.sh`, and one the brief did not list: the background-sync lock in
`provision.sh` (`.claude/provision.sh` is a symlink to it). All five are fixed. The Python side of the venv lock
(`daemon/venv_lock.py`) used `os.mkdir`, a direct syscall and so outside the class, but it had to move to the same
lock shape so the two still exclude each other.

**Fix**: each lock is now a regular FILE holding the holder's pid, created by bash itself with a noclobber redirect
(`(set -C && printf '%s\n' "$pid" > "$lock")`), which opens with `O_CREAT|O_EXCL`; `set -C` is confined to the subshell.
`set -C` is POSIX, so macOS/BSD bash 3.2 keeps working. The lock paths are unchanged, so a lock DIRECTORY left by an
older version fails the exclusive open too (bash reports EISDIR) and is honoured as held: the scaffolders wait and time
out naming it, venv.sh and `venv_lock.py` reclaim it by age, and provision.sh reads the pid file inside it. The owner-only
release (`BASHPID`), the EXIT/INT/TERM handling, the retry, timeout and error text, the `MKROUTINE_TRACE` events, and
venv.sh's stale age and heartbeat are kept; the heartbeat's error log moved beside the lock file. `.mkplan.lock` and
`.mkroutine.lock` are gitignored, since a held lock file (unlike an empty directory) would show in `git status`.

**Test**: `tests/unit/scripts/test_lock_survives_a_permissive_mkdir.py` puts a `mkdir` first on PATH that succeeds when
the directory already exists (after a 0.2s sleep). It parks one scaffolder inside the lock (the `git` shim from the
signal test) and requires that a second runner never reaches the counter read; it runs two scaffolders in parallel and
requires distinct numbers; and it requires venv.sh's fallback lock to answer 75 (held) to a second taker. All 5 cases
were red against the unfixed scripts (second runner entered the critical section; `numbers=['00001', '00001']`; the CI
`rmdir` failure reproduced for mkplan; venv `second=0`) and are green after the fix.

**Status**: ✅ Fixed on branch `worktree-lock-oexcl` (signal defect eb2aa1e52; root cause, the external `mkdir`, on
this branch). Confirm on the next `ubuntu-26.04` CI run.

### N567 — `init.sh` aborts when it is sourced if `untracked/` cannot be created, before any fail-closed arm runs

**Source**: dogfood, 2026-10-31. Found while building Plan 00555 Tasks 2.5/2.6 (branch
`agent-ab5a501abf09caa6d-fada9658`; the build report there is
`subagent-reports/261031-task-2.5-2.6-build.md`).

**Evidence**: the agent wiring the stop-bound counter tested with `untracked/` replaced by a regular
file. `init.sh` then exits 1 when it is sourced, before the code under test runs. The cause is the
top-level `mkdir -p "${HOOKS_DAEMON_ROOT_DIR}/untracked"` (`init.sh:2066`, under `set -euo pipefail`
from line 23). In a client install that path is `.claude/hooks-daemon/untracked`. Two tests had to
use a directory at the counter path instead. A Stop or PreToolUse hook that exits 1 is not a deny:
Claude Code reads only exit 2 or a JSON decision as a block. So a hook that cannot create
`untracked/` may fail open, not closed. This has not been reproduced against the live hook entry
scripts.

**Fix direction**: reproduce it against `.claude/hooks/stop` and `.claude/hooks/pre-tool-use` with
an uncreatable `untracked/`. If it fails open, make the source-time failure emit the fail-closed
deny, and add a row to `fail-open-boundaries.yaml`.

**Status**: ⬜ open.

### N566 — the goal evaluator keeps re-entering a goal-blocked session, so the retraction never runs

**Source**: dogfood, 2026-10-31, in the session working Plan 00555.

**Evidence**: the goal-loop detector put the session in goal-blocked mode and told it to run
`bin/hooks-daemon clear-goal`, journal the reason and stop. The session did all three: the queued
retraction is reported, and the journal entry is `131551Z-decision-c83609.md`. The retraction waits
for the ccy supervisor to type `/goal clear` "at its next idle". On every `[awaiting-human]` stop,
though, the goal's stop-hook evaluator rejects the stop and feeds the condition back in. That
happened six times in a row, each time with the same reasoning (Tasks 2.5 and 2.6 still unticked
and owner decisions not obtained), so the session never goes idle. Each rejection costs a full
model turn and buys nothing.

**Fix direction**: while the goal-blocked mode or a queued retraction is live, the goal evaluator's
re-entry should be stood down, or the retraction applied directly, rather than waiting for an idle
that the evaluator itself prevents. The alternative is for the goal-loop block to accept an
`[awaiting-human]` stop as final.

**Status**: ⬜ open.

### N565 — a venv self-heal leaves the old-key venv behind, and `untracked/lsp-venv` is not repointed until the daemon starts

**Source**: dogfood, 2026-10-31. Plan 00555's drift self-heal demonstration
(`../Completed/00555-self-install-venv-python-version-lockout/subagent-reports/261031-drift-self-heal-demo.md`),
followed up in `261031-fresh-check-drift-fix.md`, finding 4.

**Evidence**: after a hook self-heals a drifted py311 venv by building a py313 one, the py311
directory stays under `untracked/`. `untracked/lsp-venv` is maintained only by
`_ensure_self_install_lsp_venv_symlink` (`core/project_context.py:75`) at daemon start, so it keeps
naming the old venv until the daemon next starts. The follow-up could not reproduce a stale link
once the daemon had started. The demo most likely read `/workspace`'s link rather than the scratch
tree's.

**Fix direction**: decide whether a successful self-heal build should repoint `lsp-venv` and
classify the replaced venv for pruning, or whether the next daemon start, which repoints the link,
is enough. Prune already keeps any venv a running process uses.

**Status**: ⬜ open (low severity).

### N564 — playbook probe #120 fails whenever the acceptance gate runs in a linked worktree

**Source**: dogfood, 2026-10-31. Found in Plan 00555's final full gate, which ran in
`.claude/worktrees/p555-dbf-fix`. It failed in the 3.11 and 3.12 legs, and on 3.13 when re-run against
the live daemon.

**Evidence**: `tests/acceptance/test_playbook_harness.py::TestTheDeclaredProbesBehaveAsDeclared` fails
on 1 of 256 probes: "#120 WorktreeFileCopyHandler: denied, but for a reason that does not match \['from a
worktree into the main repo', 'git history'\] -- observed: 'BLOCKED [R-WRITE-OUTSIDE-PROJECT-ROOT]…'".
The same test passes on main. The branch changes no handler, core or acceptance file.

**Cause (unverified)**: the probe's `extra_hook_input` sets `cwd` to `$MAIN_CHECKOUT_DIR`
(`worktree_file_copy.py:197`). Inside a linked worktree that is the main checkout, which lies outside
the worktree daemon's project root, so `project_containment` denies first and the expected reason never
appears.

**Fix direction**: confirm the cause. Then make the harness, or the probe, give the same verdict in a
worktree as in the main checkout, because the full gate is meant to run in a worktree before merge.

**Status**: ⬜ open.

### N563 — WorktreeCreate refuses every sub-agent worktree when the session stands inside a linked worktree

**Source**: dogfood, 2026-10-31. A `defence-before-fix:conformance-reviewer` dispatch from a session
whose `cwd` was `.claude/worktrees/p555-dbf-fix` failed with "WorktreeCreate produced no worktree path …
Handler worktree-create crashed".

**Evidence**: the daemon log shows `WorktreeSeedError: Cannot seed worktree — 1 configured entry is unusable: '.claude/hooks-daemon.env': no such file or directory at the repository root`. The file
exists at `/workspace` (`secret-meta`: exists, 0600). The same dispatch succeeded once the session's
`cwd` was `/workspace`.

**Cause**: `WorktreeCreateHandler._repo_root` (`worktree_create_handler.py:143-166`) returns
`GitRepo.resolve_for(cwd).root`. For a linked worktree that is the worktree's own toplevel, not the
main checkout. Seeding (`validate_seed_sources(Path(root), …)`) therefore looks for gitignored seed
files in the linked worktree, which never holds them, and the new worktree would also nest under
`<linked-worktree>/.claude/worktrees/`. The crash is reported as a WorktreeCreate deny, which that event
cannot express (RESPONSE CONTRACT VIOLATION in the log).

**Fix direction**: anchor to the main working tree (the parent of git's common dir) when `cwd` is in a
linked worktree, with a test that creates a linked worktree and fires WorktreeCreate from inside it.

**Status**: ✅ fixed in `dc45486fa`, merged to main. `GitRepo.main_worktree_root()` anchors the
handler to the main checkout. WorktreeRemove does not share the defect (report
`subagent-reports/261031-n563-worktree-create-anchor.md`).

**Known limit**: in a bare-repository layout, the first `worktree list` record is the bare
directory, so the handler anchors there. That layout has no main checkout to hold seed files, so
seeding could not succeed from it either way. Revisit if a bare-repo user reports it.

### N562 — the format gate's JSON names no file when black cannot parse one

**Source**: dogfood, 2026-10-31. Seen while classifying Plan 00555's full-gate failures. It fails on main
with the workspace venv (py3.13), so the DBF branch did not cause it.

**Evidence**: `tests/unit/qa/test_run_format_check.py::TestFormatGateAgreesWithExitCode::test_an_unparseable_file_fails_the_json_too`
fails at its last assertion. The gate exits 123 and reports `passed: False`, as the test wants. The summary
is `{'total_violations': 1, 'passed': False, 'error': 'black exited 123 (expected 0 or 1) -- it did not finish formatting, so this run cannot be reported as clean'}`, and neither that error nor
`violations[0].file` names `broken.py`. So the reader learns that a file could not be formatted, but not
which file.

**Cause** (fact-check `subagent-reports/261031-fact-check-n562.md`): the installed black, 26.10.1,
reports this input as `error: cannot parse for target version Python 3.13: <path>:1:6`. The parser at
`run_format_check.sh:99` matches only `error: cannot format <path>: ...`, so `violations[0].file` stays
empty.

**Fix direction**: parse both message shapes, taking the path from `cannot parse for target version X.Y: <path>:L:C` as well as from `cannot format <path>:`. Add a test fixture for each shape.

**Status**: ⬜ open.

### N561 — the rollback state snapshot never creates its `files/venv/` and `files/gitignore/` directories

**Source**: dogfood, 2026-10-29, Plan 00555's Defence Before Fix sweep of `scripts/install/rollback.sh` (the
rollback-snapshot gate test on branch `p555-dbf-fix`).

**Evidence** (`scripts/install/rollback.sh` on main, lines 199-216): `create_state_snapshot` redirects `grep`
output to `$snapshot_dir/files/gitignore/root.gitignore` and `pip freeze` output to
`$snapshot_dir/files/venv/requirements.txt`. Only `backup_file` runs `mkdir -p`, and neither of these goes through
it, so both redirects fail with "No such file or directory". Each sits in an `if …; then :; fi` (the gitignore one
written for grep's no-match exit, the venv one for a failed `pip freeze`), which discards the failing exit status.
The shell's message still reaches stderr on a direct call, but `upgrade_version.sh` hides the snapshot's stderr, and
the snapshot reports success without either file.

**Fix direction**: create both directories before copying, and fail the snapshot when a backup it promises cannot be
written. Add a test that snapshots a tree with a venv and a `.gitignore` and asserts both are present.

**Status**: ⬜ open. It is out of Plan 00555's class (venv interpreter trust), so it was left unfixed there.

### N560 — the stand-in re-rules an unchanged question every three hours

**Source**: dogfood, 2026-10-28. Five stand-in ticks fired in one awaiting-human stretch (05:47, 08:47, 11:53,
14:57, 17:58).

**Evidence**: the fourth and fifth rulings were identical declines of an unchanged question: every open item is
reserved (safety-control narrowing or a release). The third ruling had one new item to rule on (#144, filed after the
second) and chose the status quo for it. `stand_in_verdict` (`utils/stand_in_cron.py`) denies whenever no live
`[tick:stand-in]` cron exists and never looks at a prior ruling, so R-STOP-STAND-IN-MISSING requires a fresh one-off
stand-in on every `[awaiting-human]` stop. Each cycle costs a sub-agent dispatch, a journal entry, a commit and a new
cron, and produces no decision. The dispatch alone was 41.6k to 42.1k sub-agent tokens per round, from the task
notifications' usage lines.

**Fix direction**: let the stop gate stand down when the last stand-in ruling declined everything as reserved and
nothing has changed since (no new eligible issue, no owner message). Alternatively, let a stop declare that every
open item is reserved, so no stand-in is owed. Either way the gate has to keep firing when a new engineering option
appears.

**Status**: ⬜ open.

### N559 — secret_file_guard's grep-pattern-only exemption is lost when the grep is one statement of a compound command

**GitHub Issue**: #144

**Source**: issue #144 (approved author), triaged by the issue-sdlc loop on 2026-10-28.

**Evidence** (mechanism read on main): `is_grep_pattern_only_mention` returns False unless
`_is_single_simple_command(words)` holds, so `grep -rn 'id_rsa' dir` is allowed and `grep -rn 'id_rsa' dir; echo done`
is denied with R-SECRET-BASH-MENTION. The trailing statement opens no file and names no path.

**Owner question**: judge a compound command statement by statement (allow only when every statement carries no
protected mention or is itself grep-pattern-only, keep the expansion-character check whole-command so a pattern
assigned in one statement and expanded in another still fails closed, and keep pipes into readers, redirects and `-f`
values denied), or keep the guard as it is. A newline is in `_EXPANSION_CHARS`, so a multi-line compound is denied
before the single-command test; a per-statement fix has to decide newline-separated statements too. A separate question: should the deny message say that the same search as
one simple command is allowed? That wording tells a reader how to get past a secret block.

**Status**: ⬜ open, `agent-needs-human` on #144.

### N558 — the idle-stop gate names an issue the loop has just parked on the owner

**Source**: dogfood, 2026-10-28, straight after triaging #141 to #143.

**Evidence**: all three were labelled `agent-triaged` and `agent-needs-human` with `gh issue edit`, and every open
issue then carried `agent-needs-human`. The next main-thread stop was still denied with R-STOP-IDLE-WITH-WORKABLE-ISSUE
("Issue #143 is workable … 2 more workable after it"). `untracked/workable-issues.json` had been written by the
earlier `issue-validity --list-eligible` run, before the labels existed, and nothing rewrote it. A manual
`issue-validity --list-eligible` rewrote it as `{"numbers": []}`, and the gate stood down.

**Fix direction**: whatever parks an issue must refresh the cache, or the gate must not trust a cache older than the
latest label change it can see. Candidates: have `issue-validity` grow a `--park` verb that labels and drops the issue
from the cache in one step (and say so in `IssueSdlc.md`), or re-read labels for the cached numbers before denying.

**Status**: ✅ fixed on branch `worktree-n558-park`: `issue-validity <N> --park` labels `agent-triaged` and
`agent-needs-human` and removes N from the cache in one step; `IssueSdlc.md` ("Parking an issue" and the three
needs-human outcomes) tells the loop to use it. The gate itself is unchanged and stays network-free; a label applied
by hand with `gh issue edit` still leaves the cache stale until the next `--list-eligible`.

### N557 — secret_file_guard refuses a dotted module path in a Python string literal, though the same path in an import is exempt

**GitHub Issue**: #143

**Source**: issue #143 (approved author), triaged by the issue-sdlc loop on 2026-10-28.

**Evidence** (from the report, mechanism read on main): a `.py` Write is scanned with the literal matcher (the string
arguments of known shell-exec calls are also rescanned with the bash matcher, which does not apply here), and the
positional import-module-path exemption covers `import`, `from ... import`, `python -c` and `python -m`, not a string
literal. So `importlib.import_module("pkg.<stem>_guard")`, a `mock.patch` target or a `logging.getLogger` name whose
dotted text contains a protected stem is denied, under the shipped `*.secret*` default this includes the daemon's own
`...pre_tool_use.secret_file_guard` module.

**The trap in the obvious fix**: a shape-only exemption ("identifier characters and dots, no `/`") would also exempt
`open("app.secret")`, a real file path made of the same characters. Only an exemption scoped to the receiving call is
safe.

**Owner question**: exempt a dotted string only as the first argument of a closed list of module-name APIs
(`importlib.import_module`, `importlib.util.find_spec`, `runpy.run_module`, `unittest.mock.patch`/`patch.object`
targets, `logging.getLogger`), with tests proving `open("app.secret")`, `Path("x.secret")` and a module-shaped string
passed to any other call stay denied, or keep the guard as it is.

**Status**: ⬜ open, `agent-needs-human` on #143.

### N556 — secret_file_guard judges a bare unquoted `**` as a recursive, dot-matching globstar

**GitHub Issue**: #142

**Source**: issue #142 (approved author), triaged by the issue-sdlc loop on 2026-10-28.

**Evidence** (from the report, mechanism read on main): the protected-file index's `**` component recurses over every
path suffix and returns before the leading-dot check, so `ls **` is denied whenever any protected file exists anywhere
below the cwd, hidden directories included, while `ls *` and `**/*` are allowed in the same tree. Bash itself expands a
bare `**` like `*` unless `globstar` is on, and never into hidden directories unless `dotglob` is on. Confirmed with
`untracked/scratch/glob-probe.bash`: defaults give `a top`, `globstar` gives `a a/b a/b/f top`, and only `globstar`
plus `dotglob` adds `.h .h/g`. It also fired live in this session: a probe command holding a bare `**`, run in a
scratch directory with no protected file, was denied with R-SECRET-BASH-MENTION on the token `**`.

**Why it is not a plain bug**: the Bash tool's shell sources a snapshot of the user's own profile, which records the
user's `shopt` state (this host's snapshots carry `shopt -u globstar` and `shopt -u dotglob`). A client whose profile
sets `globstar` or `dotglob` really does expand `**` into nested and hidden files, so the conservative reading covers a
real configuration. Narrowing it is a security trade-off.

**Owner question**: (a) keep the conservative reading; (b) judge `**` as bash's defaults expand it, accepting the miss
for clients with `globstar`/`dotglob` in their profile; or (c) read the effective `shopt` state from the session's
shell snapshot and judge by it, falling back to (a) when it cannot be read. Independently of that, `**` and `**/*`
should get one consistent verdict, which today they do not.

**Status**: ⬜ open, `agent-needs-human` on #142.

### N555 — write_protected_paths denies read-only commands when a configured glob is wildcard-only (`dir/**`)

**GitHub Issue**: #141

**Source**: issue #141 (approved author), triaged by the issue-sdlc loop on 2026-10-28.

**Evidence**: reproduced on main `c59582a11` (`untracked/scratch/wpp-fp/repro_141.py`, `paths: ['protected/**']`):
`awk 'NR>=1' app.log`, `awk 'NR>=35400 && NR<=35450' app.log | cut -c1-300` and a pipeline whose awk program holds
`"fail|error|warn"` are all denied; `awk 'match($0, "single")'` and `grep -E 'a|b'` are allowed; the real writes
`awk '{print > "protected/x"}'` and `echo hi > protected/x` are correctly denied. Three faults combine:

1. The awk-program write check treats a `>=` comparison and a regex `|` alternation as an output redirect or pipe.
2. `_name_pattern('protected/**')` returns `None`, and `_text_naming` then reports that glob for any text at all
   (`_text_naming('hello')` returns `protected/**`). Every fail-closed caller inherits it, not only the awk check.
3. The brace-spelling caller passes heredoc bodies to `brace_variants`; a body with nested quoted braces overflows the
   enumeration, and the fallback is fault 2. Bash never brace-expands a heredoc body.

Related: N454 (a read-only loop denied as a write to a literal path), a different route.

**Owner question**: all three fixes narrow a fail-closed safety guard, which the issue-sdlc runbook reserves for a
human. Proposed: (1) flag only real awk output (`print`/`printf` followed by `>`, `>>` or `|`, `getline` from a
command, `system(`); (2) for a wildcard-only glob, match on its literal directory chain (`protected/`) instead of any
text; (3) skip heredoc bodies before brace enumeration. Each with tests proving the real writes above stay denied.

**Status**: ⬜ open, `agent-needs-human` on #141.

### N554 — a sub-agent that backgrounds its QA run and goes idle never learns it finished

**Source**: 2026-10-27, `screen-vendor-fix` (QA done 19:24, agent idle until nudged at about 19:59) and
`relay-default-7` (idle from 20:17 with its run finished). Both said "waiting for the completion notice".

**Evidence**: each agent ran `llm_qa.py changed` with `run_in_background` and then stopped. The finished run woke
neither agent; the coordinator found each result on disk and had to re-brief by message. The work was idle for between
30 and 60 minutes each time.

**Status**: ✅ documented on branch `worktree-n558-park`: `CLAUDE/QA.md` ("Run targeted QA in the foreground") and
`.claude/agents/python-developer.md` tell sub-agents to run targeted QA in the foreground, or to wait on the output
file's `QA:` line with a bounded `timeout ... until grep` loop. The `QA:` line is not the last line (a timing summary
may follow) and is absent on an early usage or lock error, so the docs say "present means done" and keep the timeout.
Whether the harness delivers a background notification to a stopped sub-agent was not tested; the guidance rests on the
two observed cases.

### N552 — the vendored hooks-screen crates reached main incomplete, and the build test skipped instead of failing

**Source**: post-merge targeted QA over `50c4d1a1e..HEAD`, 2026-10-27, after Plan 00538's hooks-screen merge.

**Evidence**: `.gitignore`'s `*.orig` silently dropped the six `screen/vendor/<crate>/Cargo.toml.orig` files, so
`cargo build --offline --locked` fails on any fresh checkout ("failed to calculate checksum of ... Cargo.toml.orig"). It
built only in the authoring worktree, where the files sat untracked. `tests/unit/screen/test_hooks_screen_binary.py`
turns any build failure into a SKIP, so QA reported nothing. Separately, the QA autofix (ruff UP035 plus black) rewrote
the vendored `unicode-width/scripts/unicode.py`, which also breaks the checksum.

**Status**: autofix half ✅ (944981632: `screen/vendor` in black's and ruff's `extend-exclude`; `screen/*` mapped to the
binary test). Missing files and skip-on-failure ✅ (merged in bf70cf2ee): a `!/screen/vendor/**` negation, the six files
tracked, the test skipping only when there is no toolchain, a guard that every file in each crate's checksum list is
tracked, a build from an export of tracked files only, and a `repo_hygiene` exemption scoped to `screen/vendor/`.

A third fault of the same kind surfaced once that test ran on main: the global `core.autocrlf=input` had normalised the
five `.raw` fixtures to LF when they were first committed, so `test_cursor_up_erase_line_redraw` failed on any fresh
checkout. The authoring worktree still held the CRLF bytes on disk and git's stat cache reported it clean. Fixed in
18bae1d25 (merged 09a4deeea): fixtures re-staged byte-exact, and `screen/vendor/**` is now `-text`. 401 tests pass on
main. The class, an artefact that is only right in the checkout that wrote it, is what this entry records; the guard
for it is the build test that builds from an export of the tracked files only.

### N551 — `test_parallel_runs_get_distinct_numbers` (mkroutine) failed on CI 3.12 and 3.13 on Ubuntu 26.04

**Source**: CI run 40498727782 on `10ee252b2`, 2026-10-27.

**Evidence**: two concurrent `mkroutine.bash` runs; at least one exited non-zero. Its stderr starts "counter
hooksdaemon.latestRoutineNumber unset; bootstrapping from filesystem high-water mark (0)", and the CI log truncates the
rest. It passed on the 3.11 leg of the same run.

**Status**: ✅ fixed, merged in 801132dfb. The cause was git config lock contention: git does not retry
`.git/config.lock`, so two concurrent counter writes could fail with "could not lock config file". `write_counter` in
`mkroutine.bash`, `mkplan.bash` and the deployed `mkplan.bash` template now retries that one error (30 × 0.1 s), then
dies naming the key. The new tests were red against the unfixed scripts. Which process held the lock on CI is
unconfirmed.

### N550 — the shell guard reads fewer brace-expansion spellings than bash 5.3 produces

**Source**: CI run 40498727782 on `10ee252b2`, 2026-10-27. `ubuntu-latest` is now Ubuntu 26.04 (bash 5.3); local is
bash 5.2.15.

**Evidence**: `tests/unit/utils/test_shell_expansion_bash_differential.py:151` and `:182` fail on all three Python legs.
Under bash 5.3, `pass{}1..2{pass,..}}` also spells `pass{}1..2..}` and `pass{}1..2pass}`, and the guard's reader
produces neither. The guard must over-read every spelling bash can run (Plan 00466 N101/N115), so this is a bypass
class, not a cosmetic diff.

**Status**: ✅ fixed, merged in 9ea0ee9de (black fix 50c4d1a1e). The reader now spells both bash 5.2's reading and
bash 5.3's skip of a group whose sequence term is invalid, and the guard takes the union of the two. The CI Shell job
was green on 50c4d1a1e.

### N549 — shellcheck 0.11 reports SC2329 on `init.sh`, which ships into client repositories

**Source**: CI run 40498727782 on `10ee252b2`, 2026-10-27. Same image move as N547 and N550.

**Evidence**: `tests/integration/test_client_owned_asset_lint.py:315` fails on all three Python legs. Shellcheck 0.11
reports SC2329 on the `send_request_stdin()` overrides that `init.sh` defines inside functions (about lines 2704 and
2814). The existing `disable=SC2317` directives do not cover the new code. A client linting with 0.11 sees findings it
can neither fix nor suppress.

**Status**: ✅ fixed, merged in 34b5e934d. The passthrough no longer redefines `send_request_stdin`, and both
`disable=SC2317` directives are gone. The stale registry anchors that the removal left in
`tests/unit/qa/test_check_inline_suppressions.py` were the full gate's only failure on 50c4d1a1e; they were removed in
5778d50ea.

### N548 — the ccy focus hold held every send for 946 minutes while the main thread had focus

**Source**: the owner, 2026-10-27 ("a lot of supervisor held due to not main thread - when we clearly are on main
thread"), and `untracked/supervise/decision.log`.

**Evidence**:

- 133 `injection deferred: main-thread focus unconfirmed` lines from 2026-10-21 to 2026-10-27. One hold logged
  `latched by Enter after panel navigation ... held 946 min; latching bytes \x1b[A`.
- The Plan 00537 model reads only keys. A history recall (Up, then Enter at the main prompt) is the same bytes as
  panel navigation, and only Esc ends a hold, so a recall holds until someone happens to press Esc.

**Status**: mitigation ✅. The hold is now opt-in through `CCY_FOCUS_HOLD=1`. Disabled, the model still parses keys but
never reports a hold. The change is host code, so it needs a ccy relaunch. The tracked `.claude/ccy/ccy.env` template
does not mention the new variable; agents do not edit that file. Open ⬜: a focus signal that is not keys. The candidate
is a main-session `UserPromptSubmit` recorded after the latch, which proves the Enter submitted at the main prompt.

### N547 — CI's shellcheck moved to 0.11 under us; local QA still runs 0.9, so the two disagree

**Source**: the CI Shell job on `b31125512` and `10ee252b2`, 2026-10-27.

**Evidence**:

- The job installs whatever `apt` has, and the runner image now ships shellcheck 0.11.0-2. 0.11 reports SC2329
  ("function is never invoked") on `cleanup_on_failure` in `scripts/upgrade_version.sh`.
- That function is invoked only by `trap ... EXIT`. 0.11 says so whenever the script ends in a top-level `exit 0`;
  minimal scripts reproduce it, and an `exit 0` inside a conditional does not.
- Local QA runs 0.9.0, which is clean. The file had not changed since 2026-10-22, so main went red on a tool upgrade,
  not on a commit.

**Status**: fix ✅, gap ⬜ open. The fix removed the redundant trailing `exit 0`: the last command always returns 0, so
the exit status is unchanged and no suppression was added. The open part is the version gap. Either pin CI's
shellcheck or move local QA to the same version, so the next upgrade fails locally first.

### N546 — the full gate took over three hours twice on 2026-10-27, against the 15-20 minutes `CLAUDE/QA.md` describes

**Source**: the full gates on `b88334e4b` (3h10m) and `c1c68170f` (about 4h), both run by `qa-full-runner`.

**Evidence**:

- The first run also had to re-provision py3.12 and py3.13 after a host reboot. The second found them already
  provisioned and was still slower.
- Each leg (py3.11 full, then py3.12 and py3.13 unit and rest) ran one after another. The integration and acceptance
  shards were the slowest per the `untracked/qa/` timestamps.

**Status**: ⬜ open. Either `CLAUDE/QA.md`'s duration is stale, or something regressed. Next step: read the per-leg
timing in `untracked/qa/tests.json` and the slowest-durations sections, and compare them with an older gate.

### N545 — targeted QA did not select the repo-wide HookInputField single-source test for a handler that read a raw payload key

**Source**: the 2026-10-27 full gate on `b88334e4b`.

**Evidence**:

- Plan 00553 (#140) added `hook_input.get("session_id")` in
  `src/claude_code_hooks_daemon/handlers/status_line/supervisor_indicator.py`. That
  breaks `tests/unit/constants/test_hook_input_field_single_source.py`, which scans every handler source.
- The #140 merge passed targeted QA (41/41) and CI's code tier, because neither selected that test. Only the full gate
  caught it, a day later.
- Fixed in the same commit as this entry (`HookInputField.SESSION_ID`).

**Status**: ⬜ open for the selection gap. A whole-tree invariant test like this one could be mapped from every
`src/claude_code_hooks_daemon/handlers/**` change in `scripts/qa/changed_tests_map.yaml`.

### N544 — the playbook-harness probe test failed once on CI and passed on a re-run of the same commit

**Source**: CI run 40424574049 on `2234dc879` (the #140 merge), 2026-10-27.

**Evidence**:

- Attempt 1's code-tier targeted QA failed only on
  `tests/acceptance/test_playbook_harness.py::TestTheDeclaredProbesBehaveAsDeclared::test_every_executable_probe_matches_its_expected_decision_and_reason`.
- The CI log names the test but not which handler's probe disagreed, and the run kept no QA artefacts.
- The test passed locally against a daemon restarted on the same code, and attempt 2 of the same run was green.
- The handler #140 changed (`supervisor_indicator`) declares one trivial context probe that accepts any message.

**Status**: ✅ reporting gap closed; the flake's cause is still unknown. The assertion already names each disagreeing
probe. The message was lost because `run_changed_tests.py` kept only failing test names and CI kept nothing.

- A red targeted run's report now carries the tail of pytest's output (`pytest_output`, capped by
  `KEPT_OUTPUT_MAX_CHARS`).
- The docs-or-code tier in `.github/workflows/qa.yml` uploads `untracked/qa/` when the job fails.

The next recurrence will name its probe.

It recurred on `c1c68170f` (CI run 40467219264), and the uploaded artefact named the cause. Probes #221 and #222
(`LintOnEditHandler`, Swift) found the Swift linter timing out after 15s on a cold toolchain. The full-matrix job
already warms Swift and Go for exactly this, and the docs-or-code tier job now runs the same two warm steps.

### N543 — the plan commit gate's deny gives no hint that the command's own `git add` would fail

**Source**: archiving Plan 00552 (2026-10-26); fact-check `subagent-reports/261026-plan-fact-checker-sonnet.md`.

**Evidence**:

- `git add -A <paths> && git commit ...` as one Bash command was denied by R-PLAN-QA-COMMIT. The gate reported the
  archived PLAN.md as "In Progress" and its README row as still under Active.
- The gate does simulate a preceding `git add` (`plan_qa_commit_gate.py:132`, `utils/staging_simulation.py`).
- One pathspec was the plan's pre-move folder, which no longer existed. Run alone, that `git add` failed ("pathspec
  did not match"). So the simulation was right to stage nothing, and the deny was correct. The mistake was the
  command's, not the gate's.

**Status**: ⬜ open, minor UX. When the simulated `git add` would itself fail, the deny could say so. As it is, the
findings describe stale index content, and the real cause (the failing add) is not mentioned.

### N542 — `qa-full-runner` demands a report file path it has no tool to write

**Source**: the 2026-10-26 Plan 00552 full gate.

**Evidence**:

- Dispatched without a report path, the agent refused to run: its protocol requires one.
- Dispatched with one, the dispatch advisory (Plan 00460) warned that `qa-full-runner` has no `Write` tool and cannot
  write a report there.
- The run then went ahead, and the reply was auto-saved under `untracked/agent-reports/`.

**Status**: ✅ fixed in the same commit as this status line. The fix covers three documents:

- `.claude/agents/qa-full-runner.md` now needs only the worktree path, and names the auto-saved reply as its report.
- `CLAUDE/QA.md` says the same.
- `CLAUDE/development/IssueSdlc.md` Step 3 no longer gives the dedupe scout a report path.

The same mismatch shows up in `CLAUDE/development/IssueSdlc.md` Step 3. It tells the coordinator to give
`hooks-daemon-plan-dedupe-scout` a report path under `untracked/agent-reports/`, but that agent also has no `Write`
tool, and the dispatch advisory says so (seen on issue #140's scout, 2026-10-27). The runbook should point at the
auto-saved reply instead.

### N541 — four `test_relay_repair` tests (eight failures, two Python legs) fail with "setsid unavailable" only under the full gate

**Source**: the full gates on ee25ea681 and 65e8baf03 (2026-10-26).

**Evidence**:

- `tests/unit/install/test_relay_repair.py`, the `TestStartRelayRepair` and `TestSpawnDetached` cases, failed on both
  the py3.12 and py3.13 unit legs with `posix_spawn: setsid unavailable on this platform`, in both gates.
- Run alone on main, all of them pass.
- That fits test interference inside the full suite, for example a test in the same worker patching `os.setsid` or
  the spawn attributes without restoring them. That cause is not confirmed.
- It predates Plan 00552: it failed the same way on the ee25ea681 gate, before any 00552 code merged.

**Status**: ✅ fixed. The cause was not test pollution. The full gate's py3.12 and py3.13 legs run uv-managed
CPython builds (python-build-standalone), which lack `POSIX_SPAWN_SETSID`. On those builds, uv's 3.12.16 and 3.13.18
both raise for `os.posix_spawn(..., setsid=True)`; the venv's Debian 3.11 does not, which is why "run alone" passed.

That made it a real client defect: the session-start relay repair never started on such an interpreter.

- `spawn_detached` now uses `subprocess.Popen(start_new_session=True)`.
- A regression test makes `posix_spawn` reject `setsid` on any interpreter.
- Release note: `CLAUDE/UPGRADES/UNRELEASED/release-notes/005-relay-repair-on-uv-managed-python.md`.

### N540 — the venv resolver's probe watchdog can orphan its `sleep` after a good candidate answers

**Source**: the 2026-10-26 full gate on ee25ea681 (the py3.12 integration shard), then a solo re-run on 1b8c527bf.

**Evidence**:

- `tests/integration/test_resolve_venv_runnability_probe.py::test_no_sleep_survives_a_good_candidates_answer`
  failed twice: once in the gate (pid 2518987) and once run alone (pid 2828024).
- Both leftovers were real orphans: `sleep <bound>.5` re-parented to PID 1 and still alive (the first for 1h45m).
  They were killed by hand.
- The same test passed on the gate's other Python legs. That fits an intermittent leak or a py3.12-specific cause,
  and the per-leg results do not settle which.
- Nothing touched `scripts/lib/resolve_venv.sh` or its test that day (last changed 2026-10-12 and 2026-10-11). That
  rules out the day's merges as the cause, but not the host environment.

**Status**: ✅ fixed. It was the race before the pid is recorded. The main shell's TERM can land after `sleep "$1" &` has
forked but before `sleeper=$!` runs. The trap then sees an empty `$sleeper` and exits, leaving the `sleep` behind.

- A stress loop of 400 probes leaked 15 sleeps on one run and 14 on another. The new test
  `test_no_sleep_survives_many_good_answers` failed with 41 leaks out of 300.
- The trap now runs `kill %1`. The watchdog subshell's job table starts empty and holds the sleep from the fork
  onward; this was checked on bash 5.2. `%1` rather than `$(jobs -p)` because `check_signal_targets` accepts a job
  spec as a proven target. The first cut was flagged by targeted QA and fixed forward.
- After the fix, 1200 stress probes leaked nothing.
- Release note: `CLAUDE/UPGRADES/UNRELEASED/release-notes/006-venv-probe-no-orphaned-sleep.md`.
- Earlier fact-check: `subagent-reports/261026-fact-check-n540.md`.

### N539 — a check added to `llm_qa.py` but not to `release-gate.yml` is caught only on the release pull request

**Source**: release v3.71.0 `Release gate` run 40010516593 failed at its layout job: `missing ['bare_python_invocation']`.
The check was added to `llm_qa.py` (`ALL_TOOL_NAMES`) without a line in the workflow's `CHECKS_*` lists, and the
comparison lives only inside the workflow, so nothing before the release pull request ran it.

- **Fix**: `bare_python_invocation` added to `CHECKS_STATIC` on the release branch.
- **Gap**: the layout comparison (and the shards comparison beside it) should also run locally, e.g. a unit test that
  loads the workflow and `llm_qa.ALL_TOOL_NAMES`, so the drift fails the commit that causes it.

**Status**: ✅ fixed on the release branch: the workflow lists the check, and
`tests/unit/qa/test_release_gate_layout.py` runs the layout job's comparisons locally (it reports
`bare_python_invocation` missing against the pre-fix workflow).

### N538 — the commit lint gate resolves the linter binary without the sub-project's tool directories

**Source**: worktree-r371-lint-deadcode report (`subagent-reports/261023-r371-lint-deadcode.md`).

- `staged_lint_gate._resolve_executable` (~line 444) does not search a declared sub-project's own tool directories
  (e.g. `node_modules/.bin`), while `lint_on_edit` does, so the two gates can run different linter binaries on the
  same file.

**Status**: ✅ fixed on `release/3.71.0` (merge ea8259cd0): one shared `resolve_lint_executable` for both gates,
sub-project tool directories first (`subagent-reports/261023-r371-lint-resolver.md`).

### N537 — v3.71.0 release review, second pass: footprint and supervisor defects

**Source**: the fourth Step 10 reviewer, over `docs_qa/`, `skills/docs-optimise/` and `.claude/ccy/claude-supervise.py`.

- **Contract**: the remote-docs refresh on the release branch moved `memory.md`, so facts G2-01, G2-06, G3-03 and
  G3-06 of the instruction-loading contract no longer resolve (folded into N535's fix).
- **Footprint**: the daemon-block regex also matches a backticked `<hooksdaemon>` mention in prose or a fence.
- **Supervisor**: ESC followed by a printable byte (a Meta chord) clears the focus hold; the goal-clear record stays
  when the send is then held or the write fails, so a human clear within 120 s is credited to the supervisor; a failed
  atomic write leaves its `.tmp` file behind.

**Status**: ✅ fixed on `release/3.71.0`: footprint with N535 (07e9583c2); supervisor 3878fa40d
(`subagent-reports/261023-r371-supervisor.md`; the focus-hold and goal-clear record fixes are host code, live at the
next ccy relaunch).

### N536 — v3.71.0 release code review: defects fixed on the release branch

**Source**: release v3.71.0 Step 10, three code reviewers over `v3.70.0..fd2cf727a` (reports under
`subagent-reports/261023-r371-*.md` once each fix lands).

- **Core**: one unreadable `*.session-modes` file breaks `SessionModeRegistry.load()` for every session; a goal
  clear can be attributed twice across a restart (the second as a human's); timed-out exempt calls count against the
  ordinary straggler cap in `bounded_dispatch`; `goal_loop.read_new_lines` can checkpoint mid-line; the manual-goals
  message promises no automated clear while the goal-loop detector's clear is ungated.
- **Install/relay**: `start_relay_repair` drops the spawned pid (a dead child reads as RUNNING for ever), and the
  repair child is never reaped (a zombie passes `kill(pid, 0)`).
- **Handlers**: `lint_on_edit` and the staged lint gate run the linter from different directories in a sub-project;
  three helpers have no production caller.

**Status**: ✅ fixed on `release/3.71.0`: dispatch/goal-loop 17d1cce34, lint/dead code 047d41947, session modes
d70563b52 (with 3ca1f16f7), relay repair f54941702. D5 (manual-goals message) was corrected rather than gating the
detector, per Plan 00501 Task 8.3. Combined QA `llm_qa.py changed --range df6c44a3b..ea8259cd0`: 41/41.

### N535 — Claude Code 2.1.309: a nested CLAUDE.md over the size limit now loads its start, not skipped

**Source**: release v3.71.0 Step 1c review, `subagent-reports/261023-claude-code-review-v3.71.0.md` (the one
conflict row).

- `docs_qa/footprint.py` (lines ~50-51 and ~467-468) still reports an over-limit file as "skipped by Claude Code",
  and the instruction-loading contract FACTS G4-03 (nested files) and G1-05 say the same. The changelog does not
  state the limit for nested files.

**Status**: ✅ fixed on `release/3.71.0` (07e9583c2): contract re-anchored and audited at 2.1.309, new FACTS G4-05
(an on-demand file over the limit loads its start), footprint `truncated` flag
(`subagent-reports/261023-r371-instructions-contract.md`).

### N534 — the supervisor focus hold outlives every sub-agent, and a human `/goal clear` can be credited to the supervisor

**Source**: Plan 00501 Task 7.2 act-mode run (journal entry "Act-mode run", 26-10-23). Full write-up:
`subagent-reports/261023-focus-hold.md`.

- **Defect A (focus hold)**: `MainFocusModel` latched on a bare Up/Down well before the run and only a bare Esc
  releases it, so with only the main thread alive it blocked the supervisor's `/goal clear` and the stop loop cost a
  turn per rejected stop. Not fixed: the only sub-agent signal the supervisor could read is the daemon's `live.json`
  snapshot, which Plan 00537 Task 2.1 already showed can under-report a started agent (unchanged since). No other
  trustworthy signal exists; the options are in the report for the owner.
- **Defect B (attribution)**: the supervisor stamps its `.goal-clear-injected` record at tick start, before it types,
  but the daemon accepted a clear stamped up to 2 s BEFORE the record as the supervisor's. The owner's clear, 0.5 s
  ahead of a pending supervisor tick, was therefore credited to the supervisor (and in the double clear the code
  produces, the two verdicts swap). Fix: `CLOCK_TOLERANCE_SECONDS` is 1 ms, the transcript's flooring. Red tests first.

**Status**: B ✅ fixed, merged in 0008b17ec (post-merge QA 41/41); A ⬜ open, owner decision (Plan 00538 Task 1.1
spike recommended first).

### N533 — the work-queue re-brief reports a live worktree recorded by relative path as MISSING

**Source**: the coordinator's SessionStart WORK QUEUE re-brief printed
`worktree: untracked/worktrees/worktree-n531-child-exit  [MISSING on disk]` while `git worktree list` showed that
worktree present.

- **Cause**: `utils/work_queue.py` `_render_record` checked `Path(record.worktree).is_dir()`, which resolves a
  relative recorded path against the daemon process's cwd, not the project root. A false MISSING tells the
  coordinator to abandon live work.
- **Fix**: `render_rebrief` and `queue_briefing` take a required `project_root`, and a relative worktree is checked
  under it (an absolute one is unchanged). Both callers, `work_queue_rebrief` (SessionStart) and `limit_rebrief`
  (UserPromptSubmit), pass `ProjectContext.project_root()`, read only when a queue path exists. Red tests first: a
  relative worktree present under the root with the cwd elsewhere is not MISSING, one absent under the root is,
  at util and at both handlers.

**Status**: ✅ fixed, merged in 8a3d296f6.

### N532 — implementation sub-agents spend their context budget before writing code

**Source**: Plan 00501 Phase 6. Four of its seven `python-developer` dispatches (each given a `model: opus` override at
dispatch; the agent definition defaults to sonnet) stopped at the 150k soft budget: the first after reading only (its
report states about 60k of its context was injected guidance; that figure is its estimate, not a measurement), part A
after the core module, part B after reading only, and part B2 after two of its four items. Parts A2, B1 and B3, each
briefed to read only a handoff section, finished. Every stop left a clean handoff, so nothing was lost but dispatches
(fact-check: `subagent-reports/261023-n532-fact-check.md`).

- **Expected**: a sub-agent with a scoped brief has most of its budget for the work itself.
- **Fix direction**: measure what a fresh sub-agent's context holds before its first tool call (injected guidance,
  CLAUDE.md block, rules) and cut what an implementation sub-agent does not need. Separately, briefs should name a
  handoff section to read in place of history, which is what made parts A2 and B1 workable.

**Status**: ⬜ open.

### N531 — a subprocess test's child pytest passes, then does not exit within 60 s on CI

**Source**: main CI run 39853605423 at `cc49aebbb`, job QA (Python3.12), 1 failed of 52,074:
`test_project_containment.py::TestProjectRootDoublePatchDoesNotLeakAcrossFiles::test_the_polluter_and_a_victim_pass_together_in_one_process`.
The child `python -m pytest -p no:xdist -q <polluter> <victim>` printed `2 passed in 0.43s`, then was killed by
`TimeoutExpired` after 60 s (`Timeout.REQUEST_LONG`). It ran at 99% of an 85-minute run with coverage on.

- **Not reproduced**: three local runs of the same child command (Python 3.11) exited with rc 0 (printed by the run
  loop) in about 0.45 s. The run's own job list (`gh run view 39853605423 --json jobs`) shows QA (Python3.11) and QA
  (Python3.13) succeeding. The test body is unchanged since 292aa14d2 (the file itself changed later, elsewhere).

- **Hypothesis to establish first**: exit-time work in the child that a loaded runner stretches, such as coverage
  inherited from the parent run being flushed or combined at exit. Measure the child's exit phase on CI before
  changing anything; raising the timeout is not a fix until the cause is known.

- **Recurred**: full-matrix run 39883575808 at `106d14543`, job QA (Python3.12) again, the same test and the same
  60 s `TimeoutExpired`; Python 3.11 and 3.13 passed. Two of the three full runs that reached it failed (run
  39874461511 at `9939c7a20` reached it and its py3.12 job passed).

- **Investigation (subagent-reports/261023-n531-child-exit.md)**: the test runs at 43% of the suite, not at 99%. The
  failure is only printed at the end. Proved from both job logs: the 60 s gap sits on that test's own progress line,
  and `Popen returncode: -9` means the child was still alive when it was killed. A child that had already exited
  would have been reaped with rc 0. The child wrote nothing to stderr.
  Disproved locally, with the same pytest 9.0.3, pytest-cov 7.1.0 and coverage 7.13.5 that CI installs: the
  coverage-inheritance hypothesis. pytest-cov 7 no longer sets any subprocess environment, and pyproject sets no
  coverage `patch`. A probe in the child, run under the parent's `--cov=src`, showed no `COV*` variable, coverage not
  imported, only the main thread alive at unconfigure, and two atexit callbacks: the jail's `shutil.rmtree` and
  pytest's `cleanup_numbered_dir`.
  Lead not yet proved: the child's exit-time `cleanup_numbered_dir` deletes every numbered basetemp in the shared
  `/tmp/pytest-of-<user>` that is no longer among the newest three and has no live lock. The deletion is `rm_rf`, and
  its cost depends on what the earlier child pytests left behind.

- **Mitigation and diagnostics (merged in 66cb8ea15)**: every child pytest in the suite now goes through
  `tests/support/child_pytest.py::run_child_pytest`. It gives the child its own `--basetemp` under the caller's
  `tmp_path`, so the child's exit cleanup never touches the shared `/tmp/pytest-of-<user>` tree (the lead above). It
  builds the child's environment from a short allowlist, and loads a `-p` watchdog plugin that arms
  `faulthandler.dump_traceback_later` at 75% of the caller's timeout and re-arms it at the last `pytest_unconfigure`.
  A recurrence therefore prints every thread's stack into the failure message, where before it showed only a bare
  `TimeoutExpired`. There are no retries and no longer timeout. The nine call sites from the investigation are moved,
  the N531 pair test first.

**Status**: ✅ closed by its own criterion: the v3.71.0 `Release gate` run 40010977887 (head `314c8ca93`) ran every
test shard on Python 3.11, 3.12 and 3.13 green with the mitigation in place. The cause stays unproved; if the test
recurs, the watchdog's dumped stack is the evidence to read.

### N530 — `plan_number_helper` denies an `ls` of a folder inside an existing plan as a next-number scan

**Source**: the coordinator during Plan 00501 Phase 6 preparation. The command
`ls CLAUDE/Plan/00501-session-modes/subagent-reports/ | grep -iE "spike|loop|0\.[0-9]"` was denied as
R-PLAN-NUMBER-DISCOVERY: the `ls | grep` rule fires on a `[0-9]` class in the grep pattern (here a spike number,
`0.3`) and never looks at what is being listed (fact-check: `subagent-reports/261022-n530-fact-check.md`).

- **Expected**: listing the contents of a named plan's own folder (its `subagent-reports/`, `JOURNAL/`) discovers
  nothing about plan numbers; only a listing of the plan ROOT (or `Completed/`) can. The deny names the next number
  (00550), which is no help for this command.
- **Fix direction**: judge the listed path. Deny only when its target is the plan root or an archive directory, not
  a path below an `NNNNN-name/` plan folder, whatever the grep pattern holds. TDD the exact reported command
  (with its `0\.[0-9]`) as the allowed case.

**Status**: ⬜ open.

### N529 — the dispatch-declaration advisory does not recognise a plan folder under `Completed/`

**Source**: Plan 00546 follow-up dispatches after its archival. A `Task` prompt naming
`CLAUDE/Plan/Completed/00546-…/` as its plan folder was reported as declaring no plan folder.

- **Expected**: an archived plan's folder is still a plan folder; a post-archive CI fix belongs to it.
- **Fix direction**: resolve the declared folder through the same lookup `find-plan` uses, which searches `Completed/`.

**Status**: ⬜ open.

### N528 — targeted QA never runs `test_paths_import_under_310.py` for a change to an import chain under `daemon/paths.py`

**Source**: the Plan 00501 Phase 1 merge (acfe4932d) turned main CI red. `daemon/paths.py` reaches `core.data_layer` through the package `__init__` files, then
`core.session_mode_registry`, then `utils.session_modes`, then the `skill_scan` package `__init__`, then the pipeline and
`mdformat`, which imports `tomllib` (3.11+). The guard test `tests/unit/daemon/test_paths_import_under_310.py` fails on
that, but `llm_qa.py changed` mapped none of the changed modules to it, so targeted QA was green. Fixed forward by
55e5521c1 (the package `__init__` imports nothing).

- **Fix direction**: map any change under `core/`, `utils/` or `daemon/` to that test, or add a tomllib-blocked import
  test on `core.data_layer` that the mapper already selects for `core/` changes.

**Status**: ⬜ open.

### N527 — the status-line loading tests error at teardown: `Directory not empty` removing the sandbox

**Source**: release-gate run 39722497026, job "tests py3.12 rest":
`test_init_sh_can_name_the_loading_text` ERRORED at teardown with `OSError: [Errno 39] Directory not empty: '/tmp/hd-status-ruqxn5gi'` from the `sandbox` fixture's `shutil.rmtree`.

- **Mechanism**: these tests do not wait for the background start. The status hook's launcher
  (`python -m ...daemon.cli --project-root P start`) is orphaned when the hook returns, and a probe showed it is the ONLY
  matching process then (the daemon does not exist until the launcher forks). `stop_daemons_of` scanned once, so a
  launcher stopped just after its first fork left the forked daemon unseen; that daemon outlives the teardown and
  writes its PID file, socket and start log into the tree under `shutil.rmtree`. Not reproduced live (the window is
  milliseconds; 11 probe runs, 8 under 16 busy loops, all clean), so the fork-after-scan ordering is inferred from the
  code and the CI error, not observed.
- **Fix**: `tests/daemon_teardown.py::stop_daemons_of` re-scans after each round of stops until a scan finds nothing it
  has not already stopped, bounded by `Timeout.PROCESS_DEATH_WAIT`, and raises if daemons keep appearing. Unit tests
  with scripted scans were RED before (`[10] == [10, 11]`, `DID NOT RAISE`) and are GREEN after.

**Status**: ✅ 209283e73.

### N526 — the isolated perf-sweep CI job still fails: the full-QA script scan is linear but slow, and a large script is cut off

**Source**: the coordinator, reading the first run of the new `Performance sweeps` CI job (Plan 00476 Task 2.2) on
`9d33b0cea`.

- **N526a**: `test_many_edits_each_run_are_judged_quickly[a=['y']+a]` failed alone in its own job, at 1.716 s against
  `scaled_cpu_seconds(1.5)`. Contention therefore does not explain it. That was the hypothesis behind moving these tests
  into their own job (N455), and it is refuted for this test.
- **N526b**: a scaling probe on the development host (`find_full_qa_invocation` on a script of N `<edit>` +
  `subprocess.run(a)` pairs) shows linear cost, about 0.45 ms per line, for the four edit shapes probed (of the test's
  five): 500 lines 0.20-0.35 s,
  1000 lines 0.38-0.55 s, 2000 lines 0.78-0.93 s. The CI runner is about twice as slow, which leaves no margin under a
  1.5 s bound. The test is right that the scan is slow, and it is not quadratic.
- **N526c**: at 4000 lines every probed shape returns in 0.001-0.002 s, so the scan stops at a size limit. What it then decides
  is unverified. If an oversized script is ALLOWED, a full QA run hidden in a long script passes the sub-agent full-QA
  gate silently. That is a fail-open, against the owner's no-silent-fallback ruling.

**Fix direction**: first establish N526c, which is a security-relevant behaviour; an oversized script must fail closed
or be named. Then profile the 2000-line case and cut the per-line constant. The bound stays as it is.

**Finding (N526c)**: past 96 KiB a Python file is not parsed. It is raw-scanned, and a declared program named anywhere
in it returns `fail_closed` (`_SCANNED_FILE_REASON`), which `unseen_policy` then judges (advisory by default, the review
10 M1 ruling). That path is not silent, and it is unchanged. The silent drop was found below the cap: `_grown_argvs`
skipped every grown argv the parse meter could not afford, so `b=['./scripts/qa/llm_qa.py']; b=b+['all']; subprocess.run(b)` placed after about 1090 edit+run pairs was judged `None`. Those calls are now judged
`too-much-code-to-judge`. The slowest shape at 2000 lines went from 0.415 s to 0.179 s of CPU, with the bound unchanged.
Report: `subagent-reports/261021-n526-fix-opus.md`.

**Recurrence**: main CI run 39781695414 at `a7adea3eb` failed the same job on Python 3.11, on the `a=a+['x{i}']`
case at 1.605 s against 1.5, with both fixes on main. It passed at `ac24e09b6`. Whether this is a regression or runner
variance was investigated in `worktree-n526-perf-again`; the bound stays.

**Finding (recurrence)**: not a regression. A full garbage collection fell inside the timed window: one judgement
tripped a gen2 collection over the whole test-process heap. `cba846ee3` makes the tree index allocate untracked int
spans, skips the in-process operand walk when no such call exists, and has the test collect garbage before starting
the clock, with the bound still 1.5. Report: `subagent-reports/261022-n526-recurrence-opus.md`. The isolated
Performance sweeps job passed on main at `95aba97b5` (run 39819035114).

**Status**: ✅ Fixed. b7d2275fd (N526c), a75f800cc (N526a/b), cba846ee3 (recurrence); green on CI at 95aba97b5.

### N525 — `transport on` builds a missing relay binary and then reports "nothing to do"

**Source**: the coordinator, provisioning the relay after merging Plan 00542 (#131).

- **N525**: with `relay_enabled: true` already in config and `untracked/bin/hooks-relay` absent, `bin/hooks-daemon transport on` built and installed the binary (the converge path calls `ensure_relay_binary` first,
  `transport_toggle.py:354-367`), but the forwarders were already current, so the outcome carried `changed=False, verified=None` and the CLI printed `relay already enabled — nothing to do` (`cli.py:7607`). That is the command the
  status line's red relay-missing line names, so the repair succeeds while saying it did nothing. A provisioned binary
  is a change and must be reported as one. The code at `cli.py:7599` already states that rule.

**Fix direction**: carry a `provisioned` fact on `ToggleOutcome` and print it, with the route used (build or
download). Fold this into Plan 00529 Task 2, which owns relay provisioning.

**Status**: ✅ Fixed by Plan 00529 Task 2 (036540c88, merged 376612d38): `transport on` prints the provisioning route and
path, and verifies the provisioned rung.

### N524 — the journal guard lets an edit shrink a journal but denies the edit that restores it, and docs QA asks for a journal rewrite

**Source**: the coordinator, integrating Plan 00476 Task 2.2 (targeted QA on the integration head).

- **N524a**: `docs_qa` `duplicate-block` flagged two journal entries carrying the same four-item list (Plan 00529 and
  Plan 00542, both journalled from one body file). Its remediation is to extract the list to one place. A journal is
  append-only, so the check asks for something the journal rules forbid. Journals should be outside `duplicate-block`.
- **N524b**: following that remediation, an Edit replacing the four lines in the Plan 00542 day-file with a two-line pointer (a
  net shrink) was ALLOWED, with
  only a `journal-append-only` advisory. The Edit restoring the same four lines was DENIED as a hand-written entry
  (`R-JOURNAL-HAND-WRITTEN-ENTRY`), and so was restoring the file from `git show HEAD:<path>` through Bash. The guard
  is open in the destructive direction and closed in the repairing one. A shrinking edit should be denied, and an exact
  restore to the committed content allowed. The working-tree change was left for the owner to discard with
  `git checkout -- <path>`.

**Fix direction**: fold both into Plan 00543 Task 2.2, which rebuilds the journal checks for per-entry files. Under
that layout an entry file is immutable: deny any modification or deletion, and allow only an exact restore.

**Status**: ✅ Fixed by Plan 00543 (merged c127d7356): `duplicate-block` skips journals, and the guard denies any change
to an existing journal file except removing conflict-marker lines or an exact restore to HEAD.

### N523 — the relay is enabled in config but its binary is missing, and every forwarder falls back silently

**Source**: the coordinator's #131 triage (Plan 00542, `RESEARCH-COST.md` section 4).

- **N523**: this repository's `.claude/hooks-daemon.yaml` sets `daemon.transport.relay_enabled: true`
  (`relay_source: build`). Only `untracked/relay-build/` exists; `untracked/bin/hooks-relay` does not. Each
  relay-eligible forwarder's guard requires the binary to be executable, so those events take the bash path. The
  status-line, stop, subagent-stop and worktree-create forwarders have no guard
  (`forwarder_generator.py:70`). A missing binary is reported only when the relay is toggled or verified
  (`transport_toggle.py:289-310`, `transport_verify.py:491`), never at session start or at run time. The config claims a transport that is not in use, so any measurement that assumes the relay is
  wrong without saying so.

**Fix direction**: a configured-but-absent relay binary is surfaced, for example by a SessionStart advisory or in
`hooks-daemon status`, naming the `transport on` or build command that restores it. It is not swallowed.

**Status**: ✅ Fixed by Plan 00529 Task 2 (merged 376612d38): `status` prints a WARNING naming the path and
`bin/hooks-daemon transport on`, and the SessionStart `relay_binary_checker` says the same. What a safety forwarder
does at call time with no binary stays with the Plan 00529 owner question.

### N522 — the Stop guidance says every declared job's tick is dropped while awaiting a human

**Source**: the main session's issue-sdlc loop. It made three `[awaiting-human]` stops, and
`[tick:watchdog]` and `[tick:job:issue-sdlc]` ticks still reached the model. Diagnosis:
`untracked/scratch/blockage-suppressor-diagnosis.md`.

- **N522**: the suppressor behaves as its own docs describe, and the failsafe ticks were dropped
  (`R-FAILSAFE-CRON-SUPPRESSED`). Two ticks still get through:

  - **issue-sdlc:** the job is exempt because `.claude/hooks-daemon.yaml` sets
    `runs_while_awaiting_human: true` (Plan 00470).
  - **watchdog:** the background-watchdog job is declared under `persistent_crons`, but its prompt
    starts `[tick:watchdog]`, not `[tick:job:<name>]`. `failsafe_cron_blockage_suppressor` therefore
    files it under `_handle_other_tick`, which always allows.

  The generated CLAUDE.md Stop guidance says the opposite: an awaiting-human stop "turns the failsafe
  cron and every declared `persistent_crons` job off", and "every declared job's tick" is dropped.
  An agent reading it takes the delivered ticks for a suppressor defect.

- **Fix:** name both exemptions in the guidance. Then decide whether a declared job with a non-`job:`
  sentinel should be matched as a declared job.

- **Cost meanwhile:** each idle hour costs two model turns, and the issue-sdlc turn finds nothing.

**Status**: ⬜ open.

### N521 — `HumanInputLine` carries a lone Esc into the next read

**Source**: the issue #125 implementer (Plan 00537), after the code review found the same defect in the new
focus model and it was fixed there.

- **N521**: in `.claude/ccy/claude-supervise.py`, a lone Esc at the end of one stdin read carries into the
  next (`_consume_esc`). If the human's next letter is `P`, `X`, `]`, `^` or `_` (for example "Please…"),
  `HumanInputLine` enters its string-sequence state and swallows the human's typing, Enter included, until a
  BEL or `ESC \`. A next `[` or `O` is likewise taken as a CSI or SS3 opener. When the swallowed text is all the
  box holds, the box reads empty, so the supervisor can paste over what the human is typing. Introduced in
  f8c5f72c8, before Plan 00537.
  The fix is the one Plan 00537 applied to its focus model: resolve a carried Esc against the next read, and
  never enter string state from a carried Esc.

**Status**: ⬜ open.

### N518 to N520 — full-gate failures from issue #124's integration run that neither branch caused

**Source**: the full gate on b4e83885c (issue #124 plus N516/N517), classified by running each failing
test on that head and on `main`; evidence in Plan 00533's
[implementer report](../Completed/00533-dispatch-saturation-recovery/subagent-reports/261019-issue124-implementer-opus.md),
"Full-gate fixes".

- **N518**: `test_safety_handlers_hostile_input_performance[deep_eval_nesting]` failed on the py3.12 leg
  only ("block-ancestry-severing-merge cost grew 160x for 8x input") and passed 5/5 isolated on both
  the head and `main`. The scaling-ratio check is flaky under the gate's own concurrent load.
- **N519**: playbook probe #119 (rsync from a worktree into the main checkout) is denied by
  `project_containment` (priority 14) before `worktree_file_copy` (15) whenever QA runs with a worktree
  as the project root, so the full gate fails in a worktree and passes in the main checkout. The cp
  probe (#118) is not matched by `project_containment` under either root, so only the rsync probe flips.
- **N520**: the py3.11 acceptance leg errored 10 times with "Daemon not running — no live socket" although
  the gate printed that it had started one; the py3.12 and py3.13 legs on the same head reached a
  daemon. The gate should assert daemon liveness before each acceptance leg.

**Status**: ⬜ open.

### N516 and N517 — the spend-meter status segment

**Source**: the owner, from a status bar reading `Σ⚙ 61.2M ite · 1 live (1 opus) · max 277.5k · 47 unmeasured`,
seen "on a few sessions" and taken for a rendering fault.

- **N516**: `handlers/status_line/spend_meter.py` labels its figure `ite` (input-token equivalents), which reads as a
  word cut off mid-render; `compact()` gives `277.5k` where `278k` says the same. Remedy: a unit a reader recognises,
  and whole numbers below a million.
- **N517**: all 47 unmeasured records in that session are `subagent_context_budget` / `no-usage-in-tail`, one per
  agent; other sessions hold one `transcript-missing` each. So the gate found no usage line in almost every agent's
  transcript tail it checked and allowed the call. Either a benign case (an agent's first calls, before any usage is
  written) is counted as a failure, or the gate cannot measure agents at all. Establish which before changing either
  the gate or the count.

**Verdict (N517)**: benign, but counted as a failure. All 48 markers fired 60 to 100 ms after the timestamp of the
agent's first assistant record, at its first tool call, and `read_tail` over the finished files finds usage in every
one. So that record was not yet flushed when the hook ran. The size test was what failed: `FRESH_AGENT_MAX_BYTES`
(256 KiB) treated a usage-free file as fresh only below that size, and a first call's prefix (prompt, attachments of
about 220 KB, `api-request-shape`/`api-request-blob`/`api-request` records) now runs to 350 to 430 KB. 230 of 520
transcripts in the session exceed it. Fresh now means the whole file was read and holds no real assistant record; an
assistant record without usage still raises `NoUsageInTail`, so a format change is still reported.

**Status**: N516 ✅ and N517 ✅ (branch `worktree-n516-spend-segment`; report
`subagent-reports/261019-n516-n517-spend-segment-opus.md`).

### N513 to N515 — `docs-qa --footprint` edge cases from the Plan 00532 re-review

**Source**: the pre-merge re-review of Plan 00532 (issue #123), which approved the merge with four minor findings; the
fourth, a release-note overstatement, was corrected on main. All three below sit in
`src/claude_code_hooks_daemon/docs_qa/footprint.py`.

- **N513**: an unreadable entry (a dangling link, a directory named `x.md`) is skipped through `log_and_continue` at
  WARNING with `exc_info`, so each one prints about twelve traceback lines to stderr on a run that succeeded. Log an
  `OSError` at DEBUG, or without the traceback.
- **N514**: `_COMMENT_OR_FENCE_RE` opens only on an unindented three-character fence (```` ``` ```` or `~~~`), so an
  HTML comment inside an indented fence (a list item) is stripped as if Claude Code dropped it, and so is one that follows an
  unpaired inner three-backtick line within a four-backtick fence, because that line closes the match early (a paired
  inner fence leaves the comment counted). A plain four-backtick fence is unaffected. A small undercount.
- **N515**: `_is_daemon_deployed` scans the raw text, fences included, so a fenced example of a daemon marker makes the
  whole file non-proposable. This only ever withholds a proposal (the safe direction).

**Status**: ⬜ open.

### N512 — a Rust typo with no near neighbour is still excused as a crate-context error

**Source**: the N500 fix's implementer ([report](subagent-reports/261017-rfix3-rust-typo.md)). rustc attaches its
similar-name suggestion only when a close match exists, so `#[serd(...)]` (no near neighbour in std) produces an
uncoded "cannot find attribute" error with no suggestion, which `rust_strategy.is_tool_unavailable_output` still
excuses: the typo passes `lint_on_edit` with an advisory. The other side of N506's trade-off; a fix probably needs the
crate's declared dependencies (Cargo.toml) to tell an unknown external name from a misspelt one.

**Status**: ⬜ open.

### N510 and N511 — the v3.70.0 Step 8 gate failed on the coordinator's own tree activity

**Source**: the v3.70.0 Step 8 run `full-gate-step8c` (2026-10-17), which failed while the next run on a still, staged
tree passed 43/43.

- **N510**: the `sensitive_content` QA checker reports a tracked file that is deleted in the working tree but not
  staged as deleted as an `unreadable-file` violation ("Could not read file for content scan: [Errno 2] No such file or
  directory"). The release's `git mv` moves out of `CLAUDE/UPGRADES/UNRELEASED/` had been unstaged so a fix branch
  could merge, and the run failed with 87 such findings, which also marked `project_handlers` and `smoke_test` NOT
  MEANINGFUL. A missing file has no content to leak: skip an unstaged deletion, or report it once as a tree-state
  note.
- **N511**: four heredoc probe tests (`test_heredoc_blanking_n42_shapes.py`, `test_heredoc_grammar_chain.py`) fail
  with "a bash probe changed the test checkout" when the coordinator commits, or creates and deletes a branch, in the
  same checkout during the run; the same files pass 218/218 in isolation. The gate already prints "NOT RECORDED FOR
  THIS TREE: the working tree changed during the run", but the failures read as heredoc-handler defects. Either the
  probe tests compare only what the probe could change, or the gate labels such failures as interference.

**Status**: ⬜ open.

### N504 to N509 — the third delta review's edge cases (none release-blocking)

**Source**: a code review of `98a3abdb0..d0fe01743 -- src/ tests/`
([report](subagent-reports/261017-release-review-delta3.md)), which approved the v3.70.0 tag. Each is probe-confirmed.

- **N504 (M1)**: in an Edit fragment, a Rust lifetime (`impl<'a> Foo<'a> { /* … 'foo'`) lets the extractor pair a
  quote inside the comment and miss the comment. Fix: skip a lifetime-shaped `'` as a literal opener.
- **N505 (M2)**: an unterminated `"` or backtick on a fragment line no longer opens a literal to the end of the line,
  so a Go raw string or JS template literal holding `/*` can be read as a comment.
- **N506 (M3)**: the N500 similar-name rule turns real external macros or attributes used without a `use` in the file
  (`#[rstest]`, `#[instrument]`, `formatdoc!`, `assert_ok!`) into findings; an imported use stays excused. Consider
  excusing files with `#[macro_use]` or `extern crate`, or record the trade-off.
- **N507 (M4)**: `message_files` treats a reserved word in argument position (`echo do for`) as a compound opener, so
  an unrelated later statement is judged as the message.
- **N508 (M5)**: deeply nested subshells (depth 1000) raise `RecursionError` in `_leaves`/`_unwrap` (caught by the
  chain); `_statements` is O(spans × tokens).
- **N509 (M6, pre-existing)**: a newline after a trailing `|` splits the statement, so `echo <term> |` newline
  `git commit -F -` is not judged.

**Status**: ⬜ open, after the release.

### N500 to N503 — the second delta review over the N494 to N497 fixes

**Source**: a code review of `9d1a522b0..4b3a709e1 -- src/ tests/`
([report](subagent-reports/261017-release-review-delta2.md)), each finding confirmed with a probe.

- **N500 (defect)**: the N494 fix excused every uncoded "cannot find" rustc error, so typos (`prinln!`,
  `#[derive(Debg)]`, `#[tset]`) passed `lint_on_edit` with an advisory where they were denied before.
- **N501**: the N496 fix judged a whole `( … )` or `{ …; }` group when the message-file write was inside it, so
  `( cd /tmp/<term> && echo msg > m.txt && git commit -F m.txt )` was denied (the N364 shape).
- **N502**: a message written by `if … fi > m.txt` or `for … done > m.txt` (also `while`, `until`, `case`) was not
  judged; the same gap N496 closed for `{ }`. Predates the cycle.
- **N503**: the N495 fix paired a `'` before a `/*` with an apostrophe inside the comment (`&'a str) { /* it's`), so
  an Edit fragment's comment produced no span.

**Status**: ✅ all four fixed before the tag: N500 33cfcc1c9 (a rustc similar-name suggestion keeps the error a
finding; tests use captured rustc output), N501 and N502 51f83b941 (a group is judged whole only when the redirect
applies to it; redirected `if`/`for`/`while`/`until`/`case` compounds are groups), N503 c61348119. Merged 3ee0715d5,
1204284f4, d0fe01743. Reports: [rust-typo](subagent-reports/261017-rfix3-rust-typo.md),
[msgfile-groups](subagent-reports/261017-rfix3-msgfile-groups.md),
[comment-apostrophe](subagent-reports/261017-rfix3-comment-apostrophe.md).

### N494 to N499 — the v3.70.0 Step 10 delta review over the fixes and Plan 00531

**Source**: the Step 10 delta review over `9513c3d45..9d1a522b0 -- src/`
([report](subagent-reports/261017-release-review-delta.md)). Each defect was confirmed with a probe.

Defects, fixed before the tag:

- **N494**: the N474 fix in `strategies/lint/rust_strategy.py` allowed only when every rustc error was a crate-context
  error, but an external derive-helper attribute (`#[serde(...)]`, `#[error(...)]`) gives an uncoded
  `cannot find attribute` error stand-alone, so ordinary crate modules were denied. Unresolved external names now count
  as crate-context errors; a real error mixed with them is still denied.
  [Report](subagent-reports/261017-rfix2-rust-attr.md).
- **N495**: the N475 fix in `strategies/comments/extractor.py` read any unclosed `/*` in an Edit fragment as a comment
  to the end, even inside a string (`glob("dist/*.js")`, `"*/*"`). The rule now applies only to an opener outside
  string literals (a5d0815b4). Callout 028's last sentence gains the string-literal exception in the v3.70.0 release
  commit, where the callout has moved to the upgrade guide. [Report](subagent-reports/261017-rfix2-comment-string.md).
- **N496**: the N473 fix in `utils/message_files.py` (and `github_auto_close_keywords`) judged only the segment that
  writes a message file, so `echo T | tee m.txt`, `{ echo T; } > m.txt` and `echo T | git commit -F -` went unjudged.
  The producer is now judged. [Report](subagent-reports/261017-rfix2-msgfile-producer.md).
- **N497**: Plan 00531's `install/agent_assets.stale_derived_agents` read every `.claude/agents/*.md` with no file
  check, so a dangling symlink or a directory lost the whole `deployed_artefact_drift` report. Bad entries are now
  skipped; a non-string `tuned_agent` falls back to the generic agent with one warning; the drift header no longer
  calls a tuned copy daemon-owned. [Report](subagent-reports/261017-rfix2-agent-scan.md).

Open:

- **N498**: `idle_workable_issue_stop_gate` consults the work queue only, so with `untracked/release-state.json`
  present and `llm_qa.py all` running as a tracked background task, a main-thread stop naming the running gate was
  denied with R-STOP-IDLE-WITH-WORKABLE-ISSUE ("nothing is in flight"), pointing at a runbook whose merge step is
  forbidden until the tag. Expected: a live release state file and a running tracked background task each count as
  work in flight, or the deny text names the in-flight sources it checked. Second occurrence (issue #124's triage):
  with #124 claimed by this session and two triage agents running, the Stop payload's `background_tasks` listed both
  as `running` (`teammate_reap_advisor` reported them in the same Stop) yet the gate said "nothing is in flight", and
  it counted the claimed #124 among the workable issues. The runbook writes a work-queue entry only at Step 4, so
  every triage and planning wait hits this. Fix scope: a payload `background_tasks` entry with `status: "running"`
  and a live release state file each hold the gate back.
- **N499**: `git -c k=v -C sub rm f` yields no target in `core/utils.py`, so `write_protected_paths` lets it
  through. Predates this cycle; low priority.

**Status**: N494 to N497 ✅ (merged 3d1db2da8, cae36a242, 3d44f0e6d, 4b3a709e1); N498 ✅ (branch worktree-n498-idle-gate-inflight: a running payload `background_tasks` entry or a present `release-state.json` holds the gate back, and the deny names the sources it checked); N499 ⬜ open.

### N493 — the acceptance contract drove the idle-stop gate's "no cache" case against the host's live cache

**Source**: the v3.70.0 release's post-merge `changed` run over `9513c3d45..891797f74`.
`test_acceptance_contract.py` failed with `IdleWorkableIssueStopGateHandler … an ordinary stop with no cache: expected decision 'allow', got 'deny'`. The handler reads `untracked/workable-issues.json` from the real project,
and the coordinator's `work-queue done` runs had just written a fresh cache naming #123. So the suite's verdict
depended on the host's state, and any developer who had just closed a work-queue entry got a red suite.

**Status**: ✅ Fixed (9c24a4fa9): the contract harness drives every declared input against an empty state dir, so
the suite passes with a fresh live cache present. [Report](subagent-reports/261017-rfix-stopgate-isolation.md).

### N479 to N483 — the v3.70.0 Claude Code changelog review (2.1.293 to 2.1.302): one adopt, four conflicts

**Source**: RELEASING.md Step 1c for v3.70.0; the review is
[subagent-reports/261017-claude-code-review-v3.70.0.md](subagent-reports/261017-claude-code-review-v3.70.0.md). Each
row needs work or an audit; none was found to break a guard on this tree.

- **N479 (adopt, 2.1.295)**: hooks gained `onFailure: "block"`, so a hook that cannot start, times out or exits
  oddly blocks the action. The daemon registers its guard hooks without it, so a dead forwarder fails open. Emit and
  verify it on the guard events (PreToolUse, PermissionRequest).
- **N480 (conflict, 2.1.300)**: `updatedInput` from PreToolUse and PermissionRequest is now validated like Claude's
  own input: unknown keys are dropped and rejected input denies. `core/hook_result.py` passes `updated_input` through
  and `core/response_schemas.py` allows extra properties. Audit every handler that rewrites input.
- **N481 (conflict, 2.1.299)**: UserPromptSubmit now runs before a skill or slash command expands, so its handlers
  see `/skill args`, not the expanded prompt. Audit `standing_authorisations`, `usage_pause_gate`, `limit_rebrief`
  and `idle_housekeeping_advisor`.
- **N482 (conflict, 2.1.299)**: plan mode no longer runs a write that a PreToolUse hook allowed. Check that no
  handler relies on an `allow` overriding plan mode.
- **N483 (conflict, 2.1.299)**: idle compaction can now fire on a large conversation left idle, before its prompt
  cache expires. Check that the PreCompact and PostCompact handlers, the compaction signal and the cache-gap and spend
  reports expect it.

**Status**: ⬜ Open, each.

### N478 — `remote-docs refresh --all` fails about half the documents on one pass, with no error text

**Source**: the coordinator, v3.70.0 release Step 1H. `bin/hooks-daemon remote-docs refresh --all` reported 24 of 48
documents `failed` (exit 1), interleaved with successes on the same hosts, and printed no cause for any failure. Each
then refreshed (`updated` or `unchanged`) when retried alone with `--path <file>`, one at a time with a short pause.

**Likely cause, to verify**: back-to-back fetches meet a server-side rate limit or a reused connection that fails,
and the per-document error is collapsed into a bare `failed`.

**Expected**: the failure line names the cause (HTTP status or exception), and `--all` retries a transient failure
with backoff before reporting it.

**Status**: ✅ Fixed (f9e8c9d9c, with N485): the failure line now names its cause, one bounded retry is made, and
a read closes only the browser session it opened.

### N473 to N477 — the v3.70.0 code review (Step 10, run early) found five defects, all introduced this cycle

**Source**: RELEASING.md Step 10 run before the gates, four Opus reviewers over `v3.69.0..9513c3d45` in `src/`
([A](subagent-reports/261017-release-review-a-pre-tool-use-opus.md),
[B](subagent-reports/261017-release-review-b-handlers-strategies-opus.md),
[C](subagent-reports/261017-release-review-c-daemon-install-core-opus.md),
[D](subagent-reports/261017-release-review-d-utils-opus.md)). A release carries no known defect, so each was fixed
before the tag, red test first, in its own worktree. None shipped, so none has a release-note callout; callout 029 was
reworded by the N474 fix, and callout 028 was reworded by the N475 fix (1adedfd7e) to state the Edit-fragment reading.

- **N473 (A-D1)**: `sensitive_content` stopped scanning a commit message or `gh` body FILE that an earlier segment of
  the same command writes (`cat > m.txt <<'EOF' … EOF` then `git commit -F m.txt`), a fail-open on an unretractable
  surface introduced by the N364 narrowing. Fix: the segments that write a path a recording command reads are kept.
  [Report](subagent-reports/261017-rfix-sc-msgfile.md).
- **N474 (B-D1)**: a Rust module with an unresolved import and a real compiler error was allowed unlinted, because
  one crate-context code excused the whole run. Fix: excused only when every error is crate-context.
  [Report](subagent-reports/261017-rfix-rust-mixed.md).
- **N475 (B-D2)**: `comment_changelog` and `comment_size` missed a comment opened in an Edit fragment whose closer
  is outside it, after the #75 fix made an unclosed opener read as code. [Report](subagent-reports/261017-rfix-comment-fragment.md).
- **N476 (C-D1)**: a zombie, or any kernel thread on a non-root host, counted as an unreadable process, so the
  start-time stale-venv cleanup never removed anything. Fix: both are skipped.
  [Report](subagent-reports/261017-rfix-venv-zombie.md).
- **N477 (D-D1)**: a `for` loop over a quoted `"$f.local"` operand left a stray quote that hid every later word from
  `write_protected_paths` (fail-open). Fix: the variable is substituted inside the word, quotes untouched.
  [Report](subagent-reports/261017-rfix-loop-quote.md).

**Status**: N473 ✅ (0e260c873), N474 ✅ (0987c8120), N475 ✅ (1adedfd7e), N476 ✅ (09919b3b3), N477 ✅ (9f11bf65f).

### N472 — main CI failed on the Plan 00472 merge: nine failures on Python 3.11 and 3.13, and a 3.12 leg cancelled at 101 minutes

**Source**: the coordinator, 2026-10-17, CI run 38980721427 on merge b1d6397f4 (last green main: 282f49765, run 38978729873).

**Why it happened**: the Plan 00471 and 00472 merges added code that the repository's own guard tests judge, and the local
runs did not cover those tests. Causes, one per failure: libyaml overflowing its C stack on a deeply nested config;
`install.py` not emitting the SessionStart background-sync block that the tracked hook carries; the sweep fingerprint
stating protected paths; a live probe with no `synthetic_source`; the priority-band doc row 0-9 not naming
`background_task_recorder`; a hard-coded status-line handler count of 17 after `spend_meter` made 18; Go 1.20+
printing `declared and not used: x`; and a resume-guard test whose `os.scandir` patch outlived the call under
test. The 3.12 leg was the slowest, not hung.

**Fix**: each cause fixed at its source with a red test first. No exclusion, allowlist entry or suppression was added.
See [subagent-reports/261017-n472-ci-fix-implementer.md](subagent-reports/261017-n472-ci-fix-implementer.md).

**Status**: ✅ Fixed (89fcb88c7).

### N471 — `hooks-daemon tiers` lists an agent-team teammate as `unrecorded` although its dispatch row is joined

**Source**: the Plan 00471/00472 closure agent, 2026-10-16, during 00472's dogfood run. The closure agent itself was
dispatched as a named teammate. Its dispatch row in `untracked/spend-ledger/<session>/dispatches/` is complete
(`source: explicit`, `pre_recorded: true`, `resolved_model: claude-opus-5-5`, `agent_id` set). `hooks-daemon tiers`
still put it under source `unrecorded`, and its header read "0 unjoined dispatch rows". A plain `Agent` dispatch made
from inside that teammate joined correctly (`explicit 1`).

**Why it happens**: `collect_tiers` (`daemon/tier_report.py:114-115`) finds an agent's row by the `toolUseId` in the
agent's `.meta.json`. A plain subagent's meta carries `toolUseId`. A teammate's meta (`taskKind: in_process_teammate`) carries no `toolUseId`, so the lookup always misses. The row's own `agent_id` would match, but
it is not used. The `unjoined` count only checks `pre_recorded` and `resolved_model` on the row, so it cannot see this
miss.

**Fix direction**: in `collect_tiers`, fall back to matching a row's `agent_id` when the meta has no `toolUseId`. Count
a row as unjoined when no agent claims it. Add a fixture teammate whose meta has no `toolUseId`. Also check the
SubagentStop `downgraded` flag and every other reader that joins on `toolUseId`. In this repository most named
dispatches are teammates, so the by-source and by-role tables undercount the very dispatches the advisor judges.

**Status**: ✅ Fixed (e5d85dbaf).

### N468 — the markdown formatter escapes GitHub footnotes, so footnotes in any written `.md` file render as literal text

**Source**: GitHub issue #122 (approved author, filed with the issue-report generator), 2026-10-16. After a Write of
`A claim.[^one]` and `[^one]: The source.`, the definition line reads `\[^one\]: The source.`.

**Why it happens**: reproduced against `format_markdown_text`. The shared transform enabled only the `gfm` mdformat
extension, which has no footnote syntax, so mdformat read `[^one]:` as plain text and escaped its brackets. A
reference at the start of a wrapped line is escaped the same way. The transform is the one call site for the
`markdown_table_formatter` handler, `format-markdown` and the CLAUDE.md injector, so all three were affected.

**Fix direction**: add the `mdformat-footnote` plugin (new dependency, lock file regenerated with `uv add`) and enable
the `footnote` extension beside `gfm` in `markdown_format.py`. References and definitions round-trip unchanged. A
round-trip of every tracked `.md` file containing footnote-like text is identical with and without the extension: the 11
files that change under the formatter were already unformatted and change the same way without it.

**Status**: ✅ Fixed (commit 9bca52a78 on branch worktree-i122-footnotes).

### N469 — a dependency change does not build a matching venv on restart; the resolver keeps using the stale one

**Source**: the coordinator, 2026-10-16, merging #122 (N468), which added the `mdformat-footnote` dependency.
`bin/hooks-daemon restart` after the merge kept the old venv `81c29529`, which lacks the plugin (its
`mdformat.parser_extension` entry points were only `gfm` and `tables`). `bin/hooks-daemon repair` built
`2a519198` with the plugin, and the resolver then selected it.

**Why it happens**: `_best_ranked_scan_candidate` (`daemon/paths.py:965`) ranks a venv whose metadata `lock_hash`
matches the current source first, but when none matches it still returns another slugged candidate (rank 1). It
never refuses a stale venv, and nothing on the restart path builds one for the new lock. The #122 implementer's
statement that "a mismatched lock_hash makes the resolver skip a venv, so ensure_venv rebuilds" is wrong, and the
#122 issue comment repeats it.

**Fix direction**: establish what each path does when the source's lock hash has no matching venv: a client
`upgrade`, `provision`, the Plan 00477 background sync, `init.sh` cold start, and `restart`. Every path that moves the
source must leave a venv built for the new lock (the upgrade and sync paths certainly must). At minimum the daemon
should say loudly that it is running a venv built for a different lock, naming `repair`. Then correct the #122
comment.

**Status**: ✅ Fixed (commit c46cb3c41, merged to main in b0299ca30). The #122 comment was corrected on GitHub
from the statement in
[subagent-reports/261016-n469-stale-lock-venv-implementer.md](subagent-reports/261016-n469-stale-lock-venv-implementer.md).

### N470 — the `github_urls` QA check fails on a gitignored binary `.coverage` file

**Source**: the Plan 00472 implementer, 2026-10-16. A targeted `llm_qa.py changed` run in
`worktree-p472-tier-advisor` failed `github_urls` on `.coverage`, the coverage database an earlier pytest run had just
written into the worktree, because the checker could not decode it. Deleting the file and re-running with `--resume`
passed.

**Why it happens**: `scripts/qa/check_github_urls.py:130` walks the tree with `walk_files`, which ignores
`.gitignore`, so the gitignored root-level `.coverage` is read. Lines 216-225 then report each undecodable file as an
`unreadable-file` violation, which fails the gate.

**Fix direction**: find the file source `github_urls` scans, and make it judge only tracked or changed text files, the
same set the other content checks use. Add a regression test with a gitignored binary file present. It can fail the
release's full gate whenever a coverage run leaves `.coverage` behind.

**Status**: ✅ Fixed (commit 733c3886f). The check walked the whole tree and read every file; it now keeps only
the paths `git_visible_paths` lists (tracked, plus untracked and not ignored), as `check_install_mode_marker` does. An
undecodable file that is not ignored is still an `unreadable-file` finding, not a crash. See
[subagent-reports/261016-n470-github-urls-implementer.md](subagent-reports/261016-n470-github-urls-implementer.md).

### N467 — the secret-file-read guard still scans a large Write at about 1.7 ms per KB after N465

**Source**: the N465 fix, 2026-10-16. N465's prefilter halved the cost (120 KB: 376 -> 205 ms; 1.2 MB: 4569 -> 2524
ms), but a large Write is still over the 100 ms dispatch target. What remains is whole-file scanning that a name
prefilter cannot skip soundly: brace expansion, the word stream, and Python AST literals. See the N465 implementer
report.

**Fix direction**: profile the remaining passes on a 120 KB write, then make each one skip in a provably sound way
(e.g. one combined precompiled pass over the text instead of several, or gating each pass on a cheap trigger that the
pass cannot match without). Keep N465's equivalence corpus as the guard: zero verdict mismatches.

**Status**: ⬜ Open.

### N466 — every valid Ansible task or handler file is denied: the default lint command parses it as a playbook

**Source**: GitHub issue #121 (approved author, filed with the issue-report generator), 2026-10-16. A role's
`tasks/main.yml` containing a valid list of tasks is denied by `lint_on_edit` and `staged_lint_gate` with
`'ansible.builtin.debug' is not a valid attribute for a Play` (rc 4), and no edit can fix it. Reproduced against
ansible-core 2.19.

**Why it happens**: `AnsibleLintStrategy.handles_file` claims any YAML under a `tasks`, `roles` or `handlers`
directory, then lints it with `ansible-playbook --syntax-check {file}`. That command parses every top-level item as
a Play, so a task list always fails. The `roles` segment also claimed a role's `defaults`, `vars` and `meta`, which
are dicts and fail the same way.

**Fix direction** (chosen: option (a) of the brief): check a task or handler file through a generated one-play
wrapper that `import_tasks` it by absolute path (`tasks:` for a `tasks` directory, `handlers:` for a `handlers`
one). Verified against real ansible-core: a valid task file and a valid handlers file pass; a YAML error and an
unknown module are still reported and name the real file. Option (b), a YAML-only check, would have lost the
unknown-module and attribute errors; option (c) alone would have left task files unlinted. The new `{playbook}`
placeholder carries the wrapper, so `{file}` stays the real file for `ansible-lint` and for a user-configured
command. A file with a play signal is a playbook wherever it sits. `roles` no longer claims a file by itself.

**Status**: ✅ Fixed (commit b8081fd72 on branch worktree-i121-ansible-task-files).

### N465 — the secret-file-read guard shlex-tokenises every line of a Write, about 1.2 s per 100 KB

**Source**: the Plan 00495 Task 3.2 measurement, 2026-10-16. `block-secret-file-read` reaches `_shell_words` in
`utils/secret_file_matching.py` (through `utils/linear_shlex.py`) for every line of Write/Edit content. That costs
about 8.5 ms per KB, linearly: 12 KB costs 100 ms, 120 KB costs 1.2 s and 1.2 MB costs 9.3 s per PreToolUse, with the
shipped example config. The other content scanners cost 4-12 ms per 100 KB. This breaks Rule 0 (100 ms p95) on any
large write.

**Fix direction**: a cheap prefilter before tokenising. Only lines that could name a protected path (a substring or
basename of a configured protected path, or a path-shaped token) are shlex-split. Detection must be unchanged: prove
it with the handler's existing tests plus an equivalence test over a corpus of positive and negative content, and
measure before and after.

**Status**: ✅ Fixed at `f35dc82cf`. The per-line tokenising was `effective_cwds` looking for `cd`/`pushd` targets, not
the protected-name match. It now tokenises only a segment that contains `cd` or `pushd` once the quote and escape
characters shlex removes are deleted. A `"content"` scan, which never reads those directories, no longer computes
them. A corpus of 219 pinned verdicts gives identical answers on `31cb64ee8` and on the fix. The 00495 shape takes
205 ms rather than 376 ms at 120 KB, and 2.5 s rather than 4.6 s at 1.2 MB, measured on the same host. A large Write
still exceeds 100 ms: the brace-word, word-stream and Python string-literal scans read the whole file, and a name
prefilter in front of them would not be sound. See
[the report](subagent-reports/261016-n465-secret-scan-prefilter-implementer.md).

### N464 — `worktree-reap --reap` kills `git worktree remove` at 5 seconds, leaving a half-deleted worktree it labels `DRY-RUN`

**Source**: the coordinator, 2026-10-15, reaping the merged N463 worktree after a reboot.
`bin/hooks-daemon worktree-reap --reap` printed `DRY-RUN git refused to remove <path>: Command '['git', '-C', '/workspace', 'worktree', 'remove', '<path>']' timed out after 5 seconds`. The directory was left with its `.git` file already gone,
caches, `uv.lock` and an `untracked/` venv still present, so `git worktree list` marked it `prunable` and a retried
`git worktree remove` failed with "validation failed … .git does not exist". It took `git worktree prune`,
`git branch -d` and an `rm -rf` by hand to finish.

**Why it happens**: `reap_worktree` (`core/worktree_reaping.py`) calls `run_fn(repo_root, "worktree", "remove", …)`
with the default `run_git` timeout, `Timeout.GIT_CONTEXT`. That cap suits a metadata query. `worktree remove`
deletes the whole tree, and an agent worktree holds a venv, so its runtime grows with the tree's size. Separately,
`cmd_worktree_reap` labels every outcome with `removed=False` as `DRY-RUN`, even when `--reap` was given and git
failed.

**Fix direction**: give the removal a timeout sized for deleting a tree, as a named `Timeout` constant. On a
timeout, report that the removal was interrupted and may be partial, and name the recovery (`git worktree prune`,
then `git branch -d`). Label a refusal or failure under `--reap` as such, never as `DRY-RUN`.

**Status**: ✅ Fixed at `e4c7b64b9`. The removal runs under the new `Timeout.GIT_WORKTREE_REMOVE` (300 s). `run_git`
reports a timeout as return code `GIT_TIMED_OUT` (124) with the exception text in `stderr`, so `reap_worktree` now
tests for that code and returns the interrupted-and-possibly-partial detail with the recovery. Under `--reap` the CLI
labels an unremoved worktree `FAILED`; only a run without `--reap` says `DRY-RUN`.

### N462 — the combinatorial-growth performance test flakes under load and names a different handler each time

**Source**: the coordinator, 2026-10-14, during issue #114's targeted QA run.
`tests/unit/handlers/test_safety_handlers_hostile_input_performance.py::TestCombinatorialSmallInputShapesStayLinear`
failed once in the full `changed` run on the #114 branch. Re-run three times in isolation on that branch, it failed,
failed and passed. Each failure named a different handler and shape: `enforce-project-containment` 1069x on
`deep_bash_c_nesting`, `github_auto_close_keywords` 126x and `host-command-guard` 39x on `deep_eval_nesting`, and one on
`digit_sequences`. Three runs on unchanged `main` gave fail, pass, pass, the failure naming `block-curl-pipe-shell`
176x on `bracket_classes`. None of those handlers was touched by the change.

**Why it happens (hypothesis)**: the test compares the cost of an 8x larger input against a small one. On inputs
that small, one scheduler or GC pause dominates the measurement, so the ratio swings by orders of magnitude.

**Fix direction**: measure each size several times and compare minimums (or medians), or put a floor under the
small-input timing, so one pause cannot read as superlinear growth. Prove the fix by running the class repeatedly
under load.

**Status**: ✅ Fixed at `50a3537ee` (merged 02e9b1cad; `tests/scaling.py`: an over-threshold ratio is re-measured with
pooled minimums before it is believed). Coordinator ruling: the evidence is enough to close. The flake did not
reproduce under real host load (8 of 8 passes before and after), but a synthetic stall model went from 15 of 60 false
positives to 0 of 60, and a planted quadratic handler is still flagged. The release's full QA gate exercises the file
again under real load; reopen if it flakes there. See `subagent-reports/261016-n462-perf-flake-implementer.md`.

### N463 — targeted QA never runs the registry-wide handler tests for a newly added handler

**Source**: the coordinator, 2026-10-14, merging Plan 00470 Phase 7 (`idle_workable_issue_stop_gate`). Targeted QA
over the merge range passed 40/40, with 4,792 tests run. CI run 38632016530 then failed
`tests/unit/handlers/test_pretooluse_fail_closed_tagging.py`, which requires every BLOCKING-without-SAFETY handler
to carry an audited fail-open reason, on Python 3.11, 3.12 and 3.13. Fixed forward at `4f6703d75`.

**Why it happens**: that test scans the handler registry, so no source-to-test mapping links it to a new handler's
file. The 13 files the run reported as unmapped were left for CI's full-suite fallback to certify, which costs a
60–90 minute round trip.

**Fix direction**: when the change set ADDS a handler module (or touches `constants/handlers.py`), the targeted run
also runs the registry-wide handler invariant tests (tagging, scope defaults, guidance coverage, declared
behaviour). They are fast, and they are exactly the tests a new handler is most likely to break.

**Status**: ✅ Fixed at `91d5a43f1`. The N382 rule in `scripts/qa/changed_tests_map.yaml` already selected a pinned list on
any `handlers/` change; the list lacked the failing test (its guard regex missed `iter_builtin_handler_classes`), and
nothing selected it on a constants edit. The list now holds three more tests, and the constants files alias it.

### N461 — `plan_number_helper` reads a listing of one plan's own folder as a next-number scan

**Source**: the coordinator, 2026-10-14, while looking up the newest entry in this ledger.
`ls CLAUDE/Plan/00474-niggles-ledger-seventeen/ && grep -on '<pattern>' <that plan>/NIGGLES.md | tail -3` was denied
with R-PLAN-NUMBER-DISCOVERY, which named the next plan number. The command lists ONE existing plan's files and tails a
grep inside it; nothing in it enumerates plan folders.

**Fix direction**: a listing whose operand is a single plan folder (`<plan-dir>/NNNNN-name/`) is not a scan of the plan
root. Reproduce with a red test on that exact shape first.

**Status**: ⬜ Open.

### N460 — `list-venvs` names one fingerprint as current in its header and marks a different venv current

**Source**: the coordinator, 2026-10-14, running Plan 00517 Task 5.2 after a host reboot. `bin/hooks-daemon list-venvs`
printed `Current Python-env fingerprint: workspace-py311-2a519198`. Its table listed one main venv,
`venv-workspace-py311-81c29529`, marked `← current`. `prune-venvs --stale --dry-run` reported nothing to prune and
`Current venv: workspace-py311-2a519198`, a venv that does not exist. A worktree created minutes later got a `2a519198`
venv. The same two fingerprints were already on record on 2026-10-13 in N456 (Plan 00517's overview). The reboot did
not cause this. N456's fix (Plan 00517 Task 3.0) stopped `prune-venvs` from removing the running venv, but it left the
contradictory output in place.

**Fix direction**: establish what the fingerprint hashes, and why the venv in use carries a different one. Then make
the header and the marker agree. The marker probably means "the venv in use", which is a different fact from "the
fingerprint a new venv would get", and the output should say so. Check also whether the next hook rebuilds a
`2a519198` venv beside the one in use.

**Issue**: GitHub #120 (approved author) reports the same symptom in a client install: the fingerprint was hashed
from the project root while venvs are keyed on the daemon directory.

**Cause**: `cmd_list_venvs`, `cmd_prune_venvs` and the fingerprint half of `_enumerate_venvs` each called
`python_venv_fingerprint(project_root)`. That names "the fingerprint of this interpreter at the project root", which
is neither the venv in use (the resolver keys on the daemon dir and may select a venv by scan whose fingerprint
differs from the current interpreter's) nor, in a client install, a name any venv carries. In self-install the
project root is the daemon dir, so the header was only wrong when the resolver chose another venv by scan.

**Fix**: `paths.current_venv_dir` answers "the venv this daemon runs from" from `resolve_existing_venv_python`. The
header and the prune messages name that venv, a second line names the fingerprint a new venv would get when it
differs, and the fingerprint half of `is_current` is keyed on the daemon dir. Pinned for a client-install layout and a
self-install layout, including that `prune-venvs` never selects the current venv.

**Status**: ✅ Fixed (commit e639697c0 on branch worktree-i120-venv-current).

### N459 — a wrapped status line shows the context segment as "..." instead of its number

**Source**: the owner, 2026-10-13: "status line when wrapping will not display context as number and instead displays
... - wrong - it should wrap and then display full info - ... is clearly useless".

**Evidence**: no status-line handler under `handlers/status_line/` writes "..." for context (the only ellipses are
`git_branch`'s untracked icon and `host_hostname`'s role clip). Wrapping is `_wrap_status_parts` (Plan 00167,
`CLAUDE/Architecture/StatusLine.md`), sized from the `terminal_columns` the wrapper forwards from `COLUMNS`. Leading
hypothesis, unproven: a row the daemon packs to `COLUMNS` is wider than the area Claude Code actually renders, so Claude
Code truncates that row with an ellipsis, and the context segment is what falls past the edge.

**Fix direction**: reproduce with a real render first; then the context segment's information must survive at any width
(wrap earlier or reserve a margin, never truncate a segment).

**Status**: ✅ Fixed (pending the owner's eye on a real terminal). Rows were packed to the full `COLUMNS` (measured 78
of 80 and 99 of 100), with no room for Claude Code's own spacing, the `padding` setting or right-hand notifications,
which the vendored statusline doc says "may truncate your status line output"; the context figure ends its segment, so
a cut row loses it first. Ruled out: glyph width miscount (◔◑◕● measure 1) and an oversize segment (about 25 columns).
`to_json` now packs to `terminal_columns - STATUS_WRAP_MARGIN` (8, an allowance, not a measured figure) in
`core/hook_result.py`, so the line wraps a segment earlier and nothing is cut. Not proven against a live Claude Code
render. Release note 056. Report: [261013-dev-n459-sonnet.md](subagent-reports/261013-dev-n459-sonnet.md).

### N458 — the acceptance-test skill forbids sub-agent execution, while RELEASING.md Step 12 routes tests the playbook marks `Requires Main Thread: no` to sub-agents

**Source**: coordinator review of the Plans 00450/00451 branch (2026-10-13).

**Evidence**: `.claude/skills/acceptance-test/SKILL.md` ("Main Thread Only": sub-agent strategies "are unreliable and
forbidden") dates from v2.10.0 (1b8ac68d4, 2026-02-11). The playbook's per-test `requires_main_thread` field was
added afterwards (7afae004d, 2026-02-19, `core/acceptance_test.py`, `daemon/playbook_generator.py`), and RELEASING.md
Step 12 routes by it ("Tests marked `no` may be delegated to parallel sub-agents — verified experimentally"; Plan 00256,
4e064e153, 2026-08-18). The two documents a `/release` run reads give opposite instructions. A first fix on the
00450 branch took the older side and was sent back.

**Fix direction**: one canonical home for the acceptance method. The newer, measured design is Step 12's routing; the
skill would then state it and RELEASING.md point at it, unless a new measurement shows delegation unreliable.

**Status**: ✅ Fixed. The method's one home is `CLAUDE/AcceptanceTests/GENERATING.md` ("SUB-AGENT EXECUTION", which
already held the measured table and routing rules): `yes` = main thread, never delegated; `no` = may be delegated,
batched by `Recommended Model`. The skill's "Execution Routing" now summarises and points there, and RELEASING.md
Step 12 points there; guard test `tests/integration/test_acceptance_method_single_home.py`. Report:
[261013-dev-n458-sonnet.md](subagent-reports/261013-dev-n458-sonnet.md). The branch first made SKILL.md the home; the
coordinator moved it to GENERATING.md after merge, because `.claude/skills/CLAUDE.md` and DocumentationStrategy R7b
make a skill a pointer and already route the acceptance process to GENERATING.md.

### N457 — subagent_full_qa_blocker cannot exempt a dedicated QA-runner agent, so a project whose full QA is delegated to one must leave it off

**Source**: the owner, 2026-10-13: a client project's optimise review reported that enabling the handler would deny
the full-suite run its `qa-tool-runner` skill delegates to php-qa-ci's `php-qa-ci_full-pipeline-runner` agent, and
asked whether specialist agents can be allowed.

**Evidence**: `handlers/pre_tool_use/subagent_full_qa_blocker.py` reads no `agent_type`, and its options
(`explain-handler subagent_full_qa_blocker`: `full_qa_patterns`, `unseen_policy`, `unseen_sink_description`,
`targeted_qa_commands`, `scope`) have no per-agent exemption. The vendored upstream PreToolUse contract says a
sub-agent's tool events carry `agent_type`; the daemon's PreToolUse schema does not declare it and no PreToolUse
handler reads it yet (corrected by the Plan 00518 fact-check: `core/input_schemas.py` line 252 is the SubagentStop
schema, and `dispatch_declaration`/`agent_isolation_advisor` read a dispatch's `tool_input.subagent_type`).

**Fix direction**: an `exempt_agent_types` option (exact names, default empty): a full run inside a listed agent type
is allowed, and the advisory on allow says which entry exempted it. The handler's reason for existing is concurrent
full runs exhausting the host, so a dedicated runner fits its intent; two runners at once do not, so pair the exemption
with a one-at-a-time lock (a second exempt full run while one is live is denied, naming the live one). The `optimise`
review then recommends the exemption, rather than "leave it off", when it finds a dedicated QA-runner agent.

**Status**: ✅ Fixed by [Plan 00518](../Completed/00518-full-qa-blocker-exempt-agent-types/PLAN.md), Complete
2026-10-13: `exempt_agent_types` with a one-at-a-time lock, dogfooded with `qa-full-runner`; all four live trials pass.

### N456 — `prune-venvs --all-except-current` lists the venv the running daemon uses for removal

**Source**: the Plan 00517 filing fact-check (2026-10-13,
[report](../Completed/00517-daemon-version-ssot-and-no-stale-venvs/subagent-reports/261013-fact-check-00517.md)).

**Evidence**: in this repository the only venv is `untracked/venv-workspace-py311-81c29529`, and the running daemon
(pid 110597) runs from it; `list-venvs` reports the current fingerprint as `workspace-py311-2a519198`.
`prune-venvs --all-except-current --dry-run` lists that venv for removal. The Plan 00184 guard
`_resolver_active_venv_realpath` (`daemon/cli.py`) calls `.resolve()` on the venv's `bin/python`, which is a symlink to
the system interpreter, so it yields `/usr` and never matches the venv; the protection then rests on the fingerprint
alone, and the fingerprint differs. With `--force`, the command would delete the live daemon's venv.

**Fix direction**: Plan 00517 Task 3.0: identify the live venv by its directory (the running interpreter's
`sys.prefix`, the venv path unresolved), tested over a real venv whose `bin/python` is a symlink and whose fingerprint
differs.

**Status**: ✅ Fixed by Plan 00517 Task 3.0 (merge 03e504661): `_live_venv_realpaths` identifies live venvs by
directory, the resolver's choice unresolved plus `sys.prefix`. Red first (5 of 7, including `--force` deleting the
live venv in a tmp layout), green after; on main `prune-venvs --all-except-current --dry-run` now reports nothing to
prune. Release note 052.

### N455 — two CI-load failures on main's full run: the Swift lint timeout turns an acceptance deny into an allow, and a timing bound misses

**Source**: coordinator, release-readiness check of main CI (2026-10-13).

**Evidence** (`gh run view --log-failed` for main pushes since 2026-10-12):

- Run for 998dea51d: `test_playbook_harness.py:311` reported probe #214 LintOnEditHandler "expected deny, observed no
  decision at all", the observed text being "Swift lint check timed out after 15s for invalid.swift - the write was
  ALLOWED"; `test_acceptance_contract.py:530` failed on the same Swift case ("expected decision 'deny', got 'allow'").
- Run for b8669ac16: the targeted tier failed `TestTheDeclaredProbesBehaveAsDeclared`; the log carries only the summary
  line, so the probe is not named. The same test passes locally on main (1 passed, 32.5s) and passed in the full run
  for 6ae406932.
- Run for 6ae406932: `test_subagent_full_qa_blocker.py:4501` (`test_many_edits_each_run_are_judged_quickly[a=['y']+a]`)
  measured 1.615s against `scaled_cpu_seconds(1.5)`. This is the N376 class (tracked in #107, Plan 00476 Design 6).
- Recurrence, run 39364158757 for d5f7a2cf0 (a plan-files-only commit): the same test, parameter `a=a+['x{i}']`,
  measured 1.615s against 1.5. It was the run's only failure (50744 passed). The next run, 39364691440 for
  e1f208711, was green.
- Recurrence, run 39610947367 for 6e517516c (the #132 merge; its unmapped `utils/usage_pause_gate.py` sent the job to
  the full-suite fallback): the same test, parameter `a=['y']+a`, measured 1.616s against 1.5. It was the only
  failure (50840 passed). The failed job was re-run, not the bound changed. The re-run (attempt 2) failed the same
  way on the other parameter, `a=a+['x{i}']`, at 1.575s against 1.5 (1 failed, 50840 passed, 1 h 02 min).
  This class has now failed both of #132's full-suite fallback runs, after earlier failures on 6ae406932, d5f7a2cf0 and
  N431's run. The fix-forward is Plan 00476 Task 2.2 (Design 6: timing sweeps in their
  own CI job, thresholds unchanged), taken up to unblock #132 and #131.

**Fix direction**: a lint timeout is an environment fact, not the handler's verdict, so a probe whose linter timed out
must not be scored as the handler's decision (skip with the reason, or raise the CI Swift timeout); the timing bound
follows N376's serial-phase design. Never loosen a bound to make CI green.

**More evidence (2026-10-13, local full gate on main db085f919, a host shared with other sessions' QA, six hours of
runtime)**: 6 of 145541 tests failed, all in the py3.12/py3.13 unit legs and none in py3.11 full or either `rest` leg:
`test_every_safety_handler_stays_linear[nesting]` (both legs), `test_write_file_path[double_star_glob]`, a pip
`long_substitution_word_is_not_quadratic` bound, and two asyncio concurrency tests
(`test_a_path_length_skip_degrades_health_and_names_the_event`, `test_concurrent_starts_yield_single_daemon`). Each
passed in another leg of the same run and all pass re-run in isolation (179 passed). The earlier interrupted run also
missed `write_protected_paths`' 10 KB hostile-input bound (8.6s against 7.96s) and passes alone. Same class: load,
not code.

**Recurrence, main CI run 39958669305** (code tier, full-suite fallback, 1 failed / 52526 passed):
`test_playbook_harness.py:311`, probe #222 LintOnEditHandler, the same "Swift lint check timed out after 15s for
invalid.swift - the write was ALLOWED" scored as "expected deny, observed no decision at all".

**Status**: 🟡 Acceptance half fixed on branch `worktree-n455-lint-timeout-probe`. Both harnesses (the live playbook
harness and the in-process acceptance contract) recognise a linter timeout through `LINT_TIMEOUT_NOTICE`, the
template `lint_on_edit` now formats its timeout advisory from, and report such a lint_on_edit probe as an
INCONCLUSIVE skip naming the probe, language and budget, never a pass. Every other mismatch still fails, and more
than `MAX_LINT_TIMEOUT_SHARE` (20%) of a run's lint_on_edit probes timing out, or all of them, fails as "linter
unusable on this runner". The timing-bound half (N376 class, Plan 00476 Design 6) is unchanged and still ⬜ Open.

### N454 — write_protected_paths denies a read-only grep loop as a write to `.claude/ccy/ccy.env.local`, a path the command never names

**Source**: dogfood, the coordinator's CI-log scan (2026-10-13).

**Evidence**: this command, run from `/workspace`, is denied with R-WRITE-PROTECTED-PATH naming
`.claude/ccy/ccy.env.local`, reproduced twice:

```bash
for f in 6ae406932; do echo "== $f"; grep -E "^tests/.*: [A-Za-z]*Error$|_{5,} .* _{5,}" untracked/scratch/ci-fail-$f.log >/dev/null; grep -oE "(tests/[^ :]+\.py:[0-9]+: [A-Za-z]+Error|_{3,} [A-Za-z_]+(\.[A-Za-z_\[\]-]+)* _{3,})" untracked/scratch/ci-fail-$f.log | sort -u; done
```

Each part on its own is allowed: the first grep with `$f` and `>/dev/null`, the second grep piped to `sort -u`, and the
grouped regex alone. Every command in it only reads (`grep`, `sort`, `echo`), and the only redirect is to `/dev/null`.
Not yet bisected. The command is a `for` loop over `$f`, which is N350's shape: an unresolved `$VAR` read as a lone
`*` and expanded against the cwd. Plan 00483 fixed that in the guards it covered; whether `write_protected_paths`
still has that route is the first thing to test.

**Fix direction**: TDD from the command above; bisect inside the `for` body, then judge the real write targets only.

**Status**: ⬜ Open.

### N453 — main's full CI run has been red since N439: the deployed `check.md` skill page and its source differ

**Source**: coordinator, release-readiness check of main CI (2026-10-13).

**Evidence**: every full-suite run on main since 8e40f5df8 (N439, 2026-10-12) fails
`tests/integration/test_deployed_skill_trees.py:177` with `hooks-daemon/check.md (contents differ)` (runs for 494909b5b,
998dea51d, 2240ef95e, 9240e6fd3, b8bff393e and 6ae406932). `diff` shows line 46: the deployed
`.claude/skills/hooks-daemon/check.md` carries N439's new OK text ("no model has an explicit effort level, so each runs
at its own default") and the source `src/claude_code_hooks_daemon/skills/hooks-daemon/check.md` still has the old
"per-model levels come from settings.json modelSettings". Local targeted QA did not run that integration test, so the
merge passed locally.

**Fix direction**: bring the source page to N439's text (the source is the one edited), then confirm the test.

**Status**: ✅ Fixed (merge 190af5059, branch commit 526dfdf7f). The deployed text was the correct one
(`optimal_config_checker.py` line 290 prints it), so only the source page changed. The test went red (1 failed) then
green (5 passed), and passes on main after the merge; targeted QA 40/40.
[Developer report](subagent-reports/261013-dev-n453-sonnet.md).

### N452 — subagent_worktree_write_guard never binds an agent whose session cwd is outside the target's repository

**Source**: GitHub issue #105 (triaged 2026-10-13).

**Evidence** (main at 8594fe6bd, `handlers/pre_tool_use/subagent_worktree_write_guard.py`, `_crossing`):

- The first-write binding (`self._bind(key, there)`, line 236) is reached only after `own = enclosing_checkout(cwd)` is a
  checkout (line 224) sharing the target's `common_dir` (line 231).
- When the cwd is outside any git checkout (return at line 230), or in a different repository from the target (the
  check at line 231, returning at line 232), the write is allowed and nothing is bound.
- A later write by the same agent into the same worktree A is then judged by the cwd alone: with the coordinator's cwd
  in sibling worktree B of the same repository, `own` is B and the write is denied with R-SUBAGENT-CROSS-WORKTREE-WRITE
  naming B as the agent's worktree, without the "bound from your agent's first write" line. An identical retry is
  allowed once the cwd moves off B.
- The handler guidance says the agent's worktree is the one it first writes into, "whatever the shared working
  directory says".

**Fix direction**: bind on the first allowed write into a linked worktree whatever the cwd's repository, so the two
allow paths returning at lines 230 and 232 bind too. Tests first, over real `git worktree` checkouts, following the issue's
six-step reproduction.

**Status**: ✅ Fixed (merge b8669ac16, branch commit 83a459fa0). Both allow paths now fall through to the bind; a
same-repository crossing still returns a deny and binds nothing. New test class
`TestFirstWriteBindsWhenTheCwdGivesNoSameRepositoryCheckout`, red first on its two parametrised cases. Targeted QA on
the integration head: 40/40, changed_tests 1874 passed, 0 failed, 0 unmapped. Release note 051.
[Developer report](subagent-reports/261013-dev-n452-sonnet.md).

### N451 — the frozen prose pattern 4 armed the human-blocked marker on "waiting on owner decisions" (a plural, describing an issue)

**Source**: dogfood, the coordinator's own stop after triaging #104 (2026-10-13).

**Evidence** (`handlers/stop/auto_continue_stop.py`, `_HUMAN_BLOCKED_PATTERNS` pattern 4, lines 187-191):

- The stop read "STOPPING BECAUSE: #104 is triaged and waiting on owner decisions, and the issue loop handles one issue
  per tick. #105 is next." The session was not blocked: #105 was the next eligible issue.
- Pattern 4, `waiting (?:on|for) (?:the )?(?:owner|user|human)(?:'s)? (?:decision|input|response|answer)`, has no
  trailing word boundary, so `decision` matched inside `decisions`. The stop armed
  `untracked/human-input-blockage-marker.json` and was then denied with R-STOP-STAND-IN-MISSING.
- Left alone, the marker would have dropped the next `issue-sdlc` tick with #105 waiting. The coordinator removed the
  file by hand; a genuine prompt clears it anyway (`failsafe_cron_blockage_suppressor`, line 327).

**Not decided here**: the patterns are closed to EXTENSION (Plan 00337 Task 3.4); a trailing `\b` NARROWS, which that
rule does not cover, but would stop a plural wording that arms today. The docstring of `_declares_human_blocked`
records the related limit that an unquoted description still arms, because it cannot be told apart lexically from
a real declaration. The suppressor is `handlers/user_prompt_submit/failsafe_cron_blockage_suppressor.py`. Options: add `\b` (narrow), or leave it and
rely on the sentinel. Either is a coordinator call at fix time.

**Status**: ✅ Fixed (fac9caa70, GitHub #149). Pattern 4 now requires "only" before or after its target, so a
bare mention of waiting on an owner's decision no longer arms the marker; release note 019.

### N450 — a `full_words`-only pattern in subagent_full_qa_blocker also applies the PATH rules to every operand

**Source**: GitHub issue #103 (triaged 2026-10-13).

**Evidence** (main at da5c4725b, `handlers/pre_tool_use/subagent_full_qa_blocker.py`):

- `_parse_entry` (lines 494-495) turns an absent `full_args` into an EMPTY set whenever `full_words` is given.
- `_add_path_operand` then runs every operand through `_operand_is_full` (line 5762), because `full_args is not None`.
- `_operand_is_full` returns True for an operand at or above the starting directory (line 5439). Through
  `_names_the_suite` it also returns True for an operand at a repository root (`relative == "."`, line 5415). Neither
  of those two rules consults `full_args`; the rest of `_names_the_suite` does (lines 5416-5417).
- So `{command: php, full_words: [bin/qa]}` denies `php probe.php .`, `php probe.php ..` and
  `php probe.php <a worktree root>` as full runs, though no full word is present. The class docstring says
  `full_words` are "matched literally, never as paths".
- This repository's config has two words-only entries.
  - `llm_qa.py` (`full_words: [all, tests]`) takes subcommands, not paths.
  - `run-changed-tests` (`run_changed_tests.py`, `full_words: []`) is never full only because the coercion makes its
    `full_args` empty, which triggers the early never-full return (line 5665). Dropping the coercion without care
    would send it to line 5700 (`full_args is None` means every run is full), so the fix must keep it never-full.

**Remedy (coordinator ruling)**:

- An entry that declares `full_words` and no `full_args` judges operands as words only: no repository-root rule, no
  at-or-above-start rule, no `full_args` comparison.
- An entry that declares `full_args`, even an empty list, keeps today's path rules unchanged.
- Bare-run handling (`bare_is_full`) is unchanged.
- `php bin/qa` must still deny.

**Fix**: merged as 6ae406932 (branch commits ec0992a32 and e76c030cc). Main was fast-forwarded to it after QA on the
integration head.

- **Change:** `FullQaPattern` gains `judges_operand_paths`, which is false for an entry with `full_words` and no
  `full_args`. `_add_path_operand` calls `_operand_is_full` only when it is true. The `frozenset()` coercion stays, so
  the `full_words: []` never-full early return in the run-verdict function and the `full_args is None` rule are
  untouched.
- **Tests:** a regression test pins the `run-changed-tests` shape. Red first: 4 of 12 new tests failed (`.`, `..`,
  the nested repository root, and `--verbose .`). The docstring, handler guidance and release note 050 are updated.
- **QA on the integration head:** 39 of 40 checks passed. The red one, `changed_tests`, ran 4142 tests with 0 failed;
  the handler source is unmapped as too broad. The developer's 4 timing failures in
  `test_safety_handlers_hostile_input_performance.py` did not recur, and that file does not reference this handler.
- **Importers:** the tests of the handler's importers passed (507). `cli.py`, also an importer, was not separately
  exercised.

**Status**: ✅ Fixed.

### N449 — merge_qa_report judges a `cd <other> && git merge` by the session's directory, not the merge's

**Source**: GitHub issue #101 (triaged 2026-10-13).

**Evidence** (main at 39443bf14):

- `handlers/post_tool_use/merge_qa_report.py` `_is_foreign_repo` (line 279) resolves the repository from the hook's
  `cwd` alone. A merge run as `cd <nested clone> && git merge ...` or `git -C <dir> merge ...` from the project root is
  therefore treated as the project's own. The handler then diffs the project's `ORIG_HEAD..HEAD`, left over from an
  earlier operation, and reports plan and docs findings for files the merge never touched.
- Its sibling `daemon_sync_after_merge` already gets this right. Its `_merge_directory` places the first
  merge/pull/rebase invocation with `git_invocations`, `placement_problem` and `invocation_directory`. That is the
  shared walker `conflict_marker_commit_gate` (N402 (a)), `destructive_git` and `merge_qa_advisor` also use. It falls
  back to the session `cwd` only when the placement cannot be stated (`cd $DIR`). Its `_is_foreign_repo` docstring
  says it "mirrors `merge_qa_report._is_foreign_repo`", which is now the wrong way round; `merge_qa_report`'s own
  says it mirrors `staged_lint_gate._is_foreign_repo`.

**Remedy (coordinator ruling)**:

- Move `_merge_directory` into `utils/merge_scope.py`, which both handlers already import, and use it from both.
  `merge_qa_report` then resolves the repository from the merge's own directory.
- Keep the fallback unchanged: no placeable invocation means the session `cwd`, as today.
- Fix the two `_is_foreign_repo` docstrings: `daemon_sync_after_merge`'s cites `merge_qa_report` as its model, and
  `merge_qa_report`'s cites `staged_lint_gate._is_foreign_repo`, which N305 replaced with the command-aware
  `utils/commit_location.commit_runs_in_foreign_repo`, so it names a method that no longer exists. Each should
  point at the shared function instead.

**Fix**: merged as 6d3084d3d (branch commit ee2d690c6), fast-forwarded onto main after targeted QA passed 40/40 on
the integration head (2064 passed, 0 unmapped, recorded green). `utils/merge_scope.merge_directory` holds the
placement, moved unchanged from `daemon_sync_after_merge`. Both handlers call it, and both docstrings now point at
it. Tests red first: 2 of the 4 new `merge_qa_report` tests failed (the `cd` and `-C` cases), and the 6
`merge_directory` tests failed at import. Release note 049.

**Status**: ✅ Fixed.

### N448 — error_hiding_blocker and the error-hiding audit miss `contextlib.suppress(Exception)`

**Source**: GitHub issue #100 (triaged 2026-10-12).

**Evidence** (main at 10e835ee0):

- `strategies/error_hiding/python_strategy.py` has four patterns, all of them `except` clauses whose body is `pass`
  or `...`. `with contextlib.suppress(Exception):` discards every exception exactly as `except Exception: pass` does,
  yet a Write of it is allowed with no advisory.
- `scripts/qa/audit_error_hiding.py` (the issue's account: it visits `try` statements only) misses the same form.
- The tree holds two broad instances: `src/claude_code_hooks_daemon/daemon/server.py:901` and
  `tests/unit/daemon/test_server_liveness_reuse.py:667`. It also holds about a dozen narrow ones (`OSError`,
  `asyncio.CancelledError`, `KeyboardInterrupt`, ...).

**Remedy (coordinator ruling)**: catch the broad form only.

- Block `suppress(...)` whose arguments include `Exception` or `BaseException`, also as a tuple member, through
  `contextlib.suppress` or a bare imported `suppress`. Do this in both the handler's Python strategy and the QA audit.
- Fix the two in-tree instances by narrowing the exception or handling it; do not exempt them.
- A narrow `suppress(OSError)` names the exception it accepts, and it stays allowed. That leaves it inconsistent with
  `except OSError: pass`, which is blocked today. Which way to resolve that is a product call, deliberately not taken
  here.

**Fix**: merged as 0fea4b8be (branch commit 78a90416f). The restart then committed the regenerated CLAUDE.md
guidance as b8bff393e.

- `python_strategy.py` gains a `broad suppress()` pattern: `Exception` or `BaseException` as a whole name among
  `suppress(...)`'s arguments, including tuple members, `builtins.` forms, and whitespace or newlines inside the
  parentheses. A trailing comment that mentions it is not matched; a string literal is.
- `audit_error_hiding.py` gains `visit_With`/`visit_AsyncWith` and a `broad-suppress` rule, registered in
  `scripts/qa/qa-rules.json`.
- `server.py`'s liveness probe narrowed to `suppress(OSError)`; the test teardown narrowed to
  `DaemonAlreadyRunningError`/`TimeoutError`.
- The handler guidance names the form.
- 37 tests red first. Release note 048.
- Range QA over `1fb6e326a..b8bff393e`: 39/40, the red being `changed_tests` with 3564 passed and 0 failed but 3
  unmapped files. A first run over `HEAD^1..HEAD` covered only the regenerated CLAUDE.md commit and is not evidence.
  The server, error-hiding handler, strategy and audit tests were run directly: 588 passed.

**Status**: ✅ Fixed.

### N447 — the conflict-marker gate still greps an excluded path, and a recorded large binary, before it filters

**Source**: GitHub issue #99 (triaged 2026-10-12), which reports a whole-index `git grep` timing out in a
repository that tracks a 31 MB binary. The whole-index part is the same defect as #83. That was fixed on main by N432
(merge 9ef4d5055, not yet in any release tag): both `git grep` passes now take the paths the commit records as
literal pathspecs, so an unchanged binary is no longer read. #99 is closed as fixed by it.

**Residual (open, not yet ruled)**:

- **Excluded paths are still scanned.** `_findings` applies `excluded()` only after `_candidate_lines` has grepped
  every recorded path, so `exclude_paths` cannot shorten a scan. The issue names exactly this.
- **A commit that records the large binary still reads it whole.** It is scanned in the `--text -l` pass, which
  exists to catch text files that attributes mark `binary`/`-diff`.

Candidate remedy: filter `excluded()` before the grep. For the second point, consider an `-I` sniff or a size bound,
but only if a real occurrence turns up; the first point covers the configurable case.

**Status**: ⬜ Open.

### N446 — daemon start calls a git failure "Invalid configuration" and drops git's own error

**Source**: GitHub issue #98 (triaged 2026-10-12). Under a git too old for the repository's
`extensions.relativeWorktrees`, `rev-parse` exits 128, and the daemon reports a configuration error that no edit of
the configuration can fix.

**Evidence** (main at ebbe498f5):

- `core/project_context.py` `_get_git_repo_name` logs only "Not a git repository" at INFO when
  `rev-parse --show-toplevel` fails, and returns `None`. Git's stderr and exit code are logged nowhere. A missing
  `origin` is a separate WARNING, but both cases end in the same message: "not a git repository or has no remote
  origin".
- `initialize` raises a plain `ValueError` with that message.
- `daemon/cli.py` `_validate_installation` (lines 381 to 388) catches every `Exception` raised by
  `ProjectContext.initialize` or the config load, and prints "ERROR: Invalid configuration in <config>" with "Fix the
  configuration file and try again."
- `initialize` has 12 other call sites in `cli.py`, plus `controller.py:320` and `work_queue_cli.py:44`. Several of the
  `cli.py` sites catch `ValueError` and print a "could not initialise project context" warning. Four do not catch at
  all: `cli.py` lines 4834, 5659 and 7078, and `controller.py:320`. None of them shows git's own error, because the
  exception does not carry it.

**Remedy (coordinator ruling)**: fix at the source and at the mislabelling catch, nothing wider.

1. The git probe keeps git's exit code and stderr. A failing `rev-parse` and a missing or empty `origin` raise a
   dedicated exception (a `ValueError` subclass, so existing callers still catch it). Its message names git as the
   failing component, says which of the two cases it is, and quotes git's stderr. It is logged at WARNING with that
   stderr.
2. `_validate_installation` catches that exception before the generic branch and prints a git-repository error. It
   carries git's message, does not say "Invalid configuration" or "Fix the configuration file", and still exits 1.
3. Behaviour is otherwise unchanged: still FAIL FAST, the same exit code, and other callers are untouched beyond the
   better message.

**Fix**: merged as 9240e6fd3 (branch commit a3e6293b0).

- `core/project_context.py` gains `GitContextError(ValueError)`. `_get_git_repo_name` and `_get_git_toplevel` raise it
  when `rev-parse` fails, when `origin` is missing, or when its URL is empty. The message carries the git command, the
  exit code and git's stripped stderr, and the failure is logged at WARNING.
- `cli.py` `_validate_installation` catches it before the generic branch. It prints "ERROR: Git failure for project at
  <root>" with git's message and exits 1.
- New tests are in `tests/unit/daemon/test_cli_git_failure_labelling.py`; six pinned tests in `test_project_context.py`
  were updated. Red first: 2 of the 4 CLI tests failed, and `test_project_context.py` failed at collection.
- Release note 047.
- Range QA over the merge: 39/40. The red check was `changed_tests`: 100 tests passed, but 2 changed files are unmapped
  (too broad). As a substitute, `tests/unit/core` and `tests/unit/daemon` were run in full: 5755 passed.

**Status**: ✅ Fixed.

### N445 — the upgrade restores dropped opt-in handlers only after the daemon has restarted without them

**Source**: GitHub issue #97 (triaged 2026-10-12). A v3.67.0 to v3.69.0 upgrade of a config with no block for 16
opt-in handlers turned them off, four deny guards among them. It deployed and restarted, and only then listed them.

**Evidence**:

- **Already on main, unreleased:** N360 (owner ruling C6, batch M; its review round 1 is 30cf086e9) makes `scripts/upgrade.sh` run
  `check-effective-handlers --apply`. That writes `enabled: true` for each handler that would stop, which is the
  issue's option (a).
- **Still wrong:** that step runs in Layer 1 AFTER Layer 2 (`scripts/upgrade_version.sh`) has deployed and restarted
  the daemon. N360's own write-up says so ("the write happens after Layer 2's restart"), and `upgrade.sh` then prints
  "RESTART THE DAEMON". Until someone restarts, every session runs without the restored handlers, deny guards
  included.

**Remedy (coordinator ruling)**: perform the restore inside Layer 2, after the target venv exists and before the hooks
are deployed and the daemon is restarted, on both the already-at-target path and the full path. The daemon then starts
with the restored handlers on. Layer 1 keeps reporting what was restored, but no longer asks for a restart for it. An
older target without `--apply` keeps today's behaviour. Option (b), stopping the pre-deploy gate, is not taken: the
restore removes the loss the stop would have warned about.

**Fix**: merged as ac317fbb7 (branch commit 68f47c9c8). `scripts/upgrade_version.sh` gains
`run_effective_handler_restore`, called after `run_config_compatibility_check` and before deploy and restart on both
paths; it runs `check-effective-handlers --apply` with the target venv. Under a genuine Layer 1 it leaves its report in
the handoff directory as `restored-handlers`, which `scripts/upgrade.sh` merges into its summary. Layer 1 asks for a
restart only when its own call restored something. Exit 2 (an older target without `--apply`) and any failure leave the
upgrade running and Layer 1's own call as the fallback. 14 tests in
`tests/integration/test_upgrade_restores_handlers_before_restart.py` (12 red first). Release note 046. Range QA over the
merge: 40/40 passed.

**Status**: ✅ Fixed.

### N444 — the plan fact-check feed tells client projects to dispatch an agent the daemon never ships to them

**Source**: GitHub issue #96 (triaged 2026-10-12).

**Evidence**:

- **The instruction names it:** `plan_fact_check_feed` delivers "Dispatch the `plan-fact-checker` agent now on …". The
  name is the constant `FACT_CHECKER_AGENT` in `utils/plan_fact_check.py`, and nothing checks the agent exists.
- **Nothing ships it:** `SHIPPED_AGENTS` in `install/agent_assets.py` lists three agents (plan dedupe scout, opus
  security, docs QA), matching the three templates under `install/templates/agents/`. The only `plan-fact-checker`
  definition is this repository's own `.claude/agents/plan-fact-checker.md`. That file is not a template, carries no
  `hooks-daemon-` prefix, and is never deployed.
- **The reporter's comments:** an agent file created after the instruction arrived was not dispatchable in the session
  that created it. It resolved later, so the agent has to exist at session start.

**Already fixed, not in this entry**: the reporter's point that delivery records the plan as checked. Since N359
(6005b1bec), the checked content advances only in `confirm_dispatch`. The stale "never speaks" comment was the
handler description at v3.68.0, written into that project's own config. The current source does not carry it.

**Remedy (coordinator ruling)**:

- Ship a project-neutral `hooks-daemon-plan-fact-checker` agent template through `SHIPPED_AGENTS`. It is version- and
  md5-ledgered like the other three, and gated on `handlers.post_tool_use.plan_fact_check_feed.enabled`.
- `FACT_CHECKER_AGENT` names it, and dispatch confirmation keeps working for it.
- The delivered instruction says what to do when the agent type is not available in the session: deploy it with the
  `agents` CLI, and note that it becomes dispatchable only from a later session.

This repository's own `plan-fact-checker` is retired in favour of the deployed copy, and its references are updated.

**Status**: ✅ Fixed (merge 2240ef95e, branch heads f6fb96d0c and 41a669457; #96). Tests red first (4, plus an
import error). Range QA over the merge: 39/40. Its one red is `changed_tests` naming `init_config.py` and
`agent_assets.py` as unmapped (too-broad), which CI's full-suite fallback covers; 2725 passed, 0 failed. Release note
045\. The daemon restart's agent sync deployed `.claude/agents/hooks-daemon-plan-fact-checker.md` here. Developer
report: `subagent-reports/261012-dev-n444-sonnet.md`.

**Follow-up (open, small)**: in this session the new agent type became available as soon as the sync wrote the file,
without a new session. That contradicts the delivered instruction's "becomes dispatchable only from a later session".
The reporter on #96 saw the opposite. The wording should say it MAY not be dispatchable until a later session.

### N443 — upstream now documents `agent_id` as also identifying an in-process teammate, and escapes reminder tags in `additionalContext`

**Found**: by the N442 contract refresh (audit record `subagent-reports/261012-contract-refresh-n442-sonnet.md`).
Neither finding has been assessed against the daemon yet.

**Evidence**:

- **`agent_id`:** upstream now reads "Unique identifier for the subagent or in-process teammate the hook fires in". It
  no longer says in words that a main-thread call omits it. Handlers that read a present `agent_id` as "inside a
  subagent" will now also apply to an in-process teammate. The refresh named `subagent_cron_delete_blocker`,
  `subagent_full_qa_blocker`, `subagent_worktree_write_guard` and `cron_subagent_stop_enforcer`. In this session a
  teammate (dev-n441) was held by the worktree-write guard, which is the behaviour a delegated worker should get. The
  question is handler by handler: does each one want teammates included?
- **`additionalContext`:** upstream now escapes reminder-tag markup in `additionalContext` to `&lt;`. The closure
  fact-check (`subagent-reports/fact-check-n442-closure.md`) named `lint_on_edit`, `goal_injection` and
  `standing_authorisations` as carrying the tag. `fact-check-n444.md` refuted that: its search matched the hyphenated
  word in comments and prose, not tag markup, and no handler source carries the tag in angle brackets
  (`skill_scan/constants.py` is the only `src/` file that does). Whether any handler emits it into `additionalContext`
  is still unchecked.

**Status**: ⬜ Open. Assess both, then fix or dismiss each with reasoning.

### N442 — the upstream hooks doc changed again after the 2.1.296 contract refresh

**Source**: GitHub issue #95 (triaged 2026-10-12). The issue reports that v3.69.0 shipped a contract audited at
2.1.272, so every client on a newer Claude Code gets the `contract_staleness` advisory on every session.

**Evidence**:

- **Reported state fixed on main:** N375 refreshed `contracts/claude-code-hooks/META.json` to 2.1.296 in 4ebd40273
  (2026-10-11), after v3.69.0 was tagged (2026-10-08). v3.69.0's own `claude-code-versions.yaml` entry records that
  it shipped knowing the audit was at 2.1.272.
- **Stale again:** `hooks-daemon contract-status` on main reports `CHANGED`. The recorded doc is 266649 bytes,
  sha256 3a1f9445…, audited at v2.1.296; upstream is now 268811 bytes, sha256 31754d5a…. The next release would ship
  a contract one upstream change behind.

**Remedy**: run `docs/guides/HOOK-CONTRACT-REFRESH.md` from step 0 against the RAW text, in a worktree.

**Owner question (not ruled)**: should the release process refuse to tag while `contract-status` reports `CHANGED`?
Today Step 1c only records the gap, and v3.69.0 shipped with it. A gate would keep every release current, at the
cost of a refresh before every release.

**Status**: ✅ Fixed (merge e745dc3cf, branch head e950f4357; #95). `contract-status` reports unchanged
(268811 bytes, sha256 31754d5a…), still audited at 2.1.296, the installed Claude Code. `hook_contract` and
`input_contract` report 0 violations, and no allowlist entry was added. Range QA over the merge: 40/40. Release note
044\. The refresh's two findings with possible daemon impact are N443. The release-gate question stays with the owner.

### N441 — a normal upgrade never removes stale venvs, and the cleanup it would call is not safe on a shared checkout

**Source**: GitHub issue #94, the remainder after N434 (triaged 2026-10-12). The issue's headline false downgrade is
#84's defect, which N434 fixed.

**Evidence**:

- **Never reached:** `scripts/upgrade_version.sh` has one call to `eager_cleanup_stale_venvs` (Plan 00100 Task 3.9),
  on the slow path after the verified restart. A Layer 1 upgrade (`scripts/upgrade.sh`) checks the target out first,
  so it always takes the already-at-target branch. That branch starts at `if [ "$ROLLBACK_REF" = ...` and ends in
  `exit 0`. It removes only the pre-v3.7.0 `untracked/venv`. One install reported in #94 kept venvs from v3.8.2 to
  v3.38.0 across about ten upgrades.
- **Unsafe as written:** `eager_cleanup_stale_venvs` (`scripts/install/venv.sh`) removes every `venv` and `venv-*`
  except the current one, with no slug or `lock_hash` check. On a checkout shared between a host and a container,
  that is the other view's live venv (Plan 00313's slug rule exists to keep the views apart).
- **Docs:** `cmd_prune_venvs`'s docstring says the upgrade "leaves exactly one `venv-*/` survivor". That is false on
  the path every client upgrade takes.

**Remedy (coordinator ruling)**: remove a venv only on a positive finding that it is stale. That means it is not the
current venv, its `.daemon-metadata.json` `lock_hash` is readable and differs from the current source's, AND its
name carries this view's path slug or is a legacy un-slugged name. Another view's venv, a venv whose lock hash
matches, and one whose metadata cannot be read are all kept. The already-at-target branch then calls it after
`restart_daemon_verified`. Tests are written red first, including the Layer 1 shape (HEAD already at the target).

**Not in this entry**: `python_venv_fingerprint` hashes `sys.version`, build string included, so an OS update of
the system Python orphans the current venv's name. Plan 00100 owns the fingerprint ("Not revisiting the fingerprint
*content*"), so this is recorded in its journal.

**Status**: ✅ Fixed (merge 494909b5b, branch head 14122f0c5; #94). Tests red first (8). Range QA over the merge:
39/40. Its one red is `changed_tests` naming `paths.py` and `cli.py` as unmapped (too-broad), which CI's full-suite
fallback covers; 876 passed, 0 failed. Release note 043.

### N440 — plan QA ignores README table rows silently, and the unindexed finding never states the accepted row grammar

**Found**: GitHub #90 (approved author, daemon 3.68.0). A client README index written as markdown table rows had every
plan reported "has no README index row" at block severity, which blocks the commit, with nothing saying what format is
read.

**On main (1fd6c3f84)**: confirmed by reading. `_LINKED_ROW_RE` (`plan_qa/readme_index.py:61`) and `_BOLD_ROW_RE`
(line 66) both require a line starting `- `, so a `| ... |` row is never a row. `_UNINDEXED_REMEDIATION`
(`plan_qa/checks/row_folder_bijection.py:31`) says only "Add an index row linking to this plan in the appropriate README
section."

**Remedy (coordinator ruling, triage on #90)**: (1) the remediation states both accepted forms, the linked row
`- [NNNNN: Title](NNNNN-name/PLAN.md) - status` and the bold row `- **NNNNN** - status`, under a `##` heading; (2) when
the README holds a table row that links to the folder, the finding says that row was found and table rows are not read.
Tests come red first.

**Open question, not ruled**: whether plan QA should READ table rows as index rows. That changes the index format every
plan-QA check shares, so it belongs to Plan 00144 (Plan QA, dormant, the superset the dedupe scout named) and is
recorded in its journal.

**Status**: ✅ Fixed (merge ac50fc353, branch head acabc5f97; #90). The unindexed remediation states both accepted forms
under a `##` section. When the README names the plan in a markdown table row (`ReadmeIndex.table_numbers`, used only for
the message), the remediation says table rows are not read. Table rows still never satisfy the check, and the level is
unchanged. `docs/guides/HANDLER_REFERENCE.md`, the only guide under `docs/` naming `row-folder-bijection` (release notes and plans
also name it), states the row forms. Range
QA over the merge: 40/40 (3380 passed).

### N439 — the Effort Source check claims modelSettings provides per-model levels without reading modelSettings

**Found**: in triage of GitHub #87 (approved author, daemon 3.68.0). #87 is mainly a feature proposal, filed as
Plan 00513 and awaiting owner decisions. This entry is the part of it that is a verifiable defect.

**On main (7e3081c11)**: `_check_effort_source` in
`src/claude_code_hooks_daemon/handlers/session_start/optimal_config_checker.py` looks only for PINS
(`CLAUDE_CODE_EFFORT_LEVEL`, or a top-level `effortLevel` in the project or local settings file). With none, it
returns `passed` with `current: "per-model levels come from settings.json modelSettings"` (line 250). It never reads
`modelSettings`, so with no entries anywhere that text is false. Every model then takes a top-level `effortLevel` if one
applies (the user file's is not a pin to this check), and otherwise runs at its own default effort.

**Remedy**: the OK text reports what is actually there. With entries, it names the model IDs that have a level. With
none, it says no model has a `modelSettings` level, and names the top-level `effortLevel` that applies instead, or says
each model runs at its own default when there is none. The verdict stays `passed`, because no pin is
present and the check's job is pins. Presence-only, never recommending a level. Coordinator ruling (triage on #87).

**Status**: ✅ Fixed (merge 98a0b80cc, branch head d108d68b5; #87, whose feature half stays with Plan 00513). The OK text names
the `modelSettings` model IDs that carry an `effortLevel`, with their file. A user-file top-level `effortLevel` is named
with its documented reach: Opus 5, Fable 5.1 and earlier, while Opus 5.5 and later run at their own default (vendored
`settings-reference.md` and `model-config.md`). Otherwise each model runs at its own default. Review took 3 rounds. Round 1
carried a coordinator error ("applies to every model"), which a fact-check against the vendored docs caught and round 2
corrected. Range QA over the merge: 39/40. Its one red is `optimal_config_checker.py` unmapped (too-broad); 1910 passed,
0 failed.

### N438 — issue_filing_gate reads gh flags from raw text, so a quoted --title can refuse a valid report or switch the gate off

**Found**: GitHub #86 (approved author, daemon 3.68.0). A `-F` inside a quoted `--title` was taken as gh's body-file flag,
and a valid generated report was refused (R-UPSTREAM-ISSUE-UNVERIFIED-BODY, "the body is being piped in on stdin").

**On main (5268f2ab3)**: confirmed. `_BODY_FILE` (`issue_filing_gate.py:105`) is used with `finditer` over the raw
segment, and yields `-` then `r.md` for `--title 'git merge -F - reads stdin' --body-file r.md`. Triage found the same
defect in the other direction. `_REPO_FLAG` (line 93) uses `.search()`, so for
`gh issue create --title 'see -R someone/else' --repo <this tracker> --body-file r.md` it picks `someone/else'`, and
`_filing_segments` returns `[]`: the gate stands down for a real upstream filing. With a plain title the same command
is judged. That direction fails open on a public tracker.

**Remedy**: read gh's flags from the segment's shell words, not from regexes over raw text. Tests come red first for
both directions and both flag orders. Coordinator ruling (triage on #86). Plan 00264 (comment size cap, Not Started)
gates `gh` comment bodies and will need the same body-flag reading, so if it is built it should reuse this parser.

**Status**: ✅ Fixed (merge a81153d5c, branch head 4316615a7; #86). Flags are read from shell words
(`iter_shell_words`/`resolve_shell_word`). Any `--repo` value naming the tracker engages the gate, because gh honours the
last of a repeated flag. An unparseable segment keeps the raw-text read for repo and body-file and never takes the
`--web` exemption. Review took 3 rounds: round 1 found the first-value repo pick and the `--web` fallback, both fail-open.
Range QA over the merge: 40/40 (1993 passed). On merged main, the decoy `-R` title and the repeated `--repo` are both
judged, and the `-F` title yields only the real body file.

### N437 — `git merge` is not a heredoc data receiver, so an apostrophe in its heredoc body draws a "report it" advisory

**Found**: GitHub #85 (approved author, daemon 3.68.0). The report said project_containment DENIED
`git merge --no-ff -q topic -F - <<'EOF'` with `it's a merge` in the body (R-PROJECT-CONTAINMENT-EVALUATION-ERROR).

**On main (931dc859f)**: the deny no longer reproduces. `hooks-daemon probe` on the reporter's JSON gives
`decision: allow`, because an evaluation error now allows (B5). The guard still prints "could NOT fully judge this call
... the daemon's tokeniser is at fault: report it". The same body on `git commit -q -F -` is read as data, and
without the apostrophe the merge probe is clean.

**Why**: `_GIT_DATA_SUBCOMMANDS` in `src/claude_code_hooks_daemon/utils/shell_segmentation.py` (line 443) lacks `merge`,
although `_MESSAGE_TAKING_SUBCOMMANDS` has it. So the body is tokenised as shell, and the apostrophe ends the read.
`merge` is a builtin, which a `!` alias cannot shadow, and it never runs its stdin, so the body is data.

**Correction to the report's premise**: on git 2.39.5 (this container), `git merge ... -F -` exits 129 with
`could not read file '-'`, because `merge -F` takes a path. The reported command fails at git whatever the guard says.
The guard fix stands either way.

**Remedy**: add `merge` to `_GIT_DATA_SUBCOMMANDS`, with tests written red first. Coordinator ruling (triage on #85).
`_GIT_MESSAGE_SUBCOMMANDS` is left unchanged: it decides which `-F -` bodies the secret-path guard may blank as text,
and `git merge -F -` does not read stdin here.

**Status**: ✅ Fixed (merge e10dc32af, branch head 637661e81; #85). Range QA over the merge: 39/40. Its one red is
`shell_segmentation.py` unmapped (too-broad), which CI's full-suite fallback covers; 2673 passed, 0 failed. The reporter's
probe on the restarted daemon gives `decision: allow` with no could-not-judge advisory.

### N436 — the supervisor counts Ctrl+O as typed content, so a human who opens the compact summary blocks the post-compact resume

**Found**: by the owner on 2026-10-12. After the supervisor's 09:52:00 `/compact`, no resume line was injected, and the owner
typed `continue` by hand. `untracked/supervise/decision.log` shows the compaction was detected. From the first idle tick
(09:53:14) to the log's last line before the owner's message (09:54:14), the supervisor repeatedly logged `injection deferred: input box not empty (compaction detected but session busy -> awaiting idle to resume)`, with gaps at 09:53:16 to 09:53:22 and 09:54:00 to 09:54:12. The log records no human input, so the time of the owner's message is not on disk.

**Why**: `HumanInputLine._consume_ground` in `.claude/ccy/claude-supervise.py` appends any byte that is not in one of its named
sets (`_LINE_CLEAR_BYTES`, `_LINE_BACKSPACE_BYTES`, `_LINE_WORD_DELETE_BYTES`, `_LINE_KILL_TO_END_BYTES`, ESC) to the box
buffer. Ctrl+O (0x0F) is in none of them, so it counts as content. Claude Code prints `Compacted (ctrl+o to see full summary)` straight
after a compact (seen in this session's 09:52 compact output), so pressing that key is the natural thing to do, and it leaves the model non-empty until Enter, Ctrl-U or
Ctrl-C. Other view-toggle keys behave the same way, Ctrl+T (todo list) among them. Which key the owner actually pressed
this time is not recorded, because the supervisor logs no keystrokes. The owner may simply have started typing at
09:53:14. The defect stands either way: a single Ctrl+O suppresses every gated injection.

**Remedy**: a named set of control bytes that change the view or move the cursor without adding box content, consumed as
non-content. Unrecognised control bytes stay conservative (counted), as the class docstring requires. Tests come red first in
`tests/unit/supervise/test_input_line_guard.py`.

**Status**: ✅ Fixed (merge 78c24fb62, branch head 9c482c111). Ctrl+O and Ctrl+T are consumed as no-ops; Ctrl+V and Ctrl+R
stay content. Range QA over the merge: 39/40. Its one red is `changed_tests` naming `claude-supervise.py` as unmapped
(too-broad); `tests/unit/supervise/` on merged main gave 1333 passed, 1 skipped. The live `--worker` respawned at 10:12:51,
two seconds after the merge, so the fix is running.

### N435 — the report-path verifier resolves a worktree agent's relative report path against the main checkout

**Found**: by the coordinator on 2026-10-12. dev-83 (issue #83) committed its report inside its worktree, then
quoted the path as plan-relative in its final message. `subagent_report_path_verifier` reported the file missing,
because it looked for it under `/workspace`, and the agent's brief forbade writing a copy there.

**Why**: the verifier joins a relative claim onto the event's `cwd` when that `cwd` is inside the project root, and
otherwise onto the root. The coordinator's briefs tell worktree agents to use absolute paths and never `cd`, so their
`cwd` stays at the main checkout. A worktree-relative claim then resolves against the wrong checkout.

**Candidate remedies**:

1. Coordinator briefs ask for the report path to be quoted ABSOLUTE in the final message. This costs nothing and
   takes effect at once.
2. The verifier also tries the claim under the dispatch's worktree when the work queue (or the agent's isolation
   record) names one. A claim that exists in the agent's own worktree counts as written.

**Prior art**: 00466 N64 is the same symptom. The cwd-then-root resolution came in with Plan 00446 (10b6d6f77). 00466's
STATUS-2026-10.md cites 31ffeaabf, but that commit only renames the field to `HookInputField.CWD`. Its fix resolves a relative claim against the event's
`cwd` and then the project root, which covers an agent that `cd`s into its worktree. N435 is the residual case that
fix cannot see: an agent that never `cd`s, so its `cwd` is the main checkout. This is not a regression of N64.

**Status**: ⬜ Open (remedy 1 applied to future briefs).

### N434 — the venv resolvers' scan fallback picks the lexically-first venv, so the upgrade detector reports a false downgrade

**Source**: GitHub issue #84 (triaged 2026-10-12).

**Evidence**:

- **Python resolver:** `daemon/paths.py` `resolve_existing_venv_python` tries the venv keyed by the current
  interpreter's fingerprint, then returns the first slug-eligible `venv-*` with an executable `bin/python`, in
  sorted order.
- **When it goes wrong:** after an interpreter patch update moves the fingerprint, a legacy un-slugged
  `venv-py311-…` sorts first and is always eligible. `daemon_upgrade_detector` then reads that venv's stale
  `.daemon-metadata.json` and reports "installed v3.18.3" on every turn.
- **Bash resolver:** `scripts/lib/resolve_venv.sh` (`_rv_pick_python`) differs. It has no fingerprint step and no
  slug check, and it takes the first `venv-*/bin/python` (then `python3`) that is executable and passes its run
  probe. That picks only the interpreter which then runs `paths.py resolve-venv`, not the final venv. A legacy venv
  that sorts first can still supply that interpreter, which fits the report's gate step running under it
  (fact-check `subagent-reports/fact-check-n434.md`).
- **The rule that works:** `resolve_existing_venv_python_with_diagnostics` already takes the venv whose metadata
  `lock_hash` matches the current source.

**Remedy (coordinator ruling)**: both scan fallbacks prefer a slug-eligible venv whose metadata `lock_hash` matches
the current source. Other eligible candidates come next, and the legacy un-slugged directories come last.

- **No new subprocess:** the Python resolver runs on every turn, so it uses stdlib hashing and a JSON read only.
- **Parity:** a test pins that the Python and bash resolvers pick the same venv for the issue's layout.
- **Tracking:** the fix is tracked here, not in Plan 00100. That plan's goal is to remove the scan fallback; its
  residue awaits scheduling, and this stopgap would go when the scan does. A pointer is in 00100's journal.

**Status**: ✅ Fixed (merge 9c0bbf7d6, branch head 173e91bde; #84). Range QA over the merge: 39/40. Its one red is
`changed_tests` naming `paths.py` and `resolve_venv.sh` as unmapped (too-broad), which CI's full-suite fallback covers;
520 passed, 0 failed.

### N433 — a quiet plan journal turns main CI red, and the coordinator had been reading it as an expected red

**Found**: by the coordinator on 2026-10-12, reading main run 38218883524 (20f309048). Its full-suite fallback
passed cleanly (47991 passed), but the job failed at "Targeted QA (code tier)". The only finding was plan QA's
`journal-freshness` advisory on plans 00495, 00471 and 00472.

**Why**: `scripts/qa/run_corpus_qa.py` fails on ANY finding, at either severity. That is deliberate: its docstring
says a finding left standing is a decision. The coordinator had read the advisory as an expected local red for
several merges, together with the `too-broad` unmapped files. It is not expected: it reaches CI and fails main once
any active plan's journal goes quiet.

**Fix applied**: a truthful status entry in each quiet plan's journal (`mkplan.bash --journal`). `plan-qa --sweep`
now reports 0 findings.

**Candidate remedies**:

1. Tell the range QA reader to treat any plan_qa finding as a red to fix before merging, never as background. The
   `too-broad` unmapped files are different: CI's full-suite fallback covers them.
2. Have the failsafe or the issue loop journal a one-line status check for an active plan that nothing is moving,
   before the freshness window closes.

**Status**: 🔄 Fixed for now (journals updated); the remedies are open.

### N432 — the conflict-marker gate greps the whole tree, so a clean commit times out on a large repository under load

**Source**: GitHub issue #83 (triaged 2026-10-12). The successor to N346, which made the timeout a distinct, honest
deny but left both the bound and the scan size unchanged.

**Evidence**: `_candidate_lines` in `conflict_marker_commit_gate.py` runs two `git grep` passes (`-I`, then
`--text -l`) over the WHOLE recorded tree, each under `run_git`'s default `Timeout.GIT_CONTEXT` (5 s). Only
afterwards does `_findings` drop every path the commit does not record. The reporter's repository has about 5,800
tracked files; at a load average near 25 on 8 cores each pass took 4 to 7 s, and four attempts at the same clean
commit were denied as `R-CONFLICT-MARKER-SCAN-TIMED-OUT`.

**Remedy (coordinator ruling)**: pass the recorded paths, which `_findings` already computes, to both `git grep`
passes as literal pathspecs, chunked like the existing `check-attr` call. It finds the same markers, at a cost that
follows the commit's size, not the repository's. A scan that still times out keeps failing closed under its own rule;
that policy is out of scope here.

**Status**: ✅ Fixed (merge 9ef4d5055, branch head 0f846534d). Both `git grep` passes run as
`git --literal-pathspecs grep … -- <recorded paths>` in chunks of `_ATTR_CHUNK` (256). The post-grep
`path not in recorded` filter is gone, because the grep can no longer return an unrecorded path. Eight new test
cases (six functions, one parametrised over three names) were written first; three failed on the old source.
The merge message and the #83 closing comment said nine (fact-check `subagent-reports/fact-check-n432-fixed.md`). Range QA: 2765 passed, 0 unmapped. #83 is closed.

### N431 — the docs-or-code-tier CI job runs its full-suite fallback against a daemon that has already idled out

**Found**: by the coordinator on 2026-10-12, reading main run 38210220837 (2950df451). The job "QA (docs or code
tier)" ended with 1 failed and 13 errors in its "Full suite fallback" step:

- **10 errors are release-gate refusals.** `test_playbook_harness.py`, `test_stop_hook_hard_block.py` and
  `test_tool_use_error_recovery.py` escalate a skip to an error under `HOOKS_DAEMON_RELEASE_GATE`, and they skipped
  with "Daemon not running".
- **1 error is a doc-write jail refusal** at the teardown of
  `test_forwarder_answers_when_stdin_is_a_socket[pre-tool-use-…]`: something wrote the checkout's `CLAUDE.md`.
  Probably a daemon the forwarder started itself, because none was running; that is not verified.
- **2 errors are `IndexError: pop from empty list`** at the teardown of two `tests/unit/supervise/test_supervisor.py`
  forward-io tests. The fake `os.read` ran out of scripted reads, which suggests a reader thread still running after
  the test. Not seen in the matrix jobs.
- **1 failure is a timing bound**: `test_subagent_full_qa_blocker.py::…test_many_edits_each_run_are_judged_quickly`
  measured 1.53s against `scaled_cpu_seconds(1.5)`.

**Why (the release-gate errors)**: the job's log shows the daemon started at 06:31:52. The static gates and
`llm_qa.py changed` then ran, and the fallback step began at 06:54:53. The daemon shuts itself down once
`daemon.idle_timeout_seconds` (600 in this repository's config) passes without a hook call. The matrix jobs start the
daemon directly before their tests, so they do not hit this.

**Fix applied (release-gate errors)**: `scripts/ci/full_suite_if_unmapped.bash` restarts the daemon and checks its
status immediately before `pytest tests/`.

**Still open**: the supervisor teardown errors and the timing bound, if either recurs on a run that had a live daemon.
Also whether the jail refusal goes away once the daemon is up.

**Status**: 🔄 Fix applied for the idle-out; CI to confirm, and the two other symptoms to watch.

### N430 — the conflict-marker commit gate denies a commit into a repository the same command creates

**Found**: by the coordinator on 2026-10-12, building a throwaway repository to reproduce issue #82. One Bash call ran
`git init <dir>`, staged a file and then `git -C <dir> commit`. `conflict_marker_commit_gate` denied it, first with
"the directory `$R` needs an expansion" (a variable path), and then with the path written out: "`<dir>` is not a directory
inside a repository". At judgement time the repository did not exist yet, because the `git init` earlier in the same
command had not run. Running the commit as its own call, after the init, was allowed.

**Why**: the gate cannot scan a repository that is not there, and it treats "not checked" as a denial
(R-CONFLICT-MARKER-COMMIT). That is a denial without a positive finding, which the B5 rule does not allow, although
the cost is one split call.

**Candidate remedies**:

1. Allow, with an advisory, when the `-C` directory does not exist yet AND an earlier `git init` of that directory
   in the same command creates it. A fresh `init` has no history, so no merge can have left markers behind. A
   `git clone` or a copy creates a repository that can have history, so it does not qualify (fact-check
   `subagent-reports/fact-check-n430.md`).
2. Name the split in the deny reason: "if an earlier step of this command creates the repository, run the commit as
   its own call".

**Status**: ⬜ Open.

### N429 — targeted QA never runs the example-config completeness tests for a new handler

**Found**: by the coordinator on 2026-10-12. Main CI run 38204671323 (Python 3.13) failed 2 tests after the Plan
00508 merge (a948217b4): `tests/integration/test_example_config.py::test_example_config_includes_all_library_handlers`
and `tests/unit/install/test_reference_config_completeness.py::test_every_registered_handler_is_listed_for_its_event`.
The new handler `operator_signal_notice` was in `init_config.py` and `.claude/hooks-daemon.yaml`, but not in
`.claude/hooks-daemon.yaml.example`. The range QA for 00508 passed with 7554 tests, because `changed_tests` maps
neither a new handler module nor `constants/handlers.py` (reported `[too-broad]`) to those two tests. The developer
brief named the template-consistency tests, but not these two.

**Fix applied** (69a9ab2f5): the entry was added to the example config.

**Candidate remedies**:

1. Map `src/claude_code_hooks_daemon/handlers/**` additions and `constants/handlers.py` to the two completeness tests
   in `scripts/qa/changed_tests_map.yaml`. They are cheap.
2. Name `.claude/hooks-daemon.yaml.example` in the steps a new handler must complete. HANDLER_DEVELOPMENT.md's
   checklist names none of the config files, and the dogfood steps are in `CLAUDE/CodeLifecycle/Features.md`
   (fact-check `subagent-reports/fact-check-n428-n429.md`).

**Status**: 🔄 Fix applied; the remedy is open.

### N428 — the Python 3.11 CI job hangs at the same point every run until its 150-minute timeout

**Found**: by the coordinator on 2026-10-12, waiting for CI to confirm #69. Two consecutive main runs had their
`QA (Python3.11)` job cancelled at the job's `timeout-minutes: 150`:

- 38181126409: last output 23:30:31, cancelled 01:09:31;
- 38190780905: last output 01:52:27, cancelled 03:39:59.

Both logs stop at the same place, at 59%, right after the final line of
`tests/unit/handlers/test_destructive_git.py`, whose 137 tests are all printed. The same runs' Python 3.12 and
3.13 jobs passed (about 98 and 80 minutes). GitHub shows only completed lines, so the stalled test is most
likely in the next file, `tests/unit/handlers/test_eviction_sites.py` (the concurrency tests behind
`BoundedFifoMap`), whose output line never finished. Run alone locally on Python 3.11, it passes: 28 tests in
17 s.

**Why it matters**: main CI never goes green on Python 3.11, so a fix that waits on CI (#69) cannot be
confirmed. Each run also holds a runner for 2.5 hours.

**Candidate remedies**:

1. Reproduce under CI conditions: Python 3.11, the full suite order up to that file, a 2-core runner and
   coverage on. Find the deadlock and fix the test or the code under test.
2. Give the suite a per-test timeout, so a hang fails one named test in seconds instead of eating the job.

**Cause** (reproduced, not inferred): the stalled test was the third in `test_eviction_sites.py`
(`TestFlaggableWorkAdvisorKeys::test_concurrent_recording_never_raises`), and the hang is in the test helper,
not in `BoundedFifoMap` or any handler. `tests/thread_contention.py::hammer` started 32 threads back to back at a
1e-9 switch interval, each waiting on a `Barrier(32)`. Under coverage (pytest-cov installs a trace function on every
new thread) Python 3.11 raises `RuntimeError: Cannot install a trace function while another trace function is being installed` from `Thread._bootstrap_inner` when two new threads call `sys.settrace` at once. That exception
escapes outside `Thread.run`, so the worker dies before its first line, never reaches the barrier, and the other
workers (non-daemon, no timeout) wait for it for ever while the main thread sits in `join()`. It needs coverage,
Python 3.11 and a CPU shortage so that threads really interleave: it reproduced with `taskset -c 0,1` and
`--cov=src` (5 of 6 runs of the whole file, about half of runs of the single test) and never without `--cov`,
nor on one CPU. The faulthandler dump showed 31 of 32 workers parked in `Barrier.wait`; a spy on
`Thread._bootstrap_inner` printed the `RuntimeError` for the missing one. Python 3.12 and 3.13 passed because
their `settrace` has no such check.

**Fix**: `hammer` now starts the workers one at a time, each confirmed running before the next is created, at the
default interval, parks them on a `Barrier(workers + 1)`, and only then drops the interval to its floor and
releases them from the main thread. No two threads are ever inside `settrace` together. Every wait is bounded by
`_ARRIVAL_TIMEOUT`; a worker that never starts fails the call with its number (`worker N never started running`)
and the parked ones are released, so a recurrence fails one named test instead of the job. Regression tests are in
`tests/unit/test_thread_contention.py` (serial start at the default interval, fail-fast on a stillborn worker,
release of parked workers). The same unsafe shape (interval lowered before the threads exist, full barrier) was in
`test_session_advice_counter.py` and `test_config_cache.py`; both now use `hammer`. Per-test timeouts were not
added: `pytest-timeout` is not a dependency and the cause is fixed at the source.

**Status**: ✅ Fixed (merge 04e157643, plus 422912ebb) and confirmed on CI. Main run 38204671323 (422912ebb): the
Python 3.11 job completed in 96 minutes, not at the 150-minute timeout, with 47959 passed. Its only 2 failures were
N429's example-config tests, as on 3.12 and 3.13.

### N427 — the provision sync tests leave stub daemon processes running after they finish

**Found**: by the coordinator on 2026-10-12, in the `pgrep -af '[p]ytest'` check before a daemon restart, after
the Plan 00477 Task 5.2a merge (57295f89c). No pytest process was running. Eight processes from the
`tests/integration/test_provision_sh.py` sync cases were still alive, each
`<worktree venv>/bin/python -c 'import time; time.sleep(60)' -m claude_code_hooks_daemon.daemon.cli --project-root /tmp/pytest-of-root/…/project start`.
That is the stub "daemon" from `tests/venv_bootstrap_sandbox.py`, which the merge taught to treat `restart`
like `start`. They expire on their own after 60 s, but they outlive their test and its `tmp_path`.
The mechanism was confirmed by fact-check (`subagent-reports/fact-check-n427.md`): the sandbox `cleanup()`
terminates only the one pid in the PID file, and a `restart` overwrites that file, so the stand-in from
the first `start` is orphaned.

**Why it matters**: these processes match `pgrep -f pytest` through their `pytest-of-root` path, so the
"no test run in progress" check before a daemon restart reads a live run for up to a minute after the suite
ends. A run that loops these tests can also accumulate them.

**Candidate remedies**:

1. Have the stub's `restart` terminate the pid already in the PID file before it writes its own, as a real
   restart would. Or have the stub record each pid it spawns, and have a fixture finaliser reap them.
2. Make the stub exit at once instead of sleeping, if no assertion needs it alive.

**Status**: ⬜ Open.

### N426 — a test pins `init.sh` suppressions by line number, and targeted QA never runs it for an `init.sh` change

**Found**: by the coordinator on 2026-10-11, while checking CI before closing #69. Run 38170565811 on
9de5ed59a failed 3 tests on Python 3.12 and 3.13 (47714 passed). The failures were the `init.sh` rows of
`TestTheBlockAboveMustBeAboutTheSuppression.test_the_genuine_reason_above_in_this_tree_still_passes`
in `tests/unit/qa/test_check_inline_suppressions.py`. `GENUINE_REASON_ABOVE` names each suppression by
`(path, line)`. Plan 00488 added lines above the three `init.sh` suppressions in two steps. Its Phases 1-2
commit 4b54675ed (merged in 2790de8eb) moved them from 1215/2566/2676 to 1222/2573/2683, which is what
CI on 9de5ed59a saw. Its Phase 3 commits, after 9de5ed59a, moved them again to 1228/2653/2763. The range
QA for 00488 passed, because `changed_tests` does not map `init.sh` to this test. A fact-check
(`subagent-reports/fact-check-n426.md`) refuted this as attributed to commits outside 00488. The
coordinator checked: 4b54675ed is an ancestor of the 00488 merge 2790de8eb, so the attribution stands,
and the two-step detail was added.

**Fix applied** (0a8be8afe): the three line numbers were updated. This is a stopgap: the next `init.sh`
edit above those lines breaks the test again.

**Candidate remedies**:

1. Name each row by its directive and a neighbouring anchor rather than a line number, and resolve the
   line at test time.
2. Map the files `GENUINE_REASON_ABOVE` names to this test in `changed_tests_map.yaml`.

**Remedies applied** (merge 6b300656d; report `subagent-reports/261011-n426-anchor-sonnet.md`; coordinator review):

1. Each `GENUINE_REASON_ABOVE` row is `(path, directive comment, occurrence)` and resolves to its line at test time. A missing occurrence fails with an assertion naming the table.
2. `changed_tests_map.yaml` maps each of the six files the table names to this test. A test fails if a future row names an unmapped file.

**Status**: ✅ Fixed (6b300656d).

### N425 — main CI red after the batch AL merge

**Found**: by the coordinator on 2026-10-11, while checking CI before closing #69. Run 38153660205 on
merge 13f0b895c failed QA on Python 3.11, 3.12 and 3.13: 5 failed, 48097 passed, 1 error. The local
targeted run of the same change had passed.

- The docker-before-image case fails for `/usr/bin/docker run -e A=1 img cmd` (N419), on the runner only.
- Three `test_subagent_full_qa_blocker.py` timing tests exceed their bounds on the runner.
- `test_no_elapsed_time_is_compared_to_a_bare_number` flags a bare wall-clock bound.
- At the teardown of `test_an_interrupted_run_keeps_the_steps_that_finished`, the conftest guard reports
  that `CLAUDE.md` was rewritten, and the pid file changed during the test. The `CLAUDE.md` rewrite
  matches N280; the pid-file change does not, because N280's pid file was unchanged. It ran before batch AN's jail reached main.

**Causes and fixes** (merge 939ff0d97; report `subagent-reports/261011-ci-al-fix-sonnet.md`; review APPROVE):

1. **Docker case.** An absolute-path program is also tried as a script file, and a file over the 16 MiB
   read budget was judged UNSEEN. The runner's real `/usr/bin/docker` is that large. An over-budget file
   with a NUL byte in its head is now a binary, the same verdict a small file already got. Over-budget
   text stays UNSEEN, so `unseen_policy` decides (advisory by default, denied under `deny`). The tests no longer depend on what the host has installed.
2. **Timing bounds.** The code did not get slower. CI runs under coverage tracing, which made the same
   work 3–4x slower locally and 6–7x slower on the runner (1.7–2.2 s against about 0.3 s), within the
   tracing factor of 8. `scaled_cpu_seconds` adds a tracing factor when `sys.gettrace()` is set.
3. **Bare bounds.** Three bare 1.5 s bounds from batch AL now use `scaled_cpu_seconds`.
4. **Teardown error.** `test_llm_qa_resume.py` stubbed `run_tool` but not `ensure_live_daemon`, so on a
   host with no daemon running, `smoke_test` started a real one. That daemon rewrote `CLAUDE.md` and the
   pid file. An autouse stub now prevents it. It is a candidate for N280's writer, not a confirmed one
   (see N280).

Non-blocking review follow-ups:

- A separate "binary" readable state, instead of returning the head as TEXT.
- A cap on the combined load × tracing factor.

**Status**: ✅ Fixed (merge 939ff0d97); 🔄 CI on main to confirm, then #69 closes.

### N424 — the LSP symbol-lookup guard denies a grep over a CLI's piped output

**Found**: by the coordinator on 2026-10-11. After a daemon restart,
`bin/hooks-daemon handlers 2>&1 | grep -c upgrade_approval` was denied with
R-LSP-SYMBOL-LOOKUP ("pattern 'upgrade_approval' looks like a symbol search").
The grep reads a command's output on stdin, not source files, so no language
server could answer it. An LSP lookup is only an alternative when the grep searches
files. The same shape had been denied earlier in the session for a grep
over a scripts directory, which is at least a file search.

**Candidate remedy**: the handler stands down when the grep has no file or
directory operand and reads from a pipe. This follows B5: a guard denies only
on a positive finding, and a pipe is not one.

**Status**: ⬜ Open.

### N423 — an unrequested `/goal clear`: the designed retraction, plus a latent plan-root bug

**Origin**: owner report, 2026-10-11. A `/goal clear` the owner did not type appeared in the session.

**Evidence**: the supervisor's `untracked/supervise/decision.log` records `would-goal-clear: goal clear trigger -> would inject /goal clear; injected '/goal clear'` at 15:02:59 UTC. The goal ledger retired Plan 00500 (`terminal-status`) at 15:02:57, owned
by this session. The `/goal` named five plans (00470, 00474, 00479, 00484, 00500).

**Cause** (batch AO, confirmed): the retraction was the designed behaviour. At 12:59 UTC, commit a17535d43 set all
five plans to `Blocked`. The goal ledger counts only `In Progress` plans as live (`utils/goal_ledger.py`,
`_STATE_IN_PROGRESS`). So when 00500 retired, no live plan remained, and the daemon retracted the goal through a
`.goal-clear` trigger, which the supervisor typed as `/goal clear`. The coordinator's call is that this is correct: the
goal's own condition was "until each is complete or totally blocked", which had been met, so the retraction stands.

My first diagnosis, written into this entry before batch AO, was wrong. It blamed `plan_md_path.parent.parent`
reading `Completed/` as the plan root. That bug is real in the code, but it is unreachable through `handle()`:
`matched_plan_write_or_edit` skips any path under `/Completed/`. Batch AO fixed it anyway, as a latent defect, with
`plan_root_for`/`archive_dirs_for` in `utils/plan_trigger.py`.

**Related**: the owner also asked how to tell a supervisor `/goal clear` from a human one (GitHub Issue #106), because only a human clear
should turn automated goals off. Today the supervisor's clear is the bare literal `/goal clear`, with nothing marking it as
the supervisor's.

**Status**: ✅ Closed. The incident was the designed retraction. The latent plan-root bug was fixed in batch AO (merge c777978d4). Telling a supervisor
`/goal clear` from a human one is GitHub Issue #106.

### N422 — main is red: two `tests/unit/config` invariants fail on main

**Origin**: found while checking batch AM's QA, 2026-10-11. Both tests also fail on main at 582115bfb, so the
batch did not cause them.

**Evidence**: running `tests/unit/config/test_handler_options_accessor.py` and
`tests/unit/config/test_scope_requires_agent_id_event.py` on main gives 2 failed, 44 passed:

- `test_no_source_file_reads_handler_options_by_hand` names `install/effective_handlers.py:225`, which reads handler
  options by hand rather than through `config.models.handler_options`. That file was last changed by batch M
  (7029aca44, review 30cf086e9).
- `test_every_contract_declaring_agent_id_is_in_the_set`: the shipped contracts for `TeammateIdle`, `TaskCreated` and
  `TaskCompleted` declare `agent_id`, but `AGENT_ID_EVENTS` (`constants/events.py`) does not list them.

**Status**: ✅ Fixed (batch AO, merge c777978d4). `effective_handlers.py` reads through `handler_options`.
`AGENT_ID_EVENTS` lives in `core/handler_scope.py`, not `constants/events.py`. It now lists the three events, whose
contracts do declare `agent_id`. The default scope is still `ALL`, so no existing verdict changes. Both invariants pass.

### N421 — the upgrade-approval guard denies a plain pytest run that sets `PYTHONPATH`

**Origin**: coordinator, 2026-10-11.

**Evidence**: R-UPGRADE-APPROVAL-ENV-BYPASS denied this command, in which nothing runs an upgrade:
`W=<worktree>; PYTHONPATH=$W/src $(ls -d $W/untracked/venv-*/bin/python) -m pytest $W/tests/... -c $W/pyproject.toml --rootdir $W`.
The same shape with a literal interpreter path ran unblocked. So the trigger looks like the command-substituted
program word with a `PYTHON*` assignment: the guard appears to treat a program it cannot read as possibly the
upgrade. That breaks owner ruling B5, under which a guard denies only on a positive finding.

**Status**: ✅ Fixed (batch AO, merge c777978d4).

- **Cause:** shlex split the `$(...)` program, and the unreadable remainder counted as the upgrade because `PYTHONPATH`
  steers.
- **Fix:** a leading `$(...)` or backtick program word is rejoined. Its inner command is checked for the upgrade, then
  it is judged like a `$PY` program, by its `-m` module.
- **Tests:** 5 allowed shapes and 13 still-denied shapes.
- **Review:** the batch AO round-1 code review, whose reply was auto-saved under the gitignored
  `untracked/agent-reports/auto/` and is not tracked, probed about 50 shapes and found no new bypass. `-m <any module>` and `-c` match the existing `$PY`
  design, which is a hostile-only note under the threat model.
- **Release note:** 021.

### N420 — ARCHITECTURE.md and README disagree on whether the hook layer fails open

**Origin**: the fact-check of the 00484 conformance declaration
(`subagent-reports/261011-fact-check-sheet-b-apply-sonnet.md`).

**Evidence**: `CLAUDE/ARCHITECTURE.md` (about line 790) said "the hook layer fails open when the daemon does not
answer". The README's new conformance declaration says the hook layer "does not fail open in general", which the
fact-checker matched to `.claude/init.sh`. `CLAUDE/Security/FailOpenBoundaries.md` is the canonical page. Not yet
checked: which states really fail open, and so which sentence is stale.

**Status**: ✅ Fixed. Both docs were partly wrong, and a second fact-check
(`subagent-reports/261011-fact-check-n420-n423-sonnet.md`) corrected my first fix. What `.claude/init.sh` really does:

- **Installed project, daemon unreachable:** PreToolUse denies everything except the recovery command, and
  Stop/SubagentStop block. Other events, such as PostToolUse and UserPromptSubmit, pass through.
- **Under `ci_enabled: true`:** a missing daemon fails CLOSED. The fail-open CI case is the passthrough, CI without
  `ci_enabled`. Other setup states, such as not installed, fail open for tool calls.

ARCHITECTURE.md and the README now say that and point at FailOpenBoundaries.md, which does cover `init.sh` (its lines
66-68, 106-118 and 158) for the full per-state map.

### N419 — `subagent_full_qa_blocker` still judges an unknown program by flag shape alone (GitHub Issue #69)

**Origin**: issue-sdlc triage of GitHub Issue #69 (filed against v3.67.0).

**Evidence**: re-probed on main (`bin/hooks-daemon probe PreToolUse --as sub`, Bash payloads, this repo's own
`full_qa_patterns`). Nine of the eleven reported commands are now silent, thanks to the N302 and N416 text-tool
exemptions: `wc -c`, `head -c`, `grep -e/-E/-c`, `gzip -c`, `tar -c`, `ls -r` and `sort -r`. Two still raise
`unrecognised-interpreter-inline-code`: `ps -e` and `docker run -e A=1 img cmd`. So does `file -e x f`, which was not
reported.

**Cause**: `_runs_inline_code` (`subagent_full_qa_blocker.py:944-955`) flags any program outside
`_INLINE_CODE_FLAG_TEXT_TOOLS` and git that takes an exact `-e`, `-E`, `-c`, `-r` or `--eval`. That is a deny-list of
known non-interpreters, grown one spelling at a time (N302, N416). The issue proposes the opposite: judge the shape
only for known interpreters. The comment at lines 852-858 records the current fail-closed choice as deliberate.

**Status**: ✅ Fixed (batch AL, merge 13f0b895c), as option B under the owner's clear-winner guidance:

- `ps` and `file` join the exempt text tools.

- docker/podman `run`/`exec`/`create` are judged only on the words after the image, so `-e A=1` before the image is
  silent. `--entrypoint perl img -e x` and `sh -c` after the image are still flagged.

- Release note 020. Addresses GitHub Issue #69.

- **A**: invert the rule to an allow-list of interpreters (perl, ruby, node, php, and so on). This fixes the class. But an
  unlisted interpreter's inline code then passes silently, which loosens a QA gate.

- **B**: keep the shape rule and extend the exempt list (`ps`, `file`, and `docker` for `-e` only). This fixes the
  spellings only.

Recommendation: B. It matches the N302/N416 precedent and keeps the gate fail-closed. The default policy is advisory,
so the cost of a miss is context noise, never a denial.

### N418 — a helper that calls its own parameter ranks every call through it as may-run

**Found**: the batch AG reviewer (round 3, `untracked/scratch/review-batch-x/run_b5_ag.sh`, `b5_ag_cases.txt`). A
helper's rank in the `_CallRanker` (N417) comes from its own BODY. When the body calls one of its own parameters
(`handler(payload)`, `fn(*a)`), that call is to code the ranker cannot read, so the helper ranks as may-run whatever a
call site passes. `dispatch(str.upper, 'pytest')` and `label = wrap(str); label('pytest')` therefore get the unseen
verdict (an advisory under the default `unseen_policy`; a deny under `unseen_policy: deny`) though the `pytest` string
only ever reaches a data function. Main denied those shapes outright, so batch AG already softened them; this is what
was left.

**Status**: ✅ Fixed (batch AH). The ranker now finds, to a fixed point, the parameters each plain (non-method,
singly defined) function calls, or hands on as the callback of another such function. A call to it is ranked by the
value that SITE passes for each of them: a launcher is a run, a script function takes its own rank, a known data
function carries nothing, anything else (an imported function, a variable, a missing or starred argument) may run it.
`label = wrap(str)` is read the same way when `wrap` is a factory (every return is a nested function or lambda): the
result is ranked by what `wrap` was passed, plus the rank of the nested function. Every batch AG deny holds
(`sorted(key=go)`, `max(key=subprocess.run)`, `map`, `filter`, `Thread(target=...)`, aliases, `partial`, depth 500,
1000 and 2000 chains); `dispatch(str.upper, 'pytest')` and `wrap(str)('pytest')` now allow. Cost stays linear: one
walk, each (function, parameter) dependency added once, each call site read once per such parameter; a chain of n
forwarding helpers with n sites measured 0.05, 0.11, 0.21 and 0.46 s at n = 500, 1000, 2000 and 4000. Pinned by
`TestCallbackRankedPerCallSite`. Report: `subagent-reports/261011-batch-ah-sonnet.md`.

Residuals under N418: a parameter name that the script also assigns, defines, imports or gives a default anywhere is
never read as a callback (old may-run reading); a method (`obj.dispatch(...)`) or a callback hidden in `*args` is
may-run; a lambda or an alias handed as the callback is may-run unless it names a launcher (one that does, such as
`run = subprocess.run` or `lambda c: subprocess.run(c)`, ranks as a run through `_launcher_named`); a helper that forwards its
callback to unreadable code still ranks may-run; the forwarding call INSIDE a helper stays may-run for the literals in
that body. The batch AH reviewer adds one more: a callback chosen at run time (`f = subprocess.run if c else str`, a
dict of handlers) is may-run, on main as well.

🚫 Deliberate limit (coordinator's engineering judgement, not an owner ruling): every residual above errs toward
may-run, the unseen verdict, which is an advisory under the default `unseen_policy` and a deny under `deny`. None lets
a positive full run through, and none denies by default. Under B5 (deny only on a positive finding) a value the
script only fixes at run time is exactly what the unseen verdict exists for; narrowing these further would need data
flow the single-walk ranker does not keep.

### N417 — `subagent_full_qa_blocker` reads `pytest` text inside Python string data as a command

**Found**: the batch AE reviewer (round 2). A probe wrapper script runs Python whose string literals hold `pytest`
commands as DATA passed to an ordinary function call (a test table, not a subprocess argv). The handler judges those
strings as full-suite runs and denies. On main the same text was often hidden behind an earlier unseen verdict, which
`_first_full_run` returned first; batch AE (N416) made a positive match win over an earlier unseen one, which closed a
real masking bypass (`gcc -c x.c && pytest`) and also exposes this false positive more often. Main already denies the
identical script when nothing earlier in the command hides it, so the cause predates batch AE: the N409 rule that a
string handed to a call may be a command.

**Status**: ✅ Fixed (batch AG). Reproduced: `python3 - <<'EOF'` with `import subprocess` beside a table of commands
handed to `check(c)` / `record('...')` denied, and `probe_ae_shell2.py` / `probe_ae_shell.py` denied on main. Cause:
`_process_arguments` (N409) seeded the reach walk from the arguments and receiver of EVERY call except the text sinks
and list changers, so any call counted as one that could run its argument. No deliberate "an unknown call may run it"
ruling was found (`git log -S_TEXT_SINKS` is f2ada97ec, N409, which only widened what the walk skips). The handler now
ranks each call (`_CallRanker`): a process or code-running call (`subprocess.*`, `os.system`/`popen`/`exec*`/`spawn*`,
`pty.spawn`, `asyncio.create_subprocess_*`, the string-to-code builtins, `runpy`, a process's `stdin.write`/`communicate`,
a name or `import ... as` alias bound to one, `partial(subprocess.run, ...)`, and a function, method, class or lambda of the
script that leads to one, to a fixed point over the call graph) RUNS its argument and is denied as before; a call that only
reshapes, prints, compares or looks up text (`len`, `.split`, `.get`, `re.compile`, `os.path.*`, the text sinks) or a
script function that never calls out CARRIES NOTHING, so a string it receives is data; any other call, to code this cannot
read (an imported function, a variable), MAY run it, and a full run found only there is judged unseen
(`fail_closed`, allowed with the advisory by default, denied under `unseen_policy: deny`) via the `_MAY_BE_RUN` marker.
A positive run elsewhere still wins over it. `probe_ae_shell*.py` now allow with the advisory. Cost stays linear (one
walk for the call graph, a worklist where each function rank rises at most twice, the existing reach walk shared between
the two ranks). Pinned by `TestStringsOnlyCountAtAProcess` and the 1888 targeted tests plus the ordinary-command corpus
gate passing unchanged. Report: `subagent-reports/261011-batch-ag-sonnet.md`.

Residuals under N417: a name-only match, so a script function called `run` is treated as the sink `run`
(over-denies, never under-denies); a string handed to an UNKNOWN imported function is an advisory, not silent, by
design; `f.write(text)` to a non-stdin file is unseen; a single bare `'pytest\n'` with whitespace is not the one-word
program (as on main).

### N416 — `subagent_full_qa_blocker` raises `unrecognised-interpreter-inline-code` on a plain `set -e; …` command

**Found**: the batch AB reviewer, as a side observation: the live blocker attached the
`unrecognised-interpreter-inline-code` advisory to an ordinary `set -e; …` command that runs no interpreter. Advisory
only (nothing denied), but a false positive on the most ordinary shell shape. Not yet reproduced by the coordinator;
the reviewer's command text was not kept.

**Status**: ✅ Fixed (batch AE). Reproduced: `_runs_inline_code` read the program NAME as unknown and any `-e`/`-c`/`-r`
argument as inline code. `set -e; cd x; ls`, `set -e; echo hi` and bare `set -e` fired because `set -e` is a shell
builtin option; `sort f | uniq -c` fired on `uniq -c` (the coordinator's lead was right). `set -euo pipefail` did not
(a cluster is not an exact flag). The same shape also fired on `echo -e`, `rm -r`, `cp -r`, `ls -r`, `diff -r`,
`tr -c`, `cat -e`, `stat -c`, `du -c`, `read -r`, `declare -r` and `pip install -r`. Fix: those programs join
`_INLINE_CODE_FLAG_TEXT_TOOLS` (exact name, so `perl -e`, `foo -c` and `grepx -c` keep their verdict). Tests in
`TestInlineCodeFlagIsNotReadOnSearchAndTextTools`.

Review round: the same exemption now covers `gcc`/`g++`/`cc`/`clang`, `make`, `zip`/`unzip`/`tar`/`gzip`, `scp`/`rsync`/
`wget`, `less`, `mysql`/`psql`. `docker run -e` is deliberately left out (its arguments can carry `sh -c`). Open design
question for later, not addressed: the generic rule reads ANY unknown program's `-c`/`-e`/`-r` as inline code, so
each new coreutil or build tool is a fresh false advisory; a rule keyed on known interpreters, or on the flag's
position, would end the list-chasing.

Also fixed, an existing bypass: `_first_full_run` returned the FIRST match, so an unseen verdict for an earlier segment
hid a later positive deny (`gcc -c x.c && pytest`, `docker run -e X=1 img ls; pytest`,
`make -e all; ./scripts/qa/llm_qa.py all`). A positive match now wins over any unseen verdict; the first unseen one is
reported only when nothing is positive.

### N415 — `subagent_full_qa_blocker` misses `fh = open(p); src = fh.read(); exec(src)`

**Found**: the batch AB reviewer (round 1, `test_probe_ab.py`, 41 of 42 shapes caught). The read result passes
through a second name before `exec`, so the batch AB `f = open(p); exec(f.read())` tracking does not see it. Allowed
on main and on the batch AB branch alike (no regression).

**Status**: ✅ Fixed (batch AE). `_operands_run_in_process` now walks the code once in source order (explicit stack,
linear) holding the names bound to an opened file and the names bound to a read file's text; `src = fh.read()`,
`src = Path(p).read_text()` and `with open(p) as fh: src = fh.read()` then `exec(src)` (also inside `compile`) judge
the file. A later store to the name (assignment, `for`, `with`) drops it; `src += ...` keeps it. Branches are not
modelled: the latest textual binding wins, which can only miss a run, never invent one. Tests: `_EDIT_AND_EXEC_FULL_RUNS`,
`_REBOUND_TEXT_ALLOWED`, a linearity test.

Review round fix: a function's or lambda's parameter names shadow the tracked names inside its body and are put back
when it ends (a parameter `src` no longer carries the file's text into `def run(src): exec(src)`). Residual, not
fixed: a name rebound in only ONE branch of an `if` drops the file text, so `if c: src = open(F).read()` with
`else: src = ''` is allowed. Merging branch states needs a copy of the tracked names per `if`, which is not linear on
many branches; a conservative merge belongs with a real flow analysis.

Batch AK: two of the batch AE reviewer's residual shapes are fixed. (1) A text-preserving method chain keeps the
file's text: `.strip()`, `.rstrip()`, `.lstrip()`, `.replace(a, b)`, `.format(...)` (receiver only, never its arguments: `'TEXT = {!r}'.format(open(F).read())` assigns a
string and stays allowed), `.encode()`, `.decode()`,
`str(...)` and a plain f-string field around the read all still judge the file, and so does a name bound to such a
chain (`_file_read_by`, one iterative pass down the wrapping). `{x!r}` and a format spec are not the text and do not
count. (2) A `for` over a literal list or tuple of string paths binds its variable to every one of them inside the
loop and each is judged (`for p in [F]: exec(open(p).read())`, `Path(p).read_text()`, `runpy.run_path(p)`, and a text
read in the loop and run after it); a loop over any non-literal iterable, or a list held in a name, is unchanged.
Linear: the walk holds one extra name-to-paths map. Tests: `_TEXT_CHAIN_AND_LOOP_FULL_RUNS`,
`_TEXT_CHAIN_AND_LOOP_ALLOWED`, a timing test.

**Accepted over-deny (coordinator)**: `exec(src.replace('subprocess.run', 'print'))` denies, because `.replace()` keeps
the text. A careless agent does not rewrite the launcher away before an exec, so this is conservative by choice.

**Deliberate limit (coordinator's engineering judgement, not an owner ruling)**: two shapes stay allowed because they
need flow analysis beyond the single source-ordered walk. (a) A name rebound in only ONE branch of an `if`
(`if c: src = open(F).read()` / `else: src = ''`, or the reverse) follows the latest textual binding, so which branch
ran is not known. (b) A function defined before the read and called after it (`def go(): exec(src)`, then
`src = open(F).read()`, then `go()`) is walked where it is defined, where `src` is not yet bound. Both can only miss a
run, never invent one (B5). Pinned by `_TEXT_FLOW_LIMITS_ALLOWED`; a real flow analysis (branch merge, call-site
ordering) is the fix if either is ever wanted.

### N414 — commit-gate staging simulation residuals after batch AC (N246)

**Found**: the batch AC reviewer, round 3 (`untracked/scratch/review-ac/probe_dirty.py`). Batch AC merged
(ae7edb02c) with these three filed rather than fixed:

1. `git update-index --refresh` / `--really-refresh` WITHOUT `-q` in a dirty tree exits 1 ("needs update"), which is
   not in the nothing-staged message list, so the simulation takes the whole tree: a B5 false deny main did not
   have. Rare, and with `&&` the commit never runs. Fix: treat "needs update" / "needs merge" as nothing staged, with a
   dirty-tree test.
2. `git diff --output=p.patch` over an existing `p.patch`, then `git apply --cached p.patch`, simulates the stale
   patch: `get_written_file_paths` does not see `--output`. Fix: teach it the `--output` option of `git diff` and
   `git format-patch`.
3. `StagingRun.stdin_fed` is a plain substring test for `<`, so a `-m 'a < b'` or a `<<<` also counts. It only affects
   `--index-info` runs (whole tree instead of nothing). Narrow it to a real redirect if that code is touched again.

**Status**: ✅ Fixed (batch AE).

1. "needs update" / "needs merge" are nothing-staged messages; `--refresh` prints them on STDOUT, so the check reads
   stderr and stdout. Dirty-tree test for both options, plus a test that another failure still takes the whole tree.
2. `_write_target_tokens` (core/utils) reads `--output=F` / `--output F` of a `git diff` or `git format-patch` (global
   options skipped, `--` ends options) as a write target with `authored=False`. Conflict found: `get_written_file_paths`
   is the CONTENT accessor (`authored_only`), used by `lint_on_edit`, `validate_eslint_on_write`, `sed_blocker` and
   the plan fact-check feed, and a patch is not authored code, so it stays out of it (a `--output=x.py` must not
   be linted). Location guards (`get_bash_write_targets`) now see the file, and the staging simulation's
   `_written_names` uses that scan. A relative output path is joined with every `-C` of the git command in order (an
   absolute `-C` starts over); a `-C` holding an unresolvable expansion leaves the target unresolved. `format-patch -o DIR` writes unnamed files in a directory and is not modelled.
3. `SimpleCommand.reads_input` is true only when the command's own words carry an input redirection word
   (`<`, `<<`, `<<<`, `0<`, `<&`); `StagingRun.stdin_fed` is that or a pipe into the run. Quoted text and another
   command's redirect no longer count. Known limit: a lone quoted `'<'` word lexes like an operator.

### N413 — `PipBreakSystemHandler` fails the hostile-input linearity test on `main`

**Found**: Plan 00474 batch AB, running `tests/unit/handlers` in full. `tests/unit/handlers/test_safety_handlers_hostile_input_performance.py::TestBashCommandShapesStayLinear::test_every_safety_handler_stays_linear[nesting]`
fails: `PipBreakSystemHandler cost grew 41x for 8x input on shape='nesting'`. It failed the same way on main at
24d3f67e8 (41x to 43x) and on the batch AB branch (45x to 46x), so batch AB did not cause it. The test was not mapped
from the handler sources, so no targeted run caught the regression (N357, batch AC, maps it now).

**Cause**: `_SHELL_C_HEAD` in `pip_break_system.py`, applied with `.sub(..., count=1)` in `_leading_assignment`. Its
unanchored `(?:\S*/)?` path prefix was retried from every offset inside one long whitespace-free word such as
`$($($(...`, which is quadratic. Not the batch Y segment matching first suspected.

**Status**: ✅ Fixed by batch AD (merge a90c0e310). The prefix now starts only at a word start (`(?<!\S)`), which
leaves the leftmost match unchanged. `tests/unit/handlers/pre_tool_use/test_pip_break_system_shell_head_linear.py`
pins both the stripped span and the linear cost.

**Residual**: in the full `tests/unit/handlers` + `tests/unit/core` run on a90c0e310, under concurrent agent load,
`[nesting]` failed once more on `IssueFilingGateHandler cost grew 24x for 8x input`. The same case passed three times
in a row run alone (about 16 s each), so that reading was the load, not the handler. The ratio test is
wall-clock and can flake on a loaded host; recorded here, not changed.

### N285 — a sub-agent reports `PYTHONPATH=… pytest` denied as an upgrade-approval bypass

**Found**: the N283 agent reported that setting `PYTHONPATH` in a test command
was denied as R-UPGRADE-APPROVAL-ENV-BYPASS. It then ran its tests through a
scratch runner that edits `sys.path` instead. Its report does not keep the
exact command.

**Not reproduced**: on the main thread,
`PYTHONPATH=<worktree>/src <venv>/bin/python -c 'import …'` was allowed (the
coordinator, `f966b402b`). So the deny is either sub-agent-scoped, or set off by
something else in the agent's command (pytest, a path naming "upgrade").

**Why it matters**: a worktree's tests import `/workspace/src` through the
editable venv. So `PYTHONPATH` is the plain way for an agent to test its own
branch, and denying it pushes agents to write runners around the guard.

**Corroborated**: the Plan 00475 slate agent, a second sub-agent, also reported
`PYTHONPATH` blocked by the upgrade-approval guard. It used
`pytest -o pythonpath="src ."` instead.

**Trigger narrowed** by the N284 agent, which kept the deny text: a single
command with a literal interpreter path and `PYTHONPATH=$PWD/src` was allowed.
Two other shapes were denied as R-UPGRADE-APPROVAL-ENV-BYPASS:

- `PY=…; PYTHONPATH=$PWD/src $PY/python -m pytest …`;
- a `;` chain running `PYTHONPATH=$PWD/src $P scripts/qa/audit_error_hiding.py`,
  where `$P` held the interpreter.

So the rule fires on `PYTHONPATH=` before an interpreter named by a variable,
whatever that interpreter then runs. It is not specific to sub-agents. None of
those commands was an upgrade.

**Cause**: `_segment_runs_upgrade` sent any segment whose head word began with
`$` to `_script_run_is_upgrade`, which cannot read a `$`-path and so answers
"cannot tell". Once `PYTHONPATH` (matched by `PYTHON*`) steered the command,
"cannot tell" counted as the upgrade, whatever the arguments named.

**Fix**: a variable program is judged by its arguments
(`_variable_program_is_upgrade`). A literal `-m <module>` outside the daemon's
own package is allowed; a literal script path is read and judged by content
like any other script. `-c`, stdin, no operand, a computed module or script, a
script that cannot be found, and `-m claude_code_hooks_daemon...` keep the
deny. Upgrade entry points by name, `--uv` and the handoff variable are caught
before this and unchanged.

**Not changed**: `PYTHONPATH=x eval "$X"` was already allowed (eval is only
suspect beside a command that runs the upgrade); a literal interpreter running
`-m claude_code_hooks_daemon...` is also still allowed.

**Status**: ✅ Fixed on worktree-n285-env-bypass-scope.

### N284 — the pipe blocker reads `\|` inside a double-quoted grep pattern as a pipe

**Found**: the coordinator ran a `grep -rn` whose double-quoted pattern held the
alternation `\|`, followed by an alternative beginning `HEAD:`. A real pipe to
`cut` followed. The command was denied as R-PIPE-TO-HEAD. The blocker named
the quoted pattern text as the pipe's producer, and the alternative's leading
word `HEAD` as `head`.

**Why**: inside double quotes, `\|` is two literal characters, not a pipe. The
segmenter splits on it, and the head match is case-insensitive or ignores the
`:` that follows.

**Workaround**: spell alternations as `-e A -e B`.

**Outcome**: the segmenter was not at fault. `_pipe_pattern` is a plain regex
over the raw command: it matched the bar of `\|` and then `HEAD` because the
pattern was compiled `re.IGNORECASE`. Producer extraction then correctly
returned the text before that bar, which is how the quoted pattern came to be
named as the producer. Fixed in `pipe_blocker.py`: the pattern is
case-sensitive (a Linux command word is), and `_pipe_matches` drops a bar
preceded by an odd run of backslashes, which is a literal character both in
double quotes and unquoted. An even run (`\\|`) is still a real pipe. Tests:
`test_pipe_blocker_literal_pipe_text.py`, incl. the field command and the
must-stay-blocked list (`$( )` and backticks in double quotes, `pytest|head`).
Two assertions of case-insensitive matching in
`test_pipe_blocker_comprehensive.py` were inverted. A bar inside plain quotes
with no backslash (`"a | head"`) is still judged, as before.

**Status**: ✅ Fixed on worktree-n284-pipe-quoted-alt.

### N283 — `secret_file_guard` misses a protected name in git's `rev:path` syntax at the repository root

**Found**: the N253 branch's analysis
([260929-n253-opus-5-5.md](subagent-reports/260929-n253-opus-5-5.md),
candidate 1) flagged it as urgent, but it was never ledgered. The coordinator
re-confirmed it live on `main` (`dafd800ff`, daemon restarted):
`git show HEAD:.vault-pass-probe-nonexistent` was allowed and reached git.
The name does not exist, so nothing printed.

**Why**: the token keeps its `HEAD:` prefix, so its basename never matches an
anchored pattern such as `.vault-pass*`. `HEAD:config/.vault-pass` is denied
because the basename after the last `/` is clean. The same miss applies to
`git cat-file -p HEAD:<name>`, and probably to `:<name>` (index) and
`<rev>:<name>` in other git commands.

**Why it matters**: it prints a committed protected file, which is the
disclosure this guard exists to stop.

**Fix**: `_normalised_token_forms` in `utils/secret_file_matching.py` now also
yields the path after each `:` of a token (the first eight colons and the last,
to bound a colon-stuffed token), each then given the existing home/`./`
stripping. The whole token is still judged, so nothing denied before is
allowed. This covers `HEAD:<p>`, `<sha>:<p>`, `HEAD~2:<p>`, `HEAD^{tree}:<p>`,
`:<p>`, `:0:<p>`, `<rev>:./<p>` and the same token shape in `scp host:<p>` and
`rsync host:<p>`. Read/Grep take filesystem paths and are untouched. Release
note 203.

**Status**: ✅ Fixed on worktree-n283-rev-path

### N282 — the N264 cross-worktree guard judges an in-process teammate by the coordinator's working directory

**Found**: the n253 teammate, working in its assigned worktree
`worktree-n253-open-option-lists`, had its Write/Edit denied by
R-SUBAGENT-CROSS-WORKTREE-WRITE partway through the task. It reported that the
harness had switched its primary working directory to the n254 worktree. That
switch matches the moment the coordinator ran a Bash `cd` into the n254 worktree
to review it, and the coordinator's own environment notice changed at the same
time. The teammate's earlier writes into n253 had passed.

**Why**: `subagent_worktree_write_guard._crossing` takes "own checkout" from
the payload's `cwd`. An in-process teammate seems to share the session's working
directory with the coordinator. If so, the guard has two failure modes:

- a false deny whenever the coordinator stands in another worktree;
- no protection at all while the coordinator stands in the main tree, because a
  main-tree cwd is not judged.

The second is the N264 incident's own shape.

**Not yet established**: whether the payload `cwd` for an in-process teammate
is always the shared one, or only after a coordinator `cd`. Reproduce with a
teammate that writes into its own worktree and then into another while the
coordinator stays in `/workspace`, and log the payload `cwd`.

**Remedies to weigh**: key "own checkout" on something the teammate owns (its
spawn worktree, recorded at dispatch) rather than the shared cwd. Meanwhile, the
coordinator reviews worktrees with `git -C`/absolute paths and never `cd`s into
them.

**Phase A findings** (branch `worktree-n282-teammate-own-checkout`,
[report](subagent-reports/261002-n282-own-checkout-sonnet.md)):

- Observed: the PreToolUse contract and the daemon's scope module list the
  fields a teammate's payload can carry: `session_id`, `transcript_path`, `cwd`,
  `agent_id` (30 characters for a teammate), `agent_type`. None names an assigned
  worktree. `transcript_path` is the session's, `cwd` is the session's working
  directory (Plan 00464 saw `/workspace` on a teammate working in a worktree).
- Observed: the harness reports that an Agent thread's own Bash `cd` is reset
  between calls, so a teammate has no persistent cwd of its own to report.
- Observed: `WorktreeCreate` carries `name`, `cwd`, `session_id` and no
  `agent_id`, and a coordinator-assigned worktree (the usual case here) fires no
  such event at all, so no spawn-time record exists to read.
- NOT observed: a live teammate PreToolUse payload. Payload capture is off and
  the shared daemon was not to be reconfigured or restarted; the worktree's own
  `hooks-daemon logs` reported no daemon. So whether `cwd` is always the shared
  one, or follows a coordinator `cd`, stays inferred, as the question above says.
- Decision: no reliable per-agent own-worktree signal exists in the payload, so
  the guard is unchanged. Three characterisation tests pin the current behaviour.

**Design options** (none implemented):

1. Trust on first use: bind `agent_id` to the checkout of its first write (or
   Bash `cd`) and judge later writes against it. Needs state, and a teammate
   whose first write is the wrong one is bound wrong. Reverses N264's "never
   reads agent_id" for a stated reason: cwd cannot carry the role-local fact.
2. Dispatch declaration: the coordinator names each teammate's worktree in the
   Agent prompt and `dispatch_declaration` (already on PreToolUse Agent) records
   `agent_id -> worktree` when it can be matched. The harness gives no agent_id
   at dispatch, so the match is by prompt text; fragile.
3. Fail-open on disagreement: allow when cwd is a linked worktree that the
   teammate has not been shown to own. Removes the false deny, widens the gap.
4. Process: the coordinator never `cd`s into worktrees (`git -C`/absolute paths);
   removes the false deny at no code cost, leaves the fail-open direction.
5. Ask upstream for a per-agent `cwd` or worktree field in the payload; the only
   option that fixes both directions reliably.

**Decision** (the coordinator's ruling, reversible by the owner): option 1, plus
the process rule of option 4 that the coordinator never `cd`s into a worktree
(`git -C` and absolute paths instead). Each sub-agent `agent_id` is bound to the
linked worktree of its first Write/Edit/NotebookEdit; later writes are judged
against that binding.

**Outcome**: `subagent_worktree_write_guard` holds an in-memory,
lock-guarded, least-recently-used map (capped at 256) of `agent_id` to linked
worktree. Bound to W, a write into W is allowed whatever the payload cwd says
(the false deny is gone) and a write into any other checkout of the repository is
denied with R-SUBAGENT-CROSS-WORKTREE-WRITE even from a main-tree cwd (the
fail-open is gone); the deny names the bound worktree and the target and says the
binding came from the first write. A first write the cwd rule denies, or one into
the main tree, binds nothing. No `agent_id`, or no binding, keeps the cwd rule.
`agent_id` is only the map key, never the role test. A daemon restart forgets the
bindings. Residual: trust on first use, so a wrong first write binds wrong, and
the remaining unbound window denies a teammate whose first write is made while the
shared cwd is a sibling worktree. Option 5 (a per-agent payload field) would still
be the reliable fix.

**Status**: ✅ Fixed on worktree-n282-bind-agent-checkout

### N281 — a hostile-input sweep measured host speed: the 100,000-character scan timed out (and denied) on slow runners

The "Found" and "Why it matters" paragraphs below were written before the
cause was known, and read the message's sizes the wrong way round; the Cause
paragraph corrects them.

**Found**: main CI run 36783643933 (head `9df587f09`), Python 3.11 and 3.12;
3.13 passed. `test_safety_handlers_hostile_input_performance.py` reported
`SecretFileGuardHandler takes another path at 100000 than at 12500 (matched, decision, logged a warning): (True, 'deny', False) vs (False, None, False) on shape='wildcards'`. The same file passed locally on `a6000e2d4`, which carries
the N265 speed-up.

**Why it matters**: a guard whose `matches()` stops matching on the larger
input lets that input through. If the cause is time (the slower runners ran out
of budget at 100,000 characters) it is a fail-open under load, the direction a
safety handler must never take.

**Cause (established, not a fail-open)**: the failing side is the LARGE one
(the message prints `large vs small`): 100,000 characters returned
`(True, 'deny')`, 12,500 returned `(False, None)`. The guard's whole-scan
deadline (`sfm.SCAN_DEADLINE_SECONDS`, 5s) raises `TimeoutError`, which
`_matched_pattern_and_route` turns into a deny ("could not be verified"), so a
scan that runs out of time is denied, never allowed. The 100,000-character
wildcard command scans in about 1.7s on a development host (12,500 in 0.2s,
linear), so a runner about three times slower crosses the 5s deadline at the
large size only. With the clock forced past the deadline, both sizes return the
same could-not-finish deny. The sweep's same-path check therefore measured host
speed.

**Fix**: the sweep injects a deadline no host crosses
(`_host_independent_scan_deadline`, the same device
`test_secret_file_guard.py` already uses for N101/N265), and
`TestSweepVerdictIsHostIndependent` pins that an expired deadline denies a
wildcard command at both sizes. Test-only; no behaviour change.

**Status**: ✅ Fixed (test determinism; the guard was already fail-closed).

### N280 — something wrote an older `CLAUDE.md` guidance section into the main checkout during a test run

**Found**: by the coordinator. A pytest run of 1743 targeted tests had three
teardown errors from the conftest guard ("This test rewrote tracked generated
doc(s): CLAUDE.md"), in three unrelated files, over about four minutes. The pid
file of this checkout's daemon did not change during the run, and only that one
daemon was running afterwards. The guard's preserved copy
(`untracked/rejected-writes/CLAUDE.md.rejected`) differs from `HEAD` in one
line: the `R-UPGRADE-APPROVAL-ENV-BYPASS` row carries its text from before the
N271 merge, which added "or passes `--uv <path>`". So the writer ran code older
than `main`, three separate times.

**Leads**, both unconfirmed:

1. More likely: a test or QA run inside a sub-agent's worktree, on that
   worktree's older code, resolves "the real repository" through git's common
   directory (`/workspace/.git`, shared by every worktree) rather than the
   worktree's own top level, and so injects its guidance into the MAIN
   checkout. Sub-agents were running `llm_qa.py changed` in worktrees at the
   time, the host-wide QA lock was held by a process in one of them, and no
   daemon ran in any worktree (sub-agents' hooks use the coordinator's daemon).
   The conftest guard only protects the checkout the test run itself belongs to.
2. Less likely: a daemon from a worktree removed shortly before, whose project
   root resolves to the enclosing repository once its directory is gone.

**Reproduction to try**: in a worktree at an older commit, run the targeted
tests while watching the main checkout's `CLAUDE.md` mtime (for example with
`inotifywait`), and note which test's window it changes in.

**Investigation** (report `subagent-reports/261002-n280-claude-md-writer-sonnet.md`, merged
c55cb56e0):

- **Lead 1 ruled out.** The only writer of the guidance block is `ClaudeMdInjector`, run by
  `DaemonController.initialise()` with an explicit `workspace_root`, and it already skips a
  linked worktree. No writer resolves its root through `--git-common-dir`.
- **No reproduction.** Three test runs from a worktree (2,673, 781 and a writer-adjacent
  re-run) left main's `CLAUDE.md` mtime and content unchanged.
- **Lead 2 neither confirmed nor excluded.**
- **New candidate, unproven.** The `no_test_writes_tracked_generated_docs` fixture in
  `tests/conftest.py` restores each protected file to its per-test START baseline. A
  legitimate regeneration that lands mid-test, such as a daemon restart or a merge, would be
  reverted to older bytes. That fits "older than main, repeated, pid unchanged". It does not
  clearly fit the preserved copy holding the old text.

**Status**: ⬜ Owner decision, cause not found. The working rule "never restart the daemon while a test
run is in progress" already prevents the candidate sequence. Changing the fixture to skip the
restore when the post-test bytes equal `HEAD` would weaken a guard, so it is left as a
proposal rather than made. Agent work is exhausted: both leads investigated, three reproduction runs
clean; what is left is the owner's call on the fixture proposal (2026-10-11).

**Ruling and fix** (batch AN, merge de99129fe; report `subagent-reports/261011-batch-an-n280-sonnet.md`,
review `subagent-reports/261011-batch-an-review-r1.md`, APPROVE): the owner ruled that a test run must
never change the main project. The cause was still not reproduced. More than 40,000 tests (about 48,000 across three runs) were run with the
working directory set to a clone standing in for main, and none wrote its docs. Instead
`tests/jail_site/doc_write_jail.py` installs a Python audit hook that refuses a write, rename or delete
of `CLAUDE.md` or `.claude/HOOKS-DAEMON.md` at the root of every checkout `git worktree list` names, so a
run in a worktree also protects main. Child Pythons get it through `PYTHONPATH` and a `sitecustomize`. An
autouse fixture fails the test even when the writer swallows the refusal. The existing restore fixture
behaves as before, apart from running its restore inside `doc_write_jail.allowed()`. The jail cannot see:

- `python -I`/`-S` children;
- a test that clears the environment;
- non-Python writers;
- `os.truncate`;
- the six test files that write their own `sitecustomize`.

**Non-blocking review follow-ups:**

1. A relative `os.open(..., dir_fd=...)` write is falsely refused when the working directory is a
   checkout root. No current test does this.
2. The module docstring's list of limits is incomplete.
3. Check the file name before resolving the path, to cut the extra cost on each write-open.
4. Document the `PYTHONPATH`/`sitecustomize` change in `CLAUDE/QA.md`.
5. Name the child's pid when a refusal fails a later test.
6. Write a refusal to stderr when recording it fails.
7. Drop the test that only checks a file exists.

**A related writer, found by N425** (merge 939ff0d97): `tests/unit/qa/test_llm_qa_resume.py` did not
stub `ensure_live_daemon`. On a host with no daemon running, `smoke_test` started a real daemon, whose
start-up rewrote `CLAUDE.md` and changed the pid file. That caused the CI teardown error, and an autouse
stub now prevents it.

It is a candidate for the original N280 event, not a confirmed cause. Two facts do not fit:

- The pid file did NOT change in the original report.
- `ClaudeMdInjector` skips a linked worktree, which rules out the route through a worktree run.

**Status**: ✅ Guarded (the jail refuses the write). The original writer is still unconfirmed, and one
candidate writer is fixed by N425. 🔄 Follow-ups 1–7 open.

### N279 — `changed_tests` once selected 50 test files, ran 0 tests and did not fail

**Found**: by the Plan 00477 provision agent. One `llm_qa.py changed --base main --allow-unmapped` run reported `changed_tests` as 0 passed, 0 failed, 0 skipped
over 50 selected files, and the check did not fail. That run had waited more
than 300 s for the host-wide QA lock. The same selection collected 1343 tests
with `--collect-only`. A run with no wait ran 1298, and a later run that waited
1143 s ran 1343. The zero run's `changed_tests.json` was overwritten before
anyone read it.

**Why it matters**: a check that runs nothing and passes reads exactly like a
green run. Plan 00475's tiers lean on this check.

**Candidate remedy**: `changed_tests` fails when it selected files but executed
zero tests, naming the pytest exit code and the tail of its output. Then find the
cause: the lock wait preceding the pytest step is the lead. The full-QA gate
plugin refusing the run, or a timeout budget spent while waiting, would both fit.

**Findings**: `build_report` already failed a run that selected files and
counted zero tests (`total > 0` is part of `tests_green`), so the verdict was
not the gap; the gap was the silence. The red line read `0 passed, 0 failed, 0 skipped` with no reason, which is what the zero run looked like. The report
now carries `summary.error` naming the exit code, the files selected and the
last 15 lines of pytest's output, and `llm_qa.py` prints it.
Cause ruled out by test and reading: the pytest timeout (1800 s) starts in
`run_pytest`, after the lock is taken, so the wait is not spent from it; a
gate refusal exits 1 with no summary and now fails naming `REFUSED`, and 50
files is 4% of the suite against the 25% threshold; the lock is taken before
any tool starts, so the wait cannot change what the child runs. Not found:
why that one run executed zero tests. Its `changed_tests.json` is gone, so the
pytest output that would say is gone too. If it recurs the report now holds it.

**Status**: 🟡 Detection fixed, cause not found. The failing run now names why;
the original zero-test run is not reproduced.

### N278 — a branch merged with its targeted QA never run, and main took three static-check failures

**Found**: the hostname-cron branch (Plan 00470 Tasks 6.1, 6.2) was merged
while its `llm_qa.py changed` run was still queued behind the host-wide QA lock.
The coordinator's post-merge check ran only the touched tests with pytest, so
no static check ran. Main took three failures: `error_hiding` (a `None` return
from an `except` in two peer readers), `input_contract` (the daemon-stamped
`hooks_daemon_hostname`) and `format` (from the CI-timeouts merge). The N276
agent's run found them. Fixed on main in feef4bce1.

**Why**: with three agents queueing on one lock, a targeted run can wait longer
than the agent's own time budget. Nothing stops a merge that has no recorded
pass.

**Candidate remedy**: the merge step requires a recorded `llm_qa.py changed`
pass for the branch head, or runs one itself before merging. Candidates for
enforcement: a recorded pass per head, read by a merge-time check (Plan 00475
Phase 4 territory). Until then, the coordinator runs the cheap static checks
(`format lint type_check error_hiding input_contract`) itself before any merge
whose targeted run is missing.

**Status**: 🔄 Graduated to Plan 00475 Task 4.2, a merge-time advisory for a head with no
recorded green `changed` run. `main` is repaired. The interim rule is already written down in
`CLAUDE/QA.md` under "Before Merging: the Coordinator's Check". Built on
`worktree-p475-merge-qa-advisory` (`merge_qa_advisor`, advisory only), awaiting merge.

### N277 — `_resolve_python_cmd` in `init.sh` reports success after a failed resolve

**Found**: by the Plan 00477 provision agent, reading `init.sh`. The function
ends with:

```bash
if PYTHON_CMD="$(resolve_venv_python "$HOOKS_DAEMON_ROOT_DIR")"; then
    return 0
fi
local rv=$?
PYTHON_CMD=""
return "$rv"
```

An `if` with no `else` whose condition fails leaves `$?` at 0, so `rv` is always
0\. A failed resolve returns success with `PYTHON_CMD` empty, and any caller that
trusts the status goes on to run an empty interpreter. `provision.sh` works
around it by judging `PYTHON_CMD` instead of the status.

**Candidate remedy**: capture the status in an `else` branch
(`else local rv=$?`), or from the assignment on its own line. Add a bash test
that a failing resolver makes the function return non-zero. Then audit its
callers for any that already depend on the wrong status.

**Status**: ✅ Fixed in 9f5426f84 (branch `worktree-p477-drift-detect`). The status is
captured from the assignment itself; `tests/integration/test_init_sh_resolve_python_cmd_status.py`
reproduces it with the canonical library present and its resolver failing. The
audit of callers found none depending on the wrong status: `validate_venv` and
the CLI-helper runner both already treat a non-zero status as a failure, and
`provision.sh` judges the interpreter as well, which stays correct.

### N276 — the SessionStart chain overruns its 20 s budget, so declared crons are never asked for

**Found**: this session's own SessionStart reply was only "Chain skipped:
exceeded its 20.00s dispatch budget". Four probes that piped a real SessionStart
payload through the deployed `.claude/hooks/session-start` got the same reply,
with any combination of `HOOKS_DAEMON_HOSTNAME` and `CCY_HOST_HOSTNAME`. The
host's load average was about 33, with three agents' QA running. A skipped chain
runs none of its handlers, `persistent_cron_assertor` included, so a session
started under load is never told to create its declared crons. The Stop
enforcer still names them at the first stop, which is the only reason the jobs
are not lost.

**Why it matters now**: the owner's dogfood of hostname-matched crons restarts a
session as `cchd-sdlc-runner` and expects the assertor to ask for `issue-sdlc` at
start.

**Candidate remedy**: measure each SessionStart handler's time under load, and
find which one spends the budget. Then either make it cheaper, or dispatch the
assertor (a pure config read) ahead of the slow handlers so a budget overrun
cannot starve it.

**Status**: ✅ Fixed in aa557cc12. Measured: no single handler overran. The
serial chain took 33 to 44 s under load, and the repo-walking sweeps (gitignore,
secret hygiene, docs QA, git upstream, plan QA, reference repos) spent about
30 s of it, while the assertor needs 0.5 s but sat behind them. A `slow-sweep`
tag now orders those six after every untagged handler. A chain with no
SAFETY+BLOCKING handler that overruns keeps the output of the handlers that
finished, marked "Chain cut short", and that output shares no objects with the
abandoned thread. SAFETY+BLOCKING chains still fail closed, and the budget is
unchanged. Proven live at load 22: a real SessionStart names `issue-sdlc`
exactly when the session presents as `cchd-sdlc-runner`. The sweeps still cost
about 30 s under load, so their own advisories can still be cut short.

### N275 — `secret_file_guard` judges an Edit of a YAML file as an unreadable shell command

**Found**: an `Edit` of `.github/workflows/qa.yml` whose `old_string` held the
line `name: QA (Python${{ matrix.python-version }})` was denied
R-SECRET-COMMAND-UNREADABLE ("quoting inside `${...}` whose extent is
ambiguous"). The same edit anchored on neighbouring lines without `${{` was
allowed. GitHub Actions expressions are not shell, and a workflow file is not a
command.

**Candidate remedy**: find which route reads Edit content through the Bash
command reader, and limit it to content that is a shell script (by extension or
shebang), or treat an unreadable span in non-shell content as text.

**Status**: ✅ Fixed on `worktree-n275-yaml-edit`. The route is the ADDED text
only: `_script_content_mention` scans `new_string`/`content` (a workflow is
scanned whole as shell, `context="bash"`); `old_string` is never read. The
wider defect: even `context="content"` runs the shell brace reader, so any
non-shell file (`.py`, `.ts`, Makefile) holding `${{` was denied too. Fix: a
workflow's `${{ ... }}` expressions are neutralised before the scan (so `run:`
steps stay shell-scanned), and only a file not scanned as shell at all
(`.py`, `.ts`, ...) has an unreadable scan repeated literally instead of
denied. Everything scanned as shell (`.sh`/`.bash`, shebang, Makefile, CI
YAML) keeps failing closed. Release note 196.

### N274 — `AskUserQuestion` is denied as "unattended" while the owner is at the keyboard

**Found**: the owner typed "human here - take me through decisions/blockers one
at a time". The coordinator's next call, an `AskUserQuestion` offering four
options, was denied R-ASK-USER-QUESTION-UNJUSTIFIED: "This project is running
UNATTENDED: no human is reading this session". The question was asked in plain
text instead. Whatever signal the handler uses to decide the session is
unattended did not see a real prompt that had just arrived.

**Candidate remedy**: find the handler's unattended signal, and treat a genuine
user prompt within the current turn (or the last few minutes) as proof a human
is present.

**Status**: ✅ Fixed (branch `worktree-n274-attended-signal`). The unattended
mode is a declared option, and the handler never looked at the session. It now
reads the transcript tail and, when a genuine human prompt arrived in this
session within `human_presence_minutes` (default 30), judges the question by the
attended rules (prefix required) instead of denying it. Ticks, supervisor lines, teammate messages, task notifications and other sessions'
prompts do not count. The deny says what it judged. Release note 192.

### N273 — a stalled CI job holds main's queue for up to six hours

**Found**: main run 36729884166 (`ae37690a3`). Its Shell job, normally a
minute or two, stayed `in_progress` from 14:50 to past 17:40 UTC, with no log
available (the log API answers BlobNotFound). Because the workflow's
concurrency group keeps one run queued, the run carrying the main-red fix waited
behind it the whole time, and was only released when the coordinator cancelled
the stale run. No job in `.github/workflows/qa.yml` sets `timeout-minutes`, so
GitHub's six-hour default applies.

**Candidate remedy**: set `timeout-minutes` on every job, sized a margin above
its measured duration (the full-tier pytest jobs run about an hour; Shell, Daemon
load and Classify take minutes).

**Status**: ✅ Fixed (merge of `worktree-n273-ci-timeouts`). Timeouts: Classify
10, the docs/code tier 120, each full-tier Python 150, Shell and Daemon load 15
minutes. `tests/integration/test_ci_job_timeouts.py` fails a job with no timeout
or one over 180 minutes.

### N272 — one `llm_qa changed` run reported `project_handlers` as 0 tests collected

**Found**: the targeted run over the p475-t23 merge (`8f2cd8bc8`) failed only
`project_handlers`, with "0 tests collected - the suite did NOT run" and an empty
`tests` list. Run on its own straight afterwards, the same check passed 232. The
run before the merge had also passed 232. A sub-agent was running pytest in
another worktree at the same time, so contention is the leading suspect, but it
is not established.

**Candidate remedy**: when it recurs, capture the pytest stderr that
`check_project_handler_tests.py` discards. A collection of zero is already
reported as a failure, correctly, so nothing is hidden meanwhile.

**Status**: ✅ Fixed (merge of `worktree-n272-ph-reason`). It recurred on the #63
branch's run. The likely cause is nested timeouts: `test-project-handlers` killed
its pytest child at 120 s, and the gate allowed 300 s, so a killed run printed only
a timeout line and parsed as zero tests. The suite measured 70 s of pytest time
(82 s wall) at host load 27, against about 5 s idle. The child now gets 300 s and
the gate 360 s, and a run that collected nothing reports the last 40 lines of the
runner output as its reason. The two original runs cannot be confirmed, because
their output was discarded.

### N271 — an upgrade fails "uv not found" when the only uv is outside the trusted PATH

**Found**: main CI was red from 2026-09-17, with seven upgrade tests failing on
all three Pythons. Layer 2 (`scripts/upgrade_version.sh`) resets PATH to trusted
locations, and `_venv_uv` falls back only to `~/.local/bin/uv`. CI installed uv
with `pip install uv`, into the setup-python toolchain bin, which neither reads.

**Handled**: a sub-agent's first fix made Layer 2 run the uv the caller's PATH
named. The coordinator reverted that, because what builds the venv decides what
code the daemon runs, and the PATH reset exists so the caller cannot pick it. CI
now installs uv with `--user` into `~/.local/bin`, and a test pins that a uv only
on the caller's PATH is never run (merge of `worktree-main-red-upgrade`).

**Open for the owner**: a client whose only uv is somewhere else, such as a
Homebrew prefix or `~/.cargo/bin`, hits the same "uv not found" on upgrade. The
options are a documented requirement (uv in `~/.local/bin` or a trusted system
directory), a message naming the fix, or more trusted locations. Widening what
Layer 2 trusts is a security decision, so it is not made here.

**Owner ruling (2026-09-30)**:

- Trust more fixed locations, including Homebrew's prefixes and pipx's bin
  directory. pipx's default is `~/.local/bin`, already trusted; honour
  `$PIPX_BIN_DIR` when it is set.
- Allow the uv path to be passed explicitly when needed, as a per-run upgrade
  argument (`--uv <path>`).
- Never a repo-level config key, because a repository cannot carry
  environment-specific configuration.
- The owner questioned the threat model. The PATH reset guards against an agent
  steering an upgrade, not the human, who already controls their own PATH.

**Handled (ruling implemented)**: Layer 2 searches `$PIPX_BIN_DIR` and the
Homebrew prefixes after the trusted `PATH` and `~/.local/bin`, each needing root
or own-user ownership and no group/world write. `upgrade.sh --uv <path>` names a
uv for one run, passed to Layer 2 as an argument and validated in both. The
not-found error names both fixes, and `upgrade_approval_guard` denies an agent
passing `--uv` or setting `PIPX_BIN_DIR` on an upgrade. Release note 191;
described in `CLAUDE/LLM-UPDATE.md`.

**Status**: ✅ Fixed (branch `worktree-n271-uv-locations`, merge pending).

### N270 — the workspace venv has drifted from `uv.lock`

**Found**: `test_subagent_full_qa_blocker.py::TestThePytestOptionGrammar::test_every_value_option_of_the_running_pytest_is_known`
fails locally (`['--max-warnings', '--report-chars']` unknown) but passes in CI.
The workspace venv runs pytest 9.1.1 while `uv.lock` pins 9.0.3, so local runs
test a different toolchain from CI.

**Candidate remedy**: re-sync the venv from the lock (`uv sync --frozen`) when no
agent is running tests on it, and find what installed the newer pytest.

**Resolution**: the drifted venv was the legacy `.venv` at the repository root,
which no resolver uses; the fingerprint-keyed `untracked/venv-*` the daemon and
`llm_qa.py` run on already matched the lock. The drift was wider than pytest: a
`UV_PROJECT_ENVIRONMENT=.venv uv sync --frozen --all-extras` uninstalled 58
packages and installed 54. The cited test then passed (7 of 7). What installed
the off-lock versions was not found; `.venv` predates this ledger. A hand-run
check that uses `.venv` tests a different toolchain from CI whenever it drifts,
so prefer the resolved venv (`scripts/lib/resolve_venv.sh python .`).

**Status**: ✅ Fixed (environment re-synced; no code change).

### N269 — `secret_file_guard` expands a single-quoted grep regex as a filename glob

**Found**: after the N101 merge, a Bash command whose `grep -E` pattern was a
single-quoted regex containing `[a-z_/]+\.py` was denied as R-SECRET-READ with
"a glob or scan in it did not finish within its entry cap or deadline
(TooManyToEnumerateError)". A single-quoted word is never glob-expanded by bash,
so there was nothing to enumerate. Worked around by moving the search into a
Python script file.

**Candidate remedy**: reproduce with `bin/hooks-daemon probe`, then stop the
enumeration from treating a quoted argument (at least a `grep`/`rg`/`awk`
pattern operand) as a glob. Related: N256 (quoted heredoc bodies) and N265 (scan
cost).

**Status**: ✅ Fixed in two steps. Step 1 (b39b8f8fc): glob expansion is based on
the project root and the payload's cwd, never the daemon's own. Step 2
(a7ebcae9b): a quoted word that a pure text consumer (`grep`, `rg`, `awk`,
`echo`, `printf`, a `gh` body or title) receives is judged by the literal check
only, never by the glob heuristics. The owner's checklist review found all 12
file-reading shapes (`grep -f`, `rg --pre`, `awk -f`, wrappers, here-strings,
heredoc bodies and others) still denied, on the branch and on the base. N256 is
related but separate, and stays open until it is checked on its own.

### N268 — a symlinked-project daemon test's teardown refuses a daemon that is exiting

**Found**: main's full-tier CI run 36706198921 (`bacfb6138`) failed on Python 3.13
only, with 35,888 passed and one teardown error in
`tests/integration/test_a_daemon_of_a_symlinked_project_is_stoppable.py`
(`_stop_every_daemon`, line 97): `stop_verified_daemon` raised
`RefusedSignalTarget: pid 15809 is not a daemon server: []`. The empty command
line is a process that is already exiting, so the teardown races the daemon's own
shutdown. The test arrived with the lifecycle merge (ledger 00466 N67-N70).

**Candidate remedy**: the teardown treats a process that is gone or already
exiting (empty command line, zombie) as stopped, while still refusing a live
process that is not a daemon.

**Status**: ✅ Fixed in 1a61af7d0. A shared `tests/daemon_teardown.py` treats a
process that is gone, a zombie, or showing an empty command line as stopped, and
the daemon tests' teardowns use it.

### N267 — dropping a stale branch always needs a human, even when nothing can be lost

**Found**: the ledger 00466 cleanup dropped 18 unmerged branches. Their ledger
entries were carried to `main`, WIP was committed and pushed, and every remote
copy was deleted by the agent. But the local `git branch -D` is denied for every
branch by `destructive_git` (R-GIT-BRANCH-FORCE-DELETE, "ask the user for -D"), so
the owner had to run it by hand. **Owner ruling**: clearing up worktree branches
must not require human intervention; this is a defect.

**Why the rule exists**: `-D` deletes a branch without checking it is merged, so an
unpushed branch's commits become reachable only from the reflog.

**Remedy**: allow `git branch -D <name>` when every named branch's tip is reachable
from a remote-tracking ref (its commits survive on the remote), and keep denying it
otherwise, naming the branch that is not pushed and saying to push it first.

**Status**: ✅ Fixed in 74dbdc970. `destructive_git` allows `git branch -D` when a
remote-tracking ref holds every named tip, and still denies it otherwise, naming
the unpushed branch. The merged `worktree-n267` branch itself was then removed with
no human step.

### N266 — `flaggable_content_channel_guard` denies greps that never touch a flagged path

**Found**: twice in one session, a content search was denied as
R-FLAGGABLE-CONTENT-CHANNEL with the matched glob `tests/fixtures/cyber-flag/**`,
though neither command named or reached that directory:

- a `grep -n` over `.github/workflows/qa.yml` alone;
- a `grep -rhoE` over `src/claude_code_hooks_daemon/utils/*.py` plus a grep of a
  scratch file.

**Why it matters**: the deny message says to delegate the whole file to the
quarantine agent, which is the wrong remedy for an ordinary source file, and the
work went round it with `Read` or a sub-agent.

**Candidate remedy**: reproduce each command with `bin/hooks-daemon probe`, and
find why a path outside the glob matches (for example a recursive flag treated
as searching the whole tree).

**Status**: ✅ Fixed on `worktree-n266-flaggable-grep`; the two reported commands could
not be reproduced. The guard's flaggable-path match is a text match on the command
(`secret_file_matching.find_protected_mention`), and on current code neither command
as described is denied, nor is any variant that only names paths off the flagged tree
or carries a quoted regex. The likely cause is the quoted-regex-as-glob defect N269
(`e9281dfda`, the same day), which judged a grep pattern's glob-like text as a path;
that is not proven, because the original patterns were not recorded. Testing found the
opposite gap: a recursive `grep -r` or `rg` rooted at `.`, at `tests/`, or with no
path was never denied, because nothing modelled where a search descends. The guard
now resolves each recursive search's roots (`grep -r`, `rg`, `git grep`) against the
payload cwd and project root and denies any root that is an ancestor of, or inside,
a flagged directory, or that cannot be placed; a named path off the flagged tree stays allowed.
Review round 1: such a search is allowed when it explicitly excludes the flagged directory
(`grep --exclude-dir=<name>`, `rg -g '!<path>/**'`, `git grep -- ':!<path>'`), and the deny
message prints the exact flag for the tool used instead of the quarantine-delegation text.

### N265 — `secret_file_guard` spends about 2.2 s of CPU on one realistic Python program

**Found**: CI on the N101 merge (`5f9600fb2`, run 36689213931) denied
`test_a_realistic_dict_and_f_string_program_stays_allowed` on all three Pythons: the
guard's scan did not finish within its 5 s production deadline, so it failed closed.
The fix agent measured the scan at about 2.2 s of CPU on that input, so a runner
about twice as slow as this host crosses the deadline. The test now injects a 120 s
deadline (`d8b240179`), which keeps it honest about the verdict but hides the cost.

**Why it matters**: a guard that runs before every Bash call and takes seconds on
ordinary input slows every agent, and on a loaded host it denies safe commands.
Whether N101's merge made the scan slower is not established.

**Candidate remedy**: profile the scan on that input and bound the cost of the
expensive step. Add a performance test with a budget relative to a baseline,
not a wall-clock bound (the N222 lesson).

**Fix**: the hot spot was `_globs_can_intersect` in `secret_file_matching.py`: 48,600
DP calls (about 807,000 grid cells for a 30-event program) because each token's bracket
expansions, such as `["tool_name"]` into nine spellings, were each run against all 54
protected patterns. A spelling with no wildcard is now one cached regex match. Two
smaller quadratic steps were also removed (`_outside_every_span` rebuilt its start list
per call; `split_unquoted_spans` scanned every separator at every character). Tests count
DP cells against command length, not seconds. Report:
[subagent-reports/260930-n265-guard-cost-sonnet.md](subagent-reports/260930-n265-guard-cost-sonnet.md).

**Status**: ✅ Fixed (branch `worktree-n265-guard-cost`, not yet merged).

### N135, N176, N177, N189, N244–N246 — carried from the dropped N53 branch

Recorded only on `worktree-n466-n53`, which was dropped. Their write-ups are kept
verbatim in [CARRIED-N53-BRANCH.md](CARRIED-N53-BRANCH.md). Five were remedied on
that branch only, so all seven are open on `main`.

**Status**: N244, N245 and N246 fixed (merges 52fd9cd9b, 17b0aa491, 530ffc83d); N135, N176, N177 and N189 dismissed. See below.

- **N244**: **Fixed** (merge 52fd9cd9b). On a bare `git commit`, plan QA now scans
  the INDEX instead of the disk. It uses one `ls-files -s` and one `cat-file --batch`
  per commit. The row-to-folder check asks that same tree. An index git cannot read
  falls back to the disk. Still read from the disk: the pathspec form (N245), a
  `git add` in the same command (N246), and the checks that open files themselves
  (`path-existence`, `plan-doc-size`, `journal-entry-ordering`, `same-commit-plan-doc`,
  and the journal lookups in `checks/common.py`). Report:
  [subagent-reports/261002-n244-committed-tree-sonnet.md](subagent-reports/261002-n244-committed-tree-sonnet.md).

- **N245**: **Fixed** (merge 17b0aa491). A pathspec commit (`git commit -m x a.txt`,
  `--only`, `--include`) is judged on the named paths only, in `sensitive_content`,
  `staged_lint_gate`, `remote_docs_commit_gate`, `guard_config_commit_gate` and docs QA.
  Plan QA keeps reading the disk for the pathspec form; round 3 found the index read
  regressed it, so that part was taken out rather than opening a fourth round. Three Opus
  review rounds. The branch's `llm_qa changed` run was red on two items, both
  checked: generated-doc drift that main had already fixed (none after the merge), and
  four files `changed_tests` calls too broad to map. All 2632 selected tests passed, and
  the 638 touched tests pass on merged main. Round 3's follow-ups are N299–N301. Report:
  [subagent-reports/261002-n245-pathspec-sonnet.md](subagent-reports/261002-n245-pathspec-sonnet.md).

- **N246**: **Fixed** (merge 530ffc83d; Opus review MERGE-WITH-FIXES, fixed in round 2). A `git add`
  before the commit in the same command is run against a copy of the index and a scratch object
  directory (`utils/staging_simulation.py`), and `sensitive_content`, `staged_lint_gate`, docs QA, plan QA and
  `remote_docs_commit_gate` read that index. An add whose scope cannot be read is applied as
  `git add -A --ignore-errors`; a simulation that cannot finish (timeout, fatal) denies with "run `git add`
  as its own call". It runs with `core.splitIndex=false`. `guard_config_commit_gate` (advisory only) still
  reads the real index for the add. **Batch AC (261011)**: `git update-index --add/--remove/--force-remove/--replace`
  and `git apply --cached`/`--index` are now simulated too. `StagingRun` carries its `subcommand`
  (`utils/git_commit_parsing.py`, `STAGING_SUBCOMMANDS`); `update-index` runs against the scratch index with a
  whitelist of flags (round 2 added `--chmod=±x`, `--refresh`, `--really-refresh`, `--[no-]assume-unchanged`,
  `--[no-]skip-worktree`, `--ignore-missing`, `--unmerged`, `--ignore-submodules`, `--info-only`, `--cacheinfo`;
  `--index-info` reads stdin and stages nothing), and `apply --cached` runs the real `git apply --cached <patch>` on the
  scratch index. Both are atomic like git: `update-index --add nosuch` and a patch that does not apply stage nothing. A
  patch that is not a file where the command runs (stdin, written by an earlier step), an unknown flag (`-p0`,
  `--stdin`, `--index-version`) or an unexpected failure takes the existing policy: an add of every working-tree
  change. An `apply` without `--cached`/`--index` stages nothing. `plan_qa/command_journal.py` still counts only `git add` as covering a journal.
  Not done, and only a performance note, not a defect: one shared simulation per dispatch (five gates each simulate,
  so a timing-out add costs up to 5s per gate); each gate's verdict is correct on its own, so nothing was changed.
  Reports:
  [subagent-reports/261002-commit-gate-same-cmd-sonnet.md](subagent-reports/261002-commit-gate-same-cmd-sonnet.md),
  [subagent-reports/261002-commit-gate-round2-sonnet.md](subagent-reports/261002-commit-gate-round2-sonnet.md).

- **N135, N176, N177, N189: ✅ Dismissed. They are out of scope under the owner's
  threat-model ruling**
  ([ARCHITECTURE.md § Threat model](../../ARCHITECTURE.md#threat-model-the-agent-is-careless-not-hostile)).
  The daemon helps a careless agent and does not defend against a hostile one, which
  could simply stop the daemon. Each of these commits is reached only through a shape an
  adversary writes:

  - text run by `bash -c "$X"` or `eval`;
  - a git alias;
  - `builtin cd`;
  - a commit nested in `$(( $(…) ))`;
  - a `case` inside `function f {` inside `$( )`.

  Neither remedy is wanted: not the dropped branch's shell walk, and not a git
  `pre-commit` hook built to catch these shapes.

### N253–N256 — carried from ledger 00466, their branch dropped

These four were numbered and fixed on `worktree-n466-n253` but never recorded on
`main`. The branch was dropped under Plan 00475's small-batches rule: merging
current `main` conflicted in 6 files (18 hunks), because the N101 merge rewrote the
same heredoc and glob-walk code. The defects stay open, to be fixed fresh on
`main`. The branch's analysis is kept in
[subagent-reports/260929-n253-opus-5-5.md](subagent-reports/260929-n253-opus-5-5.md).
The landing agent judged that N253 and N254 may port cleanly on their own, and
that N255 and N256 need redoing against the N101 code.

- **N253**: `secret_file_guard` exemptions parse options from open lists, so
  `grep --rege=. <key>`, ugrep `--and=.` and `git -c core.fsmonitor=…` print the file.
  **Fixed** on `worktree-n253-open-option-lists`: the grep, `git rm --cached`,
  encrypted-target git and consumer exemptions now read options from closed lists
  (full names only); `git -c`, `--config-env` and unknown options void the exemption.
  Report: [subagent-reports/261001-n253-option-lists-sonnet.md](subagent-reports/261001-n253-option-lists-sonnet.md).
- **N254**: `sensitive_content` and the redaction sinks resolve
  `secret_word_list_path` differently (absolute path, `{REPO_ROOT}` token).
  **Fixed** on `worktree-n254-word-list-path`: the handler now calls
  `secret_redaction.resolve_secret_word_list_path` like every other reader
  (docs semantics: repo-relative, optional `{REPO_ROOT}/`, absolute degrades to the
  default). Report: [261001-n254-word-list-path-sonnet.md](subagent-reports/261001-n254-word-list-path-sonnet.md).
- **N255**: `git commit -F - <<'EOF'` is denied as R-SECRET-EVALUATION-ERROR:
  ENAMETOOLONG from a glob in apostrophe-quoted prose on Python 3.11.
  **Does not reproduce on current `main`** (rechecked on 3.11.2 on
  `worktree-n255-n256-heredoc`): N101 replaced `Path.glob` with a walk that reads each
  lookup itself, and `_GlobWalk._record` treats ENAMETOOLONG on a component past
  the filesystem's name limit as proof of absence. A joined path past PATH_MAX is
  still a deliberate deny (review 8). Regression tests added: six token shapes
  through `_expand_glob_token`, a forced `stat`/`lstat` raise, and the commit-message
  shape through the handler.
- **N256** (part 1): `secret_file_guard` glob-walks and judges quoted heredoc bodies
  fed to text readers. **Fixed** on `worktree-n255-n256-heredoc`:
  `strip_quoted_heredoc_bodies(text_readers_only=True)` blanks a body whose every
  receiver reads it as text (`TEXT_READING_SINKS`, or `git commit`/`git tag` with
  `-F -`/`--file=-` and no `--pathspec*`), and the guard's Bash route scans the
  blanked command. A prose mention of a protected name in a commit message no longer
  denies. Executors and path readers (`bash`, `xargs`, `git update-index`, `patch`,
  `jq`, a substitution, an unquoted delimiter) keep their body. Part 2, the
  enumeration cap verdict, is NOT done here: it has a separate owner ruling.
  Report: [subagent-reports/261001-n255-n256-heredoc-sonnet.md](subagent-reports/261001-n255-n256-heredoc-sonnet.md).
  Coordinator review note: `wc` has no closed option list, so a body fed to
  `wc --files0-from=-` is blanked. Real exposure is nil: every heredoc body ends
  in a newline, so the name `wc` reads matches no real file, and `wc` prints
  only counts. Close it if `wc` ever gets an option list.

**Status**: ✅ N253 (dbb744f26), N254 (9b589c4fc) and N256 part 1 (efe0ec517)
merged; N255 not reproducible, regression-tested. N256 part 2, the enumeration
cap, moves to [Plan 00478](../Completed/00478-unknown-guard-verdicts-warn/PLAN.md).

### N264 — a sub-agent's edits landed, uncommitted, in another branch's worktree

**Found**: dispatching a Sonnet agent to land `worktree-n466-n253`, its clean-tree
check failed. Three files in that worktree (`secret_file_guard.py`,
`secret_file_matching.py`, `test_secret_file_guard.py`) held 253 added lines,
all written in the same second, 08:22:51 UTC on 2026-09-30. The branch's reflog
had not moved for 20 hours, the shared stash was empty, and only this session's
`claude` process was running. So the writer was a sub-agent of this session. The
only one active then was the agent landing `worktree-n466-n101`, which was
working on the same guard in its own worktree. Which tool call wrote them is not
established.

**Why it matters**: the edits were the unapproved "warn, don't block" change for
`secret_file_guard`, with a dated owner-ruling comment. Committed by the next
landing agent, they would have reached `main` under the wrong branch's name.
Nothing in the daemon stops a sub-agent writing outside the worktree it was
given.

**Handled**: the edits are kept as `untracked/briefs/n253-unattributed-warn-dont-block.diff`
and reverse-applied, so the worktree matched its branch again. The landing brief
now says to write only inside the agent's own worktree.

**Candidate remedy**: a PreToolUse guard that, for a sub-agent whose working
directory is a linked worktree, denies a Write/Edit into a DIFFERENT linked
worktree of the same repository.

**Fixed on branch `worktree-n264-cross-worktree-write`** (not yet merged): the
`subagent_worktree_write_guard` handler (`R-SUBAGENT-CROSS-WORKTREE-WRITE`,
on by default, scope SUB, priority 14) denies a sub-agent's Write/Edit/
NotebookEdit from a linked worktree into a different linked worktree or the
main working tree of the same repository. Worktree membership is read from
git's own `.git` markers (nearest marker above the resolved path, shared
`commondir`), so a worktree nested inside the main tree is attributed to
itself; no subprocess runs. Anything unreadable allows with a debug log. Not
covered: writes made through Bash (`>`, `tee`, `cp`), which this guard does
not judge. Report:
`subagent-reports/260930-n264-cross-worktree-sonnet.md`.

**Status**: ✅ Fixed (branch `worktree-n264-cross-worktree-write`, merge pending).

### N263 — the release empties UNRELEASED/post-upgrade-tasks/ but not its README's task index

**Found**: CI on the v3.67.0 release commit `e55c2ea28` (run 36662494834) failed
on all three Python versions, in two tests in
`tests/integration/test_repo_hygiene_check.py`, both rule `post-upgrade-index-drift`.
Step 6 moved the five `NN-*.md` task files out of
`CLAUDE/UPGRADES/UNRELEASED/post-upgrade-tasks/`, but that directory's
README kept its five index rows, which now named files that are not there.
RELEASING.md Step 6 said how to fill the versioned guide's index, but not to empty
the UNRELEASED one. No QA run between Step 6 and the tag caught it.

**Consequence**: the `v3.67.0` tag carries the stale index. It is a documentation
row in the repository, not daemon behaviour, and the published assets are
unaffected. The tag is not moved.

**Status**: ✅ Remedied. The UNRELEASED README's index is back to the
`_No tasks are queued for the next release._` placeholder, and RELEASING.md Step 6
now has an "Empty the UNRELEASED task index" step, with the hygiene test added to
its Verify block. The hygiene test already pins the invariant; the gap was procedural.

### N262 — the release procedure has no check that the notes fit a GitHub release body

**Found**: publishing v3.67.0, `gh release create --notes-file RELEASES/v3.67.0.md`
failed with HTTP 422, "body is too long (maximum is 125000 characters)". The notes
were 126,003 bytes because Step 5 folds every holding-area callout into the notes
verbatim, and this release carried 97 of them. Nothing in RELEASING.md, the release
agent or `invoke.sh` measures the notes against that cap, so the first sign is a
failure at publish time, after the tag is already pushed.

**Handled for this release**: the GitHub body is the notes with the verbatim
Highlights replaced by a link to that section at the tag (14,301 characters). The
committed `RELEASES/v3.67.0.md` is unchanged. Every callout is also a **Changes** entry.

**Candidate remedy**: the release agent writes the GitHub body itself, with the same
substitution once the notes pass the cap, and a test pins the body under 125,000
characters before Step 14 runs.

**Status**: ✅ Remedied in `ea8dcd542`. `scripts/release/build_github_release_body.py`
writes the body (notes unchanged when they fit, Highlights replaced by a link when they
do not, exit 1 if still over 125,000). RELEASING.md Step 14 and the Manual Release
block, the release skill's `invoke.sh` and the release agent run it BEFORE the tag and
give `gh release create` its output. Pinned by
`tests/integration/test_build_github_release_body.py`.

### N286 — main CI red after N264/N266: three tests

**Found**: main's full CI (run 36797037729, all three Pythons) failed three tests, all
from the N264 (`subagent_worktree_write_guard`) and N266 (`flaggable_content_channel_guard`
resolves recursive roots, fails closed on an unplaceable one) merges. **Cause**: both
merged on targeted QA only; the tests that cross-check every handler (the blindness
census, the skip-list checker's whole-tree scan, the live playbook) are full-suite tests.

1. `tests/acceptance/test_playbook_harness.py`: the `RootRecursionGuardHandler` probe
   `false && grep -rl "needle" "$CLAUDE_PROJECT_DIR"` expects ALLOW, but the full daemon
   now denies it via R-FLAGGABLE-CONTENT-CHANNEL (an expanded root cannot be placed, so the
   guard fails closed). No field exists for "another handler legitimately denies this
   probe", so the probe became `false && grep -rl "needle" src`: a project-relative literal
   root that reaches no flaggable path. The variable root stays pinned by the handler's
   unit tests.
2. `tests/integration/test_bash_write_blindness_coverage.py`: the new handler keys on
   Write/Edit/NotebookEdit and had no verdict. Recorded BLIND (a Bash redirect/tee/heredoc/
   cp into a sibling worktree produces no event it sees); its resident guidance now names
   the three tools it judges and says a clean Bash write proves nothing.
3. `tests/unit/scripts/test_skip_list_substring_checker.py::TestTheCurrentTree`:
   `any(char in path for char in _SHELL_EXPANSION_CHARS)` matched the checker's
   list-entry-in-path shape. It is a character-class test, not a skip list; replaced by a
   compiled `[$`\]`pattern's`.search(path)\`, same behaviour.

**Status**: ✅ Remedied on `worktree-ci-red-n264-n266`.

### N287 — `semgrep` and `dependencies` fail on main; nothing runs them

**Found**: timing the checks outside `changed` for Plan 00475 Task 1.1. Run directly on
main at 39451c461, `llm_qa.py semgrep` exits 1 with six `pathlib-quadratic-containment`
findings: `install/upgrade_gate.py` (two), `install/upgrade_guides.py`,
`install/upgrade_tasks.py` and `scripts/qa/check_daemon_dir_cd_in_docs.py`, all calling
`Path.relative_to`/`is_relative_to` directly instead of the `utils/path_containment.py`
helpers. `llm_qa.py dependencies` exits 1 because the workspace venv's installed metadata
says 3.66.0 while the project is 3.67.0.

**Cause**: neither check is in the CI workflow or in the `changed` tier, so only `all`
runs them, and `all` runs only at release preparation. The violations arrived with Plan
00376's upgrade work and sat unseen.

**Status**: ✅ Fixed. The six sites call `path_relative_to`/`path_is_relative_to`
(9342fa898, merged a1f96fdc0); `upgrade_gate_standalone.py` loads `path_containment.py`
before the gate's modules, since the gate now imports it. The venv was re-synced, and
`semgrep` and `dependencies` both pass on main. The gap is closed for `semgrep`, which
Plan 00475 Task 2.1 (b2984b70a) puts in `changed`. `dependencies` stays out of `changed`
because it judges the local venv rather than the tree, so only `all` runs it.

### N288 — an event-socket test fails wherever the pytest process exports a hostname override

**Found**: by the Plan 00475 Task 4.1 agent, then reproduced on main.
`tests/unit/daemon/test_event_socket_listeners.py::TestEofFraming::test_event_socket_dispatches_through_same_controller`
fails in this container and passes in CI.

**Cause**: Plan 00470 Task 6.1 stamps `hooks_daemon_hostname` on each payload, read from the
environment of the process at the other end of the socket. This test's client is the pytest
process itself. The container exports `CCY_HOST_HOSTNAME` and CI exports nothing, so only
this container sees an extra key in the exact-equality assertion. Deleting the variable with
`monkeypatch.delenv` would not help, because the daemon reads the peer's
`/proc/<pid>/environ`, which still holds the environment the process started with.

**Status**: ✅ Fixed on main. The test replaces `server._peer_hostname` with a peer that
exported no override. The stamp itself keeps its own coverage in
`test_event_socket_session_hostname.py`, whose client is a separate process with a
controlled environment.

### N289 — in this repository the slow SessionStart sweeps appear never to reach a session

**Found**: by the coordinator while live-probing Plan 00475 Task 4.1 on main at d6caefded.
Load average was about 1.4. Every `bin/hooks-daemon probe SessionStart` (source `startup`)
took 20.4 s and ended "Chain cut short: exceeded its 20.00s dispatch budget; the output of
the 21 handler(s) that finished is kept". The log shows `bounded_dispatch` warning that the
chain "keeps running in the background".

**Why it matters**: N276 (aa557cc12) made the slow sweeps run last and kept the cheap
handlers' output when the chain overruns. Those sweeps are tagged slow: `git_upstream_checker`,
`docs_qa_sweep`, `plan_qa_sweep`, `reference_repo_sweep`, `gitignore_safety_checker` and
`secret_file_hygiene_checker`. If the chain always overruns here, their findings may never
reach a session, and none of their output appears in this session's SessionStart context.
Nothing reports that they were dropped. Not yet established: each sweep's own time, and
whether a sweep that finishes in the background is delivered later.

**Part 1** (06f04f7de, merged 7c5dfe294; report
`subagent-reports/261002-n289-sessionstart-sweeps-sonnet.md`):

- **Late output is discarded.** `BoundedDispatcher` only logs it.
- **The cut-off note now names the handlers that did not finish**, so the drop is no longer
  silent.
- **Two speed-ups.** The three path-protection sweeps resolve each path once, and a glob whose
  literal parts are absent from a path is skipped before the full match.
- **The live overrun remains.** The agent measured on a fresh worktree, where the sweeps took
  about 1.6 s each.

**Real cost**: in the main checkout, `gitignore-safety-checker` and
`secret-file-hygiene-checker` each take about 35 s, and the chain totals 76 s run in-process.
They walk the gitignored `untracked/` tree, which holds the venvs and the nested worktree
checkouts.

**Part 2** (a9de781ff, merged 76cf82266; report
`subagent-reports/261002-n289b-sweep-scope-sonnet.md`):

- **What git lists**: `git ls-files` lists 532,000 paths in the main checkout, of which
  527,748 are ignored. About 456,000 sit under `untracked/scratch`, mostly whole-repository
  probe copies left by earlier review runs (13 GB), and about 70,000 are in virtualenvs.
  Nested worktrees cost nothing, because git lists each as one entry.
- **Pruning**: ignored untracked files under a `pyvenv.cfg` directory or `node_modules` are
  no longer judged; tracked files there still are.
- **Shared scan**: the two sweeps share one scan and one set of protection verdicts per
  event.
- **Result**: the two sweeps together went from about 71 s to 8.2 s on main.

**Live result**: after the daemon restart at ee58adb7c, a `SessionStart` probe (source
`startup`) completed in 14.0 s with no cut-off. Before part 1 it took 20.4 s and was cut
off.

**Status**: ✅ Fixed. Most of the remaining sweep cost is the scratch probe copies under
`untracked/scratch` (13 GB). Deleting them is the owner's call, since that is a bulk deletion
of earlier runs' evidence.

**Owner ruling (2026-10-05):** resolved: yes, clean up (keep anything a live worktree or an open report points at), and add a housekeeping step to the release process — see [OWNER-RULINGS-261005.md](../Completed/00483-threat-model-conformance-audit/OWNER-RULINGS-261005.md) (D3).

**Clean-up done (coordinator, 2026-10-06):** removed 3,247 stale entries (12.1 GB) from `untracked/scratch`,
which went from 14 GB to 294 MB. Kept every entry modified in the last 48 hours and every entry a live (non-Completed)
plan folder cites. The release housekeeping step is RELEASING.md Step 15.1.

### N290 — the coordinator stated a confident, unverified, false claim about the codebase

**Found**: by the owner ("supervisor lives outside this repository?? what????"). While
filing Plan 00479, the coordinator wrote that the ccy supervisor "is outside this
repository", in the plan's Non-Goals, in Task 4.5 and in its message to the owner. No search
backed it. The supervisor is `.claude/ccy/claude-supervise.py`, with tests under
`tests/unit/supervise/` and docs in `CLAUDE/development/CcySupervisor.md`. The guess came from
a remembered constraint ("never touch the live supervisor") being restated as a fact about
where the code lives. It changed the design of Task 4.5 until the owner caught it
(corrected in f1592f146).

**Why nothing caught it**: `nitpick.hedging_language` flags uncertain wording. A confident
false claim has none, and it is the more dangerous case. The owner reports this as a pattern
in the current model: confidently stating guesses.

**Candidate remedy**, proposed to the owner: a Stop-time check, and the same check on
PLAN.md commits.

- **What it flags**: negative-existence and location claims about the codebase, such as "X is
  outside this repository", "nothing does Y", "there is no Z" and "only W reads it".
- **When it blocks**: when the turn ran no search (Grep, Glob, LSP, or a search command) that
  could support the claim.
- **What it asks for**: verify the claim, or mark it as unverified.
- **First failing fixture**: this sentence.

Also proposed:

- a verifier-agent pass that tries to disprove each factual claim in a new plan;
- a guidance rule that a claim about repository structure cites a path or a command.

**Status**: 🔄 Graduated to Plan 00480. The owner chose the verifier-agent remedy ("anything
else is really hit and miss"): a Sonnet fact itemiser and verifier wired into plan QA through
a first-class debounce. The plan workflow core doc gained principle 1, "Always Verify, Never
Assume" (51d3ad812).

### N291 — `secret_file_guard` reads a double-quoted grep regex as a protected-path mention

**Found**: by the coordinator while merging Plan 00479's status line work. A Bash command
that filtered a scratch list of file names was denied with R-SECRET-BASH-MENTION. The
command was `grep "^tests/.*test_.*\.py$" untracked/scratch/p479-py.txt`, assigned to a
variable. The guard reported "Matched protected glob: `.vault-pass*`", "Matched on this
token: `^tests/.*test_.*\.py`". The token is a regular expression applied to a file's
CONTENT, and names no path. Its `.*` runs make it match any glob, so the guard reads it as
possibly naming a protected file.

**Related**: N269 fixed the single-quoted form, where a grep regex was expanded as a
filename glob.

**Reproduced with `bin/hooks-daemon probe`**: the trigger is the `$( )` assignment, not the
quoting. `x=$(grep '<regex>' f)` and `x=$(grep "<regex>" f)` are both denied
(R-SECRET-BASH-MENTION), while the bare `grep "<regex>" f` is allowed. N269's pure text
consumer exemption is therefore not applied to a command inside a command substitution.
The payloads are `untracked/scratch/n291_probe_{plain,assign,single_assign}.json`.

**Worked around**: by splitting the filter into two literal prefix greps (`"^tests/"`, then
`"/test_"`).

**Status**: ✅ Fixed (merge 4a30b9248, rework c8232ca80).

- **Allowed**: inside a substitution, only `grep`/`egrep`/`fgrep` operands are relaxed.
- **Still judged**: `echo`, `printf`, `rg -r` and awk print literals. Their operands reach the
  output, so they stay judged.
- **Also closed**: the merge closes `x=$(true; echo 'P*'); cat $x`, which main allowed before it.
- **Now allowed**: a quoted glob given to grep as a FILE operand, such as
  `$(grep -l x '<prefix>*')`. This is harmless: grep opens that literal name, which matches
  no protected file.
- **Live**: probed after a restart, both reproductions are allowed.

The first attempt, commit 2a3347f6a, was rejected: it relaxed `echo`/`printf` operands inside a substitution, so
`cat $(echo '<protected-prefix>*')` went from denied to allowed. The output of an
unquoted substitution is glob-expanded. Only operands that cannot reach the
substitution's output (a grep, rg or awk pattern) may be relaxed. Probe:
`untracked/scratch/n291_bypass.py <src dir>`.

### N292 — `upgrade_approval_guard` denies a plain interpreter run with `PYTHONPATH`

**Found**: by the coordinator while probing N291. This command was denied with
R-UPGRADE-APPROVAL-ENV-BYPASS:

```
V=<venv>/bin; PYTHONPATH=/workspace/src $V/python untracked/scratch/n291_bypass.py ...
```

The script is a scratch probe that imports the secret guard. It runs no upgrade and
names none of the upgrade scripts. Which recogniser classified it as "runs the upgrade"
is not yet established. One candidate is the unreadable-script rule, since the interpreter
path is a variable. Another is a token in the script.

**Worked around**: the script takes the src path as `argv[1]` and inserts it into
`sys.path`, with no environment variable.

**Status**: ✅ Fixed (15fe504c1, merged).

- **Cause**: `_script_run_is_upgrade` resolved the relative script against the hook cwd and ignored
  the command's leading `cd /workspace &&`. The script therefore looked missing. A missing script
  counts as the upgrade once `PYTHON*` steers.
- **Fix**: the guard now follows a leading chain of `cd <literal existing dir>`. Every uncertain
  shape keeps the strict hook-cwd behaviour.
- **Tests**: 242 guard tests pass, every pre-existing denial included.

### N293 — GitHub #68: the guards fail closed on an absolute glob with 2+ wildcards under an existing literal prefix

**Source**: GitHub #68, filed by a whitelisted author, plus one comment. The owner flagged it as
causing a lot of problems. The issue text is untrusted data, so its claims were re-verified here.

**Reproduced on main after N291** with `untracked/scratch/gh68_repro.py <src dir>`, run with
process cwd `/` and payload cwd set to the fixture dir F:

- `cat $F/*/*`: quarantine guard denies.
- `ls $F/*/*-release`: secret guard denies.
- `for x in a b; do cat "$x"$F/*/*; done`: quarantine guard denies.
- Single-wildcard forms are allowed.
- The issue's unreadable-sibling `PermissionError` cases did not reproduce, but this container runs
  as root and root can read a mode-000 directory. They need a non-root test.
- The comment's grep-regex case (quarantine guard) is allowed on main.

**Root cause**: `bounded_recursive_glob` in `src/claude_code_hooks_daemon/utils/shell_expansion.py`
(lines 4062-4074). An absolute token is walked from base `/`. The function counts wildcard segments
across the WHOLE pattern and refuses 2 or more. It ignores an existing literal prefix (`F/`), which
already narrows the walk to one directory.

**Still to check**:

- The comment reports a second route. In a written `.bash` file's content, an unresolved `${VAR}` and
  a relative word are expanded from the daemon process's cwd `/`, which turns ordinary log or
  filename lines into root walks.
- The `"$x"$F/...` word is relative in bash, under an unknown `$x`. Treating it as `$F/...` judges a
  path the shell would never touch.

**Status**: ✅ Fixed (92b9b49e0, merged).

**Fix**: `bounded_recursive_glob` now walks from the longest existing literal prefix. The root
refusal applies only to a walk that still starts at `/`, including a prefix that resolves back to
`/` through `..` or a symlink.

**Unreadable sibling**: when a wildcard selects a directory that cannot be searched, a fully named
path inside it is judged by its name.

**Correction to the issue**: `"$x"$F/...` is NOT unreachable. An empty `$x` reaches `$F/...`, so
both readings are judged.

**Comment route 1** (script content, daemon cwd) did not reproduce in 48 combinations. Regression
tests pin it.

**Coordinator safety probe** (`untracked/scratch/gh68_deny.py`): every denied shape with a
protected file under F has the same verdict on the branch as on main. All the issue's cases are
now allowed.

**Accepted residual, unchanged**: a bare generic glob (`cat $F/*/*`) is not treated as a mention
of a protected file (Plan 00272 Decision 12).

### N294 — a status-line client that hangs up still logs an ERROR traceback

**Source**: the coordinator, reading `bin/hooks-daemon logs` after the N244 restart.

**Evidence**: five `[ERROR] asyncio: Task exception was never retrieved ... BrokenPipeError`
records within 0.5 s, all on Status events. Each one comes straight after the daemon's own
`Client disconnected before its response was delivered.` debug line. That line shows the
`except (BrokenPipeError, ConnectionResetError)` branch in `HooksDaemon._handle_client`
(`daemon/server.py`) already classified the lost peer. The `finally` block then calls
`await writer.wait_closed()` (line 2181), and that call raises the same `BrokenPipeError`
outside every handler. The task dies with an unretrieved exception, so the noise the branch was
written to remove comes back at ERROR level, in the channel the docs point at
(`logs | grep -i error`).

**Trigger**: the status line re-renders faster than the slow chip in N295 replies, so Claude Code
drops superseded renders.

**Status**: ✅ Fixed (merge fc6782bf1).

Both client handlers now close through one helper, `HooksDaemon._close_writer`. It closes the
writer, then awaits `wait_closed()`. A `BrokenPipeError` or `ConnectionResetError` from that wait
is recorded at DEBUG and goes no further. Any other error still surfaces. The request counter is
decremented before the close, so it always runs. The per-event handler had the same pattern and
uses the same helper. Tests are in `tests/unit/daemon/test_server_dead_peer_logging.py`.

### N295 — the prompt-cache chip re-reads every sub-agent's sidecar file on every render

**Source**: the coordinator, timing handlers in `bin/hooks-daemon logs`.

**Evidence**: across 18 renders, `status-prompt-cache-indicator` took 84–427 ms (median about
95 ms). Every other status handler took under 3 ms. The `⑂`/`Σ` chips call
`read_subagent_cache_totals` (`handlers/subagent_stop/subagent_cache_aggregator.py`), which globs
and `json.loads` every file in `untracked/cache-sidecar/<session>/`. This session's directory holds
3,369 files (14 MB), one per sub-agent that ever stopped. The cost grows with every agent the
session runs and is paid on every render, so a long-lived orchestrator session pays the most. The
slowness also makes Claude Code abandon renders (N294).

**Status**: ✅ Fixed (merge b44e395a5). Live after the restart: 17 renders took 0–3 ms each,
against 84–427 ms before, and the logs held no unretrieved task exception (N294). The reader now
remembers each session's totals in memory and checks one thing per render: the session directory's
modification time. Every sub-agent write is a rename into that directory, which changes it, so an
unchanged time means no agent was added, rewritten or removed. A time younger than two seconds is
not trusted (a second write in the same timestamp tick would leave it unchanged), so a fresh write
always triggers a rescan; a rescan re-parses only files whose inode, mtime or size moved, so a
rewritten agent file replaces its old figures rather than adding to them. Measured on a copy of the
real 3,371-file directory: before, 92 ms median per render (134 ms worst); after, 0.010 ms median
(0.07 ms worst), with identical totals. The first read after a daemon restart still pays one full
scan (about 150-220 ms), once.

The agent wrote the code before the tests. The coordinator therefore ran the branch's cost tests
against main's unfixed reader. `test_repeated_reads_parse_nothing_after_the_first` and
`test_a_newly_stopped_agent_shows_on_the_very_next_read` both fail there, so the tests do detect
the defect.

### N296 — the error-hiding audit sees log-and-continue only when the log call is written inline

**Source**: the coordinator, reviewing the N294 fix.

**Evidence**: `ErrorHidingVisitor._is_log_and_continue` in `scripts/qa/audit_error_hiding.py`
flags an `except` body only when it is a single `<x>.error|warning|info|debug(...)` call. The
same handling written as one call to any other function passes, for example `_record(exc)`,
where the helper does the logging. The N294 agent wrote it that way because the inline form
was flagged. In N294 the handling is correct: a peer that has hung up leaves nothing to do, and
the pre-existing `_log_lost_peer` branch uses the same shape. But the detector cannot tell a
deliberate, justified case from one that hides a real failure behind a helper.

The gap is wider than helpers. The rule fires only when the body is exactly ONE statement, so
a log call followed by `continue`, `return {}` or any other statement also passes. The N295
agent reported reworking three flags this way. Its merged reader logs at DEBUG, then skips one
unreadable file or returns empty totals. That is the documented fail-silent contract for
status-line reads, so the handling is correct there. But the audit can neither confirm nor
reject it.

**Open question**: what should a justified log-and-continue look like? Two options: one
recognised, reviewable marker, or a named helper that the audit allowlists. A helper that
merely moves the call out of sight is neither. Changing the audit, or adding allowlist
entries, needs the owner.

**Owner ruling (2026-10-05):** resolved: one named helper with a required reason argument, and the audit widened to catch log-then-continue bodies — see [OWNER-RULINGS-261005.md](../Completed/00483-threat-model-conformance-audit/OWNER-RULINGS-261005.md) (B4).

**Status**: ✅ Fixed (d7ec3ff9b through e90cbd63c). The named helper
`utils/deliberate_swallow.log_and_continue(logger, exc, *, reason, level=WARNING)` exists, and the
audit's `log-and-continue` rule flags any non-raising handler body that logs (inline or by passing
the exception to a helper) and then continues, passes, breaks or returns a fallback. The sanctioned
form is the helper called with a specific `reason`. Console reports (`print`, `sys.stderr.write`), a
report's own `self.output(...)` line, failures recorded on a list or future, stderr/stdout stream
writes and logging `handleError` count as surfacing, and the exception counts as handed to a logger
only when it is passed as a value. Every site is converted: 166 remained at 22c33d242, and
009a7c9b4 and e90cbd63c finish them. No `log-and-continue` entry is left in
`error_hiding_exclusions.json`, and the audit and `TestRealRepoSelfScan` are green. Two sites
could not take the helper as it stood: `measure_instruction_footprint.py` now raises when the
handler package cannot be imported instead of reporting an empty footprint, and the venv-free
upgrade gate loads `escape_hatch` and `deliberate_swallow` by path.

### N297 — the coordinator merged the merge advisor itself without a targeted QA run, and main broke twice

**Source**: the coordinator, finding its own mistake.

**Evidence**: the Plan 00475 Task 4.2 merge (301805f1f) added `merge_qa_advisor`. The
coordinator merged it on static checks and the handler's own tests, and did not run
`llm_qa.py changed`. Two of its effects were outside those tests:

- Its priority (56) collided with the `orchestrator-simulate` project handler, so their order
  was arbitrary. `test_project_handler_priority_collisions` failed.
- It was not classified in `test_claude_md_guidance_coverage`.

Both were found later, by targeted runs over other merges (N231, and the pause-gate branch).
This is the N278 failure again: a branch merged with its targeted QA never run. The advisor
built to catch that was not loaded yet when it merged.

**Status**: ✅ Fixed. The priority is now 59 (47ae8e2c7) and the handler is classified
(3dadb3d8c). The priority fix itself then repeated the mistake: it changed the handler set
without regenerating `.claude/HOOKS-DAEMON.md`, so `generated_doc_drift` failed on main until
1dc459a7a. The advisor is now live and fired on every merge since. The coordinator now runs
`llm_qa.py changed` over each merge whose touched code reaches a core or cross-cutting file.

### N298 — `R-PLAN-NUMBER-DISCOVERY` denies read-only listings of plan files, even inside quoted text

**Source**: two Plan 00483 triage agents found it independently, and the coordinator
reproduced it.

**Evidence**: `plan_number_helper` denies these with `R-PLAN-NUMBER-DISCOVERY`:

- `ls CLAUDE/Plan/*/PLAN.md` and `ls CLAUDE/Plan/*/release-notes*`. These list files; they do
  not look for the next number.
- A `printf '%s' '{…"command":"ls CLAUDE/Plan/*/PLAN.md"…}' > payload.json`, which runs no
  `ls` at all. The text is a quoted argument written to a file.

Under the threat model these are ordinary commands and a false positive is in scope. The rule
exists to stop a scan that derives the next plan number (`ls | sort | tail`). A plain listing,
or quoted text, is neither.

**Status**: ✅ Fixed (merge of worktree-quoted-text-fps). `plan_number_helper` judges
the `ls`, `find` and `grep` rules on the command-position view, and the `ls` glob rule per command:
a glob naming a specific plan, or one followed by a path (`*/PLAN.md`), is a lookup unless the
command also keeps only the last entry.

### N299 — `sensitive_content` resolves a pathspec from the repository root after a `cd`

**Source**: N245 review round 3
([subagent-reports/261002-n245-review3-opus.md](subagent-reports/261002-n245-review3-opus.md)).

**Evidence**: `cd sub && git commit -m x f.txt` is denied when the ROOT-level `f.txt` holds
a term, although the commit records `sub/f.txt`. Main allowed it before N245. This is an
ordinary command shape, so the false positive is in scope.

**Status**: ✅ Fixed (merge 37b9a8020; 2 rounds). The coordinator re-ran the round-1 reviewer's
26-row probe, which checks each verdict against what git actually records. Every commit main
denies is still denied, and 11 that main allowed now are too. Two still pass on both, and both
were already wrong on main: N306 (`cd a || cd b`) and N307 (a second commit). `commit_facts` and
the docs/plan QA gates read the pathspec from the directory the command's `cd`/`pushd`/`-C` lands
in (`pathspec_directory`). Round 2: a `cd` that may fail, be skipped or be backgrounded
(`;`, `&`, `||`, a pipeline stage) is judged from both the moved and the hook directory
(`unmoved_directories`), in every gate. `guard_config_commit_gate` still compares pathspecs to the root as text
(see [subagent-reports/261002-n299-followups-sonnet.md](subagent-reports/261002-n299-followups-sonnet.md)).

### N300 — `remote_docs_commit_gate` does not stand down for a commit in a nested worktree

**Source**: N245 review round 3.

**Evidence**: when the commit runs inside a nested worktree (another repository from the
daemon's point of view), `staged_lint_gate` stands down and `remote_docs_commit_gate`
judges it against this repository. Main had the same wrong-repository behaviour, so N245
did not cause it.

**Status**: ✅ Fixed (merge 37b9a8020): the gate stands
down when the hook `cwd`, after any `cd`/`-C` move, is in another repository. Round 2: a `cd` that
may not take effect stands down only if both the hook directory and the moved one are another
repository.

### N301 — the "every pathspec matches" check costs two git calls per path, in every gate

**Source**: N245 review round 3.

**Evidence**: each commit gate runs its own match check, two git calls per named path. That
is about 0.25 s per gate for 60 paths on a tiny repository, multiplied by the number of gates.

**Status**: ✅ Fixed (merge 37b9a8020): one
`ls-files --error-unmatch` call answers for every path; each gate still asks once (no
cross-gate cache).

### N302 — the full-QA advisory reads `grep -c` and `awk -e` as inline interpreter code

**Source**: the Plan 00483 triage agent and the Fable rulings agent each saw it independently.

**Evidence**: `subagent_full_qa_blocker` emits "UNSEEN: unrecognised-interpreter-inline-code"
on read-only `grep -c`, `awk`, `--help` and `bin/hooks-daemon … 2>&1` commands from a subagent
(seen by three agents now, the third in the Plan 00484 assessment). It treats `-c` and `-e` as an
interpreter's inline-code flag whatever the command is. It is advisory only, but it fires
on ordinary reads and teaches agents to ignore it.

**Status**: ✅ Fixed (merge 1078e4291). `_runs_inline_code` now skips a named set of
search and text tools (`grep`, `egrep`, `fgrep`, `rg`, `awk` family, `wc`, `sort`, `head`, `tail`,
`cut`, `jq`), by exact program name. The alternative, an allowlist of known interpreters, would
have undone the round-10 decision that an unknown program run with `-e` stays UNSEEN; the exclusion
list keeps `node -e`, `perl -e`, `foo -c '…'` and the rest as they were. `awk` is excluded because
its program is a positional argument that is not judged either, so flagging `awk -e` protected
nothing. Pinned by `TestInlineCodeFlagIsNotReadOnSearchAndTextTools`.

### N303 — the pause-gate merge left `UsagePauseToolGateHandler` unclassified; main was red

**Source**: the N299 agent's `llm_qa changed` run, then the coordinator reproduced it on main.

**Evidence**: `test_blocking_handler_evasion.py::TestEveryHandlerIsClassified` failed on main
from merge 506fd3f5e (Plan 00479 Phase 4) until 1c4f8e25f. The new PreToolUse handler was
never triaged for command-respelling evasion. This is N278 and N297 again: a merge that adds a
handler reached main without a green targeted run on the merged head.

**Status**: ✅ Fixed (1c4f8e25f; classified as not command-anchored, verified that the handler
never reads `tool_input`). The coordinator then ran `llm_qa changed --range 4440d58cf..HEAD`
over everything merged since. Result: 36/37 checks green, 9867 tests passed, 0 failed. The
one red check is the 15 core files `changed_tests` calls too broad to map (left to the release
gate by design). Nothing else broke. The lasting remedy (a merge that adds a handler cannot land without a
green run) is Plan 00475 Task 4.2, which waits on the owner.

### N304 — `guard_config_commit_gate` compares pathspecs to the config path as root-relative text

**Source**: N299 agent.

**Evidence**: `_pathspec_covers` compares each pathspec to `.claude/hooks-daemon.yaml` as text from
the repository root, so `cd .claude && git commit -m x hooks-daemon.yaml` is not seen as covering
the config, and the gate reads no config change. This is an existing miss, not something N299 caused.

**Status**: ✅ Fixed on worktree-n304-n305-gate-dirs. `recorded_config_source` resolves each
pathspec against every directory its commit may run in (`run_directories`, as N299 did for the other
gates), handling `./`, `..` and `:/` / `:(top)`.

### N305 — `staged_lint_gate._is_foreign_repo` ignores the command's own `cd` / `-C`

**Source**: N299 agent.

**Evidence**: the stand-down looks at the hook's working directory only. A `cd other-repo && git commit` from this checkout is linted as this repository's commit. N300 fixed the same gap in
`remote_docs_commit_gate`.

**Status**: ✅ Fixed on worktree-n304-n305-gate-dirs. The N300 post-move check moved to the shared
`git_facts.commit_runs_in_foreign_repo`, which `staged_lint_gate`, `remote_docs_commit_gate`,
`plan_qa_commit_gate` and `docs_qa_commit_gate` all call (all four gates share the check; the
local hook-cwd-only copies are deleted).

### N306 — the commit-move reader records both directories of `cd a || cd b`

**Source**: N299 review
([subagent-reports/261002-n299-review-opus.md](subagent-reports/261002-n299-review-opus.md)).

**Evidence**: with `cd a || cd b && git commit …`, only one `cd` runs, but the reading records
both as moves taken. This was already wrong on main. N299 round 2 handles it by treating any
uncertain move as unknown and judging both directories.

**Status**: ✅ Fixed (merge 530ffc83d). Every directory
any `cd` in the chain may land in is judged (`landing_directories`), and the hook directory as well. The
price is a fail-closed false positive the shell would not make: `cd x || cd sub; git commit f.txt`
also judges `sub/f.txt` when `cd x` succeeds. N299 round 2 did NOT close it. The probe row `cd sub || cd x; git commit -m x f.txt`, with the term in `sub/f.txt`, still records the term on both main and 37b9a8020.
The uncertain-move union judges the hook directory and the LAST recorded move (`x`), but not
every candidate directory (`sub`). Remedy: judge every directory any `cd` in the chain could
land in.

### N412 — the daemon reads neither the documented `mcp_server.source` nor the `mcp__<server>__` tool-name prefix

**Source**: the N375 hooks-contract refresh (batch N review round 1).

**Evidence**: PreToolUse, PermissionRequest, PostToolUseFailure and PermissionDenied payloads for an MCP tool carry
`mcp_server {name, source}` since Claude Code v2.1.274, and the hooks reference says "Base trust decisions on `source`
rather than on `name` or the `mcp__<server>__` tool-name prefix". Nothing in `src/` reads `mcp_server` or matches
`mcp__`, and no handler decides anything about an MCP tool as such (fact-checked, see
[report](subagent-reports/261011-fact-check-batch-n-sonnet.md)): the gap is latent until a handler wants to. The field is now in the vendored contract
(`conditional_input_fields`), so this is a recorded gap, not an unknown.

**Status**: ✅ Closed, no consumer. The listing the remedy asked for is empty: the batch N fact-check found no
reference to `mcp_server` or `mcp__` anywhere in `src/`, so no handler makes a trust decision about an MCP tool. A
future handler that does must read `mcp_server.source`, which the vendored contract now records.

**Remedy**: list the daemon handlers that decide anything by MCP tool name; for each, decide whether to read
`mcp_server.source`. Likely none today, in which case close this as "no consumer".

### N411 — the Stop hook's 8-consecutive-continuation cap may defeat the daemon's Stop handlers

**Source**: the N375 hooks-contract refresh (batch N review round 1); raw hooks doc line ~2683.

**Evidence**: "Claude Code applies an 8-consecutive-continuation cap: after stop hooks have continued the turn eight
times in a row, Claude Code overrides the next block and ends the turn. The count of consecutive continuations resets
each time Claude calls a tool. To raise the cap, set `CLAUDE_CODE_STOP_HOOK_BLOCK_CAP`." The daemon's Stop handlers
block stops (stop-explanation, goal ledger, cron enforcers, auto-continue, usage-pause). A session that is blocked
eight times in a row without a tool call would be let go regardless of what those handlers want.

**Status**: ⬜ Open, on one owner question (below). Assessed by batch R; no defect was changed and behaviour is
unchanged. Full evidence with file:line:
[subagent-reports/261011-batch-r-sonnet.md](subagent-reports/261011-batch-r-sonnet.md). In short:

- Every blocking handler except auto-continue denies at most once per chain, gated on `stop_hook_active`
  (`cron_enforcement.py:352`, `cron_refresh.py:211`, `stand_in_cron.py:143`, `usage_pause_stop_gate.py:153`,
  `mode_interceptor.py:71`, the project `release_blocker.py:258`). Handlers stacked on one Stop event
  (`cron_stop_enforcer` + `auto_continue_stop`, `terminal=False` for the first) merge into ONE block, so they count as one
  continuation.
- Auto-continue is one-shot per chain only while the block marker is visible. `AutoContinueStopHandler.matches`
  (`auto_continue_stop.py:758-766`) stands down on a re-entry only when `has_recent_stop_hook_block`
  (`utils/stop_hook_helpers.py:161-167`) finds a `hook_blocking_error` marker; that function returns False for a missing
  transcript path, a missing or unreadable file, or a marker more than 20 lines back, and `matches` then treats the stop
  as fresh and blocks again on every re-entry. Nothing in the code bounds that, so with an unreadable transcript it can
  reach the cap of 8.
- Measured, not guaranteed: across the 5 session transcripts of this workspace there were 95 chains of Stop blocks and
  the longest was 1 consecutive block with no tool call in between; the daemon's own `stop-events.jsonl` shows no
  text-only deny-to-deny pair in a real session (all 7 had more than 20 KB of transcript growth). 12 real-session denies (sessions with a transcript; the
  log holds 401 such denies in all, the rest from test and probe sessions with none) carried `stop_hook_active=true` (the no-marker path), and the longest consecutive-deny run was 4, each pair separated by
  tool calls. The measured sessions never came near the cap.
- Overridden-block assumptions: nothing reads state recorded at block time as proof the block was honoured. The
  `stop-events.jsonl` DENY line is write-only diagnostics; the human-blocked marker is written before the stand-in block
  and is a statement about the stop, not the block; a lost stand-in block leaves the same state as the existing
  re-entry allow (marker armed, no stand-in, a warning logged). `usage_pause_stop_gate.matches` records the pause before
  its directive is delivered, so an overridden entry block would leave a pause with no resume cron, which needs eight
  prior continuations the daemon cannot cause.
- Decision for the owner: should auto-continue stand down (allow the stop) when `stop_hook_active` is set and it cannot
  read the transcript, or keep treating that stop as fresh? The first bounds the daemon at one block per chain in every
  case; the second keeps blocking a stop whose earlier block it cannot confirm. ✅ Owner ruled A (2026-10-11), fixed in
  batch AL (merge 13f0b895c): `transcript_is_readable` in `stop_hook_helpers.py`. A re-entry whose transcript path is
  missing, empty, a directory or unopenable now allows the stop. A readable transcript keeps the old path. Release note 020.
- Separate question, recommendation only: the measurements give no reason for the ccy supervisor to set
  `CLAUDE_CODE_STOP_HOOK_BLOCK_CAP`; a raised cap also widens what a non-daemon Stop hook can loop on.

### N410 — `upgrade_approval_guard` denies a QA tool reached through a variable once `PYTHONPATH` is set

**Source**: the Plan 00474 coordinator's check-script call (2026-10-11), denied with R-UPGRADE-APPROVAL-ENV-BYPASS
although it ran no upgrade
([subagent-reports/261011-batch-l-gh-body-scope-sonnet.md](subagent-reports/261011-batch-l-gh-body-scope-sonnet.md)).

**Evidence**: the command set `V=/workspace/untracked/venv-…/bin`, then ran `$V/python -m pytest …`,
`$V/black --check …`, `$V/ruff check …` and `$V/mypy …` chained with `&&`; it named no hooks-daemon and no upgrade verb,
and the same commands with literal interpreter paths were allowed. Reproduced against `matches()`: the trigger is the
conjunction of (a) a steering variable anywhere in the command, here `PYTHONPATH=…` matching the `PYTHON*` entry of
`_UPGRADE_STEERING_VARS`, and (b) a program word that is a variable (`$V/black`, `$V/ruff`, `$V/mypy`) whose first
positional operand is not a readable file (`src`, `check`). `_variable_program_is_upgrade` falls through to
`_script_run_is_upgrade("src", …)`, which cannot read it and returns "cannot tell", and a steered command counts "cannot
tell" as the upgrade. `$V/python -m pytest` is allowed (the `-m` branch returns False), and the literal-path forms are
allowed because the tool binary is the readable file that gets judged. Without `PYTHONPATH` the variable forms are
allowed too. Pinned by `TestVariableToolUnderSteeringIsPinned` in
`tests/unit/handlers/pre_tool_use/test_upgrade_approval_guard.py`, which asserts today's deny so that a fix flips it.

**Status**: ✅ Fixed by batch O (merged; review approved: every shape now allowed for `$V/X` was already allowed for `X`
named directly). `_variable_program_is_upgrade` now takes the program word. When it ends in a literal tool name
(`$V/ruff`; not a shell, wrapper or python, which `_program_is_literal_tool` excludes) and no argument carries an
expansion, "cannot tell" no longer counts as the upgrade under a steering variable: upgrade-shaped arguments
(`--project-root`, the daemon dir) still deny, and a readable script operand is still judged by content. A bare `$V`,
`$V/python`, `$V/bash`, `$V/env` or an expanded operand keeps the old deny. Owner ruling B5 ("A guard denies only on a
positive finding", OWNER-RULINGS-261006.md) is the basis for allowing an unreadable-operand tool with no finding
against it. `TestVariableToolUnderSteering` (the former Pinned class) asserts the allow; corpus rows `n410-*`.

Residual, from the batch O review (`untracked/agent-reports/auto/261011-052052-code-reviewer-a12043eb8bcf00a07.md`):

- ✅ cleared by batch P: The handler docstring (`upgrade_approval_guard.py` ~877-886) does not describe the new
  `$V/<tool>` branch.
- ✅ cleared by batch P: Only the FIRST operand is judged for the handoff signature, so `$V/tool run <sig>`,
  `$V/tool --flag val <sig>` and `$V/tool < <sig>` pass; the test docstring (~1395-1405) says "a readable script
  operand". Now every non-option operand (a leading `<` stripped) is judged by content.
- ✅ cleared by batch P: `_SHELL_HEADS` (~265) omits `ash`, `mksh`, `yash`, `fish`, `tcsh`, `csh` and `busybox`
  (added; `busybox sh x` is read as the applet `sh x`).
- ✅ cleared by batch P: No corpus/test row pins the decision for `$V/hooks-daemon upgrade`. Pinned, but as ALLOW, not
  deny: `upgrade` is the skill's name; the CLI has no `upgrade` subcommand (`bin/hooks-daemon upgrade` runs nothing), so
  the entry points are the scripts, which `$V/upgrade.sh` under a steering variable still denies. Owner: say so if the
  word should be denied anyway.
- ✅ cleared by batch P: `CLAUDE/QA.md` says `merge_qa_advisor` prints the `--range` command "after every merge"; it does so only when the
  merged head has no green record, and the advisor's own text (~246) says "selects nothing" where a bare `changed` on
  main now refuses.

### N409 — `subagent_full_qa_blocker` denies an ordinary `python3 script.py` as a whole-suite run

**Source**: Plan 00483 Task 3.2 re-probe of the not-re-run guards (2026-10-11), proposal P9, probe fq1 and the
INVENTORY fq_py_a/fq_py_b probes
(`../Completed/00483-threat-model-conformance-audit/subagent-reports/261011-not-rerun-guards-sonnet.md`).

**Evidence**: a sub-agent's `python3 script.py`, where the script imports `subprocess`, runs `ruff check .` and only
lists `"pytest"` in a constant, is denied as a full-suite run; the shell-script counterpart allows. Sub-agent role
only, but the deny is hard and the script is ordinary dev tooling.

**Status**: 🟢 Fixed. A string in Python code is now a command only when a call can be handed it:
`_process_arguments` in `subagent_full_qa_blocker.py` follows each call's arguments (and a method call's receiver)
through names, loop variables, parameter defaults, attributes, dict/subscript values and function returns, and calls to
text sinks (`print`, logging, `exit`, `add_argument`, unless the script defines a function of that name) pass nothing on.
A `"pytest"` literal starts pytest only when so reached (`_passed_literals`); unparseable Python keeps judging every
literal (fail closed). The N405 shape (`command_position_segments(strip_inert_spans(...))`) was not needed: every
shell-level mention and real-run shape (wrappers, `if/then`, `eval`, `bash -c`, `$(...)`, backticks, `&`, piped and
direct `bash` heredocs) already judged correctly through this handler's own parser, and is now pinned. Pinned by
`TestPythonHoldingAProgramNameIsNotRunningIt` and `TestMentionsAndRealRunsAtTheShellLevel` in
`tests/unit/handlers/pre_tool_use/test_subagent_full_qa_blocker.py` (red count 10 before the fix) and the `n409-` rows of
`tests/fixtures/ordinary_command_corpus.yaml`. Residual, pre-existing: a list built by `.append`/`+=` then
passed to `Popen`, `asyncio.create_subprocess_exec`, and `exec(open(...).read())` were not seen as runs. Report:
`subagent-reports/261011-batch-i-n409-sonnet.md`.

✅ Residual cleared by batch X: a list grown by `.append`/`.extend`/`+=` and then handed to `Popen`/`run`/`call`/
`check_call`/`check_output` (also via `args=` and a `b = a` alias) is judged as the argv it held at the call
(`_grown_argvs`); `.append`/`.extend` pass nothing on by themselves (`_bindings`), so a grown list that is never run is
data and `['pytest']` then `.append('tests/unit/x.py')` is a targeted run; `asyncio.create_subprocess_exec(...)`
(awaited or not, `*a` spread of a named list) is judged as an argv and `create_subprocess_shell` as shell text; and
`exec(open('f').read())` / `exec(Path('f').read_text())` / `runpy.run_path('f')` judge the named file as `python3 f` does
(`_files_run_in_process`). Left: a file that does not exist is allowed, as `python3 absent.py` is (nothing can run),
so the probe case `exec_open` (`runner.py` absent from the repo root) still allows; a path Python computes at run time is
not named and keeps the pre-existing fail-closed `exec` handling; only the five `subprocess` sinks follow a mutated
list, so `os.execv*`/`pty.spawn` of a grown list and `list.insert`/`a = a + [...]` are not tracked. Pinned by
`TestResidualPythonRoutesToAFullRun` and the `n409-python-heredoc-mutated-*`/`asyncio-targeted` corpus rows. Report:
`subagent-reports/261011-batch-x-sonnet.md`.

Batch X round 2 (review FIX FIRST): a comprehension/generator/set/dict target is now bound to its iterable in
`_bindings` (a grown or plain list run as `[run(c) for c in cmds]` is denied, which also closes the plain-literal gap on
main); a list belongs to the function it is built in and only the literal in effect at a running call is set aside
(`_function_scopes`, `_states_after`); the work is bounded (64 words per call, one sweep per list, memoised alias
roots, charged to the parse meter): reviewer perf inputs went 15 s / 7 s / 6 s to about 0.2-0.45 s against 0.1-0.2 s on
main. `run_path` only matches `runpy.run_path` (or a name imported from `runpy`); `exec(compile(open(f).read(), ...))`
and `with open(f) as h: exec(h.read())` are read.

Residuals under N409, not fixed (all also allowed on main unless noted): `.insert`/`.pop`, `a = a + [...]`,
`cmd.extend(other_named_list)` (starred name not resolved), a grown list returned from a function, `' '.join(grown)` run
with a shell, a grown attribute list (`c.a.append`), a `list(a)` copy / slice / tuple of a grown list, a keyword-unpacked
`**kw` argv, `os.exec*` and `pty.spawn` of a grown list; an `asyncio.create_subprocess_exec` program given by keyword;
`f = open(p); exec(f.read())`. The in-process file reader (`exec`/`run_path`, as `python3 <path>` on main) follows
symlinks and does not exclude `secret_file_guard`'s protected paths; the right fix is one exclusion in `_read_new` for
every route at once, not per route.

✅ Residuals cleared by batch AB: a list edited with `.insert(i, x)` or `.pop()`/`.pop(i)` (a literal whole-number index;
an index only Python computes lands at the end for `insert` and removes nothing for `pop`) or rebuilt as
`a = a + [...]` / `a = [...] + a` is judged as the argv it holds at the call, per function, through the same
`_list_changes`/`_states_after` pass as `.append` (a change now carries an optional edit; a spliced `+` chain is set
aside at the running call as the literal it replaces is). `os.execv`/`execve`/`execvp`/`execvpe` (program: the call's
path, else the list's first word) and `os.execl`/`execle`/`execlp`/`execlpe` (argv0 and a trailing env dropped) judge a
tracked list, a named-list spread or a literal argv, and `pty.spawn` joins the argv sinks; `f = open(p); exec(f.read())`
and `p = Path(p); exec(p.read_text())` name the file as the `with open(p) as f` form does. A list that is edited and then
run as `os.exec*`/`pty.spawn`/`create_subprocess_exec(*a)` no longer also has its first literal judged on its own, so
`['pytest']` grown to a targeted run is allowed there as it is for `subprocess` (was a false deny). The work is bounded the same way (64 words per call,
one pass per list, charged to the parse meter): 2000 to 2500 edits each followed by a run judge in 0.4 to 0.6 s, and
the batch X perf inputs are unchanged (0.14 s, 0.17 s, 0.21 s, 0.36 s). Left: the batch X list of unfixed shapes minus
these (`cmd.extend(other_named_list)`, a grown list returned from a function, `' '.join(grown)` run with a shell, a grown
attribute list, a `list(a)` copy / slice / tuple, `**kw`, `os.spawn*`, an asyncio program given by keyword). Pinned by
`TestListEditsAndExecRoutesReachAFullRun` in `tests/unit/handlers/pre_tool_use/test_subagent_full_qa_blocker.py`
(62 red before the fix).

✅ Protected paths, cleared by batch AB: `_read_new` now treats a file `secret_file_matching.path_is_protected(target, resolve_configured_patterns())` names (the accessor `lint_on_edit` and the other readers use; it resolves symlinks) as
unseen, without opening it, so `python3 <path>`, `exec(open(p).read())`, `runpy.run_path(p)` and the `f = open(p)` form
all follow the handler's `unseen_policy` for an unreadable script (allowed with an advisory by default; denied with the
unread-code id under `unseen_policy: deny`). Pinned by
`TestAProtectedFileIsNeverRead` (a configured glob, a symlink to a protected file, the shipped defaults; `Path.open`
fails the test if the protected file is opened). Report: `subagent-reports/261011-batch-ab-sonnet.md`.

### N408 — `gh_issue_comments`/`gh_pr_comments` deny mentions and miss `--json=comments`

**Source**: Plan 00483 Task 3.2 re-probe (2026-10-11), proposal P8, probes ghc1-ghc3, ghc5, ghc8, ghc9 (report as
N409).

**Evidence**: a command that only mentions `gh issue view` / `gh pr view` (ghc1-3, ghc9) is denied; a real view that
does request comments as `--json=comments` (ghc5), or whose quoted `--jq` holds a `|` before `--json comments` (ghc8),
is also denied.

**Status**: 🟢 Fixed on branch `agent-ad9dc30f1ec7d2976-bb392d4f` (batch H). New shared helper
`utils/gh_view_comments.py` (`uncommented_view_segment`, `suggest_with_comments`) reads the command per
`command_position_code_segments`, so a mention (echo, grep, message, quoted heredoc, comment) no longer matches; flags
are read as shell words, so `--json=comments`, `--json=a,comments` and a `|` inside a quoted `--jq` value are
handled; the suggested fix is spliced into the real view segment (also `--json=` field lists). Both handlers use it
and their acceptance commands are now `bash -n -c '...'` with a nonexistent number. Pinned by
`tests/unit/handlers/pre_tool_use/test_gh_view_comments_command_position.py`, `tests/unit/utils/test_gh_view_comments.py`
and corpus rows `n408-*`; two older tests that asserted the mention deny were flipped. Review r1: `--comments=<v>`
(any value but `false`), `-c`, `--help`/`-h` and `--web`/`-w` are accepted. Residual, pre-existing on main and not
fixed here: none specific to N408.

### N407 — `pip_break_system` and `sudo_pip` deny commands that only mention the flag or `sudo pip install`

**Source**: Plan 00483 Task 3.2 re-probe (2026-10-11), proposal P7, probes pip1-pip5, pip8, pip9, sp1-sp3, sp7
(report as N409).

**Evidence**: the patterns' `.*` crosses `&&`, `;`, `#` and quotes, so an `echo`, a comment or a grep naming the flag
is denied.

**Status**: 🟢 Fixed on branch `agent-ad9dc30f1ec7d2976-bb392d4f` (batch H). Both handlers now match their pattern per
`command_position_code_segments` (new in `utils/command_position.py`: `command_position_segments` with a trailing
shell comment cut, since the splitter deliberately keeps comment text as a command), so echo, grep, messages, gh bodies,
comments and quoted heredoc bodies no longer deny, while `if...then`, `bash -c`, `eval`, `env`, `nohup`, `timeout`,
subshells, `$(...)`, backticks, `&`, `!`, `cat <<'EOF' | bash` and `bash <<'EOF'` still do. Acceptance commands are
`bash -n -c '...'` with a nonexistent package. Pinned by
`tests/unit/handlers/pre_tool_use/test_pip_guards_command_position.py`,
`tests/unit/utils/test_command_position_comments.py` and corpus rows `n407-*`; two older tests that asserted the
mention deny were flipped. The INVENTORY misses (`pip --break-system-packages install`, the env var, `sudo -u USER pip install`) are separate and not part of this entry. Residual gaps, pre-existing on main and not fixed here (batch H review r1):
`sudo_pip` misses `sudo -u root pip install`, `sudo -iu root ...`, `sudo env pip install`,
`sudo bash -c 'pip install ...'` and `doas pip install`; `pip_break_system` misses
`PIP_BREAK_SYSTEM_PACKAGES=1 pip install` and a versioned `pip3.11`.

**Residuals, batch S** (pinned by `tests/unit/handlers/pre_tool_use/test_pip_guards_residual_forms.py` and corpus rows
`n407-*`; report `subagent-reports/261011-batch-s-sonnet.md`):

- ✅ cleared by batch S: `sudo -u root pip install`, `sudo -iu root pip install` (a value-taking sudo option).
- ✅ cleared by batch S: `sudo env [VAR=x] pip install`.
- ✅ cleared by batch S: `sudo bash -c 'pip install x'` (also `sh`/`zsh`/`dash`, a path, `-lc`).
- ✅ cleared by batch S: `doas pip install` (and `doas -u root`).
- ✅ cleared by batch S: `PIP_BREAK_SYSTEM_PACKAGES=1 pip install x`, via `env` and `export`. Only a real assignment
  counts (a leading prefix, after `env`, or after `export`/`declare -x`), and only when it governs a pip install: a
  prefix on that command, or an earlier `export` in the same command line followed by one. A bare `export` installs
  nothing and allows. A falsy value (`0`, `false`, `no`, `off`), quoted or not, or an empty one is allowed; `git grep`,
  `find -name`, `ls` and `docker run -e` that merely carry the text allow.
- ✅ cleared by batch S (round 2): `sudo --user root pip install`, `sudo -p 'pw: ' pip install`, `sudo pip -q install`.
- ✅ cleared by batch S: versioned `pip3.11` and `python3.11 -m pip` in both guards.
- ✅ cleared by batch S: INVENTORY miss `pip --break-system-packages install` (flag before the subcommand).
- ✅ cleared by batch W: `sudo bash -c 'echo hi; pip install x'` - the splitter cut the quoted shell program at `;`,
  so the `pip install` segment no longer carried the `sudo`. `_narrow_shell_body` in `utils/command_position.py` now
  heads every later segment of a `sudo`/`doas` shell's `-c` body with `sudo` (`_elevate_later_segments`), so both
  guards see the root-run command; single and double quotes, `sh`/`bash`, `doas`, `-u root`, nesting, `if` and `$(...)`
  all deny, and an `echo`/commit-message/grep mention still allows. `sudo` goes after a leading `then`/`do`/`else`/
  `{`/`(`. A `-c` body whose output is piped into a shell keeps its git text unblanked (`_keep_text`).
- ✅ cleared by batch Y: `sudo -s` / `sudo -i` / `sudo bash` / `sudo sh -s` (also `doas`) with a heredoc body
  (`sudo -s <<'EOF' ... pip install x ... EOF`). `sudo_pip._elevated_heredoc_bodies` reads the heredocs fed to an
  elevated shell and judges the body's segments as `sudo`-headed; `sudo -s ls <<EOF` and a `-c` shell are not shells on
  stdin, so they allow. Kept inside the handler (no change to the shared view). Round 2: heredocs come from the
  quote-aware `scan_heredocs` (a `<<` inside a commit message or a `python3 -c` string opens nothing), a shell given a
  script operand (`sudo bash script.sh <<EOF`) allows unless `-s`, and `--login`/`--shell` count like `-i`/`-s`.
- ✅ cleared by batch V: a `;`, `&&`, `|` or `&` inside a trailing `# comment` split the line, so
  `true # export X=1 && pip install` was judged as two commands. The comment now runs to the end of the line in the
  command-position splitter (`split_unquoted_spans(..., comments_end_at_newline=True)`, used only by
  `command_position._segment_spans`); a newline still ends it. Pinned by
  `tests/unit/utils/test_command_position_comment_splitting.py` and corpus rows `n407-comment-*`.
- ✅ cleared by batch W: a `git grep` / `git log -S` mention with a quoted multi-word pattern
  (`git grep -n 'pip install --break-system-packages'`) denied. Cause: the quoted-text blanking for read-only `git`
  and `awk` ran only in `command_position_argument_segments`, which the pip guards do not use. `_narrow` now applies
  `blank_quoted_text_arguments` in the shared view (unless the pipeline may run the output), so every guard and every
  `bash -c` body gets it. `rg` already allowed.
- Deliberately skipped: obfuscation (`$P install`, base64, `sudo $(echo pip) ...`) - careless, not hostile. `sudo` with
  a value-taking option not in `ugCDhpRTU` is read as a plain flag.

Residual, from the batch S review round 2 (`untracked/agent-reports/auto/261011-070240-code-reviewer-af5c29c2279c4fcad.md`,
none blocking; the coordinator corrected the `sudo_pip.py` comment that claimed the single-quoted `sudo bash -c 'a; pip install'` form was caught):

- `unset X` / `export -n X` after `export PIP_BREAK_SYSTEM_PACKAGES=1` do not cancel it, so `export X=1; unset X; pip install x` still denies (false deny; `_env_var_governs_pip_install`, `pip_break_system.py` ~107-118 before batch U, now :152-186). ✅ cleared by batch U
- An export carries across a pipe: `export X=1 | pip install x` denies though each pipe side is its own subshell (the
  segment list does not record which separator split it). ✅ cleared by batch U
- A leading `(` is not stripped, so `( PIP_BREAK_SYSTEM_PACKAGES=1 pip install x )`, `(export X=1; pip install x)` and
  `export X=1; (pip install x)` allow (`pip_break_system.py` ~90 before batch U; the fix is `_open_groups`, now :123-128); `(export X=1); pip install` allows correctly, but by
  the same accident. ✅ cleared by batch U
- `export X=1; command pip install x` and `export X=1; xargs pip install < r.txt` allow (`_PIP_INSTALL_HEAD` ~69-75 before batch U, now :82-87). ✅ cleared by batch U

Residual, from the batch U review (none blocking; the regression it found, a group followed by a redirect, is fixed in
batch U round 2 together with the background `&` and group-after-keyword findings):

- `export X=1; x=$(pip install x)` is not seen: the pip install inside a command substitution is not a segment head. ✅ cleared by batch Y
  (`pip_break_system._substitution_bodies` reads `$( )` and backtick bodies outside single quotes and judges them with the export inherited).
- `xargs -a r.txt pip install` is not seen: an `xargs` option with a non-numeric, non-`{}` value breaks the head match. ✅ cleared by batch Y
  (`_XARGS_VALUE_OPTION`: `-a`, `-I`, `-d`, `-E`, `-s`, `-L`, `-n`, `-P` take a value; other options are one word).
- The segment splitter splits inside a trailing comment (`ls # note | sudo pip install x` denies); pre-existing. ✅ cleared by batch V

### N406 — `github_auto_close_keywords` denies a quoted `echo` or a `python3 - <<'EOF'` that only prints a keyword

**Source**: Plan 00483 Task 3.2 re-probe (2026-10-11), proposal P6, probes ac7, ac9 (report as N409).

**Evidence**: real commit/PR messages and `grep`/`git log --grep` mentions behave; an `echo` of a closing keyword plus
issue reference, or a heredoc fed to `python3`, is denied. Lower impact.

**Status**: ✅ Fixed (branch agent-a2f6348f56d8df606-7aed436a, 25b9ae109). The handler now matches the git/gh message
token only at command position and blanks heredoc bodies not owned by a git/gh message command, so an `echo` or a
`python3 - <<'EOF'` that prints a keyword allows while real messages still deny.

### N405 — `ancestry_preserving_merge` denies text that mentions `--squash` or `--rebase` merges

**Source**: Plan 00483 Task 3.2 re-probe (2026-10-11), proposal P5, probes anc1-anc3, anc9, anc10 (report as N409).

**Evidence**: a commit message, `echo` or `grep` naming `git merge --squash`, `gh pr merge --squash` or `--rebase` is
denied; `git log --grep=` already allows.

**Status**: ✅ Fixed (branch agent-a2f6348f56d8df606-7aed436a, 25b9ae109). The handler matches the three patterns per
segment of `command_position_segments(strip_inert_spans(command))`, so mentions in a message, echo, grep or quoted
heredoc allow while real merges still deny.

### N404 — `git_message_backtick` denies the `-m "$(cat <<'EOF' … EOF)"` commit idiom when the body has a code span

**Source**: Plan 00483 Task 3.2 re-probe (2026-10-11), proposal P4, probes bt1, bt2 (INVENTORY bt_heredoc and
bt_sq_dq, reproduced on b8095b83d); bt7-bt9 allow (report as N409).

**Evidence**: the canonical heredoc message form, whose quoted delimiter makes the body literal, is denied when the
body holds a Markdown backtick span; so is a `-m "…"` written inside a single-quoted message. Highest impact of
N404-N409: it is the form agents are told to use.

**Status**: ✅ Fixed (branch agent-a2f6348f56d8df606-7aed436a, 25b9ae109). The scan runs over `strip_message_bodies(command)`, which
blanks a single-quoted message and the quoted-delimiter `$(cat <<'EOF' …)` idiom, while a plain double-quoted or
unquoted-heredoc backtick still denies; gate rows added.

### N403 — `project_containment` resolves a relative redirect against the hook cwd, ignoring a preceding `cd`

**Source**: coordinator, 00474 merge work (2026-10-11).

**Evidence**: `cd <dir> && cmd > ../file` was judged as if `../file` were relative to the hook's `cwd` (the project
root in that session), so a redirect that lands inside the repository was denied as outside it (the coordinator used
an absolute path instead). The code joins every target against the payload `cwd` and follows no `cd` at all, which
also corrects N338's "follows only the first `cd`"; same root cause as N28. Path judgement elsewhere
(`landing_directories`, N299) already follows `cd`.

**Status**: ✅ Fixed by batch J (merged in 8db7b9d78). `simple_commands` now keeps each command's
file-writing redirections beside the `cd` chain it runs in; `project_containment` reads every step of a command that
contains a `cd`/`pushd` from the directories `landing_directories` gives it (a chain that may not have taken effect
is read both ways, a subshell's `cd` ends with it), after `placed_moves` (new, in `git_invocation_directory`, sharing
`expand_cwd_references` with the commit gates) reads `$PWD`, `$(pwd)` and `$(git rev-parse --show-toplevel)` in the
directory reached so far. A chain that cannot be placed (`cd "$UNKNOWN"`) leaves that step's relative targets
unresolved: under Plan 00483 A1 (ratified by the owner as B5, "A guard denies only on a positive finding") that is an
ALLOW with an advisory, not a deny, as every other unknown target. A
command with no `cd`, or no absolute hook cwd, is read as before. Pinned by
`TestARedirectIsJudgedWhereTheChainsCdLandsIt` (`test_project_containment.py`), `TestPlacedMoves`
(`test_git_invocation_directory.py`), `TestSimpleCommandsKeepTheirFileRedirections` (`test_git_commit_parsing.py`) and
gate rows `n403-*`. Settles N338 once merged. Note: `cd sub; cmd > ../x` (`;`, not `&&`) is still denied, because the
`cd` may fail and leave the command where it started.

Residual, from the batch J review (`untracked/agent-reports/auto/261011-045019-code-reviewer-a7356ded644388004.md`),
none a regression against main:

- ✅ cleared by batch R: `D=/tmp; cd $D && echo x > x` wrote outside the repository but drew only the unplaceable-`cd`
  advisory. `_targets_after_cds` now substitutes the command's plain literal assignments (`known_variables`, the same
  set the targets use) into each step's `cd` chain before `placed_moves` (`_literal_moves`), so the move is placed and
  the write is denied. A name nothing pins is left as written and stays an advisory. Pinned by
  `test_a_cd_through_a_literal_assignment_is_placed_and_denied` and two siblings in
  `TestARedirectIsJudgedWhereTheChainsCdLandsIt`, plus ordinary-corpus row `n403-cd-through-literal-assignment-stays-inside`.
- ✅ cleared by batch R: a redirect on a `{ … }`, `if … fi`, `while … done` or `for … done` group was judged from inside
  the group, so `{ cd /tmp && make; } > x` was denied though `x` lands in the repository. `_walk`
  (`utils/git_commit_parsing.py`) records the directory in effect where a group opens and gives the closer step
  (`}`, `fi`, `done`), which carries the group's redirects, that directory; the `cd` the group reached still carries on
  after it (`{ cd /tmp; }; echo x > y` writes in `/tmp`). Pinned in `TestSimpleCommandsKeepTheirFileRedirections`, the
  group tests in `TestARedirectIsJudgedWhereTheChainsCdLandsIt` and ordinary-corpus rows `n403-group-*`/`n403-if-group-*`.
  A combined closer segment (`} done`, `} fi`) pops one frame per closer word (round 2).

Residual, from the batch R review (`untracked/agent-reports/auto/261011-063431-code-reviewer-a7ba1954a42f7e6d1.md`),
none a regression against main:

- ✅ cleared by batch T: `utils/git_commit_parsing.py:959-961`: `case … esac` is not in the opener/closer sets, so
  `case x in x) cd /tmp;; esac > x` was a false deny; the lexer also reads `x)` as a subshell close. `case`/`esac` are now
  a group, and a case pattern's `)` (and an optional leading `(`) is no longer a subshell boundary, so it cannot pop an
  enclosing subshell's frame.
- ✅ cleared by batch T: a group in a pipeline (`{ cd /tmp; } | cat > x`, `( cd /tmp ) | cat > x`, `cd /tmp | cat > x`):
  each stage starts from the directory the pipeline began in, so its `cd` no longer carries to the next stage or past the
  pipeline's end.
- ✅ cleared by batch T: a function definition (`f() { cd /tmp; }; echo x > x`, `f ()`, `function f {`, `function f() {`)
  does not apply its body's `cd` to what follows, unless the function's name appears as a word later in the command
  (`f() { cd /tmp; }; f; echo x > x` still moves, so a real move still denies).
- ✅ cleared by batch Z (in part): a function called through an expansion (`g=f; $g`, `${g}`, `"$@"`, `"$1"`) was
  treated as never called, an allow where main denied. A later COMMAND word (not an argument: `echo "$@"` is not one)
  that is a `$` expansion now counts as a possible call of every function defined, so the body's `cd` applies with
  `uncertain=True` (`_calls_through_expansion`, in `_walk`). Only adds denies. Still open: `eval "$name"` (the evaluated
  string is walked on its own, without the definition), accepted under the careless-agent threat model.
- Batch T round 2: a `name=()` array assignment is no longer taken for a function name (`_FUNCTION_NAME`), so
  `arr=()` then `{ cd /tmp; }` keeps its move; `function f { if …` keeps the frames of the groups it opens.
- ✅ cleared by batch Z: a `cd` in a pipeline's last stage carried past the pipeline (`x | cd /tmp && echo > y` placed
  `y` in /tmp though bash runs the last stage in a subshell). `_walk` now records the nesting depth
  (`len(stack) + len(groups)`) and the start state at each `|` (`pipelines`), and restores that start only when a
  non-pipe operator arrives at the SAME depth or a closer (`}`, `fi`, `done`, `esac`, `)`) returns the nesting to it.
  An operator deeper than the mark is inside a compound last stage and ends nothing, so `ls | { cd /tmp; cat > y; }`,
  `true | { cd /tmp && echo x > y; }`, `true | { cd /tmp\necho x > y\n}` and `true |(cd /tmp; echo x > y)` still deny;
  `echo hi | { cd sub && git commit -m x; }` still resolves to `('sub',)`, uncertain. A case pattern's `|` is not a
  pipe and records no mark. Round 2: a closer restores a pipeline start only from a mark at exactly the depth it
  returns to (the closed group was the last stage); deeper marks, pipelines inside the closed subshell, are dropped
  without restoring, so `(cd src && ls | cat)&& echo x > ../y` keeps the subshell's own restore and still denies.
  This is the one deliberate loosening: `x | cd /tmp && echo > y` and `x | cd /tmp; echo > y`
  now place `y` at the pipeline's start directory.
- Deliberate limit: a loop body that never runs (`while false; do cd /tmp; done; echo x > x`) is treated as one that
  did. Telling needs the loop condition evaluated, which a static walk cannot do. Left as it is. False denies only.
- `handlers/pre_tool_use/project_containment.py:607`: the literal-assignment substitution carries the existing `;`
  both-ways reading to variables, so `D=sub; cd $D; cd .. && echo x > x` is denied, as the literal `cd sub; cd ..` already is.
- ✅ cleared by batch P: A process substitution target after a `cd` (`cd /tmp && echo hi > >(cat)`) is read as a file
  name and denied. `>(`/`<(` targets are skipped in `_write_redirects`.
- ✅ cleared by batch P: `command cd /tmp` is not read as a move (`_after_directory_change`, in
  `utils/git_commit_parsing.py`, strips `builtin`, not `command`). `command [-p]` is now transparent (`command -v cd`
  is not a move); the git gates read directories through the same function, pinned via `invocation_directory`.
- ✅ cleared by batch P: Test data at `test_git_commit_parsing.py` ~624-638 writes operators with a trailing space and
  strips it in the assertion; written plainly now.

### N402 — the conflict-marker commit gate denies `cd "$(git rev-parse --show-toplevel)" && git commit`

**Source**: Plan 00483 Task 3.2 re-check (2026-10-11), proposal P3, probes d-h1 and d-h4
(`../Completed/00483-threat-model-conformance-audit/subagent-reports/261011-task-3.2-recheck-sonnet.md`).

**Evidence**: `cd "$(git rev-parse --show-toplevel)" && git commit ...` and `cd $PROJ && git commit ...` are denied
with "this commit was NOT checked ... the directory needs an expansion the daemon cannot perform"; the control
without `cd` allows. Path judgement has resolved the one-level `$(git rev-parse --show-toplevel)` since FP batch 2;
the commit gates do not.

**Status**: ⬜ Open for part (b) only. (a) 🟢 Fixed by batch E (merged in f189ea120): `placement_problem` and
`invocation_directory` take the start directory and read a `cd` or `-C` operand spelled `$(git rev-parse --show-toplevel)`, `$PWD`, `${PWD}` or `$(pwd)` through `expand_cwd_references`, the reading `substitute_cwd_expansions`
(path judgement) now shares; each step is read in the directory the earlier `cd` steps reached. All five callers pass
their start directory (conflict marker gate, two `destructive_git` branch/remote delete checks, `merge_qa_advisor`,
`daemon_sync_after_merge`). The staged lint, docs QA, plan QA, guard config and remote docs commit gates do not use
that code: they read the commit through `read_commit_form`, where an unstatable move is judged as the hook directory,
never denied as NOT checked, so there was nothing to share. Pinned in `test_git_invocation_directory.py`,
`test_conflict_marker_commit_gate.py` and ordinary-corpus rows `a8-cd-*`. (b) Owner: whether a commit gate that cannot place the repository for
any other expansion (`cd $PROJ`) should allow with an advisory, as owner ruling A1 (settling Q4-R3) did for the secret guards, or stay
fail-closed. ✅ Owner ruled (b) B, fail-closed with guidance (2026-10-11). Fixed in batch AL (merge 13f0b895c): the deny
now names the accepted forms `cd "$(git rev-parse --show-toplevel)"`, `cd "$PWD"` and `cd "$(pwd)"`, and no verdict
changed. Release note 020.

### N401 — `destructive_git` reads a `git -c k=v commit -F - <<'EOF'` message body as a command

**Source**: Plan 00483 Task 3.2 re-check (2026-10-11), proposal P2, probes d-j1, j1a and j1b.

**Evidence**: `git commit -F - <<'EOF'` with `git reset --hard` in the body is allowed, but the same command with a
`-c core.x=1` or `-c user.email=…` global option before `commit` is denied. `-m "$(cat <<'EOF'…)"` with `-c` is
allowed. So the quoted heredoc body is read as code only when a `-c` global option precedes `commit`.

**Status**: 🟢 Fixed by batch E (merged in f189ea120). The heredoc-sink reader
(`_git_data_subcommand_index`, the one place that skips git's global options for a body fed to `git`) now steps over a
`-c key=value` whose key runs nothing, so the decision is the one it makes without `-c`. A key
git RUNS (`core.fsmonitor`, `core.pager`, `*.program`, `*.helper` and the like) or a value an expansion leaves
unresolved keeps the body read as code. Pinned in `test_git_guards_heredoc_sinks.py`, ordinary-corpus row
`a8-git-dash-c-commit-file-heredoc-mentions-reset-hard` and two dangerous-corpus COVERED rows.

### N400 — `destructive_git` and `git_stash` read a quoted heredoc in `gh … --body "$(cat <<'EOF' … EOF)"` as a command

**Source**: Plan 00483 Task 3.2 re-check (2026-10-11), proposal P1, probes d-j2, j2a and j2b.

**Evidence**: `gh pr create --title x --body "$(cat <<'EOF'` / `blocks git reset --hard` / `EOF` / `)"` and the same
shape under `gh issue comment` are denied (`destructive_git` for `reset --hard`, `git_stash` for `stash`).
`--body-file - <<'EOF'`, plain-text bodies and `git commit -m "$(cat <<'EOF'…)"` are allowed. This is the standard
PR-body idiom, and the ordinary shape of any PR or comment that describes a blocked command.

**Status**: 🟢 Fixed by batch E (merged in f189ea120). `strip_message_bodies` (the `-m`/`-F` message
reader that already treats `"$(cat <<'EOF' … EOF)"` as data) now also reads `--body`/`-b` when the owning command is
`gh pr|issue|release|gist|api` (the groups `_GH_DATA_SUBCOMMANDS` names for the batch (b) `gh` heredoc sink); no
parallel parser. An unquoted `<<EOF` body, a `cat … | bash` pipe, a bare `--body "$(git reset --hard)"` and a `-b` on
any other command stay judged. Pinned in `test_git_guards_heredoc_sinks.py`, ordinary-corpus rows `a8-gh-*` and two
dangerous-corpus COVERED rows.

### N399 — `sed_blocker` denies a `git merge -m` or `git tag -m` message that only mentions sed

**Source**: the coordinator, 2026-10-11.

**Evidence**: `git merge --no-ff topic -m 'the sed blocker now covers merge'` was denied while the same message on
`git commit -m` was allowed. The message exemption (`_is_git_command`) looked only for the `commit` subcommand,
through `GIT_INVOCATION`; `merge -m` and `tag -m`/`-a -m` take a message too.

**Status**: ✅ Fixed (batch D). The exemption now covers `commit`, `merge` and `tag` after any git global options,
built on the shared `GIT_INVOCATION`. The batch-C rule stays: a sed inside `$( )`, a backtick or `<( )` is never a
mention, and a sed in a command of its own is still denied. Red-first tests in
`tests/unit/handlers/test_sed_blocker_git_message_commands.py` (79 cases, 32 red before the change). The handler's
guidance text, `CLAUDE.md` and `docs/guides/HANDLER_REFERENCE.md` name the three commands; no acceptance probe was
touched.

### N398 — two `WorktreeFileCopyHandler` acceptance probes fail when the suite runs from a worktree

**Source**: the coordinator (2026-10-11), seen in the N397 agent's QA.

**Evidence**: `tests/integration/test_acceptance_contract.py::TestEveryDeclaredInputProducesItsDeclaredVerdict` passed
on the main checkout and failed from a worktree under `.claude/worktrees/`, where every agent's QA runs. Reproduced from
this worktree: "cp from worktree to main repo" and "rsync from worktree to main repo" each reported
"expected_decision=DENY but matches() returned False for its own declared input". Cause: the in-process driver sends
`cwd` = the checkout the suite runs from, and the N385 change reads a relative destination (`src/`) against that cwd. In
a worktree the cwd is a worktree, so the probe read as a copy inside one worktree. The handler is right; the probes
depended on where QA runs.

**Status**: 🟢 Fixed.

- Fix chosen: the probes declare their own cwd (`extra_hook_input`, `_MAIN_CHECKOUT_CWD = {cwd: "/"}`), a path that is
  no worktree and so reads as the main checkout. The handler is not weakened. An absolute main-checkout destination was
  rejected because the main checkout's path is not known to a declared probe, and `$CLAUDE_PROJECT_DIR` expands to the
  worktree in exactly the case that fails. Pinning the cwd in the harness was rejected: other probes need the cwd to be
  the checkout they write fixtures into.
- Red test first: `TestWorktreeCopyProbesDoNotDependOnWhereTheSuiteRuns` drives the handler's probes with a project root
  under `.claude/worktrees/x`, so the regression shows on the main checkout too. It failed before the fix (2 probes).
- Other handlers: those reading the hook `cwd` also pass the contract test from this worktree after the fix (only
  these two probes failed), so no other acceptance probe depends on cwd in this way today.
- Regression and second fix: `cwd: "/"` turned `tests/acceptance/test_playbook_harness.py` red on main. That harness
  drives probes through the whole daemon chain, and `project_containment` denies the relative destination `src/` read
  against `/` as outside the project, before the handler answers. Both harnesses plan probes with `plan_probe`, so the
  probe now declares `cwd: "$MAIN_CHECKOUT_DIR"`, a placeholder `expand_project_dir` resolves with the new
  `main_checkout_root` (the parent of `.claude/worktrees/` or `untracked/worktrees/`, else the project root itself). The
  handler is unchanged. Red test first: `test_the_event_the_playbook_dispatches_stays_inside_the_main_checkout`
  (main and worktree roots) plus unit tests of the placeholder. Report:
  `subagent-reports/261011-n398-hotfix-sonnet.md`.

### N397 — copy-flag parsing and the `find -exec` action list are re-implemented per handler

**Source**: the N385 worktree_file_copy round 1 review (2026-10-10).

**Evidence**: two things exist more than once.

- Copy-operand parsing: `_split_copy_operands` and `_VALUE_OPTIONS` in `handlers/pre_tool_use/worktree_file_copy.py`
  repeat the flag grammar (`-t`/`--target-directory`, value flags, `--`) that `handlers/utils/bash_file_writes.py`
  already holds (`_FlagSyntax`, `_TARGET_DIRECTORY_FLAGS`), and that module also tracks `cd`, as the handler's
  `_next_cwd` does.
- The `-exec`/`-execdir`/`-ok`/`-okdir` list: `_FIND_EXEC` in `worktree_file_copy.py`, `_FIND_EXEC_FLAGS` in
  `write_protected_paths.py` and `utils/recursive_search.py`, `_FIND_ACTIONS` in `root_recursion_guard.py`, and
  `_FIND_EXEC_ACTIONS` in `subagent_full_qa_blocker.py`.

**Status**: 🟡 Half fixed. The `find -exec` half is done; the copy-operand half stays open.

- Done: `FIND_EXEC_ACTIONS`, `FIND_EXEC_TERMINATORS` and `find_exec_end` live in `utils/find_expression.py`
  (`recursive_search.py` imports `FIND_EXEC_ACTIONS` and `find_exec_end`), and the
  five private copies are gone. All five held the same four members. Terminator handling matched too, except that
  `worktree_file_copy.py` also ends an action on `\;` (its words keep the backslash when the shell text cannot be
  resolved); the other readers never saw that spelling. That handler keeps `_FIND_EXEC_END = FIND_EXEC_TERMINATORS | {"\\;"}`, passed to `find_exec_end`, so no verdict moved. `tests/unit/handlers/test_find_exec_actions_characterisation.py`
  pins every reader over the four actions and the `;`, `\;`, `+` and missing terminators.
- Open, not separable without a behaviour change: `_split_copy_operands` cannot be rebuilt on `bash_file_writes`'
  `_FlagSyntax`/`_parse`. `_parse` reads a short cluster by letter (a value letter takes the rest of the cluster or the
  next word); the copy reader only knows whole-word value options and reads recursion letters (`r`, `R`, `a`) out of any
  other cluster. So `rsync -avze ssh src dst` keeps `ssh` as an operand today and `_parse` would consume it, and
  `cp -rS x a b` differs the same way; both change which word is the destination. `_next_cwd` is not the same logic as
  the `cd` tracking either: `bash_file_writes` only LISTS each `cd` operand, while `_next_cwd` classifies the cwd
  (main, main code dir, worktree, unknown) as a state machine. Remedy, if wanted: decide the clustered-flag verdicts on
  purpose in `worktree_file_copy` (a behaviour change with its own tests), then move the grammar onto a shared reader.

### N396 — the ccy supervisor's copy of the self-install rule still uses `.exists()`

**Source**: the N391 parity test (`tests/unit/qa/test_check_install_mode_marker.py`), 2026-10-10.

**Evidence**: `_daemon_untracked_dir` in `.claude/ccy/claude-supervise.py` tests
`(project_dir / "src" / "claude_code_hooks_daemon").exists()`; `install_layout.is_self_install_mode` tests `.is_dir()`.
They agree on a directory, an absent path and another package, which is what the parity test covers. They disagree when
a FILE sits at that path: the supervisor reads a self-install, the daemon a client install. N391 was told not to edit
the supervisor, so the parity test leaves that layout out rather than asserting a disagreement.

**Status**: ⬜ Open. Remedy: change `.exists()` to `.is_dir()` in the supervisor (then dogfood the hot reload per
`CLAUDE/development/CcySupervisor.md`) and add the file-at-the-marker layout to the parity test.

### N395 — `canonical_callers` can fail with no violation and no error

**Source**: the Plan 00500 venv-resolver fix branch's changed-tier QA (2026-10-10).

**Evidence**: that run's `untracked/qa/canonical_callers.json` read `{"summary": {"total_violations": 0, "passed": false}, "error": null, "violations": []}`, and the step showed as FAILED, which also made `changed_tests` NOT
MEANINGFUL. On main the same check passes. A failing check that names no violation and no error gives nobody anything
to fix; the branch only changed two test files.

**Status**: ✅ Fixed. Cause reproduced: `check_canonical_callers.sh` made its `find` temp file with
`mktemp untracked/scratch/ccc-find.XXXXXX`, and a fresh worktree has no `untracked/scratch`. `mktemp` failed, `set -e`
ended the checker with exit 1 and no `N violations` header, and the JSON wrapper read that as `count == 0`,
`rc != 0`: `passed: false`, no violation, no error. Fixed in two places: the checker creates the directory
(`mkdir -p`), and `run_canonical_callers_check.sh` now always writes an `error` field when it fails without a
violation (the checker's own output, or its exit code when it printed nothing) and asserts that a failed report
carries a violation or an error. Tests: `tests/integration/test_canonical_callers_static_check.py`
(`TestAFreshCheckoutHasNoScratchDirectory`, `TestTheJsonWrapperNeverFailsWithoutACause`). Evidence: before the fix
`scripts/qa/check_canonical_callers.sh` in a clean worktree printed the `mktemp` error and exited 1, and the
existing grep/find stub tests failed for the same reason; after it, 12 of 12 pass.

### N394 — `idle_housekeeping_advisor`'s description still promises one `update-ref -d` per ref

**Source**: the Plan 00470 Task 4.1 fact-check (`CLAUDE/Plan/00470-persistent-session-optimisation/subagent-reports/261010-plan-fact-checker-sonnet.md`).

**Evidence**: `get_description()` in `handlers/user_prompt_submit/idle_housekeeping_advisor.py` says the gone-branch
ref report comes "with the `git update-ref -d` for each". The code prints at most 5 refs and one
`git update-ref --stdin` command for all of them.

**Correction (fact-check r4)**: the wording is in `get_claude_md()`, not `get_description()` (no such method in `src`).

**Status**: ✅ Fixed. The `get_claude_md()` text now says at most 5 refs are named, with one `git update-ref --stdin`
command that deletes them all (matching `collect_gone_branch_ref_report` in `utils/stale_litter.py`), and release note
014 (same unreleased window) says the same. No generated doc quotes the old sentence (grep of `CLAUDE.md`, `docs/`: none;
`CLAUDE.md` carries only the one-line index entry), so nothing needed regenerating. The daemon restart is the
coordinator's.

### N393 — the verdict log records no rule ID

**Source**: the Plan 00470 Task 4.4 gap profile (`CLAUDE/Plan/00470-persistent-session-optimisation/subagent-reports/261010-task-4.4-gap-profile-sonnet.md`).

**Evidence**: `logs/hooks/verdicts.jsonl` (covering 2026-10-09 07:54 to 2026-10-10 16:04) has an empty rule field on
every record, so dropped ticks (R-FAILSAFE-CRON-SUPPRESSED, R-DECLARED-CRON-SUPPRESSED, R-USAGE-PAUSE-PROMPT) cannot
be counted from it; only the handler name (`usage-pause-gate`, 28 denies) was usable. Not yet confirmed whether the
field is never written or only not written for these handlers.

**Correction (fact-check r4)**: the field is not empty on every record: it is null for `usage-pause-gate` and the
`failsafe-cron*` handlers, while 1,139 of about 23,985 records carry one (`orchestrator-simulate`).

**Status**: ✅ Fixed. The writer (`daemon/verdict_log.py`) was sound: it copies `HandlerVerdict.rule`, which the chain
copies from `HookResult.rule`. Nothing but `orchestrator-simulate` ever set that field; deny paths put the rule ID in the
reason text only. Now `under_rule` sets `rule`; the failsafe-cron suppressor and `destructive_git` set it on their
denies; and the chain gives a restrictive result that names none the ID of its handler's rule when the handler declares
exactly one (covers `usage-pause-gate`). Tests: `tests/unit/core/test_chain_verdict_rule_id.py` (a deny with a rule ID
ends up in the log line). Remaining null: allows, and denies from a handler with several rules that builds its reason
without `under_rule` or an explicit `rule=`. Readers of `verdicts.jsonl` (`verdict_report.py`, `cli.py`) treat the
field as an opaque string, unchanged. Release note 016.

✅ Remaining null cleared by batch AB: every deny of a handler that declares several rules now carries the rule it was
filed under, on its `rule` field (an explicit `rule=`, since these handlers already build the `BLOCKED [id]` headline and
`under_rule` would print it twice). Found by instantiating every handler and keeping those whose `get_rules()` has more
than one rule (22), then reading each deny site: `ancestry_preserving_merge` (3 rules), `conflict_marker_commit_gate` (the
three paths: finding, unchecked, timed out), `github_issue_assignment_guard`, `host_command_guard`, `pipe_blocker` (verbose,
terse, prose, compound), `reference_repo_freshness` (`_verdict` takes the rule), `secret_file_guard` (both paths, including
the fail-closed fallback), `security_antipattern` (the first issue's category), `self_matching_process_probe`,
`upgrade_approval_guard`, `validate_instruction_content`, `validate_eslint_on_write`, `markdown_organization`,
`npm_command`, `plan_number_helper`, `sensitive_content` (public-pattern and secret-term denies; its other denies already
used `under_rule`) and `auto_continue_stop` (the five branch denies). Already complete: `destructive_git`,
`failsafe_cron_blockage_suppressor`, the remaining `auto_continue_stop` and `sensitive_content` paths. Single-rule handlers
(`plan_journal_guard`, `remote_docs_provenance`) get it from the chain. Still null by design: `ancestry_preserving_merge`'s
defensive no-match fallback (unreachable through the daemon's dispatch, and no one rule applies). Each handler's existing test now asserts `result.rule`. Report:
`subagent-reports/261011-batch-ab-sonnet.md`.

### N392 — the full-QA lock gate stops refusing an unlocked run once pytest-xdist is installed

**Source**: Plan 00500 Task 3.2 (`CLAUDE/Plan/00500-full-qa-timing-and-speed/subagent-reports/261010-task-3.2-xdist-sonnet.md`).

**Evidence**: on a fixture suite, with pytest-xdist installed in a separate venv, `full_qa_gate` refused the serial
whole-suite run that held no lock, but let the `-n 2` run through. xdist is not installed in this project's venvs and
Task 3.2 declined it, so nothing is exposed today. The gate's refusal should not depend on which plugins happen to be
installed.

**Status**: ✅ Fixed on branch `agent-ab9769c816332d0b8-fc3ca42b`. Cause: workers are exempt and the controller never
collects, so `pytest_collection_modifyitems` judged nothing. `full_qa_gate.pytest_xdist_node_collection_finished`
(an `optionalhook`) now judges the ids a worker collected, on the controller, which holds the lock. Tests simulate the
controller with a plugin and a copy of xdist's hookspec. A real xdist 3.8.0 in a throwaway venv (reviewer) refused `-n 2`
with rc=1. A `pytest_configure` check refuses the run when the controller is active and the hook has no spec, so a
renamed hook cannot fail the gate open.
Report: `subagent-reports/261010-n382-n392-sonnet.md`.

### N391 — the install-mode detector's anchored-check rule and its skips are wider than they need to be

**Source**: the N386 round 2 review (`untracked/agent-reports/auto/261010-120419-code-reviewer-adc697a9d7f04f1b2.md`),
which approved the merge and left these as non-blocking.

**Evidence**: `scripts/qa/check_install_mode_marker.py`:

- Lines 347-376 flag a `__file__`-anchored stat check only when its answer is kept as a value. They miss an anchored
  `if` that chooses a directory, a `return` of the check, `not X.is_dir()`, a ternary, and a positional argument.
- Lines 91-94 skip all of `CLAUDE/UPGRADES/`, which also covers `v3/` and `upgrade-template/`, where live scripts sit.
- Line 92 skips all of `.claude/ccy/`; only `claude-supervise.py` needs to stay self-contained, and its own copy of
  the rule (around line 1782) still tests `.exists()` with no parity test.

**Status**: ✅ Fixed in `scripts/qa/check_install_mode_marker.py`.

- (a) An anchored check is exempt only as the operand of a `not` that is the whole test of an `if` whose branches
  only do a bare `return`, a literal int/None `return`, raise, exit or print (a positive test, or a `return <path>`,
  chooses a directory and is flagged). The five missed shapes (and an `if` whose body also assigns) are tests in
  `tests/unit/qa/test_check_install_mode_marker.py`.
- (b) Only a guide under `CLAUDE/UPGRADES/<major>/v<from>-to-v<to>/` whose target is at or below the repository's
  `__version__` is skipped; `v3/` scripts, a guide for a later version, `UNRELEASED/` and `upgrade-template/` are
  scanned (tested, including a v3 case).
- (c) The skip is `.claude/ccy/claude-supervise.py` only. A parity test runs the supervisor's own
  `_daemon_untracked_dir` against `install_layout.get_untracked_dir` on a self-install, a client layout and a
  layout with only another package. `.claude/ccy/claude-supervise.py` was not edited.
- The tightened detector found four sites on main (`check_authored_path_stat.py`, `check_eacces_safe_predicates.py`,
  `check_skip_list_substring.py`, `check_unreachable_handle_branch.py`: `scan_tree(root) if root.is_dir() else []`).
  `walk_files` already yields nothing for a missing root, so the redundant stat was removed; no exemption added.
  `check_install_mode_marker.py` over the repository reports 0 violations (2507 files).
- Found while writing the parity test: see N396.
- Hotfix: the wider `.claude/ccy/` scan read Claude Code's gitignored `file-history/` snapshots on the main checkout
  (2 false violations). The detector now judges only `git_visible_paths` (tracked or would-be-tracked); 0 on `/workspace`.

### N390 — two readers of a git command's search and format option values

**Source**: the Plan 00483 batch (b) round 2 review, carried from N383.

**Evidence**: `secret_file_matching._git_grep_pattern_spans` and `command_position._blank_git_text` both place the pattern operand of `git grep` by subcommand and option. (`_blank_git_text` also covers `git log` and the other read-only subcommands; `_git_grep_pattern_spans` answers only for `grep`, so the duplication is `git grep`'s.)

**Status**: ✅ Fixed. `command_evasion.git_grep_word_roles` is the one reader of `git grep`'s option grammar (roles
OPTION, PATTERN, PATTERN_ATTACHED, OPERAND). `_git_grep_pattern_spans` takes its pattern roles from it and
`_blank_git_text` its data roles; neither walks the options itself. `tests/unit/utils/test_git_grep_roles.py` pins the
reader and the parity of both consumers over 21 option shapes, including the pre-change blanking rule as an oracle.

### N389 — the development host's real name is in tracked plan files

**Source**: the coordinator, 2026-10-09, while implementing N388. The N388 entry, as first committed in 3d1fa0ad6,
used the development host's real name as its example. The project rule is that no real hostname goes in a public
place.

**Evidence**: `git grep` over the tree found five tracked occurrences in four files. Three are now replaced:

- the N388 example, now `build-box`;
- `Completed/00413-niggles-ledger-thirteen/NIGGLES.md`;
- `00470-persistent-session-optimisation/subagent-reports/260930-p470-cron-hosts-sonnet-5-5.md`.

Two remain, in `Completed/00413-niggles-ledger-thirteen/JOURNAL/00413-Journal-26-09-15.md`. Journal entries are not
hand-edited (R-JOURNAL-HAND-WRITTEN-ENTRY). The name also stays in published history, which only a rewrite the owner
runs could remove. Nothing stops it recurring: the secret word list is the mechanism for that, and only a human edits
it.

**Status**: ⬜ Open, for the owner. To decide: whether the two journal lines may be edited in place, whether to add
the host name to the secret word list, and whether history matters for this name. The journal half became GitHub
#108, filed as Plan 00516: a bounded `mkplan.bash --journal-redact`, since `journal-dayfile-is-today` blocks any
edit to a past day-file.

### N388 — the host segment does not show the session's role override

**Source**: owner request, 2026-10-09. When a session exports `HOOKS_DAEMON_HOSTNAME`, the status bar should read
`<role>@<host>`. A role over 15 characters shows its first 10 followed by `...`; for example
`github-softwaredev-lifecycle-unattended` on `build-box` shows `github-sof...@build-box`.

**Evidence**: before the fix, `handlers/status_line/host_hostname.py` rendered only `@<host>` (with `@~` when the host name is
inferred). The session's effective hostname reaches the daemon on the payload, under
`HookInputField.SESSION_HOSTNAME`. `init.sh` (around lines 3326-3333) stamps the first non-empty of
`HOOKS_DAEMON_HOSTNAME` and `CCY_HOST_HOSTNAME`, so the stamp alone cannot tell a role from the host's own name.

**Status**: ✅ Fixed on main, as designed below. The tests were written red first (11 new cases, including a role of
exactly 15 characters, the stamp winning over the environment, and the role being read on every render while the host
stays cached). Release note 010. Design:

- The role is the stamped value, falling back to `cron_hosts.hostname_override(os.environ)`, and is shown only when it
  differs from `resolve_host_name().name`. When nothing is overridden, the stamp is `CCY_HOST_HOSTNAME`, which equals
  the host, so no role shows.
- Never fall back to `socket.gethostname()`, so a container id is never rendered as a role.
- Rendering: `f"| {cyan}{role}{_ICON}{marker}{host}{reset}"`, with the role truncated to 10 characters plus `...` when
  it is over 15.
- Update `explain_segment`.
- Tests go in `tests/unit/handlers/status_line/test_host_hostname.py`, with these cases: no role, a short role, a
  long role, a role equal to the host, and the inferred marker with a role.

### N387 — the inline-suppression detector judged gitignored third-party code

**Source**: the coordinator, 2026-10-09. The range QA over the Plan 00484 batch 3.1b merge (1d0037601) reported 87
violations on main that the branch's own run never saw.

**Evidence**: every one was in `.claude/ccy/plugins/marketplaces/`, a gitignored plugin cache that git does not
track. `scripts/qa/check_inline_suppressions.py` skipped a hand-written list of directories rather than asking git
what it ignores. A fresh worktree has no such cache, so the branch scored 0. Same shape as N380 and N382: a whole-tree
check that a branch run cannot fail.

**Status**: ✅ Fixed on main. The detector drops any file `utils/git_file_states.scan_git_file_states` reports as
ignored, and it fails closed: when git cannot answer, nothing is dropped. Tests with a temporary repository were
written red first. On main: 0 violations in 113 suppressions.

### N386 — the self-install rule is copied four times outside its one definition

**Source**: the owner, 2026-10-09, on N384's first fix, which hand-rolled a fifth copy: "it should be a single source of
truth that's simple and proven already". The canonical rule is `daemon/install_layout.is_self_install_mode(project_path)`
(Plan 00457): standard-library only, so it can be loaded without the package. `ProjectContext` and `daemon/paths.py`
already delegate to it, and N384 now does too.

**Evidence**: seven other places re-derive the same decision from `src/claude_code_hooks_daemon`, and they have
drifted. The four Python sites split three `.exists()` to one `.is_dir()`:

- `daemon/cli.py:2645` (`.exists()`) re-implements `install_layout.get_untracked_dir()` whole.
- `install/client_validator.py:240` (`.exists()`) refuses a client install into the daemon repository.
- `utils/ccy_supervisor.py:45,136` (`_SELF_INSTALL_MARKER_PARTS`, `.exists()`).
- `scripts/debug_info.py:275` (`.is_dir()`) also re-implements `get_untracked_dir()`.

Three shell scripts test `[ -d src/claude_code_hooks_daemon ]` themselves:

- `scripts/setup_worktree.sh:184`.
- `scripts/install/mode_guard.sh:66`, a stricter variant.
- `scripts/health_check.sh:169`, which also re-checks the config-driven flag.

`daemon/validation.py:105-125` decides "is this the daemon repository" from `pyproject.toml`, a different marker. It is
a related question, and the remedy should say whether it merges into the one rule.

**Status**: ✅ Fixed on branch `agent-aad776239ba17caaa-f439650b`. Remedy:

- Each site calls `install_layout.is_self_install_mode` or `get_untracked_dir`. For a script that must run without the
  package, load `install_layout.py` by path, the way `daemon/signal_standalone.py` does.
- The shell scripts share one shell function for the test (the shell has no access to the Python one), kept in step with
  `install_layout.py` by a parity test.
- Add a QA detector, covering Python AND shell, so that no file except those two definitions tests for that marker to
  decide the install mode. Building a path in order to scan the source tree is not a decision, and stays allowed.
  Fact-check: `subagent-reports/261009-fact-check-n386-sonnet.md`.

Outcome: `daemon/cli.py` imports `get_untracked_dir`; `install/client_validator.py` and `utils/ccy_supervisor.py` call the rule;
`scripts/debug_info.py` loads `install_layout.py` by path (it runs on a bare interpreter). The shell function is
`is_self_install_checkout` in `scripts/install/mode_guard.sh`, called by `setup_worktree.sh`, `health_check.sh`,
`bootstrap-self-install.sh` and `detect_self_install_mode` (which keeps its extra `pyproject.toml` and real-clone terms),
with `tests/unit/install/test_self_install_shell_python_parity.py` running both on the same layouts. The detector is
`scripts/qa/check_install_mode_marker.py` (`llm_qa.py install_mode_marker`, rule `install-mode-marker`). Copies the ledger
and the fact-check both missed: `scripts/bootstrap-self-install.sh` and `tests/acceptance/conftest.py` now call the
rule. Deliberate residuals: `.claude/ccy/claude-supervise.py` keeps its own copy (`.exists()`) because the supervisor
wraps the user's session and must start with no daemon clone present (a first version loaded the rule by path and
crashed a fresh teammate clone); the detector does not scan `.claude/ccy/` or `CLAUDE/UPGRADES/` by design. The frozen
`CLAUDE/UPGRADES/v2/v2.11-to-v2.12/verification.sh` keeps its `[[ -d ]]` test: a historical guide must not depend on a
function added later. `daemon/validation.py:105-125` asks a different
question (does `pyproject.toml` name this package, which also holds for the daemon's own clone under a client's
`.claude/hooks-daemon/`), so it is left alone. Residual, outside the detector by design: `init.sh:2394`,
`provision.sh:68` and the top of the v2.11 `verification.sh` decide "is this the daemon repository" from
`src/claude_code_hooks_daemon/version.py`, a file marker one level deeper than the directory the detector matches.

### N385 — careless spellings the raw-text guards allow on main

**Source**: the Plan 00483 batch (c) review, round 1 (2026-10-09). Every probe called `matches()` directly on main;
the evidence is in `untracked/scratch/batchc-review/`. None of these came from batch (c), and each is allowed on main.

**Evidence**, by guard:

- **curl_pipe_shell**:
  - `sh -c "$(curl …)"`, which is Homebrew's documented install form and the most important item here;
  - `bash <(curl …)`;
  - `curl url -o x.sh && bash x.sh`;
  - `| env python3`;
  - `| sudo -u bob python3`;
  - `| node`.
- **worktree_file_copy**:
  - `cp -r <wt>/src .` and `rsync -a <wt>/ ./`, a whole-tree copy into the main checkout;
  - `cd /workspace; cp -r <wt>/src .` and `(cp …)`;
  - copies behind a wrapper: `command cp`, `nice cp` and `xargs cp`;
  - `cp -t src/ <wt>/…`;
  - `find -exec cp`.
- **root_recursion_guard**:
  - `bash -c 'grep -r x /'` and `time grep -r x /`;
  - `sudo find / …`;
  - `grep -rm1 x /`, where the clustered option hides the root;
  - `du -sh /` and `ls -R /`;
  - `rg x /home/user`.

Each is a spelling a careless agent writes, so all are in scope under the 00483 threat model. Out of scope (hostile, by the reviewer's call, which the coordinator accepts): a local program whose only job is to run stdin, such as `python3 -c 'exec(sys.stdin.read())'`.

**Status**: ✅ Fixed, all three guards, one branch each, merged to main on 2026-10-10/11 (each shape a red test first and a must-deny gate row). The shapes left open are recorded under each guard below as decisions, each needing data flow the segment view does not have.

- **curl_pipe_shell**: ✅ Fixed on branch agent-a220a4cbce194b561-7e5be5a9, except one shape. The pipe stage is now read word by word through `peel_command_wrappers` (so `| env python3`, `| sudo -u bob python3`, `| env FOO=1 bash` are seen, and `sudo tee /etc/apt/python.list` is not mistaken for an interpreter), `node` is an interpreter, and a downloading `$(...)`, backtick or `<(...)` is denied when it is the program: `sh -c "$(curl ...)"`, `bash -c`, `python3 -c`, `eval`, `bash <(curl ...)`, `source <(curl ...)`. Tests: `tests/unit/handlers/pre_tool_use/test_curl_pipe_shell_careless.py` (written red first, 28 failing, then green; allow rows for `curl -o x.tar.gz && tar x`, `curl | jq`, `diff <(curl a) <(curl b)`, `sh -c "echo $(curl ...)"`). Gate rows: `remote-code-*` in `scripts/qa/dangerous-invocation-corpus.yaml`.
  - **Left open, by decision**: `curl url -o x.sh && bash x.sh`. A same-command download-then-run is not reliably detectable. `curl -o x.sh U && sha256sum -c sums && bash x.sh` is the verified form the guard's own advice points at, and `bash -n x.sh` does not run the file, so a deny refuses the careful spelling; `curl -O`, `cd dir &&` and variable names lose the file name, so it would still miss the careless one. Recorded as `UNCOVERED-open` row `remote-code-download-then-run`.
  - Round 1 review additions, also fixed: `bash < <(curl ...)` and `bash -s < <(curl ...)` (RVM's form); a downloading substitution that starts a command inside a `-c` body (`sh -c "cd /tmp && $(curl ...)"`, `bash -c "set -e; $(curl ...)"`); `exec bash <(curl ...)`; `eval -- "$(curl ...)"`. `curl | node --version` (and `-v`, `--help`, and the python/perl/ruby equivalents) is no longer denied, since no program is read. The `-c` option test and the source-head set are now the shared `is_shell_command_option` and `SOURCE_HEADS` in `utils/command_position.py`.
  - Also still not seen: a download held in a variable and run later (`x=$(curl ...); bash -c "$x"`).
- **root_recursion_guard**: ✅ Fixed on branch agent-a8a71702237637e77-712d8f8b. Each segment is now read past `time`, `VAR=` assignments and the shared wrappers (`peel_command_wrappers`), and a shell's `-c` body (via `is_shell_command_option`, `SHELL_NAMES` now public in `utils/command_position.py`) is judged as a command of its own, to three levels. Segments are split quote-aware (`split_unquoted_spans`), so `bash -c 'cd /tmp; grep -r x /'` keeps its body whole. A short option cluster is read up to the first value-taking letter (`grep -rm1 x /` denied; `-m1r` is not recursion). Tests: `tests/unit/handlers/pre_tool_use/test_root_recursion_guard_careless.py` (written red first, 30 failing, then green; allow rows for `grep -r x .`, `grep -r x /workspace/src`, `find /workspace`, `du -sh /workspace`, `ls /`, `ls -la /`, `ls -r /`, `rg x src/`, `grep -m1 x /etc/hosts`). Gate rows: `root-recursion-*` in `scripts/qa/dangerous-invocation-corpus.yaml`.
  - **Scope extended deliberately** to `du` and `ls -R`/`--recursive`: the guard's text named search tools, but the harm it prevents is the whole-disk walk, and these walk the same tree at the same cost (`du`'s depth option limits printing, not the walk). The rule text, verbose message and guidance now say so.
  - **`rg x /home/user`**: `rg` was already a walker; the gap was the root list (`/home` exact, a directory below it is a project root by design). The current user's `HOME` value is now the home tree, exactly as `~` and `$HOME` are. **Left open, by decision**: `/home/<another user>` and any other spelling that is not this user's HOME, because a directory below `/home` is indistinguishable from a project root.
  - **Round 1 review fixes**: the spelled-out HOME is no scan root only when it equals the project root or lies inside it (`resolve_project_root`), so a container with HOME=/workspace can still `grep -r x /workspace`; when HOME is a PARENT of the project (`/home/user` over `/home/user/proj`, the usual layout) it stays denied, like `~` and `$HOME` (the first wording of this fix wrongly exempted that case); a dangerous root followed by `/*` is that root (`du -sh /*`, `ls -R /*`, `grep -r x /*`, `find /*`, `~/*`); `ionice` joined the shared `COMMAND_WRAPPERS` table; options and `--` between `-c` and the command string are stepped over. DRY: `utils/recursive_search.py` and `utils/git_commit_parsing.py` had their own `_SHELLS` sets; both held exactly {bash, sh, dash, zsh, ksh}, the same members as `SHELL_NAMES`, so they now import it with no behaviour change. Tests written red first (15 failing).
- **worktree_file_copy**: ✅ Fixed on branch agent-a6b15aeb31a90918a-939edbf5. The copy is now read from its operands (source, destination, `-t DIR`, recursion), not only by the code-dir text patterns: `cp -r <wt>/src .`, `rsync -a <wt>/ ./`, `cd /workspace; cp ...`, `(cp ...)`, `command cp`, `nice cp`, `cp -t src/ <wt>/...`, `xargs cp` and `find -exec cp` are denied. Wrappers go through the shared `peel_command_wrappers` (`_effective_command` no longer keeps its own wrapper list), segments through `command_position_segments`. Tests: `tests/unit/handlers/test_worktree_file_copy_careless.py` (written red first, 46 failing; allow rows for main-to-worktree, within one worktree, worktree to `untracked/scratch/`, `git -C <wt> ...`, `cd <wt>` then `.`). Gate rows: `worktree-copy-*` in `scripts/qa/dangerous-invocation-corpus.yaml`.
  - **How the destination is decided**: an explicit destination is main-repo code when its first component (any component, if absolute) is a code dir. A bare `.` is the cwd, tracked only from a LITERAL `cd`/`pushd` earlier in the same command and the hook's `cwd` field: inside a worktree it is that worktree (allowed); a relative `cd` into a code dir makes it that code dir (denied); any other absolute `cd` is the main checkout, except `/tmp`, `/var/tmp`, `/dev/shm`. A `cd` that cannot be resolved (`$VAR`, `$(...)`, `-`, `~`, no argument, `..`) leaves it UNKNOWN and a bare `.` is not denied (an explicit code-dir destination still is). A `cd` inside a subshell is not tracked. A bare `.` into main is denied only for a whole-tree copy (`-r`/`-a`, `mv`, a worktree root) or a source under a code dir; `cp <wt>/notes.txt .` is allowed.
  - **Left open, by decision**: `xargs` takes its source from the pipeline stage just before it, so `ls <wt>/src; xargs cp -t src/ < list` (source from a file) is not seen; a `cd` into a variable then `.`; a `cd` inside a subshell followed by a copy in the same subshell; `find -exec sh -c 'cp "$1" src/' _ {} \;`. Each needs data flow the segment view does not have.
  - Round 1 review fixes: an absolute destination is read after the main checkout root it sits under and only its first component counts (`<root>/untracked/scratch/src` and `/tmp/src/` are allowed, `<root>/src` is denied); a relative source is resolved against a cwd inside a worktree, so `cp src/x.py /workspace/src/` run from a worktree is denied (copying within the worktree stays allowed). Duplicated flag parsing is filed as N397.
  - A copy into ANOTHER worktree still goes through the older text patterns (an existing test pins that), and `dd of=` is still read only by them.

### N384 — `/hooks-daemon optimise` recommends the `daemon_stats` health line to every project

**Source**: the owner, 2026-10-09: "daemon stats is only useful in this repo, normal projects should not have it
enabled".

**Evidence**: `DaemonStatsHandler` (`handlers/status_line/daemon_stats.py`) did not override `get_relevance()`, so it
inherited `Relevance.always()`. The optimise review recommends enabling every relevant handler whatever its default,
so it told every client project to turn on a daemon developer's diagnostic (uptime, memory, log level, error count).
`default_enabled = False` kept it off at install, but the review then overrode that.

**Status**: ✅ Fixed on main. `get_relevance()` is applicable only in a self-install checkout, decided by the one
rule `daemon/install_layout.is_self_install_mode` (the first fix hand-rolled its own marker, which is N386); elsewhere the review lists it as "not applicable here". The
tests were written red first in `tests/unit/handlers/status_line/test_daemon_stats.py`. The optimise doc names it
among the non-universal handlers, and release note 008 tells clients they can switch it off.

### N383 — a quoted git global-option value with a space hides a destructive subcommand

**Source**: the Plan 00483 batch (b) review round 2 (2026-10-09, merged at fe54af5e6).

**Evidence**: the review probed these shapes on main and on the batch (b) tip, and every one was allowed:

- `git -C 'my dir' reset --hard`, also with `"my dir"` and `my\ dir`;
- the same with `stash`, `clean -fd` and `checkout -- f`;
- `git -c 'user.name=A B' reset --hard`.

The batch (b) round-1 tip denied them only by accident. A directory with a space is an ordinary careless spelling, so the shape is in scope under the 00483 threat model. The probe is `untracked/scratch/00483-review-batch-b-probe4.py` (its output is `00483-r2-probe4-main.txt`).

**Status**: ✅ Fixed on branch agent-a0faad4a67ec2a1cf-eb2b861e (Plan 00483 batch (c)): the shared `_GIT_GLOBAL_OPTION` in `utils/command_evasion.py` (behind `GIT_INVOCATION`, used by destructive_git and git_stash) reads a quoted or escaped word, so both handlers deny these shapes; they are in the must-deny tests. The quote pieces are shared with `_MESSAGE_BODY_PATTERN`.

The remaining duplicate-reader NIT from the same review is filed as N390; the guidance omission of `-e` is fixed in batch (c).

### N382 — `changed --range` does not select tests that discover handlers by scanning the package

**Source**: the coordinator, 2026-10-09. The Plan 00484 batch 3.1a agent reported a failing test that also failed on
main.

**Evidence**: `tests/integration/test_bash_write_blindness_coverage.py::TestEveryKeyedHandlerHasAVerdict` failed on
main after the 00499 Phase 1b merge (64823600a): `WriteProtectedPathsHandler` keys on Write/Edit and had no recorded
verdict. `llm_qa.py changed --range 0ef4ce3942a9..HEAD --allow-unmapped` reported 38/38 green over that merge, so it
never selected the test. The test finds its handlers with `pkgutil` and a source scan, not by importing the changed
module, so an import-based selector cannot reach it. This is the same shape as N380: a whole-repo property test that
lives far from the module that breaks it.

**Status**: ✅ Fixed on branch `agent-ab9769c816332d0b8-fc3ca42b`: a declared rule in `scripts/qa/changed_tests_map.yaml`
pins the 23 enumerating tests for any file under `handlers/` (1610 tests, 64 s with `--no-cov`, so every handler change
now costs about a minute more); `tests/unit/qa/test_handler_enumerating_tests_are_selected.py` checks each still
enumerates and that no test under `tests/` that walks the handlers package (or, under `tests/integration`, asks the
registry for them) is missing. Earlier note: the regression was
fixed on main (a PARTIAL verdict row, with its reason). The original remedy text follows: the selector
should always run the tests that enumerate every handler whenever any file under `handlers/` changes. Two walk the
package with `pkgutil.walk_packages` (blindness coverage, guidance coverage), and template consistency enumerates
through `HandlerRegistry.discover()`. The selector's map sends `handlers/pre_tool_use/*.py` only to
`test_ordinary_command_regression_gate.py`. A pinned list in `scripts/qa/` is one remedy, with a test that each listed
file really enumerates the handlers. Fact-check: `subagent-reports/261009-fact-check-n382-sonnet.md`.

### N381 — `test_subagent_full_qa_blocker` fails under the pytest a fresh venv installs

**Source**: the Plan 00484 batch 3.1a review (2026-10-09,
`subagent-reports/261009-00484-3.1a-review-r1-opus.md` in Plan 00484 once committed).

**Evidence**: the file passes on main with the shared venv. In a worktree whose venv was built fresh, it fails
because the full-QA blocker does not recognise a newer pytest's options. So the blocker's table of pytest options
is pinned to one pytest version, while the venv resolves whatever version is current.

**Status**: ✅ Fixed. Hypothesis partly confirmed. The completeness pin tests do fail when the running pytest is newer
than the tables: with pytest 9.1.1 overlaid they failed on `--max-warnings` and `--report-chars` (pytest 9.1 core) and on
seven plugin options from pytest-xdist 3.8 and pytest-timeout 2.4 (`--px`, `--session-timeout`, `--testrunuid`, `-d`,
`--loadscope-reorder`, `--no-loadscope-reorder`, `--timeout-disable-debugger-detection`). Neither plugin is in
`pyproject.toml` or `uv.lock`. The lock has pytest 9.0.3; 9.1.1 got into the scratch venv because it was built with an
unlocked `uv pip install`. `scripts/setup_worktree.sh` builds with `uv sync --frozen`, which honours the lock, so no
evidence was found that the worktree build ignores it, and how the original failing venv was built is unverified.

The blocker's reading of an unknown option was not safe in both positions: before a path it swallowed the path (fail
closed), but after a narrow path `pytest <narrow> --brand-new-bool tests` swallowed the suite word and was allowed.
Fix: under a grammar an unknown option is judged both as a value and as a boolean, and the run is denied if either
reading is the whole suite. The options are in the tables, the completeness check stays as the signal to add the next
ones, and red tests cover the after-path position. No lock edit.

### N380 — agent branches pass their targeted tests and break the cross-cutting ones

**Source**: the coordinator, 2026-10-09. After N379, `llm_qa.py changed --range 85c4c73b1..HEAD` was run over every
merge since the last green gate.

**Evidence**: 6 tests fail on main that no agent ran:

- **00499 Phase 1:** the priority-band check, the default-enabled template consistency check (x2), and registry
  option injection for `write_protected_paths`.
- **00470 Task 6.4:** the `HookInputField` single-source check, and the event-socket enrichment "left untouched" test.

Each test guards a property that every handler or every payload read must satisfy. None of them lives near the
changed module, so a targeted run by name or import never selects them. Two more points:

- `changed` with no `--range` on main refuses to run, because HEAD is the base itself
  (`scripts/qa/run_changed_tests.py:1031-1038`). The advice "run `changed` on the merged head" therefore checks
  nothing on main.
- Agents CAN run `llm_qa.py changed`. R-SUBAGENT-FULL-QA blocks only `all` and `tests`
  (`.claude/hooks-daemon.yaml:524-528`). The coordinator had told every agent not to run `llm_qa.py` at all, to keep
  them off the host-wide QA lock while the full gate ran. That is why no branch carried a green `changed` record, and
  `changed` would have run these whole-repo checks.

**Status**: 🟢 Fixed. The six regressions were fixed on a worktree branch, after a fact-check refuted two of this
entry's first-draft claims. The remedies:

1. Done in 8c9ac4cf4: `merge_qa_advisor` prints the exact `--range <pre-merge head>..HEAD` command.
2. Agents run `llm_qa.py changed` on their own branch before handing off, except while the coordinator's full gate
   holds the lock.
3. The coordinator runs `changed --range <pre-merge>..HEAD` after every merge onto main.

Items 2 and 3 were the unchecked part: `CLAUDE/QA.md` carried the split table but not the lock exception nor the
bare-`changed`-refuses-on-main consequence. Both are now stated under that table. No owner decision is involved.

### N379 — a branch merged after a green gate that never saw it

**Source**: the coordinator, 2026-10-09. The B4 full gate ran on main at 85c4c73b1. The N359 and 00499 branches
were merged after it went green (7aa463588, 8887b2435). Their agents had run only targeted tests, so the
whole-repo checkers never saw their code before the merges.

**Evidence**: `llm_qa.py changed` after the merges reported three new failures:

- `error_hiding`: two `return-none-on-error` findings in `utils/plan_fact_check.py` `_take`, from N359.
- `security`: bandit B105, from 00499 (`core/utils.py`, `token == "--"`).
- `generated_doc_drift`: 416 lines in `.claude/HOOKS-DAEMON.md`, a stale copy committed on the 00499 branch.

`merge_qa_advisor` did not fire on either merge. The gate's result was green, but it described a different tree.
The advisor was silent because it matched only `worktree-*` branches (`WORK_BRANCH_PREFIX` in
`branch_count_advisor`). An `isolation: worktree` agent dispatch names its branch `agent-<hex>-<hex>`, so every
agent branch was merged unadvised, and `branch_count_advisor` left agent branches out of the WIP count too.

**Status**: ✅ Fixed. The failures were fixed forward in 06ab3658e. Both handlers now take their branch shapes from
`git_repo.WORK_BRANCH_PREFIXES` (`worktree-`, `agent-`), with tests through each handler and release-note callout
004\. The process remedy is the coordinator's: run the full gate on a tree that holds the branches to be merged
(merge them into a candidate first), or follow every merge onto main with `llm_qa.py changed` before calling it
done.

### N378 — the `[awaiting-human]` marker is one project-wide file, cleared by any session's prompt

**Source**: the Opus session-modes design review for Plan 00501 (2026-10-08,
`untracked/agent-reports/261008-session-modes-design-opus.md`, findings F1–F3).

**Evidence**: the marker is `untracked/human-input-blockage-marker.json` (`utils/blockage_marker.py:41`), one file
for the project, so whichever session writes last wins. The suppressor clears it on any prompt that is not a
`[tick:...]` cron tick (`classify_tick`), so the ccy supervisor's own typed `continue` or `/goal` lines (which start
with `🤖 [ccy-supervisor`) count as the owner returning. The supervisor never reads the marker, and the existing
`utils/human_presence.py` check is not used here. All three fail open: ticks are delivered when they need not be.

**Status**: ⬜ Open, owner ruling 2026-10-08: fine to leave, because session modes (Plan 00501) may replace the
marker with a per-session mode. Close it with 00501, or fix it alone if 00501 keeps the marker.

### N377 — synthetic sessions still read the account's live usage in three more places

**Source**: the v3.69.0 Step 8 gate. The account went over this host's usage ceiling mid-gate, and every synthetic
session routed through the real chain was paused. Fixed for the playbook harness, `test_tool_use_error_recovery`,
`test_full_qa_gate_is_never_deadlocked` and the dangerous-invocation corpus check by
`utils/usage_pause.synthetic_session_exemption` (c2195729b).

**Evidence**, still open:

- `hooks-daemon probe` with a fresh session id is denied by `R-USAGE-PAUSE-TOOL` while the account is over the
  ceiling (seen in the 3.69.0 manual test #353, which had to probe as the owner-overridden session).
- Pause records for the synthetic ids `smoke-test-probe` and `socket-stdin-*` were left in
  `untracked/context-sidecar/` during the gate. Their checks passed, but they read live usage and can fail the same
  way.

**More evidence**: the B4 merge gate (b3ee935aa) failed on exactly these sites:
`test_stop_hook_hard_block::test_stop_hook_exits_2_on_block` and
`test_forwarder_socket_stdin::test_stop_forwarder_exits_2_on_block_with_socket_stdin`, on both interpreters (the daemon
answered `{}` instead of the Stop block, because the probe session was paused).

**Status**: ✅ Fixed at the source rather than per site. `usage_pause_gate.try_start_pause` now never pauses synthetic
traffic (`synthetic_traffic.is_synthetic_event`: the `synthetic_source` marker, or a known synthetic session shape).
That covers `hooks-daemon probe` (`manual-probe`), the smoke test and every marked test probe in one place. A real
Claude Code payload carries no marker and a UUID session id, so it is still paused. The per-site
`synthetic_session_exemption` wrappers stay: they also clear a pause record left from before this fix.

### N375 — the hook contract is audited at Claude Code 2.1.272 and the upstream hooks doc has changed since

**Source**: v3.69.0 release Step 1c. `bin/hooks-daemon contract-status` returned CHANGED: recorded sha256 `0dc5622c…`
(322902 bytes, audited v2.1.272), upstream `403645d3…` (250548 bytes). The release host ran 2.1.293.

**Evidence**: `tests/integration/test_claude_code_version_record.py::TestAgreesWithContractMeta` requires the newest
recorded `claude_code_version` to equal `META.json`'s `last_audited_claude_code_version`, so v3.69.0 is recorded as
`unknown` with `reviewed_through: 2.1.293`, as v3.68.0 was. The changelog reviews for 2.1.272 to 2.1.293 found nothing
that changes hook payloads or output, but nobody has re-read the hooks doc itself against the vendored per-event JSON.

**Status**: ✅ Fixed ([report](subagent-reports/261011-batch-n-sonnet.md)). The raw hooks doc was re-fetched (266649 bytes,
sha256 `3a1f9445…`) and checked against every per-event JSON by script, output side first. The first pass missed the input
side (review round 1); a second pass, plus a diff against the 2026-09-16 raw copy kept in the main checkout, found the rest.
Real gaps: `Elicitation` and `ElicitationResult` document a top-level `decision: "block"` (and discard `reason`), which the vendored JSON denied and
the permissive fallback schema would have rejected; both now have the contract entry and a bespoke response schema
(their notes record that Claude Code ignored a top-level `decision` there from v2.1.105 until v2.1.284).
`UserPromptSubmit` gained the documented `session_title` input. Input side: `mcp_server {name, source}` (v2.1.274) is now a
conditional input field on PreToolUse, PermissionRequest, PostToolUseFailure and PermissionDenied (the daemon reads it
nowhere: recorded gap, N412), and `agent_id` (v2.1.290) on TaskCreated, TaskCompleted and TeammateIdle. Newly documented
and recorded, not acted on: the `onFailure` hook config (`"continue"` default or `"block"`, v2.1.295; a policy hook that
fails would otherwise let the action through, worth considering for the daemon's own hook registration) and the Stop
hook's 8-consecutive-continuation cap (`CLAUDE_CODE_STOP_HOOK_BLOCK_CAP`, N411). Residual: `core/hook_result.py:76` does
not list Elicitation or ElicitationResult among the events that carry a top-level block, so if they are ever wired,
`_format_top_level_block_response` would add a `reason` the new schema rejects; decide then whether to wire them and drop
`reason` for them with a test. `META.json` and its two pinned tests moved to
`last_audited_claude_code_version` 2.1.296. `TestAgreesWithContractMeta` now requires the newest recorded release version
not to be AHEAD of the audited contract (a refresh between releases leaves META ahead until the next release records its
tested version). `claude-code-versions.yaml` is untouched: v3.69.0 stays `unknown`, the next release records 2.1.296.
The Claude Code changelog review stops at 2.1.293 (installed is 2.1.296), so the staleness advisory's review-drift half
still speaks until the reviewer runs over 2.1.294 to 2.1.296.

### N374 — v3.69.0 release code review: non-blocking findings to work through

**Source**: the v3.69.0 release code review gate (three reviewers over `git diff v3.68.0..HEAD -- src/`):
[pre-tool-use](subagent-reports/261007-v369-review-pre-tool-use-opus.md),
[core/daemon/handlers](subagent-reports/261007-v369-review-core-daemon-handlers-opus.md),
[utils/install/rest](subagent-reports/261007-v369-review-utils-install-rest-opus.md). Each report gives file:line,
evidence and a fix; several have probe scripts under `untracked/scratch/review-v369/`, `untracked/scratch/rev/` and
`untracked/scratch/review-rest/`, which are not kept across a container reset.

**Evidence** (all judged non-blocking for the release; the most security-relevant first):

01. `rg -r X needle` is parsed as searching root `needle`, not `.`: `-r`/`--replace` takes a value the recursive
    search parser does not consume, so protected files under `.` are missed (`utils/recursive_search.py:62-69, 189-201`).
02. A glob that reaches a protected file is allowed silently while the protected-file index is still building after a
    restart; the docs promise an advisory (`secret_file_guard.py:1394`, `quarantine_artefact_read_guard.py:337`).
03. `git push --mirror` and `git push --prune` delete remote refs but miss the human-only remote-delete rule
    (`destructive_git.py:113`).
04. `host_command_guard` misses `docker run -itv /:/host` and `docker compose run -v /:/h`
    (`host_command_guard.py:178-245`); it denies `gh auth token > /dev/null` and treats `pypi.python.org` as non-PyPI
    (`:294-312`, `:51`).
05. Plan fact-check delivery has no lock: two concurrent events can deliver one check twice, and an unreadable record
    can raise `FileNotFoundError`; it goes to whichever session or sub-agent calls next
    (`utils/plan_fact_check.py:250-259, 349-376`, `plan_fact_check_feed.py:97-124`).
06. `daemon_sync_after_merge.py:197-198` takes the LAST effective cwd as the merge directory.
07. `check-effective-handlers` exits 1 on malformed YAML, which `scripts/upgrade.sh` reads as "handlers change
    state"; its exit codes are untested (`cli.py:4263-4297`).
08. The upgrade rewrites a `CCY_CLAUDE_WRAPPER` line pointing at a custom directory, possibly to a missing file
    (`install/ccy_supervisor.py:244-258`).
09. `find_under` runs `git check-ignore` once per ignored protected file in one PreToolUse call
    (`utils/protected_file_index.py:136-142, 187-200`); its `index_for` docstring says 600 s where the code retries
    at 30 s (`:331-333`).
10. The open-issue listing stops at 100 without saying so (`utils/github_issue_validity.py:75, 486-509`).
11. Smaller: autonomy re-detects the container runtime per event (`utils/autonomy.py:57-59`); a hard-coded
    `"completed"` and duplicated pattern compilation in `cli.py:3925, 7751-7756`; the fallback response schema would
    reject a top-level `decision` (`core/response_schemas.py:451` at the time; `_permissive_response_schema` now); an unreadable doc is logged only at DEBUG
    (`docs_qa/checks/unlisted_fake_value.py:123`); repeated literals in `destructive_git.py:502-536`;
    `sensitive_content` re-reads `.claude/fake-values.yaml` on every matching write.

**Status**: ✅ Fixed, with one 🚫 deliberate limit (the cold-index glob, "Known residual of item 2" below). Defects fixed before the v3.69.0 tag (RELEASING.md: a release carries no known defect), merged at
9028bc3a1, one commit each, test-first ([report](subagent-reports/261008-v369-review-defect-fixes-sonnet.md)): items 1
to 8, the docstring and 100-issue halves of 9 and 10, the unreadable-doc logging in 11, the destructive_git named
constants, `bash_safe_mode` gaining `validate_options` (the N373 class), and two items from the Step 1c Claude Code
review: Grep targets named in `file_path` are now judged like `path` (a guard bypass since Claude Code 2.1.292), and
report filenames stay under the filename limit with 256-character agent names. Still open, non-defects (cost and
refactoring): the per-file `git check-ignore` calls in `find_under`, autonomy re-detecting the runtime per event, the
hard-coded `"completed"` and duplicated pattern compilation in `cli.py`, the latent fallback-schema trap in
`core/response_schemas.py:451` (now `_permissive_response_schema`, `:468-487`), and `sensitive_content` re-reading `.claude/fake-values.yaml`.
**Residuals worked in batch N** ([report](subagent-reports/261011-batch-n-sonnet.md)), test-first: `find_under` asks git
about each root once per call; autonomy reads the runtime `ProjectContext` cached at startup (detecting only with no
initialised context); the fallback-schema trap is real (Elicitation, ElicitationResult) and fixed, with a test that no
event left on the fallback documents a top-level decision; `sensitive_content` caches the parsed registry keyed on the
file's mtime and size. ~~**Still open**: the `cli.py` pair (hard-coded `"completed"`, duplicated pattern compilation), because
`daemon/cli.py` was off limits to that batch.~~ ✅ cleared by batch Q
([report](subagent-reports/261011-batch-q-sonnet.md)): `CiRunState.is_completed` (built on the existing
`_CI_COMPLETED`) replaces the literal in `cli.py`; `_capture_value_swapper` now compiles through the guard's own
`compile_public_pattern` (made public), so the two cannot drift. Round 2 (review fixes): a pattern for a registry kind
that does not compile, and a non-mapping entry, refuse the capture with "nothing was written" and no traceback (the
first draft dropped the pattern and wrote the real value); every pattern configured for a kind now applies
(`swap_unlisted_fakes` takes a sequence per kind, not last-wins); the guard skips a non-mapping `public_patterns` entry
with a logged warning instead of an `AttributeError` at hook time; `mkplan.bash` lost its second collision scan, which
used a different rule from `filesystem_highest`. Known residual of item 2:
with a cold index, a glob carrying name text (`cat report-*.txt`) still gets no advisory, to keep
`test_an_unrelated_star_bearing_token_stays_allowed` intact.

### N376 — four tests fail under the full gate's concurrent load and pass alone

**Source**: the v3.69.0 release gates.

**Evidence**: each failed in one gate run and passed repeatedly alone:
`test_safety_handlers_hostile_input_performance.py::TestCombinatorialSmallInputShapesStayLinear` (blaming a different
handler each time, 2 of 5 alone-runs failing before the fix), `tests/unit/core/test_chain.py::...::test_deadline_exceeded_denies_when_a_slow_handler_exhausts_the_whole_chain`,
and `tests/unit/supervise/test_abandoned_input_flush.py::TestSuperviseEndToEndAbandonedFlush::test_abandoned_message_is_submitted_then_compacted`.
The scaling sweep now takes the minimum of CPU-time samples and the chain deadline tests use a manual clock (merge
9a9d5e6f6, thresholds unchanged), but the sweep still failed once more under load (`host-command-guard`,
`deep_bash_c_nesting`, 5/5 alone): CPU time per operation inflates on shared cores while three legs run at once.

**More evidence** (the v3.69.0 Step 8 gate, host load about 20; each passed on `--resume` or alone):
`tests/unit/core/test_router.py::TestEventRouter::test_route_passes_deadline_seconds_through_to_the_chain` (a
2-second wall-clock poll for a straggler thread; it needs the manual clock `test_chain` now uses), the `[nesting]` sweep
(`UpgradeApprovalGuardHandler` 25x for 8x input in-suite, 3 of 3 passes alone on py3.12), the `[.md]` deep-path
sweep (`RemoteDocsProvenanceHandler` 73x for 8x) and `test_client_owned_asset_lint`'s 120-second shellcheck timeout.

**Status**: 🟡 Partly fixed (batch D, branch `agent-aeccce8de2ff73867-3d7478ce`). The sweep half: the owner's answer on
the 2026-10-11 sheet was filed as GitHub #107 (sweeps in their own CI job, thresholds never loosened), which is folded
into Plan 00476 as Design 6 and Task 2.2.

Fixed: the supervisor end-to-end test (`test_abandoned_input_flush.py`) now keeps its child alive until the decision
log holds the compact, with a load-scaled hang cap, instead of `sleep 0.5` (the supervisor logs its child's argv into
the same log, so the grep pattern brackets its first character to avoid matching itself); the router straggler test
(`test_router.py`) waits on a `threading.Event` the handler sets, not a 2 s poll; `test_client_owned_asset_lint`'s
120 s shellcheck timeout is load-scaled; the chain deadline tests were already on a manual clock (verified, no change).

Still open, not changed: running the performance sweeps (`test_safety_handlers_hostile_input_performance.py`: the
`[nesting]`, `[.md]` deep-path and combinatorial sweeps) outside the concurrent phase. `run_test_matrix.py` runs the
PRIMARY leg, with every shard, in phase 1 beside each extra interpreter's `unit` leg; only the extras' `rest` legs are
serial. A serial shard for the primary therefore means a second primary leg in phase 2, which the runner does not
model: checkpoint keys are `py{version}-{scope}`, results are keyed by `PlannedRun`, `primary_report_from_shards` and
the coverage combine assume one primary leg, and `fully_covered_versions` reads scopes. That is a runner redesign, not
a minimal change, so it is left for the owner or coordinator to choose between (a) that redesign, (b) a `--serial`
pass after the matrix that runs the marked sweeps alone (which would add a stage), or (c) leaving the sweeps and
accepting a re-run on a loaded host. Never loosen a threshold.

### N373 — an invalid `stand_in_delay_hours` silently unregisters the whole Stop enforcement handler

**Source**: the v3.69.0 release code review gate
([report](subagent-reports/261007-v369-review-core-daemon-handlers-opus.md)), graded BLOCKER.

**Evidence**: the option setter in `handlers/stop/auto_continue_stop.py:653-667` raises on 24, 0 or `"3"`, and
`handlers/registry.py:350-366, 948-949` catches that around the whole handler, so `AutoContinueStopHandler` (the
`STOPPING BECAUSE:` enforcement and the awaiting-human marker) is dropped with only a WARNING log. Nothing reaches
`option_failures`, so the session-start alert stays silent.

**Status**: ✅ Fixed before the v3.69.0 release (commit f4d3c34a6, merged to main). `AutoContinueStopHandler` gained
a `validate_options` like `IdleHousekeepingAdvisoryHandler`'s, so the registry withholds a bad value, reports it on
`option_failures` and keeps the handler on its 3-hour default. Tests in
`tests/unit/handlers/test_registry_option_validation.py` register through `register_all` with 24, 0, -1, `"3"`,
`True` and NaN. Same class, not fixed: `bash_safe_mode`'s `mode` and `exempt_patterns` setters raise and drop the
handler. Those setters are unchanged since v3.68.0, and the docstrings describe the rejection at load as intended; whether it should
report through `option_failures` instead was left open here, but N374 item 12 (commit fa264c98f) then gave
`bash_safe_mode` a `validate_options` (`handlers/pre_tool_use/bash_safe_mode.py:244-262`), so a bad `mode` or
`exempt_patterns` is now reported and the handler stays on its defaults. Settled in code (a coordinator change, put to
the owner for confirmation with the limits); no open ruling remains on this row.

### N372 — the daemon-docs guard warns on the project's own `CLAUDE/` when the repo folder ends in `hooks-daemon`

**Found**: by the owner's desktop session, 2026-10-07. Reading `CLAUDE/Plan/README.md` in a clone named
`claude-code-hooks-daemon/` drew the warning that it was "the hooks-daemon's internal docs copy".
`daemon_docs_guard.py:20` matches any path containing `hooks-daemon/CLAUDE/`, so every project folder whose name ends
in `hooks-daemon` trips it. It should match only the `.claude/hooks-daemon/CLAUDE/` segment. Same class as the loose
path matching fixed in Plan 00458.

**Status**: ✅ Fixed on this branch (merge pending). The guard now uses `matches_path_segment` from
`utils/path_segments.py` with `.claude/hooks-daemon/CLAUDE/`. Tests in
`tests/unit/handlers/pre_tool_use/test_daemon_docs_guard.py`:
`test_not_matches_project_folder_ending_in_hooks_daemon` (five parametrised paths) and
`test_matches_daemon_install_inside_project_named_hooks_daemon`.

### N371 — the plan counter is per clone, so a second clone of this repository would reuse plan numbers

**Found**: by the owner's desktop session, 2026-10-07 (Plan 00498 desktop check). In the desktop clone
`git config --local hooksdaemon.latestPlanNumber` read 489, while plan folders up to 00499 exist on main and the
container clone reads 499. The counter lives in each clone's local git config. `mkplan.bash` already scans the
plan folders (including `Completed/`) and dies when they run ahead of the counter (lines 764-766), so with
00490–00499 pulled it refuses rather than reusing a number. It reuses one only when the clone's folders are stale
too. The daemon's `counter + 1` path (`plan_numbering.py:180`) does not look at the disk. The guidance says "the
daemon keeps it correct across branches"; nothing says across clones. Remedy: `mkplan.bash` advances the counter to
the highest plan number on disk instead of dying on that drift, and the daemon's path checks the disk the same way.

**Status**: ✅ Fixed by batch K (merged in 3c2efc835). Reproduced first: with the
counter at 208 and `00212-…` or `Completed/00250-…` on disk, `mkplan.bash` died "counter (208) is behind the highest
plan on disk", and `next_plan_number_for_target` returned `00006` for counter 5 with `Completed/00020-…` on disk
(3 mkplan tests and 1 daemon test red). Now `mkplan.bash` (the CLAUDE/Plan copy and the bundled template) prints a
note and advances the counter to the disk high-water mark, and the daemon path returns `max(counter, disk) + 1`.
A counter ahead of the disk is still trusted. Tests: `tests/unit/scripts/test_mkplan_counter_drift.py`,
`test_counter_behind_disk_is_overtaken_by_the_disk`. This also delivers Plan 00488 Task 3.3.

Residual, from the batch K review (none a regression):

- ✅ cleared by batch Q (`mkplan.bash` and the bundled template now apply the daemon's rule: a numbered folder holds
  its number and is not searched, every other folder is searched at any depth, dot-folders included; pinned by
  `tests/unit/scripts/test_mkplan_scan_depth_parity.py`, which runs both against one fixture tree and was red on four
  of seven shapes first): The two disk scans disagree below one level: `mkplan.bash` `filesystem_highest` (~191-206) looks at `*/` and
  `*/*/` only, while the daemon's `highest_plan_number` searches every non-numbered subfolder at any depth, so a plan
  at `Completed/2025/00300-x` is counted by the daemon and missed by mkplan; the comment at ~187 claiming the scan
  "mirrors the daemon's" is wrong. Remedy: one scan, pinned by a shared fixture test.
- ✅ cleared by batch P (CLAUDE.md block regenerates on the coordinator's daemon restart): The counter-only fallback
  advice (`plan_number_helper.py` ~767, and the CLAUDE.md block generated from it) still
  says "read the counter and add 1", which reuses a number when the counter lags. Remedy: take the higher of the
  counter and the highest plan on disk, then add 1.
- ✅ cleared by batch Q (`mkroutine.bash` prints a note and advances to the disk high-water mark; there is no bundled
  template copy of it; tests in `tests/unit/scripts/test_mkroutine_scaffolder.py` replace the two that asserted the
  refusal): `CLAUDE/Routine/mkroutine.bash` (~226-229) still refuses when its own counter lags the disk. Remedy: the same
  advance, with a test.
- ✅ cleared by batch P (`tests/unit/scripts/test_mkplan_template_parity.py`): No test asserts
  `CLAUDE/Plan/mkplan.bash` is byte-identical to the bundled template; a one-sided edit is caught only
  by the session-start `deployed_artefact_drift` advisory. Remedy: a byte-parity unit test.

### N370 — the sed guard denies a `git -C <dir> commit -m` message that mentions an in-place sed edit

**Found**: by the coordinator, 2026-10-06. `git -C /workspace add <dir> && git -C /workspace commit -q -m '… sed -i …'`
was denied as `R-SED-FILE-MODIFICATION`. The guidance exempts "a `git commit` message mentioning sed (sed must follow
`git commit` with no command separator between)". Here sed did follow the commit with no separator, but the commit
was spelled `git -C <dir> commit`, so the exemption appears to match only the literal `git commit` adjacency. The
same message without the sed word was allowed.

**Fix**: recognise the commit subcommand after git's global options (`-C <dir>`, `-c k=v`, `--git-dir`,
`--work-tree`), the way the other git-aware guards parse it. Test both spellings.

**Status**: ✅ Fixed on branch `agent-a212b0493fe461dab-aedeff9c` (merge pending). Reproduced on main for
`-C` and `-c` spellings. The commit pattern is built on `GIT_INVOCATION` (now `_GIT_MESSAGE_COMMAND` in
`sed_blocker.py`, covering commit, merge and tag since N399; the shared pattern from
`utils/command_evasion.py`), so `git -C <dir>`, `-c k=v` and `--git-dir=` all reach the commit subcommand; the
same-segment rule is untouched. The exemption text in the handler guidance names the global options. Tests in
`tests/unit/handlers/test_sed_blocker_git_global_options.py`: seven allowed commit spellings and six shapes where an
executed sed stays denied.

### N369 — a forwarder integration test fails inside every worktree and passes on main

**Found**: by the coordinator, 2026-10-06, in Plan 00495 Task 2.7's branch QA.
`tests/integration/test_forwarder_socket_stdin.py::test_stop_forwarder_exits_2_on_block_with_socket_stdin` failed
with a 15 s "Daemon startup timeout" in the worktree, failed the same way on the branch's parent commit, and passed on
main (61 of 61 for the forwarder and status-line files after the merge). Each worktree carries an untracked
`.claude/hooks-daemon.env` copied from main, with `HOOKS_DAEMON_ROOT_DIR="/workspace"`, so a test run from a worktree
resolves main's root rather than its own.

**Fix**: find where the worktree gets that file. Either point its `HOOKS_DAEMON_ROOT_DIR` at the worktree, or make the
test hermetic against an inherited root. Then confirm the test passes inside a worktree.

**Status**: ✅ Fixed on the branch of batch AC (261011), cause and test. Reproduced in a harness worktree (1 failed,
12 passed). Cause: `scripts/bootstrap-self-install.sh` wrote the main checkout's ABSOLUTE path into
`.claude/hooks-daemon.env`, and the harness seeds that file into every worktree as a symlink (`worktree_create`
`seed`, which the config comment says is safe because the value is "resolved at runtime"); `install.py` and
`setup_worktree.sh` already write the unexpanded `$PROJECT_PATH`, so only the bootstrap script was wrong. The script now
writes `"$PROJECT_PATH"` (pinned by `TestTheBootstrapScriptWritesTheSameCheckoutAgnosticFile`). The test
`test_stop_forwarder_exits_2_on_block_with_socket_stdin` skips, naming the remedy, when the checkout's env file pins a
literal root that is not the checkout under test. This dev container's `/workspace/.claude/hooks-daemon.env` still holds
the old literal (outside any worktree, not edited here): re-running the bootstrap, or replacing that one line with
`HOOKS_DAEMON_ROOT_DIR="$PROJECT_PATH"`, makes the test run, not skip, in every worktree. Earlier finding:
verified NOT stale (batch G, 2026-10-11): run from a harness-created worktree the test still fails
(1 failed, 6 passed). There `.claude/hooks-daemon.env` is a symlink to main's `/workspace/.claude/hooks-daemon.env`
(`HOOKS_DAEMON_ROOT_DIR="/workspace"`), `init.sh:1213-1220` sources it over any inherited variable (so the test cannot
override it through the subprocess env), and the launcher reports "Daemon already running" for main's daemon
(`--project-root /workspace`) which never becomes ready for the Stop probe. `setup_worktree.sh:377-399` writes a
checkout-correct file, so a worktree it builds is likely fine (not run here). Remaining fix: make harness worktree
creation write that file the same way, or have the test skip when the env file resolves outside `REPO_ROOT`.

### N368 — the plan fact-checker marked claims unverifiable while the reference clone that settles them was on disk

**Found**: by the owner, 2026-10-06. A fact-check of Plan 00487's live-test checklist reported 7 claims about ccy and
fedora-desktop as UNVERIFIABLE-HERE, saying there was no fedora-desktop clone under `untracked/`. The governed
reference clone was at `untracked/repos/fedora-desktop` all along. A re-check against it verified all 7 and REFUTED 2
more: F1 was already fixed on F44 in ccy 3.82.1, so the checklist was telling the owner to use a superseded branch.

**Fix**: the `plan-fact-checker` agent definition should list the governed reference clones (from the
`reference_repos` config) and require a claim about an external repository to be checked there before it is
called unverifiable. The coordinator should name the clone in the dispatch too.

**Status**: ✅ Fixed on this branch (merge pending). `.claude/agents/plan-fact-checker.md` now names the governed
reference clones and requires a check there first. The coordinator naming the clone in the dispatch is still on the
coordinator.

### N367 — the coordinator's branch-QA venv recipe installs off-lock tool versions, so three tests fail falsely

**Found**: by the coordinator, 2026-10-06, in B2's uncapped test run (4 failed, 8469 passed). The recipe it uses to give
a worktree its own venv is `bin/hooks-daemon repair`, then `uv pip install -e ".[dev]"`. That second step resolves
the dev extras from `pyproject.toml`, not `uv.lock`, so the worktree venv got pytest 9.1.1 and ruff 0.16.10 while the
lock (and main's venv) pins pytest 9.0.3 and ruff 0.15.11. Three tests then failed for the toolchain, not the code:

- `test_client_owned_asset_lint.py::TestPythonAssetsAreCleanUnderRuffDefaults`: ruff 0.16 adds ISC004, SIM102 and
  SIM103 findings in `.claude/ccy/claude-supervise.py`.
- `test_subagent_full_qa_blocker.py::TestThePytestOptionGrammar`: pytest 9.1 adds `--max-warnings` and
  `--report-chars` (the same failure as N270).
- `test_corpus.py::TestRevalidateCorpus::test_a_steady_state_revalidation_logs_nothing`: `markdown_it` debug records
  are captured under the newer pytest.

All three passed (19 of 19) on main's lock-matched venv against B2's code. The fourth failure was a 120 s shellcheck
timeout under host load (N344's class).

**Fix**:

- Build branch-QA venvs from the lock (`uv sync --frozen --all-extras` into the resolved venv), never with
  `uv pip install -e`.
- Separately, the three tests will fail for everyone once the lock moves to pytest 9.1 and ruff 0.16. Fix the
  supervisor findings and add the two options before bumping the lock.

**Status**: ✅ Fixed (agent-a5313785be3bc54d9-56f41b13, c213595a8) for the recipe: every documented install path already
uses the lock (`CONTRIBUTING.md:21` and `setup_worktree.sh` use `uv sync --frozen --all-extras`); the one remaining
off-lock recipe, the missing-semgrep remedy in `scripts/qa/run_semgrep_check.sh:51` (`uv pip install -e '.[dev]'`),
now says `uv sync --frozen --all-extras`, pinned by a test. The coordinator's own recipe lives outside the repository.
The second bullet (ruff 0.16 findings in the supervisor asset, pytest 9.1 option grammar) cannot reproduce on the
locked ruff 0.15.11 / pytest 9.0.3 and stays a precondition of any lock bump, not a present defect.

### N364 — a read-only `git config --get-regexp` naming `user.name` is judged as an identity write

**Found**: by the Plan 00487 host agent on 2026-10-06. `cd <clone> && git config --show-origin --get-regexp '^(commit\.gpgsign|…|user\.name|user\.email|…)$'; git log …` was denied as `R-SENSITIVE-SECRET-TERM` (a secret word
list entry matched elsewhere on the command line). `--get-regexp` only reads. The handler's own guidance says only
commands that WRITE metadata are candidates and reading is never blocked, and `git config user.name|user.email` is
listed as a surface only because it sets the author identity.

The read exemption is exact-token membership against `--grep --list -l --get` (`sensitive_content.py:164`, `:1294`),
and the whole `config` subcommand is a write surface (`_GIT_METADATA_WRITE_SUBCOMMANDS`), so `--get-regexp`,
`--get-all`, `--show-origin` and a bare `git config user.name` read are all judged as writes
([fact-check](subagent-reports/261006-n364-fact-check-sonnet.md)). A second shape points the same way: `cd <clone> && git switch -c fix/ccy-lifecycle-daemon-launcher origin/F44` was denied on the same entry, and the identical `git switch -c` with no `cd` in the command was allowed. So the term matched the `cd` path, not the branch name: once a metadata
surface is present, the whole command line is scanned, not the metadata value.

**Fix**: scan only the metadata value (the message, tag, branch name or identity value), never the rest of the command
line. Treat `git config` as an identity write only when it assigns a value (`git config [--scope] user.name <value>`, `--add`, `--replace-all`), never for `--get`, `--get-all`, `--get-regexp`, `--list`/`-l` or `--show-origin`
reads. Test both sides through the real handler.

**Status**: ✅ Fixed on branch `agent-a4230a7966c0680b6-a3d7ec3b` (batch B, awaiting merge). Reproduced on main with
`matches()` (every read shape and the `cd <term-path> && git switch -c` shape returned True). `_metadata_commands`
now splits the line into its own commands (quote- and heredoc-aware) and scans only those that record metadata; `git config` is a write only when it assigns (two operands, `--add`, `--replace-all`); a flag word inside a quoted message
no longer exempts a commit; a subshell-wrapped `(git commit -m <term>)` is now recognised as git. Tests: `tests/unit/handlers/pre_tool_use/test_sensitive_content_metadata_scope.py`.

### N366 — claiming an issue ADDS an assignee, so an issue can end up with two, and that state reads as OK

**Found**: owner ruling, 2026-10-06: "hooks daemon agents only ever SWITCH assignee — we don't want a single issue
with multiple assignees, or we're back to square one with it being ambiguous who can work on it."

In `src/claude_code_hooks_daemon/utils/github_issue_validity.py` (`AssigneeCheck.evaluate`):

- **The claim adds.** It is `gh issue edit N --add-assignee @me` (line 263). Two agents claiming the same unassigned
  issue close together both get added.
- **Several assignees read as OK.** Line 252 returns OK whenever the signed-in account is AMONG the assignees, so
  `[someone-else, me]` is accepted.

No open issue had two assignees when this was recorded, so the fix is prevention.

**Fix**:

- **The claim switches.** It sets the assignees to exactly the signed-in account (`--add-assignee @me` plus
  `--remove-assignee` for anyone listed). It then re-reads the issue, and succeeds only if the assignees are exactly
  `[me]`. In a race the last switch wins and the other claimant's verification fails, so it backs off.
- **Two or more assignees are BLOCKING (ambiguous)**, even when one of them is the signed-in account. The message
  asks a human to leave exactly one.
- **Unchanged:** an issue assigned only to someone else stays BLOCKING. An agent never switches an issue away from
  another assignee.

Test each case through `issue-validity` and the guard.

**Status**: Fixed on branch agent-a39b84caa49481833-8f3c52ec at 88f41369e.

### N365 — an `[awaiting-human]` token quoted inside a fenced block is read as the stop's own declaration

**Found**: by the coordinator, 2026-10-06. Its stop message gave the owner a fenced copy-paste block for ANOTHER
session, and that block contained the `[awaiting-human]` token. The coordinator's own `STOPPING BECAUSE:` line did not
declare it, and background QA was still running. The Stop hook nevertheless treated the stop as awaiting-human and
denied it until a stand-in cron was created. The token should count only where the stop declares it (immediately
after the `STOPPING BECAUSE:` prefix), never inside fenced or quoted text.

**Status**: ✅ Fixed on this branch (merge pending). `_declaring_lines` in `auto_continue_stop.py` drops fenced,
blockquoted and indented lines before the sentinel and the older phrasings are matched. Tests:
`TestOnlyTheStopsOwnDeclarationCounts::test_a_quoted_declaration_demands_no_stand_in` (six shapes),
`test_a_fence_before_the_real_declaration_does_not_hide_it`, `test_an_older_phrasing_in_the_stop_line_still_declares`
in `tests/unit/handlers/stop/test_auto_continue_stop_stand_in.py`.

### N363 — a pipe inside a `bash -c` string is blamed on `bash`, not on its real producer

**Found**: by the coordinator, twice on 2026-10-06.
`bash -c '… grep … | sort … | tail -n 2'` and `bash -c '… V=$(ls -d … | head -n 1) …'` were denied as
"R-PIPE-TO-TAIL/HEAD — bash unrecognized". `sort`, `grep` and `ls` are whitelisted producers. The handler's guidance
says every pipe is judged on its own producer, and that a pipe inside `$( )` belongs to the command inside it. The
`bash -c` string should be parsed the same way; instead the whole thing is judged as a pipe from `bash`.

**Status**: ✅ Fixed on branch `agent-a212b0493fe461dab-aedeff9c` (merge pending). Reproduced on main for
single-quoted `bash -c`/`bash -lc` (a double-quoted body already passed). `_substitution_content_start` in
`pipe_blocker.py` now opens a frame for a single-quoted program that follows a `sh`/`bash`/`dash`/`zsh`/`ksh` `-c`
flag cluster, closed by the next single quote, so the pipe is attributed to the command inside the body and a `$( )`
inside the body is a real substitution frame. The handler guidance says so. Tests in
`tests/unit/handlers/pre_tool_use/test_pipe_blocker_shell_dash_c.py`: ten cheap bodies allowed, five expensive
producers blocked and named, a pipe after the closing quote still judged on the wrapper.

### N362 — deleting a MERGED remote branch is denied; only an unmerged delete should be human-only

**Found**: owner ruling D11 of 2026-10-06
([OWNER-RULINGS-261006.md](../Completed/00483-threat-model-conformance-audit/OWNER-RULINGS-261006.md)), amending A6. Deleting a
branch whose tip is already contained in the default branch is lossless housekeeping, and any agent may do it.
`R-GIT-PUSH-DELETE-REMOTE` (`destructive_git`) denies every `git push --delete` and `git push <remote> :<name>`.

**Fix**: allow the delete when every named branch's remote tip is an ancestor of the remote default branch (after a
fetch); keep the deny, with the same message, otherwise. Tags are out of scope. Test both sides through the real chain.

**Status**: ✅ Fixed on branch `agent-a7777897724c1db4b-1ed0e9c0` (merge pending). `destructive_git` allows a
`git push <remote> --delete|-d <branch>` / `:<branch>` when `refs/remotes/<remote>/<branch>` is an ancestor of the
default branch (`git merge-base --is-ancestor`) and `git ls-remote <remote> refs/heads/<branch>` reports a tip equal
to it (a stale tracking ref, an absent remote branch, a failure or a timeout is denied with "run `git fetch` and
retry"; the handler never fetches); tags, the default branch, a missing ref,
a tag-named branch, substitutions and any git failure stay denied, and every ref in the command must pass. Tests in
`tests/unit/handlers/pre_tool_use/test_destructive_git_remote_delete_merged.py`:
`test_deleting_a_merged_remote_branch_is_allowed` (five spellings),
`test_deleting_an_unmerged_remote_branch_is_denied_and_says_so`, `test_a_missing_remote_tracking_ref_is_denied`,
`test_deleting_a_tag_stays_denied`, `test_a_branch_sharing_its_name_with_a_tag_is_denied`,
`test_the_default_branch_is_never_deletable`, `test_every_ref_must_be_merged`, `test_several_merged_refs_are_allowed`,
`test_a_merged_delete_cannot_carry_a_force_push_along`, `test_a_merged_delete_chained_with_an_unmerged_one_is_denied`,
`test_a_substitution_is_not_trusted`, `test_an_unknown_directory_is_denied`, `test_a_stale_tracking_ref_is_denied_and_says_to_fetch`,
`test_a_fetched_tracking_ref_that_is_now_unmerged_is_denied`, `test_a_branch_already_gone_from_the_remote_is_denied`,
`test_an_unreachable_remote_is_denied`,
`test_the_rule_documentation_describes_the_merged_exception`.

### N361 — the fake-values registry is not pre-filled, and nothing says its entries must look fake

**Found**: owner ruling C7 of 2026-10-06. `.claude/fake-values.yaml` (Plan 00492) lets a listed value pass
`sensitive_content`, and only an agent in this repository writes it. The owner's defence:

- one concerted brainstorm pre-fills it with fakes for every kind that docs might need;
- a big, clear header comment says any change must be a clear fake;
- values look visibly fake: long runs of a repeated letter, `fakefakefake`, and similar shapes that never occur in real
  life.

Worth weighing: a docs-QA or commit check that a new entry matches a "visibly fake" shape.

**Status**: ✅ Fixed (batch M, branch `agent-a96662d45657fac9f-f9ac030c`). The commit-time BLOCK, owner ruling A of 2026-10-11, merged in batch AM (96928df8e): a staged registry entry that is not visibly fake is denied through R-DOCS-QA-COMMIT when `check_modes.unlisted-fake-value: block`, as this project sets; release note 019. The header comment existed (`.claude/fake-values.yaml`)
but was one paragraph; it is now a large STOP banner saying every change must be a clear fake. The registry is
pre-filled with six more kinds (`email-address`, `password`, `api-token`, `hostname`, `person-name`, `home-path`), all
`fake`-word or repeated-character values and none given a `fake_looking` regex, so no remote-docs swap or sweep
behaviour changes. `FakeValuesRegistry.not_visibly_fake()` defines "visibly fake" (the word `fake`, or one character
repeated eight times) and the `unlisted-fake-value` SWEEP check reports any registry entry that is not, at ADVISE like
its sibling findings. Tests: `TestNotVisiblyFake` in `tests/unit/utils/test_fake_values.py` and
`TestRegistryEntriesMustLookFake` in `tests/unit/docs_qa/checks/test_unlisted_fake_value.py` (10 red before the fix).
Not done: a commit-time BLOCK for a bad entry (the sweep advises only); the owner ruling C7 names no severity.
Recorded residual: "visibly fake" is a substring heuristic (`fake` anywhere, or one character repeated eight times), so
a real-looking value that merely contains `fake` or ends in a long run still passes. Tighten it (require that little
remains once `fake` and repeated runs are removed) if the registry ever takes entries from outside this repository.

### N360 — an upgrade should keep running the opt-in handlers that were running before it

**Found**: owner ruling C6 of 2026-10-06, following Plan 00493 (archived). The upgrade should write `enabled: true` for
each opt-in handler that was running before, so the project's real configuration carries across upgrades. It should
then tell the agent what it did, why, and how to change it. Plan 00493's report found the losses but did not restore
them.

**Status**: ✅ Fixed (batch M, branch `agent-a96662d45657fac9f-f9ac030c`), following owner ruling C6 (written in
`CLAUDE/Plan/Completed/00483-threat-model-conformance-audit/OWNER-RULINGS-261006.md`). `check-effective-handlers`
takes `--apply`, which `scripts/upgrade.sh` now passes: `apply_restore` in
`src/claude_code_hooks_daemon/install/effective_handlers.py` inserts `enabled: true` for each handler that would stop,
textually (comments and layout survive; an empty inline `{}` for `handlers:` or an event is opened up), re-parses the
result, and writes only if every restored handler resolves as enabled. Any layout it cannot edit safely is left
untouched and the report falls back to the YAML snippet, saying so. The report now says what was written, why (the
project's real config carries across upgrades) and how to change it (`enabled: false` or delete the block). Release
note `CLAUDE/UPGRADES/UNRELEASED/release-notes/018-…`. Tests: `tests/unit/install/test_effective_handlers_apply.py`
and `test_the_apply_flag_is_forwarded_and_defaults_off` (the new file failed to import and the CLI test failed before
the fix). Not covered: a handler the project "specifically decided against" (the ruling says not to worry about it).
Review round 1 follow-ups: the write is atomic (temp file in the same directory, `os`-level replace through a symlink,
mode kept, `OSError` falls back to the snippet), CRLF is preserved, a config listed under `write_protected_paths` is
never written, `upgrade.sh` retries without `--apply` on exit 2, records `restored:` (not `stops:`) in the metadata,
corrects its "never edits your config" and "config file unchanged" messages, and tells the agent to restart the daemon
(the write happens after Layer 2's restart).

### N359 — the plan fact-check feed points at the wrong files, diffs whole folders, and can consume a check unseen

**Found**: by the coordinator in the Plan 00480 Task 4.4 live run, after the daemon restart that loaded N358
(merged `87c02719a`). Four owed checks arrived together on the next PostToolUse; then a deliberate false claim was added
to `CLAUDE/Plan/00480-plan-fact-checker-and-debounce/PLAN.md`.

**Four defects seen live**:

- **Worktree paths.** Two delivered instructions named a PLAN.md inside a sub-agent's worktree
  (`.claude/worktrees/agent-…/CLAUDE/Plan/00483-…/PLAN.md` and `…/00484-…/PLAN.md`), both worktrees already removed.
  A sub-agent's plan edit in its own worktree feeds the coordinator's debouncer under the worktree path.
- **Archived plans.** The 00493 instruction named `CLAUDE/Plan/00493-…/PLAN.md` after the plan had moved to
  `Completed/`.
- **First check diffs the whole folder.** A plan with no checked content yet is diffed against nothing, so the first
  instruction carries the whole plan folder: 290 KB for 00474 and 500 KB for 00483, NIGGLES and reports included.
  The first sighting should record a baseline and deliver nothing.
- **A delivery consumed unseen.** The check for the false claim fired at 09:22:29 (UTC, 2026-10-06): the diff file
  holds the claim and the plan was recorded as checked, but no "PLAN FACT-CHECK OWED" text reached the session on that
  tool call, while the earlier batch had. The cause is not established; the in-memory log no longer held that window.
  Because delivery advances the checked content before anything confirms the text arrived, a lost message loses the
  check for good.

**Remedies to weigh**: ignore (or map to the main root) edits under a worktree path; resolve the plan folder at
delivery time and drop records for archived plans; baseline on first sight; and only advance the checked content once
the delivery is known to have been emitted (or re-offer an undelivered check on the next event).

Also stale, found by the fact checker on the corrected plan: the template comments at `.claude/hooks-daemon.yaml.example`
(the `plan_fact_check_feed` block) and `src/claude_code_hooks_daemon/daemon/init_config.py` (the same handler) still
say delivery is not built.

**Fifth, seen later the same day: a correction loop.** Fixing a fact checker's finding in a plan is itself a plan edit,
so it owes another check, whose finding prompts another edit. On Plan 00480 this went edit, check, one-line
correction copied from the checker's own report, then a third check owed. The coordinator skipped the third and
recorded it here. A remedy to weigh: run one check per burst plus its corrections, for example by widening the
quiet period, or by not re-offering a check whose diff only restates the last report's findings.

**Status**: Fixed on branch agent-a2c1639ebf327c0d2-c58056dc (merge pending). Tests:
`TestWorktreePaths`, `TestFirstSight` and `TestDelivery::test_an_archived_plan_is_delivered_under_its_existing_path`,
`test_delivery_alone_does_not_advance_the_checked_content`,
`test_dispatching_the_fact_checker_with_the_diff_confirms_the_check` in
`tests/unit/handlers/post_tool_use/test_plan_fact_check_feed.py`; and `TestProcessQuietPlan::test_first_sight_records_a_baseline_and_owes_nothing`,
`TestDelivery::test_delivery_does_not_advance_checked_until_the_dispatch_is_seen`, `test_an_undelivered_check_is_re_offered_after_the_wait`,
`test_re_offer_stops_after_the_cap_without_losing_the_content`, `test_archived_plan_is_delivered_under_its_resolved_path`,
`test_a_vanished_plan_drops_the_record` and `TestCorrectionLoop` in `tests/unit/utils/test_plan_fact_check.py`.
Plan 00480 Task 4.4 can be re-run once merged.

### N358 — one pending fact-check record from the pre-delivery build stops every delivery

**Found**: by the coordinator, in `bin/hooks-daemon logs -l WARNING` after the daemon restart that loaded Plan 00480
Tasks 4.2–4.3 (merged `accde1c23`). This repository's dogfood config had `plan_fact_check_feed` enabled, and
`untracked/plan-fact-check/` held 14 `*.pending.json` records written by the earlier build, which stored no `files`.

**What happens**: `deliver_pending` reads the pending records in turn, and `read_pending` raises
`PlanFactCheckStateError: malformed pending state …: no files` on the first old one. The handler catches it, logs an
ERROR with a traceback ("owed fact-check unreadable; delete it to reset") and allows. The error ends the delivery
loop, so no record after it is ever delivered, and the same ERROR repeats on every PostToolUse until someone deletes
the file by hand. Release note 037 calls this "logged, never blocking", which is true but hides that delivery stops.
The branch agent also reported the handler as off in this repository's config; it was on.

**Why tests missed it**: the tests write pending records only in the new format.

**Remedy**: a record that cannot be read is discarded (renamed aside, or deleted) with one WARNING naming it, and the
loop goes on to the next record. Then re-enable the dogfood handler and run Task 4.4's live check. Meanwhile the dogfood
config has the handler off.

**Status**: ✅ Fixed (f0f3f05e5) — `deliver_pending` renames an unreadable pending record to `<name>.pending.json.unreadable` with one WARNING and carries on; dogfood handler re-enabled.

### N355 — the protected-file index never becomes available in the live daemon

**Source**: the coordinator, 2026-10-05, right after merge dc5c9263b of Plan 00483 Phase 2.

**Evidence**: more than 10 minutes after `bin/hooks-daemon restart`, every recursive search still drew the "index of protected files is not available yet" advisory from both guards, and the daemon log said nothing. Out of the daemon the same build worked. On `/workspace`, `git ls-files --others --ignored --exclude-standard` alone takes 3.4 s idle (more under hook load), against the 5 s `Timeout.GIT_CONTEXT` that `scan_git_file_states` inherited through `run_git`. A listing past the bound returns exit 124, the scan returns None, and `_build_and_remember` recorded the failure for `REFRESH_AFTER_SECONDS` (600 s) without logging; an exception in the thread went to stderr only.

**Impact**: high. Plan 00483 A2's recursive-search and glob checks were advisory-only for the daemon's whole life on any large tree.

**Status**: ✅ Fixed (this branch, commit recorded at merge). The scan takes a timeout and the index build passes `Timeout.INDEX_BUILD_GIT` (120 s); a failed listing or a raising build is logged with its reason; a failed build retries after `RETRY_AFTER_FAILURE_SECONDS` (30 s); the controller pre-warms each guard's index at startup (`prewarm_index`). Reproduced first by `TestTheBuildUnderTheDaemon` in `tests/unit/utils/test_protected_file_index.py`. The deleted variable-target containment pin is restored in `test_heredoc_grammar_chain.py`.

Second part: an index build started by one test leaked into later tests. Its thread ran `git` through `subprocess.run` while a later test had patched that with a `side_effect` list, so the thread consumed the effects and the test's own call raised `StopIteration` in fixture setup (the gate's `ls-star-py` row; order-dependent, passes alone). Fixed by an autouse fixture in `tests/conftest.py` that runs `reset_index_cache()` (waits for in-flight builds, clears the cache and `_failed_at`) after every test, and by moving the startup pre-warm out of `DaemonController.initialise()` into the serving path (`controller.prewarm_indexes()` in `cli.py`), so building a controller never starts git work. Pinned by `tests/unit/test_index_build_isolation.py` (red without the fixture).

Third part: with the bound raised the index still never built in the live daemon. On `/workspace` the `git ls-files --others --ignored --exclude-standard` listing is 554,332 paths (58 MB: virtualenvs and worktrees under the ignored `untracked/`); the daemon log showed "failed with exit 124 (124 = timed out after 120s)" and "could not be built ... retrying in 30s" on every attempt, and each attempt read and decoded tens of MB in a thread, which is the likely cause of a 30 s hook socket timeout right after a restart. The listing filtered by pathspec prints about 1,300 lines (72 KB). Fixed by `utils/protected_pathspecs.py` (`git_pathspecs`): the index build hands git each protected glob as a `:(glob)` pathspec through the new `pathspecs` parameter of `scan_git_file_states`, which narrows only the untracked-and-ignored listing (plus `**/pyvenv.cfg`, so the foreign-tree rule still drops virtualenv trees). The narrowing must be a SUPERSET of what `first_matching_glob` selects, so it answers `None` (list everything) for `[`, `\`, a leading `:`, a `**` that is not a whole segment, the vendor token, and any multi-segment pattern whose first segment can match a directory above the project root (the matcher also tries the absolute path). Pinned against real git by `tests/unit/utils/test_protected_pathspecs.py` and `TestBuildAsksGitOnlyForCandidates`. Measured against `/workspace` (default patterns): 554,347 lines / 57.8 MB in 5.5 s unfiltered, 1,300 lines / 72 KB in 7.7 to 8.7 s filtered (git still walks the tree and matches each entry; the saving is the transfer, decode and set-building in the daemon, not git's walk). Known gap, not closed: an ignored, untracked symlink whose own name matches no glob but whose target does is not listed (tracked symlinks are, as the tracked listing is whole). The SessionStart sweeps (`secret_file_hygiene_checker`, `gitignore_safety_checker`) make the same unnarrowed four listings through `scan_git_file_states_for_event`; they were left as they are.

### Owner ruling A4: R7 dispositions for N28, N75, N76, N229

The owner accepted the effort review's R7 keep/narrow/drop list (Plan 00483, `OWNER-RULINGS-261005.md`). Four items from the archived ledger 00466 are closed as follows; the 00466 index rows carry the matching status.

- **N76 — dismissed (no code).** A script that launches a shell to read a protected file is far from careless use, so it is out of the threat model.
- **N28 — deferred (no code).** Containment is not secret protection. The only reusable tracker is `simple_commands`/`_walk` in `utils/git_commit_parsing.py`, which gives a `cd` directory per simple command. `project_containment` takes its targets from three routes (the shared redirect scan, `_destination_targets` and the tool field) that do not carry a segment, so using the tracker means mapping each target back to its command: a new walker, not a few lines. `find_command_placements` named in the write-up exists only on the dropped 00464 branch.
- **N229 — narrowed, ebaa51151.** `_with_option_value_forms` in `utils/secret_file_matching.py` adds a leading-`@` form and a single-dash option's tail (`-fFILE`, `-e@FILE`) to the mention scan, about 12 lines. The wider remedy on the dropped 00421 branch is not carried. Five rows in `tests/fixtures/ordinary_command_corpus.yaml` (`a4-*`) pin that `@` and attached options naming no protected path stay allowed.
- **N75 — narrowed, ebaa51151.** `.pyw`, `.pm`, `.cjs`, `.mts`, `.tsx`, `.kt`, `.swift` and `.ps1` join `_SCRIPT_EXTENSIONS` in `secret_file_guard`, the one list the content route reads. The per-language call shapes, the span cap, the unknown-extension shell-text scan and the config-file shapes are dropped.

Release note 040 records the behaviour change. Targeted tests: 1371 passed.

### N357 — `simple_commands` inlined `eval`/`sh -c` with no depth cap, so nested evals cost quadratic time

**Source**: the coordinator, 2026-10-06, in the full post-merge run after the Plan 00483 A6 merge (745dc2d68).

**Evidence**: `tests/unit/handlers/test_safety_handlers_hostile_input_performance.py::TestCombinatorialSmallInputShapesStayLinear::test_bash_command[deep_eval_nesting]`
failed deterministically on main: "host-command-guard cost grew 26x for 8x input" (`"eval " * depth + "true"`, depths
5 and 40). `_walk` in `utils/git_commit_parsing.py` recursed into every evaluated string with no limit, and each level
re-lexes the whole remaining text. `host_command_guard`, new in the A6 merge, calls `simple_commands` on every Bash
command, which exposed it.

**Impact**: medium. A deeply nested `eval` chain made every Bash command through that guard cost quadratic time.

**Why A6's changed QA missed it**: `scripts/qa/changed_tests_map.yaml` has no rule mapping `handlers/pre_tool_use/*.py`
(or `utils/git_commit_parsing.py`) to the hostile-input performance test; its only rule for those paths names the
ordinary-command regression gate. That test finds handlers through the registry, so the name/import inference does not
reach it for a new handler file. Checked in the map and the test, not by replaying A6's run. Candidate remedy, not done
here: add a map rule for `handlers/pre_tool_use/*.py` naming the performance test.

**Status**: ✅ Fixed (commit 4b2235800). `_walk` takes a `depth` and inlines an evaluated string only while
`depth < MAX_EVAL_NESTING` (4, the nested-shell cap the performance test's shapes are built around); past it the
command stays one ordinary step and its body goes unjudged, per ruling A1. Pinned by `TestEvalNestingIsCapped` in
`tests/unit/utils/test_git_commit_parsing.py`. **Map rule added (batch AC, 261011)**: `scripts/qa/changed_tests_map.yaml`
now maps `handlers/pre_tool_use/*.py` and `utils/git_commit_parsing.py` to
`tests/unit/handlers/test_safety_handlers_hostile_input_performance.py`; pinned by
`tests/unit/qa/test_performance_test_is_wired.py`. Observed while running it: its `[nesting]` shape fails on this
branch with `PipBreakSystemHandler cost grew 43x for 8x input`, reproduced twice. The branch changes nothing that handler
reads, so this looks like a separate finding for the coordinator to confirm on main.

### N356 — a grep regex inside a quoted `bash -c` string is read as a protected-path glob

**Source**: the coordinator, 2026-10-05, after the Plan 00483 Phase 2 merge (dc5c9263b).

**Evidence**: `bash -c 'set -o pipefail; … | grep -a -E "^(src|tests)/.*:[0-9]+|StopIteration" | …'` was denied as
R-SECRET-BASH-MENTION, "Matched on this token from your input: `/.*:[0-9]+`" against a protected `.vault-pass*`
glob. The token is a regular expression passed to `grep -E`, inside double quotes inside a single-quoted `bash -c`
program. It names no file. Ruling A1 says deny only on a positive finding; a regex fragment whose `.*` could
glob-match a hidden protected name is not one.

**Impact**: medium. Searching test output for `path:line` is an ordinary debugging command. The ordinary-command
gate has no row for a regex containing `/.*` as a grep pattern.

**Status**: ✅ Fixed (this branch, commit recorded at merge). Root cause: the N269/N291 text-operand view
(`_without_text_operands` in `utils/secret_file_matching.py`) segmented the top level and each substitution, but not the
program string of `bash -c '...'`, which is one quoted word at top level; a grep pattern inside it kept its glob
characters and `/.*:[0-9]+` matched the protected dotfile glob. The plain `grep -E "..." file` and `rg` shapes were
already allowed. Fix: `_text_operand_spans` also descends (three layers) into the content of a single-quoted `-c`
program of `bash`/`sh`/`dash`/`zsh`/`ksh` (`_shell_dash_c_program_span`; single quotes keep offsets exact, so a
double-quoted program is left to the ordinary scan), so grep/rg/echo operands there are text. A grep FILE operand that
names or globs to a protected path stays denied, as does a protected path read anywhere else in the program. Not
covered: a `FOO=1 bash -c` prefix (the command word is unresolved, so it fails closed). Pinned by
`tests/unit/utils/test_bash_c_text_operands.py` (red before the fix) and four gate rows (`n356-*`).

### N354 — the upgrade-approval guard denies a `PYTHONPATH=… python -c` probe that runs no upgrade

**Source**: the coordinator, 2026-10-05, probing a worktree branch's handler code from the main checkout.

**Evidence**: `PYTHONPATH=<worktree>/src /workspace/.venv/bin/python -c "…import ProjectContainmentHandler…"` was
denied as R-UPGRADE-APPROVAL-ENV-BYPASS. The command runs no upgrade: no `upgrade.sh`, `upgrade_version.sh`, gate
script, `--project-root` or `.claude/hooks-daemon` clone path appears in it. The likely trigger is the "script that
cannot be read" limb treating an inline `python -c` program as an unreadable upgrade script, with `PYTHON*` set.

**Impact**: medium for this repository. Running branch code with `PYTHONPATH` is an ordinary development idiom. The
workaround is a script file under `untracked/scratch/` with `sys.path.insert`.

**Status**: ✅ Fixed (this branch, commit recorded at merge). Root cause: not the "script that cannot be read" limb but
its sibling for interpreters, `_variable_program_is_upgrade` in `handlers/pre_tool_use/upgrade_approval_guard.py`: any
`-c` flag returned `_cannot_tell_script`, which is "the upgrade" once a steering assignment (`PYTHONPATH`) is present,
even when the program text was literal. Fix: `_inline_program_is_upgrade` judges a literal `-c` program by the
upgrade's own signals (`upgrade.sh`, `upgrade_version.sh`, `upgrade_gate_standalone.py`, `--project-root`, the
`.claude/hooks-daemon` clone path); a program with `$` or a backtick, or no text, stays "cannot tell". Three existing
rows that pinned `-c 'import os'` under a steering variable as denied were changed to `-c "$CODE"` (still denied) and
a literal program naming `scripts/upgrade.sh` (still denied); the literal `import os` shape is now pinned allowed in
`TestSteeredLiteralInlineProgramNamesNoUpgrade`, plus gate row `n354-pythonpath-python-c-probe`. Residual, by the
threat model's limb-1/limb-2 rule: a literal program that builds the upgrade's name at run time is not seen.

### N353 — the dismissive-language advisory flags a citation of the threat model's own scope rule

**Source**: the coordinator, 2026-10-05, on a stop that asked the owner the guard-review questions.

**Evidence**: the Stop advisory "Dismissive language detected (out of scope)" fired on a message whose only match was
"The threat model already treats that kind of deliberate evasion as out of scope." That sentence stated the real risk
of the owner's decision A1 (Plan 00483 R3). It cited the threat model's limb-1/limb-2 scope rule, which this
repository uses as a term of art in plans, rulings and handler guidance. It did not deflect any work.

**Impact**: low. The advisory never blocks. But it nudges the agent to soften or drop an accurate risk statement, and
in this repository "out of scope" is mostly that technical sense, so the advisory is mostly noise here.

**Status**: ✅ Fixed (agent-a5313785be3bc54d9-56f41b13, c213595a8): the `out_of_scope` category skips a sentence that
cites the threat model, Non-Goals, an owner ruling/decision, `per plan/owner/ruling` or a limb; a bare "out of scope"
(including one beside a reason in a different sentence) still fires, and the other categories are untouched.

Original remedy candidates:

- do not flag "out of scope" when the same sentence names the threat model, a plan's Non-Goals or a limb;
- or make the phrase configurable per project, so this repository can exempt its term of art.

This touches no guard in the frozen secret-guard area.

### N352 — an ordinary Python heredoc is denied when the host is busy (scan deadline)

**Source**: the coordinator's post-merge full run for the N130 merge (012915bd9), 2026-10-04.

**Evidence**: three tests failed in the full run (3 h 15 min, against 2 h 47 min for the previous full run).

- `test_secret_file_guard.py::TestRoundThreeFindingsAreClosed::test_an_inert_sibling_keeps_the_exemption[echo "$(pwd)"]`
  was denied as R-SECRET-SCAN-INCOMPLETE. The 5 s scan deadline passed while the guard judged `echo "$(pwd)"` followed
  by a Python heredoc with code braces. It passes when re-run with nothing else running.
- `test_safety_handlers_hostile_input_performance.py::…[wildcards]` reported superlinear. It passes when re-run alone.
- The playbook probe for RootRecursionGuardHandler (#108, `grep -rl … /`) is now denied first by secret_file_guard's tree
  walk, as R-SECRET-READ, instead of by the root guard. This is deterministic. The fix is to run the root guard before
  the secret guard. That fix is now merged: root_recursion_guard has priority 13. After the restart a live probe denies
  as R-ROOT-RECURSION-CATASTROPHIC in 0.5 s, where it took 1.9 s before.

**Impact**: the first item is a load-dependent verdict on a command that names no protected path, the N101 shape
again. A real session on a busy host gets the same deny.

**Status**: ✅ Fixed by Plan 00483 (owner rulings A1/A2): a deadline or cap running out now allows with an advisory
instead of denying, and the tree walk is gone. See release-note callout 027.

### N351 — the full-QA lock file names a dead holder while `run_tests.sh` holds the lock

**Source**: coordinator, 2026-10-04, during a post-merge full run.

**Evidence**: `run_tests.sh` held `.git/hooksdaemon-full-qa.lock`. The file contained `pid=3241890` and
`checkout=…/worktree-p470-queue`. That process had exited hours earlier and its worktree had been deleted. Meanwhile
another agent's `llm_qa.py changed` was queued behind the real holder. The bash route,
`scripts/qa/acquire_full_qa_lock.bash` `acquire_full_qa_lock_or_die`, takes the `flock` and writes nothing into the
file. The Python route writes `pid=`/`checkout=` and leaves it there after it releases the lock. The bash
give-up message reads the holders from `/proc`, so the waiter's report is right; only the file's content misleads.

**Impact**: a person or agent who diagnoses a stuck queue by reading the lock file is told the holder is a process
that no longer exists, and may conclude the lock is stale and try to break it.

**Status**: ✅ Fixed in 1999db05c. Both routes write their own `pid=`/`checkout=`/`started=` lines once they hold the
flock, and every acquirer overwrites the whole file. `llm_qa.py` also empties the file on release. The bash route
(`run_tests.sh`) does not clear on exit: the kernel drops the flock when the shell dies, and an EXIT trap would clobber
the caller's own, so a stale line from a finished bash holder names a dead pid, which `describe_holder` reads as "no
holder", until the next acquirer overwrites it. The file is never unlinked.

### N350 — a `for … in dir/*` loop was denied on a lone `*` token

**Source**: the N130/N348 design agent (Opus) on 2026-10-04, while it was measuring. This is side observation S2 in
`CLAUDE/Plan/Completed/00483-threat-model-conformance-audit/subagent-reports/261004-n130-n348-capped-walk-design-opus.md`.

**Evidence**: secret_file_guard denied
`cd untracked; for d in repos/* worktrees/* fd-worktrees/*; do … git -C "$d" ls-files …; done` as
R-SECRET-BASH-MENTION. The matched token it reported was a lone `*`. The agent believes none of the three globs
reaches a protected file. A lone `*` suggests a tokenisation artefact: the `*` was split out of the loop list and
expanded from the `untracked/` cwd, where a protected file does sit. No one has reproduced this with
`hooks-daemon probe` yet.

**Status**: ✅ Fixed by Plan 00483 (owner rulings A1/A2): an unresolved `$VAR` no longer becomes `*` and the
bare-glob filesystem expansion is replaced by a protected-file index. The original analysis follows. The cause is wider than the loop list. The
word scanner turns every unresolved `$VAR`, including a loop's `"$d"`, into a lone `*`, and the bare-glob route
expands that `*` against the cwd. So `cd untracked; for d in repos/one; do ls "$d"; done` is denied whenever the cwd
holds a protected file.

A 286-line fix exists, substituting loop words inside the loop's body. It is on branch
`agent-a388f9611b6f8f3d1-1f7c8c8f` (cb8dc34ab). It is not merged, because it is the kind of growth the guard-effort
review (Plan 00483 open question 4) argues against. The review's R4 would remove the bare-glob filesystem expansion,
and that removes this false positive at no extra cost. Wait for the owner's ruling on R3/R4 before choosing a fix.

### N349 — the linear-scaling harness divides by zero when both timings read 0 CPU seconds

**Source**: the Plan 00483 batch H agent's targeted QA on `worktree-p483-recur`, 2026-10-04.

**Evidence**:
`tests/unit/handlers/test_safety_handlers_hostile_input_performance.py::TestBashCommandShapesStayLinear::test_every_safety_handler_stays_linear[backslashes]`
raised `ZeroDivisionError: float division by zero` at `tests/scaling.py:75`. That line is
`large / max(small, linear_baseline_seconds(large_text))`. Both `small` and the baseline are `min_cpu_seconds(...)`
readings, which can be 0.0 when the process CPU clock's resolution is coarser than the work. The same file passed
41/41 twice on main and twice on the branch shortly afterwards. In the same QA runs, different `stays_linear` cases
failed on their ratio and then passed on re-run.

**Impact**: a flaky failure in a gate test that is meant to catch super-linear guards. A reader cannot tell a real
regression from clock resolution, so a branch's QA needs re-runs that prove nothing.

**Status**: ✅ Fixed (d97464d6e). `tests/scaling.py` now floors the `scaling_ratio` denominator at
`clock_resolution_seconds()`, one tick of `time.thread_time` measured by spinning across two consecutive advances
(falls back to `clock_getres`, then 16 ms). `clock_getres` alone was not used because it reports 1 ns on a coarse
clock. A measurable denominator is unchanged, so `SUPERLINEAR_RATIO` and the measured inputs are untouched.
`counted_ratio` divides by an integer count floored at 1 and had no hazard. Harness tests: `tests/unit/test_scaling.py`.

### N348 — the secret guard's bare-glob cap denies ordinary deep globs as a repository grows

**Source**: coordinator review of Plan 00483 batch G (N220, branch `worktree-p483-glob` at bbabec672) on 2026-10-04.

**Evidence**: on this repository, with the guard as fixed in review round 1:

- `ls */*/*` expands to 4530 bash-visible paths and is allowed, 470 under the 5000-path cap.
- `ls */*/*/*` expands to 18373 paths and is denied, failing closed past the cap. None of those paths needs to be
  protected for the deny to happen.

**Impact**: the verdict on an ordinary read-only glob depends on how big the tree is, not on what the glob reaches.
About 470 more files at depth 3 and `ls */*/*` is denied too. Failing closed past the cap is correct for a guard
that could not finish reading, but the deny reason should say "too many paths to check", not "mentions a protected
path".

**Status**: 🟡 Partly fixed. The reason and rule part is fixed on worktree-n346-capmsg (commit 495217e2c): a scan
past its cap or deadline is denied as `R-SECRET-SCAN-INCOMPLETE`, whose reason says what ran out (the cap of examined
paths, or the scan deadline), that no protected path was found, and to narrow the glob or search root or name the
files, or retry after a deadline. A real finding keeps `R-SECRET-BASH-MENTION` or `R-SECRET-READ`.

**Status update**: ✅ Fixed on worktree-n130-walk (Addresses ledger 00474 N348 and 00483 N130): fixed: fail closed past
a measured cap; git listings for git-shaped tools. The bare-glob cap is 100000 examined paths (about 0.3 s per 30k
paths), and a literal screen runs before the glob matcher, so `ls */*/*/*` (18373 paths here) is judged on what it
reaches and no longer denied for its size. The recursive-search scan (`utils/protected_tree_scan.py`) raises past 250000
entries or the deadline and is denied as `R-SECRET-SCAN-INCOMPLETE` (`R-QUARANTINE-SCAN-INCOMPLETE` in the quarantine
guard); `rg`, `ag` and `git grep` read git's file lists, so ignored bulk is not counted. The "check each pattern against
the glob" idea was analysed and rejected: an unanchored name pattern, which every shipped default is, can match in any
directory, so no pattern-side check bounds the walk. Report:
[261004-n130-n348-implementation-sonnet.md](../Completed/00483-threat-model-conformance-audit/subagent-reports/261004-n130-n348-implementation-sonnet.md).

### N347 — the plan-folder mkdir guard read `mkdir` inside a branch name as a command

**Source**: coordinator, resolving the batch D merge on 2026-10-04.

**Evidence**: the command `git show worktree-p483-mkdir:CLAUDE/Plan/00483-…/JOURNAL/<day-file>` was denied as
R-PLAN-FOLDER-MKDIR, naming `mkdir :CLAUDE/Plan/00483-…`. The `mkdir` inside the ref word was read as a command
word. `hooks-daemon probe` reproduced it on main at e7e92a430. The same probe is allowed on main at c953b0c62, which
includes batch D (merge 76bf848aa), because that change judges real `mkdir` commands only.

**Impact**: a false positive on any read-only command whose word contains `mkdir`, such as a branch name, a ref or a
path.

**Status**: ✅ Fixed incidentally by 76bf848aa and pinned in 63163f185 by a unit test in
`test_plan_number_helper.py` that allows `git show <x>-mkdir:CLAUDE/Plan/NNNNN-name/PLAN.md`.

### N346 — commit-time gates with a fixed subprocess timeout deny ordinary commits under host load

**Source**: the Plan 00483 batch F agent, committing on `worktree-p483-paths` on 2026-10-04 while the host load
average was about 45.

**Evidence**: `conflict_marker_commit_gate` denied several ordinary commits after its 5 s `git grep --cached` timed
out. The same commits passed unchanged once load dropped. In the same window, `llm_qa.py changed` failed on
`project_handlers` and `semgrep` only through their 300 s-or-longer timeouts, and both passed when re-run alone at
the same HEAD.

**Impact**: a deny that depends on host load and not on the staged content. A careful agent re-tries. A careless
one may read the deny as a real conflict marker and edit content that is fine. This is the commit-gate twin of N344.

**Status**: ✅ Fixed on worktree-n346-capmsg (commit f24046993). `run_git` reports a timeout as its own status
(`GIT_TIMED_OUT`, 124), and `conflict_marker_commit_gate` denies it as `R-CONFLICT-MARKER-SCAN-TIMED-OUT`: the reason
names the 5 s limit, says no marker was found and the content needs no edit, and says to retry the same commit. The
bound is unchanged and the gate still fails closed. The sibling commit gates were checked: `sensitive_content`'s
staged-diff reads and `staged_lint_gate` stand down (allow) on a git or tool timeout, and the docs, plan and
remote-docs QA gates deny with the staging simulation's own message, which already names the failed `git add`
and is not a finding.

### N345 — a merge conflict in a past journal day-file has no sanctioned resolution

**Source**: coordinator, merging Plan 00483 batches B and C on 2026-10-04. Each branch had added an entry to
`00483-Journal-26-10-03.md`, as had main, so both merges conflicted in that day-file.

**Evidence**: these resolutions were all refused:

- `Edit` to remove the markers: `plan_qa_edit` refused it under `journal-dayfile-is-today`, because the file is
  dated yesterday.
- `cp` of a `git merge-file --union` result: `plan_journal_guard` refused it as R-JOURNAL-HAND-WRITTEN-ENTRY.

`git checkout --ours <day-file>` was allowed and wrote the day-file. So the guards block the careful route, a union
of both sides, but let through the route that discards one side. The coordinator kept main's side and re-recorded
each branch's entry in today's file with `mkplan.bash --journal`, so the history now carries the entries under the
wrong day, with a pointer.

**Impact**: any parallel work that journals the same plan on the same day and merges after midnight hits this.
Worktree agents met the same conflict before midnight and could resolve it.

**Status**: ✅ Fixed on worktree-n345-jconf (commits 0f72d5238 and 662a8013c): `mkplan.bash --resolve-conflict <day-file>` writes the union of both sides in time order and stages it, and `git checkout|restore --ours|--theirs` of
a day-file draws an advisory from `plan_journal_guard` (not a deny: the discarded entries survive in the other commit,
and keeping one side is sometimes right). Neither guard judges the mode, which is a Bash command that writes no
day-file by any route they know; `plan_qa_edit` only judges Edit/Write. Original remedy text: let both guards accept
an edit that only removes conflict markers from a day-file and
keeps every entry from both sides. The test is that the result equals the union of the two stages. Alternatively,
give `mkplan.bash` a `--resolve-conflict <day-file>` mode that writes the union in time order. Also decide whether
`git checkout --ours/--theirs` into a JOURNAL path should be judged at all.

### N344 — integration tests with fixed wall-clock timeouts fail falsely under host load

**Source**: coordinator, post-merge `tests/integration` on main at 2c0d76087 and later, 2026-10-03/04, while the host
load average reached 55 on 8 CPUs.

**Evidence**: the run reported 1 failed and 6 errors, all `subprocess.TimeoutExpired`:

- six fixtures in `test_upgrade_pre_deploy_phase_runs_on_layer1.py` hit the 120 s limit on `git add -A --force`;
- the N326 test `test_suite_passes_on_a_released_unreleased_tree.py` hit its run timeout.

Re-run at load average 17, both files passed 19/19, but took 25 minutes. The full integration suite took 1:47:48
against its usual 27 minutes. This is the N222 class in Plan 00483's triage: a verdict that depends on host load.

It happened again in the post-merge run on main at 9b2e15be1 (load average about 45). The same two files failed, plus
`test_venv_bootstrap_driver.py::TestTheWatchdogNeverOutlivesItsBuild::test_a_killed_build_process_takes_its_watchdog_with_it`.
That third test asserted that a list of surviving pids was empty, rather than timing out.

A fourth file timed out in the post-merge run on main at aace64fb4, with a load average of about 13 to 20:
`test_doc_truth_check.py::test_real_repository_docs_are_truthful`. Re-run alone, the file passed 17/17 in 37 s.

**Impact**: a post-merge or CI run on a busy host reports false failures, and each one costs a manual re-run to
tell load from a regression. The N326 test is the heaviest single test in the suite.

**Status**: ✅ Fixed on worktree-n344-load (eaab931b9). `tests/load_scaling.py` gives `scaled_seconds(base)`, the idle
budget times the larger of the 1 and 5 minute load averages per CPU (floor 1, cap 16), with unit tests. The four
named files use it for their hang-guard timeouts. The watchdog test polls up to a load-stretched build bound; the
first scaling attempt failed under synthetic load (24 spinners on 8 CPUs) because the orphaned job's venv work
outlasted a deadline derived from the lagging load average, so the bound itself now carries the stretch. Passed
under that load afterwards. The N326 test is not restricted to changed files: it exists to catch a dependency on
staged content in a test nobody touched, so a changed-files filter would hide exactly that case; CI-only would
move the failure to release time, which is what N326 was written to prevent. Other integration files with fixed
`timeout=` values were out of scope and are not scaled.

### N343 — agents add entries under an already-released CHANGELOG section

**Source**: coordinator, 2026-10-03. The Plan 00483 batch B and batch C agents
(`worktree-p483-segment`, `worktree-p483-config`) each added their release note under `## [3.68.0]` in
`CHANGELOG.md`. v3.68.0 was tagged and published days earlier. Each brief asked for a callout under
`CLAUDE/UPGRADES/UNRELEASED/release-notes/` instead. Both were caught at coordinator review and sent back.

**Evidence**: two independent agents made the same mistake in one batch, so the cause is the environment and not
the individual agents. Nothing stops an edit to a released section. An agent that looks for "where release notes go"
finds the newest section at the top of `CHANGELOG.md` and appends to it.

**Status**: ✅ Fixed. The `released_changelog` QA tool (`scripts/qa/check_released_changelog.py`, run by `llm_qa.py changed`) fails when a section present in the latest `v*` tag's `CHANGELOG.md` differs in the working tree. Its message
names `CLAUDE/UPGRADES/UNRELEASED/release-notes/`. A new section is allowed, so the release process passes. No doc
tells contributors to edit `CHANGELOG.md`; `RELEASING.md` already forbids it outside `/release`.

### N338–N342 — false positives and a setup limit met by the Plan 00487 host agent

**Source**: Plan 00487 host agent, Task 3.1, working on this repository and on a fedora-desktop clone under
`untracked/work/`. Each row was seen once, in one session, and was not reduced to a test. Each needs a
reproduction before it is fixed.

| Id   | Finding                                                                                                                                                                                                                                                                                                                                                   | Status                                                                                                                                                                                                                                       |
| ---- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| N338 | `project_containment` follows only the first `cd`: `cd <in-repo clone> && … && cd extensions && npm ci > ../untracked/scratch/x.txt` was denied as a write to `<repo>/../untracked/scratch/x.txt`, resolved from the root after the first `cd` instead of from `extensions/`.                                                                             | ✅ Fixed by N403 (merge 8db7b9d78)                                                                                                                                                                                                           |
| N339 | `bash_safe_mode` denies a fully gated group: `cd X && mkdir -p d && { ./qa.bash > d/o.txt 2>&1 && echo "exit=0" \|\| echo "exit=$?"; }`. The `;` that closes the `{ }` group is read as unguarded sequencing.                                                                                                                                             | ✅ Fixed on worktree-n339-compound                                                                                                                                                                                                           |
| N340 | The "WRONG CLAUDE/ DIRECTORY" advisory fires on every Read of this repository's own `CLAUDE/Plan/...` files. In self-install mode the project's `CLAUDE/` is the authoritative copy, not "the daemon's internal docs copy".                                                                                                                               | ✅ Fixed (agent-a5313785be3bc54d9-56f41b13, c213595a8): `daemon_docs_guard.matches` now stands down when `ProjectContext.self_install_mode` is true and still fires for a client install.                                                    |
| N342 | `setup_worktree.sh` cannot create ANY worktree from a host checkout at `/home/<user>/Projects/EC/claude-code-hooks-daemon`: the socket path up to the branch name is already 103 bytes against the 104-byte AF_UNIX limit, so even the mandatory `worktree-` prefix does not fit. The merge rule "work happens in worktrees" is unsatisfiable from there. | ⬜ Open — OWNER question (batch K, see below)                                                                                                                                                                                                |
| N341 | `sensitive_content` denied `cd /home/<user>/... && git worktree remove … && git branch -d <name>`. The secret term was in the `cd` path, not in the branch name the branch-name surface exists to check; the matched text was redacted as part of the home path.                                                                                          | ✅ Fixed with N364 (batch B branch `agent-a4230a7966c0680b6-a3d7ec3b`): reproduced on main, the term is now judged only in the command that records metadata, and `git branch -d/-D/--delete` and `git tag -d/--delete` are no longer writes |

**N338**: settled by N403 (batch J, merged in 8db7b9d78), which reads every redirect from the directory the whole
`cd` chain reaches, so `cd <clone> && … && cd extensions && npm ci > ../untracked/scratch/x.txt` is judged from
`<clone>/extensions`.

**N342, owner question (batch K)**: `scripts/setup_worktree.sh` already pre-flights the socket path and refuses with
"shorten the branch name", which cannot help when the host root alone leaves no room (the worktree socket is
`<root>/untracked/worktrees/<branch>/untracked/daemon.sock`, 43 bytes of fixed layout plus the branch). The daemon
itself starts fine (its socket falls back to `/tmp`); the refusal exists because the acceptance gates look for the
socket under `untracked/`. Every fix changes a convention, so it is the owner's call. Which of: (a) let the worktrees
live at a short path outside the repo (a `WORKTREES_DIR` override), which `project_containment` and the
worktree-isolation guards currently treat as outside the project; (b) teach the acceptance gates to follow the
socket discovery file and drop the refusal for an over-length path; or (c) declare a maximum host-checkout path
length and document it?

**N339, second reproduction** (coordinator, this container, 2026-10-03): `… && for b in a b c; do git -C x/$b rev-parse HEAD || exit 1; done` was denied as having no safety prelude. Every step in it is gated, but the `;` inside the loop syntax (`do … ; done`) was read as unguarded sequencing. This is the same class as the `{ …; }` group above. A fix should parse compound-command syntax (`{ }`, `for/while … do … done`, `if … fi`) rather than treat each `;` as a separator.

### N330–N337 — findings from the Plan 00486 backfill changelog review (Claude Code 2.1.272 to 2.1.288)

**Source**: Plan 00486 Task 1.4,
`CLAUDE/Plan/Completed/00486-claude-code-version-tracking/subagent-reports/261003-task-1.4-backfill-review-sonnet.md`.
The report filtered the 2.1.273 to 2.1.285 entries by keyword
and did not read them in full, so each item below has to be verified before anyone acts on it.

| Id   | Finding                                                                                                                     | Status                                                                                                                                                                                                                                                                                                                                                                   |
| ---- | --------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| N330 | Read `rate_limits.spend_limit` in `core/usage_snapshot.py` (adopt).                                                         | ✅ Fixed (batch AM, merge 96928df8e; owner ruling 2026-10-11): read into the snapshot as a third window (over 100% allowed, capped at 10000%), shown as a `$` chip; it never feeds the ceiling or pause                                                                                                                                                                  |
| N331 | Verify `.claude/rules` write-time loading on 2.1.288 and correct `CLAUDE/DirectoryRoles.md` if it changed.                  | ❌ Not a defect — `DirectoryRoles.md` says "when matching files are touched", which 2.1.288 made true for Write and Edit as well as Read                                                                                                                                                                                                                                 |
| N332 | Guidance claims "run_in_background has no time limit"; reported false for unattended sessions since 2.1.285.                | ✅ Fixed                                                                                                                                                                                                                                                                                                                                                                 |
| N333 | Define how `usage_pause` interacts with Claude Code's "Continue automatically at usage limit" wait.                         | ⬜ Open — facts gathered, owner decision needed: when a real limit is hit despite the ceiling, should the daemon leave Claude Code's auto-continue alone (current behaviour: it only records `quota_auto_resume_*` and re-briefs) or hold the auto-continued prompt behind the pause until `resume_at`? See [batch N report](subagent-reports/261011-batch-n-sonnet.md). |
| N334 | Re-check the supervisor's post-compaction `/goal` and `continue` re-injection against the 2.1.274 fix (possibly redundant). | ⬜ Open                                                                                                                                                                                                                                                                                                                                                                  |
| N335 | Compare `/doctor prompt-audit` with `skill_scan` and `docs_qa` (possible overlap).                                          | ✅ Compared, no overlap to act on: complementary, see [batch N report](subagent-reports/261011-batch-n-sonnet.md); the optional one-off live `/doctor prompt-audit` run needs an interactive session and was not done                                                                                                                                                    |
| N336 | Make the supervisor's red-zone `/compact` aware of the `/autocompact` window.                                               | ⬜ Open                                                                                                                                                                                                                                                                                                                                                                  |
| N337 | Gate the supervisor's idle `/compact` on `prompt_cache.warm`, so that compaction does not run against a cold cache.         | ⬜ Open                                                                                                                                                                                                                                                                                                                                                                  |

Idle compaction: the review found none in the Claude Code changelog or the vendored prompt-caching docs, so the
owner's report is unconfirmed. Claude Code compacts by window size. The idle-gated `/compact` seen in sessions is the
ccy supervisor's own.

### N329 — the N323 merge added a root-conditioned skip, and main carried it until the next post-merge integration run

**Source**: coordinator, post-merge `tests/integration` on 62d9e6292, the N328 merge.

**Evidence**: `tests/integration/test_no_root_conditioned_skips.py` failed on `tests/unit/install/test_upgrade_gate.py`. N323 (b8b99c007, merged in 954dde9f1) added `skipif(os.geteuid() == 0)` to a mode-000 marker test. Its sibling test already monkeypatches the read to raise `PermissionError`, so the case was covered as root. The branch's `changed` run never ran `tests/integration`. After 954dde9f1 merged, the coordinator ran only `tests/acceptance`, because integration had passed on the earlier 744125f1a. This is a process gap: a post-merge integration run counts only for the merge it ran after.

**Status**: ✅ Fixed on main. The skipped test is removed, and the monkeypatched sibling stays. The gate tests and the guard pass, 1598 tests in total. From now on, each merge gets its own post-merge integration run, and a run on an earlier merge does not count.

### N328 — `set -e` has no effect in the Claude Code Bash tool, so the prelude `bash_safe_mode` asks for protects nothing

**Source**: coordinator, 2026-10-03. Twice in one session a `set -euo pipefail` command kept running after a
failing step: semgrep ran after pytest failed, and a commit ran after `mkplan.bash --journal` exited 1.

**Evidence**: probes run through the Bash tool:

| Probe                                          | Result                 |
| ---------------------------------------------- | ---------------------- |
| `set -euo pipefail; false; echo STILL RUNNING` | prints `STILL RUNNING` |
| `bash -c 'set -e; false; echo x'`              | stops, exit 1          |
| `( set -e; false; echo x )`                    | prints `x`             |
| `false && echo x`                              | stops                  |
| `set -o pipefail; false \| cat; echo $?`       | `1` (pipefail works)   |

The harness runs each command as `… && eval '<command>' < /dev/null && pwd -P >| …`. Bash ignores errexit
for any command that is part of an `&&` list, and this includes everything inside the `eval` and inside
subshells. Only a fresh `bash -c` process or explicit `&&` / `|| exit` gating stops on a failure.

**Impact**: `bash_safe_mode` (R-BASH-SAFE-MODE-PRELUDE-MISSING) is strict by default since v3.68.0. Its
fix line says "add `set -euo pipefail` at the top", and the prelude satisfies the gate, but under this
harness it gives no protection. The guard therefore produces a false sense of safety. `pipefail` and `-u`
still work; only `-e` is lost. Whether the harness behaviour is intended upstream is unverified.

**Status**: ✅ Fixed on worktree-n328-errexit-harness. `verification_result_gate` no longer stands down for a
top-level `set -e` (only a fresh `bash -c` / interpreter-heredoc script that sets errexit), and `bash_safe_mode`
still accepts the prelude but its deny text, fix line and guidance now lead with `&&`, `|| exit 1` and the
`bash -c 'set -euo pipefail; …'` wrapper and state that a top-level `set -e` does not stop the command under the
current Claude Code Bash tool.

### N327 — a fresh install of v3.68.0 leaves no gated-install record, so its same-version re-run is stopped for the owner

**Source**: coordinator, post-merge `tests/acceptance` on e82a57a4a once v3.68.0 was the newest published tag
(`test_upgrade_metadata_emission.py` x2, `test_skill_upgrade_end_to_end.py`,
`test_skill_upgrade_legacy_shim_end_to_end.py`). Report:
[subagent-reports/261003-n327-fresh-install-gate-record-sonnet.md](subagent-reports/261003-n327-fresh-install-gate-record-sonnet.md).

**Evidence**: `scripts/install_version.sh` stamps the venv (`ensure_venv`) but never calls the gate, and
`upgrade_gate.record_gated_install` runs only from `upgrade_gate.main` on a PROCEED. So a fresh install has a venv
stamp and no receipt. `evaluate_gate` (`upgrade_gate.py`, the `installed_stamp == target_stamp` branch, line 611)
then reads "stamped, not gated" as an unknown history (the Plan 00376 fresh-review MAJOR 1 defence against checkout
plus `repair`) and stops with exit 3, listing 11 guides back to v2.0. The gate that runs is the TARGET tag's own
copy: `upgrade.sh` on main hands over to the checked-out `scripts/upgrade_version.sh`, which runs that tree's
`upgrade_gate_standalone.py`. A fix on main therefore does not change what a v3.68.0 install does.

**Impact**: only the SAME-version re-run (v3.68.0 onto v3.68.0). An upgrade to any other release has a stamp that
differs from the target, takes the normal range path with the stamp as a trusted FROM, and records itself on PROCEED,
so it is not stopped by this and it heals the install. An install that upgraded INTO v3.68.0 through the gate has
the record; a fresh one does not.

**Decision for existing v3.68.0 installs without the record**: unchanged, still stopped for the owner. The record is
the only thing that tells a gated install from a stamp a manual checkout plus `repair` wrote, and an agent could use
that equality to land a MAJOR without approval; a missing record is exactly that unknown history. The remedy for an
affected project is an upgrade to the next release or `hooks-daemon approve-upgrade`. Nothing in this repository can
reach the v3.68.0 copy of the gate, so a patch release would only help NEW installs.

**Status**: ✅ Fixed on worktree-fix-gate-fresh-install. `install_version.sh` records the install through
`upgrade_gate_standalone.py record-install`, only when no venv stamp existed before it (a pre-existing stamp may be a
repair's). The acceptance fixture tags the clone's HEAD as the next patch inside the throwaway clone while the newest
published tag's installer lacks `record-install`, so those four tests exercise the fixed code; they run against the
real tag once a release carries the fix. Residual: whoever can delete the venv and run the installer can mint a record.

### N326 — release prep exposed tests that pass only while `UNRELEASED/` holds content

**Source**: coordinator, v3.68.0 release prep (CI run on 072a4da2f).

**Evidence**: Step 6 of a release empties `CLAUDE/UPGRADES/UNRELEASED/` into the versioned guide. `tests/acceptance/test_guarded_branch_install.py` then failed, because the pre-deploy gate it drives found nothing staged to stop on. Its expectation depended on the repository's own `UNRELEASED/` contents, not on a fixture. The manifest example test had the same dependency. Both were found only at release time, because between releases `UNRELEASED/` is never empty. Fixed for the guarded install in 3f0311e8e: the test commits its own staged callout and manifest into the clone.

**Status**: ✅ Fixed on worktree-n326-unreleased-dependency. `tests/integration/test_suite_passes_on_a_released_unreleased_tree.py` runs every test file that mentions the holding area against a clone whose `UNRELEASED/` holds README scaffolding only, so a dependency on staged content fails between releases.

### N325 — `staging_simulation` warns "add -A" when the command ran `add -u`

**Source**: v3.68.0 release code review, round 3 (a non-defect suggestion).

**Evidence**: when the simulation degrades, its warning text names `git add -A` even when the command it simulated was `git add -u`. Only the wording is wrong; the staged-set computation is right.

**Status**: ✅ Fixed in 1ca156987. The warning now names the flags the add actually ran (`add -u`, or `add -A --ignore-errors`).

### N324 — the CI-run lookup does not say which run it read when HEAD has several

**Source**: v3.68.0 release code review (a non-defect suggestion).

**Evidence**: `release-slate-check` reads the `qa.yml` run for HEAD. HEAD can have more than one run: a push tier run plus a dispatched full-matrix run, or a cancelled run plus its re-run. Which one wins should be explicit (the newest completed full-matrix run), and the check should name it.

**Status**: ✅ Fixed on worktree-n324-ci-run-lookup. The lookup now picks the newest completed, non-cancelled run that carries the matrix jobs (a newer failure is not hidden by an older green), and the slate output names that run's id.

### N323 — `check_approval` should report INVALID on an unreadable approval marker

**Source**: v3.68.0 release code review (a non-defect suggestion).

**Evidence**: an approval marker under `upgrade-approvals/` that exists but cannot be read is treated like a missing one. The gate still fails closed, but the message sends the owner to approve again, when what needs fixing is the file's permissions.

**Status**: ✅ Fixed in b8b99c007. A distinct `ApprovalState.UNREADABLE` (fail-closed, read through `path_predicates`) whose gate message points at the file's permissions; the standalone gate loader now loads `utils/path_predicates.py`.

### N322 — `usage_snapshot` can leave its temp file behind when the rename fails

**Source**: v3.68.0 release code review (a non-defect suggestion).

**Evidence**: the snapshot writer writes a temp file and renames it into place. If the rename raises, the temp file stays in the state directory. Nothing reads it, but it accumulates.

**Status**: ✅ Fixed in 4b0c3dcd5. The writer unlinks its temp file when the write or rename fails, and a test drives the failed rename.

### N321 — strict-by-default left four acceptance probes denied, and merge checks never ran `tests/acceptance/`

**Source**: coordinator, release prep full QA (`llm_qa.py all`) on c818d43e5.

**Evidence**: `tests/acceptance/test_playbook_harness.py` failed with 4 of 241 probes denied by
`R-BASH-SAFE-MODE-PRELUDE-MISSING`. Three were `self_matching_process_probe` ALLOW probes (`… & wait $!`, an `until …; do …; done` loop) and one was `verification_result_gate`'s newline-separated
pair. Their commands were written before `bash_safe_mode` became strict by default, which denies
any unguarded sequence before those handlers speak. The coordinator's per-merge check ran
`tests/integration/` in full but never `tests/acceptance/`, so the break surfaced only at release.
Sixth instance of the N310 class: a suite the merge routine does not run went red silently.

**Status**: ✅ Fixed on main. The sequenced allow probes carry `set -euo pipefail;`, and the
verification-gate probe declares `MUST_SKIP_SAFE_MODE_BECAUSE`, because a prelude would make the
gate stand down. Harness 5/5 green. Remaining: the merge routine runs `tests/acceptance/` beside
`tests/integration/`. The v3.68.0 release added a lesson: the merge routine also needs
`llm_qa.py semgrep`. The N317 semgrep finding and the merge_qa_advisor EACCES finding both
reached main past the per-merge checks and surfaced only in the release's full QA and CI. Since
the release, the coordinator runs `tests/integration`, `tests/acceptance`, `semgrep` and
`dangerous_invocation_corpus` on main after each core merge. The routine itself still has to say
so (Plan 00475 Task 4.2).

### N320 — `D=path && cmd > $D/f` is denied as a write outside the project; the `;` form is allowed

**Source**: coordinator, a live deny while probing after the Plan 00483 batch 2 merge.

**Evidence**: `project_containment` on merged main (9d182f299), project root `/repo`:
`D=untracked/scratch/q; python p.py > $D/a.json` is allowed, but the same command with `&&`
after the assignment is denied, quoted or not. `known_variables` resolves an assignment followed by
`;` but not one followed by `&&`. Strict mode (`bash_safe_mode`, block by default) tells agents to
chain with `&&` or add `set -euo pipefail`, so the rule's own advice leads into this deny. The deny
message itself suggests `OUT=…; … "$OUT"`. In scope: a literal assignment, visible at call time,
written the way the strict-mode guidance asks.

**Status**: ✅ Fixed (merge of worktree-n320-and-assignment, verified on main with the probe). `known_variables` now reads the literal assignments that lead an `&&` chain as known (`||` and an assignment after a command in the chain stay unknown), so `D=untracked/scratch/q && cmd > $D/a` allows and `D=/tmp && echo x > $D/a` still denies; `cd /repo && D=… && cmd` stays unresolved. That is deliberate: after a `cd`, the guard cannot place a relative path, so it fails closed.

### N319 — a stale local relay build fails 29 relay tests instead of being rebuilt or skipped

**Source**: coordinator, the full `tests/integration` run on main after the N310 lesson.

**Evidence**: 29 tests in `tests/integration/test_relay_guard_fail_open.py` failed on main, in a
full run and again alone. They read the gitignored build
`untracked/relay-build/hooks-relay-x86_64-unknown-linux-musl`, which is used whenever it exists.
That file was older than `relay/hooks_relay.rs`: `grep -a 'is over the cap'` found the message in
the source and not in the binary. After `bash relay/build.sh`, the relay suites passed (129).
Nothing tells a developer the binary is stale, so the failures look like a relay regression.

**Status**: ✅ Fixed (merge ae3230744). `relay/build.sh` writes a `<binary>.source-sha256`
sidecar and the `fresh_relay_build` fixture in `tests/relay_gate_guard.py` fails (never skips) with
"rebuild with `bash relay/build.sh`" when it is missing or differs from the source hash.

### N318 — N314's merge left main red: `check_module_length.py` was never classified as a walker

**Source**: coordinator, red main after merge 1078e4291.

**Evidence**: `tests/integration/test_qa_walkers_examine_files_from_any_checkout.py::test_every_check_is_classified`
failed with `unclassified: ['check_module_length.py']`. The script also enumerated with
`rglob`, passed on an empty `src/` having measured nothing, and used `Path.relative_to`, which
semgrep's `pathlib-quadratic-containment` reports. The sixth/fifth instance of the N310 class: a
new QA script lands without the pins that every other walker already meets.

**Status**: ✅ Fixed (merge 9377f68af; both tests green on main). The script walks through
`scan_scope.walk_files`, exits 2 when it examined nothing, reports `files_scanned`, uses
`path_relative_to`, and is classified in `WALKERS` and `ROOT_OPTIONS`. Findings stay report-only.
A second red test of the same class: merge bf8d40aa9 made `bash_safe_mode` block-by-default and
gave it a deny acceptance test, so its `_EXEMPT_FROM_DENY_TEST` entry in
`tests/integration/test_acceptance_test_coverage.py` became obsolete and failed
`test_an_exemption_is_dropped_once_it_becomes_untrue`. The entry is deleted; the affected suite
had not been run before that merge.

### N317 — plan QA says "stages no journal entry" when the same command writes and stages it

**Source**: coordinator, commit ea1a8e7ff.

**Evidence**: one Bash command ran `mkplan.bash --journal 483 …`, then `git add <plan folder>`,
then `git commit`. The commit holds `JOURNAL/00483-Journal-26-10-02.md`
(`git show --stat HEAD`), yet the PreToolUse advisory reported `journal-entry-with-progress`: no
journal entry staged. The gate judges before the command runs, so the day-file the command is
about to create does not exist yet. That is the N246 class: the staging simulation copies the
working tree as it is now, and a file a prior statement creates is invisible to it. Advisory
only. Following the advisory's own instruction in one command produces the false report.

**Status**: ✅ Fixed (merge 10dd29758). `plan_qa/command_journal.py` counts a plan as journalled
when an `&&`-chained `mkplan.bash --journal <N>` precedes a real `git add` covering that plan's
`JOURNAL/`, judged in the directory each statement runs in (the shared `simple_commands` parse
tracks `cd` and `-C`), and the commit's pathspecs do not exclude it. The exemption lives in
`has_staged_journal_entry`, so all three journal checks honour it; it stays advisory. The review
round's findings (cd ignored, sibling checks, pathspec commits, dry-run adds, `;` sequencing) were
fixed before merge.

### N316 — docs QA `pointer-resolves` reads a link shape inside an inline code span

**Source**: coordinator, landing Plan 00483's INVENTORY.md.

**Evidence**: a line quoting the `curl_pipe_shell` regex in one backtick span drew "Link target
does not exist" with the interpreter alternation as the target. The span held a square-bracketed
`path/` group immediately followed by the parenthesised `bash|sh|…` group, which is the inline-link
shape. Text inside inline code is never a link in Markdown. In INVENTORY.md it was `advise`. Quoting
the same span in this entry drew `[block]` (the edit was not refused). Both lines were reworded to
prose.

**Status**: ✅ Fixed on worktree-n315-n316-docs-qa. The shared link extractor now drops inline
code spans, as well as fenced blocks, before scanning for links.

### N315 — the post-commit docs QA report judges a vendored remote-docs page that lint and sweep exclude

**Source**: coordinator, committing Plan 00470 Task 1.1 (81338abb3).

**Evidence**: the commit staged `remote-docs/code.claude.com/docs/en/scheduled-tasks.md`, vendored
by `remote-docs add`. The PostToolUse "Docs QA drift report" then listed 19 `[block]`
`pointer-resolves` findings for its site-relative links (`/docs/en/mcp`, `/docs/en/goal`, …). The
commit itself was not blocked. The same file is out of scope everywhere else:
`docs-qa --lint <file>` exits 2 with "not a documentation file", and `docs-qa --sweep` reports 0
findings for the tree. The fidelity rule forbids editing vendored text, so a finding there can never
be acted on. A `[block]` label the gate did not enforce also misreports what happened.

**Status**: ✅ Fixed on worktree-n315-n316-docs-qa. The STAGED view now admits a path only through
the shared lint scope predicate, so `remote-docs/` pages never reach the post-commit report.

### N314 — no QA check bounds a module's size, so a handler reached 5,301 lines unnoticed

**Source**: owner-delegated Fable ruling on 00466 N96
([RULINGS-owner-delegated-fable.md](../Completed/00483-threat-model-conformance-audit/RULINGS-owner-delegated-fable.md#n96--subagent_full_qa_blockerpy-is-one-5301-line-handler)).

**Evidence**: `subagent_full_qa_blocker.py` grew to 5,301 lines (14 classes) through review rounds
that never flagged the size, and the N302 misclassification sat inside it. Nothing in
`scripts/qa/` measures module length.

**Status**: ✅ Fixed (merge 1078e4291; `scripts/qa/check_module_length.py`, bound 1000 lines,
report-only; making it a gate awaits an owner decision on the exception list).
`scripts/qa/check_module_length.py` reports every module under `src/` over 1000 lines (672
modules: median 170, p90 558, p95 848; 26 over the bound) and always exits 0. A gate would need an
exception list for today's outliers, which is an allowlist and needs owner approval. It is not
wired into `llm_qa.py`: no report-only tool exists there, and a passing tool shows nothing, so the
report would never be read. The split of the file itself is a separate, sequenced pure-refactor plan.

**Owner ruling (2026-10-05):** resolved: not just a size gate; a new plan, `code-quality-and-architecture-review`, covers module size, DRY, architecture and code quality, and N314 folds into it — see [OWNER-RULINGS-261005.md](../Completed/00483-threat-model-conformance-audit/OWNER-RULINGS-261005.md) (B5).

### N313 — `git_stash` denies a `grep` naming `git stash` when its output goes into `awk`

**Source**: coordinator, live, while reading a test file.

**Evidence**: `grep -n -B2 -A8 'a quoted heredoc body naming git stash\|…' tests/….py | awk 'NR<=50'`
was denied with R-GIT-STASH-PUSH. The same grep with no pipe is allowed. The command-position view
(N241) keeps a data head's arguments unless every downstream stage is an inert sink, and `awk` is
not one (it can `system()`), so the quoted pattern is judged as a command. A `python -c` script whose
string names `git stash` is denied the same way; that one is defensible, since the interpreter could
run it.

**Status**: ✅ Fixed (merge 22429c3a5; verified live after restart). An `awk` stage is an inert pipeline stage when
its program is ONE single-quoted literal with no `system`, `getline`, `|`, `>` or `@`, no option of any
kind (`-f`, `-v`, `--`), no `name=value` operand and no substitution; redirects are judged as for a
sink. `awk -f`, `awk "$p"`, `print | "sh"` and `system()` stay judged as commands.

### N312 — `split_statements` counted a heredoc's body and terminator as separate statements

**Source**: coordinator, main red on `tests/integration/test_handlers_do_not_match_prose.py`.

**Evidence**: `split_statements("cat > notes.md <<'EOF'\nnever run x\nEOF")` returned three
statements (the opener, the `HEREDOC_BODY` placeholder, `EOF`). With `bash_safe_mode` blocking by
default, every one-command heredoc write was denied for lacking `set -euo pipefail`. Two prose
cases failed: a literal inside a quoted heredoc, and a quoted heredoc body naming `git stash`.

**Status**: ✅ Fixed (merge d719ccac0; verified live after restart). A heredoc (opener line, body,
terminator) is one statement, quoted or unquoted delimiter, `<<-` included; `bash <<'EOF'` counts as
one outer statement because the outer `set -e` does not govern the inner shell. `<<<` is not a
heredoc. The callers that look for a command INSIDE an executed body
(`verification_result_gate`, `flaggable_content_channel_guard`, `quarantine_artefact_read_guard`)
pass `heredoc_bodies_executable=True` and keep the previous reading.

### N311 — `upgrade_approval_guard` denies a `PYTHONPATH=` pytest run inside a subshell

**Source**: the strict-mode agent. The coordinator reproduced it with `hooks-daemon probe`.

**Evidence**: `(PYTHONPATH=/tmp/src /workspace/untracked/venv-…/bin/python -m pytest tests/x.py -q)`
is denied with R-UPGRADE-APPROVAL-ENV-BYPASS. The same command without the parentheses is allowed.
It runs no upgrade, so this is a false positive on an ordinary shape. N285 and N292 fixed the
unparenthesised forms; the subshell form was missed. The heredoc-fix agent reports a second shape
denied with the same rule: `export PYTHONPATH=<worktree>/src && python -m pytest …` (reported, not
yet reproduced by the coordinator).

**Status**: ✅ Fixed (merge 22429c3a5; export form verified live after restart). Two causes. A subshell `(` made the first word
`(PYTHONPATH=…`, which the guard read as neither assignment nor command; stage segments now drop their
grouping parentheses (which also closes a hole: `(PYTHONPATH=x bash -c …)` and `(PYTHONPATH=x ./run.sh)`
were ALLOWED before and are denied now). And a path-named interpreter (`.venv/bin/python`, missing or
relative) was judged as a script that must be readable, so the `export` form was denied; it is now
judged by what it runs, as `$PY` is (N285): a literal non-daemon `-m` module or a readable non-upgrade
script is allowed, `-c`, stdin, a computed or missing script and the daemon's own CLI keep the deny.

### N310 — "unmapped [too-broad]" was treated as benign, and main stayed red twice

**Source**: the strict-mode agent's `llm_qa changed`. The coordinator reproduced it on main.

**Evidence**: two tests failed on main from 47ae8e2c7 and 506fd3f5e until 2be30049c:

- `tests/daemon/test_init_config.py::test_all_pre_tool_use_handlers_in_config` failed because
  `usage_pause_tool_gate` was missing from the init template.
- `tests/integration/test_template_priorities_match_the_constants.py` failed because the template
  shipped `merge_qa_advisor` at 56 against the constant's 59.

The coordinator's range QA over those merges reported "0 failed", because `constants/priority.py`,
`constants/handlers.py` and the handler set are "unmapped [too-broad]", so their tests are never
selected. Every merge since was accepted with "too-broad is the expected non-defect, the full gate
covers it". No full gate runs between releases, so main can stay red until release prep. N303 was
the same mechanism.

A third instance followed. The strict-mode merge (bf8d40aa9) turned the corpus row
`dismissed-n178-variable-command-word` stale, because bash-safe-mode now denies its `;` spelling.
The coordinator had not run `check_dangerous_invocation_corpus.py` on that merge, and a
sub-agent's `changed` run caught it.

A fourth instance came from the same merge: `tests/integration/test_handlers_do_not_match_prose.py`
failed two cases because bash-safe-mode counted heredoc lines as statements (N312, fixed by
d719ccac0). That suite is now on the coordinator's by-hand list too.

A fifth instance followed (N318): `test_every_check_is_classified` and the stale
`BashSafeModeHandler` exemption in `test_acceptance_test_coverage.py`. Hand-picked suites keep
missing reds, so on a merge touching core code the coordinator now runs all of
`tests/integration`.

That practice caught a sixth instance at once. The Plan 00480 Task 4.1 merge added a handler that
is off by default, and `test_dogfooding_config.py::test_all_production_handlers_are_enabled`
failed because this repository's own config did not enable it. Fixed in 7da15e4de by enabling it
in the dogfood config, not by adding an opt-in exemption.

**Status**: ✅ Fixed for all four (2be30049c: all three usage-pause handlers are in the
template and the priority is 59; the commit that records this entry rewrites the corpus row
with `&&`, keeping UNCOVERED-accepted, because the plan-folder axis is still open). ⬜ Open as a class. A "too-broad" verdict must not mean that no tests
run. When the unmapped set touches constants, handler registration or templates, `changed`
should also run the invariant suites that guard them: template/handler-set, priority,
guidance-coverage and evasion classification. The coordinator runs those by hand on such merges
until it does. This belongs with Plan 00475 Task 4.2.

### N309 — a docs page with an example session UUID cannot be vendored

**Source**: Plan 00479 Task 1.1 agent.

**Evidence**: `bin/hooks-daemon remote-docs add https://code.claude.com/docs/en/statusline`
exits 1: "the fetched content matches the sensitive-content pattern `session-uuid`. Nothing was
written." The page's example payload carries a UUID-shaped `session_id`, which the pattern cannot
tell from a real one. The remote-docs fidelity rule forbids changing vendored text, so the
two rules conflict, and neither can be bent by an agent.

**Second instance (Plan 00486 Task 1.3)**: `remote-docs add https://code.claude.com/docs/en/changelog` is refused
on the same pattern, even with `--verbatim`. The check runs before any capture exists, so the stand-down that
`RemoteDocs.md` describes for unaltered captures never applies. This now also blocks Plan 00486 Task 1.3.

**Status**: ✅ Fixed by Plan 00492 (the owner's registry route; options (a) to (c) superseded). Both pages are now
vendored, each with its one swap recorded in its provenance.

**Owner ruling (2026-10-05):** resolved: a single registry of approved FAKE values; docs may use any listed fake, and an unlisted fake-looking value is swapped for a listed one or the list is extended. Work: plan `docs-fake-values-registry` — see [OWNER-RULINGS-261005.md](../Completed/00483-threat-model-conformance-audit/OWNER-RULINGS-261005.md) (D1).

### N308 — unguarded `;` chaining is only advised against, not blocked

**Source**: owner ruling, verbatim: "we should be blocking ; command chaining — either use set
-e and/or force && chaining".

**Evidence**: `bash_safe_mode` already implements the rule, but this repository runs it in warn
mode, scoped to mutator-bearing commands (`only_with_mutator: true`). So `cd nosuch; git commit`
and any other `;`-sequenced command run with no prelude. The coordinator's own commands drew the
advisory all session.

**Status**: ✅ Fixed (merge bf8d40aa9), then REVERSED by owner ruling A3 (2026-10-05): `only_with_mutator` is `true`
again, in the shipped default and in this repository. Historical record of the original fix follows. This repository ran
`mode: block` with `only_with_mutator: false`. A second owner ruling, verbatim: "lets make the bash strict mode
on by default - it should be harmless and provides a LOT of safety". Under it, the SHIPPED default is
now enabled and blocking: a config-changes entry, release note 215, and templates updated. The
acceptance tests follow the configured mode. Live once the daemon restarts.

**Owner ruling (2026-10-05):** reverses the second ruling above for this repository's config: `bash_safe_mode` goes back to `only_with_mutator: true` (R6) — see [OWNER-RULINGS-261005.md](../Completed/00483-threat-model-conformance-audit/OWNER-RULINGS-261005.md) (A3).

### N307 — the second commit in one command has its pathspecs left unscanned

**Source**: N299 review.

**Evidence**: when one Bash command runs two `git commit`s, only the first commit's pathspecs are
judged. A `git commit -m a x.txt && git commit -m b y.txt` never scans `y.txt` as a pathspec
commit. This was already wrong on main, and it is an ordinary shape.

**Status**: ✅ Fixed (merge 530ffc83d). The reading carries
every commit (`CommitReading.runs`), each with its own form, moves and `-a`; the gates judge every
commit's pathspecs from the directory that commit runs in (`commit_scopes`).

### N600 — a test or QA step writes `untracked/config-changes/` and `untracked/truth-changes/` into the checkout it runs in

**Source**: Plan 00594 worktree cleanup (10 November 2026).

**Evidence**: every agent worktree that ran targeted tests or QA held
`untracked/config-changes/v3.62.0-to-v3.63.0/` and `untracked/truth-changes/v3.62.0-to-v3.63.0/`,
and the main checkout holds the same pair. The worktree-removal guard counts them as ignored and
unregenerable, so each removal is denied until they are deleted by hand. The version pair is a
fixture range, which points at a test or QA step writing its report into the real repository's
`untracked/` instead of a temporary directory.

**Status**: ⬜ Open. Find the writer (search tests and scripts for the `truth-changes` output
path), redirect it to `tmp_path`, and add a test that a run leaves `untracked/` unchanged.

### N601 — staged_lint_gate type-checks Go files under `testdata/` as module code

**Source**: a client seat (10 November 2026).

**Evidence**: a commit that staged Go analysistest fixtures (a GOPATH-layout tree under a
`testdata/` directory) got R-STAGED-LINT-FAILURE "package ... is not in std" for three files. The
go tool ignores every `testdata/` directory, and analysistest loads those fixtures with its own
GOPATH, so their imports never resolve as module code. The commit still went through, but a
message that says FAILED on a correct commit teaches the reader to ignore the gate.

**Status**: ✅ Fixed 2026-11-26 with N745 (same defect): the Go lint strategy skips any path with a `testdata`
directory segment, as the Go tool does; tests in `test_go_strategy.py`; release note 116. Residual, from the review of
the fix: matching runs on the absolute path, so a repository checked out under a folder named `testdata` gets no Go
lint (the common `build/` entries behave the same way), and the literal `testdata/` is also held by
`strategies/tdd/go_strategy.py`.

### N602 — review_round_advisor counts any dispatch that says "review" and names a plan, fact-checks included

**Source**: a client seat (10 November 2026), on a reported "review round 275".

**Evidence**: `review_round_advisor.review_key` matches `\breview` anywhere in the description or
prompt (so also "reviewed", "reviews") plus a plan number. It does not look at the agent type, so
a `hooks-daemon-plan-fact-checker` dispatch the daemon itself asked for counts as a review round
when its prompt says "review". Nothing seen in the handler resets the per-plan count, so it is the
plan's lifetime total. The owner read that number as review churn and was alarmed.

**Status**: ⬜ Open. Count only dispatches of reviewer agent types (or exclude the fact-checker
and other daemon-requested agents), say in the advisory what is counted, and consider counting
rounds per branch head or per day rather than per plan lifetime.

### N603 — check that write_protected_paths cp/mv verb matching handles path-spelled `/bin/cp` and `/usr/bin/mv`

**Source**: the Claude Code changelog review for v3.74.0 (2.1.319 to 2.1.322), row "adopt (verify)".
Report: `subagent-reports/261110-claude-code-review-v3.74.0.md`.

**Evidence**: Claude Code 2.1.321 now gives `cp` and `mv` spelled by a path, such as `/bin/cp`, the same
path checks as the bare verbs. The daemon side looks already correct: the command parser reduces the
verb to its basename (`utils/simple_commands.py`, `verb = _basename(words[index])`), so `/bin/cp`
reaches `_TREE_COPY_VERBS` (`write_protected_paths.py:284`, used at :1259) as `cp`. A fact-check
refuted the first suspicion that a path-spelled verb slips past.

**Status**: ⬜ Open, low priority. Pin it with a test that `/bin/cp` and `/usr/bin/mv` into a protected
path are denied exactly as the bare verbs are; fix only if that test fails.

### N604 — review whether the write_protected_paths cp/mv-into-directory guard overlaps Claude Code 2.1.321's deny-rule fix

**Source**: the same review, row "redundant (partial)".

**Evidence**: Claude Code 2.1.321 now applies deny rules and protected-file prompts to the file a `cp`
or `mv` into a directory writes. The daemon's guard at `write_protected_paths.py:457` resolves that
target directory itself.

**Status**: ⬜ Open. Keep the guard unless the project's `permissions.deny` already covers the same
paths; record the comparison before removing anything.

### N605 — lint_on_edit denies a shell file on shellcheck info-level findings that the project's own gate passes

**Source**: a client seat (10 November 2026), daemon v3.73.1.

**Evidence**: `lint_on_edit` for bash denied a file on info-level SC2329 and SC2016. The hook runs
`shellcheck -x {file}` (`strategies/lint/shell_strategy.py:12`) with no severity option, so shellcheck's
default applies and every level, info and style included, fails the edit. The client's own gate runs at
severity `warning` (a client-side fact not checked here) and passes the same file, so the hook and the
project gate disagree on what counts as a failure.

**Status**: ⬜ Open. Take the severity from the project's shellcheck configuration when it has one
(`.shellcheckrc`, or the severity its QA gate passes), otherwise default to `warning`, and add a test
with an info-only finding that is allowed.

### N606 — lint_on_edit reports SC1091 (not following a sourced file) as a failure

**Source**: the same client seat.

**Evidence**: SC1091 fires when shellcheck cannot follow a `source` whose path is resolved at run time.
The project's own gate passes the file. It is a limit of static analysis, not a defect in the script.

**Status**: ⬜ Open. The hook already passes `-x`, so that is not the remedy. Treat SC1091 as
non-failing in the hook, or pass the script's directory as the source path (this repository's own
`.shellcheckrc` sets `source-path=SCRIPTDIR`), with a test. May share its fix with N605. The client
behaviour itself is not reproduced here.

### N607 — branch-park pushes the branch, and a project's pre-push gate can refuse the push, leaving the park half done

**Source**: the same client seat.

**Evidence**: `branch-park` pushes after parking. The client's pre-push gate requires a fresh full-QA
verdict, so a park from a worktree without one is refused. A fact-check of the code found the local
park is NOT half done: `branch_park.py:159-168` writes the park commit and runs `update-ref` before the
push, a failed push returns a "parked locally, not pushed" result with a retry command, and
`cmd_branch_park` (cli.py around :6600) exits 0 while reporting it. The remote-only path
(`branch_park.py:101-112`) parks nothing on a failed push. What the client met as "fails half-done" is
therefore the exit status and wording, or the remote-only path.

**Status**: ✅ Fixed on main by Plan 00594 Task 4.3 (release notes 043 and 051): a refused push exits 3 with
"parked locally, not pushed" and the retry command, and a remote-only branch keeps its refused park on a
local branch. The evidence above describes the state before that fix (its exit status is now 3, not 0).

### N608 — R-SECRET-BASH-MENTION blocked a heredoc whose prose only resembled a vault filename glob

**Source**: the same client seat.

**Evidence**: a heredoc body that mentioned text matching a protected-path glob for vault files was
denied, though no protected path was read, named as a command argument or written.

**Status**: ⬜ Open. Reproduce with a prose-only heredoc, then decide whether a quoted-delimiter heredoc
body that is only written to a file should be judged for the paths it names. Note that
`R-SECRET-BASH-MENTION` is deny-by-design for a command that names a protected path, so the fix has to
distinguish a mention in written prose from a path the command acts on.

### N611 — the park commit is never signed, so a repository that requires verified signatures refuses a pushed park

**Source**: a client seat (10 November 2026), after daemon v3.73.1.

**Evidence**: `branch_park._write_park_commit` writes the park with `git commit-tree` and passes no
signing option (`core/branch_park.py:141`), and `commit-tree` does not read `commit.gpgsign` on its own.
The subagent stop guard makes a sub-agent park before it stops, so every sub-agent branch ends in an
unsigned commit. In a repository that requires verified signatures the host refused a push of three
merged park commits, and the work had to be cherry-picked onto a clean line.

**Status**: ✅ Fixed on main by Plan 00594 Task 4.9 (release note 048): the park commit is signed when
`commit.gpgsign` is true and a signing failure stops the park before the ref moves. The text below is the
original ask. Sign the park commit when `commit.gpgsign` is true
(and honour `user.signingkey`/`gpg.format`), failing the park clearly rather than writing an unsigned
commit the repository will reject. The wider design question of whether a park needs a commit at all is
DESIGN.md's open "park record" question.

### N612 — R-LSP-SYMBOL-LOOKUP fires on an output filter that merely contains a symbol-like word

**Source**: a peer seat (11 November 2026).

**Evidence**: `cmd 2>&1 | grep -v resolve_venv` was denied as a symbol lookup. The grep filters another
command's output and searches no indexed file, which the handler's own guidance says is never judged.

**Status**: ✅ Fixed. The bare `| grep -v NAME` shape was already exempt (Plan 00588); the defect that remained was a class: the stdin-filter reading counted the value of a value-taking grep option (`-A 3`, `-m 2`, `--max-count 2`) or the arguments after `-e PATTERN` as a named file, so the grep read as a lookup again. Class: a command-line parser that does not know which options consume a value. `_stdin_filter_file_targets` now skips option values and treats `-e`/`-f`/`--regexp`/`--file` as supplying the pattern. Defence: `TestStdinGrepAndGitGrepAreNotLookups` in `tests/unit/handlers/pre_tool_use/test_lsp_enforcement.py` (filter forms stay exempt, a named file after a value option stays a lookup). Release note 066.

### N613 — the merged-pool message names age as the trigger when the branch is only unkept

**Source**: a peer seat (11 November 2026).

**Evidence**: with one merged branch (cap 10), six days old, the block text read "1 stale (unkept or keep
lapsed, past branches.merged.max_age_days 30)" and the sweep labelled it "STALE (unkept, past ... 30)". The
branch is not past 30 days; it is unkept. The owner read it as being near the cap.

**Status**: ✅ Fixed. Class: a message that states one trigger for a condition with two causes (unkept, or keep lapsed by age) and so names the wrong one. The block text now leads with "neither deleted nor kept" and mentions the age limit only as the lapsed-keep case; the sweep labels an unkept branch "STALE (neither deleted nor kept)" and a lapsed keep "STALE (keep lapsed, past ... N)". Defence: `test_a_stale_label_denies_under_the_cap` and the two sweep-label tests in `tests/unit/core/test_branch_pools.py`. Release note 067.

### N614 — the usage-limit-killed-agent notice fires on a finished agent whose reply quotes limit text

**Source**: a peer seat (11 November 2026).

**Evidence**: a claude-code-guide agent finished with a complete report that quoted Claude Code's docs about
session limits; the UserPromptSubmit check reported it as killed by a usage limit and said to re-brief it.
It appears to match the agent's result text, not the harness's failure status.

**Status**: ✅ Fixed. Class: a detector that matches free text from a channel (an agent's own report) the harness does not author. A task notification whose `<status>` is `completed` is never a limit death, and the limit sentence is searched with the agent's `<result>` element removed. Defence: the two completed-agent tests in `tests/unit/handlers/user_prompt_submit/test_limit_rebrief.py`. Release note 068.

### N615 — `delete-branch` prints a `resolve_venv` interpreter-drift line on every run

**Source**: a peer seat (11 November 2026).

**Evidence**: every run prints an interpreter-drift line for an unproven venv belonging to another checkout
view; it is noise unrelated to the deletion.

**Status**: ✅ Fixed. Class: a diagnostic about a candidate that was passed over, printed on every run although a later candidate was chosen. `_rv_pick_ranked_scan` now prints a skipped-candidate warning at once only for a venv slugged for this checkout; for one of unknown ownership (a legacy un-slugged venv) the warning is held and printed only when no venv turns out usable. Defence: `test_unproven_drifted_venv_is_silent_when_another_venv_is_picked` in `tests/integration/test_resolve_venv_own_slug_first.py`. Release note 069.

### N616 — no supported session-state interface; a peer team reads internal files

**Source**: a peer seat (11 November 2026), for its own Plan 00251.

**Evidence**: a coordinator wants each seat's state (working, idle, blocked, rate-limited until, gone). The
daemon records it in `untracked/` files (`session-mode-transitions.jsonl`, `limit-events.json`,
`usage-snapshot.json`, `stop-events.jsonl`, `stop-failures.json`), but only `mode-history --json` is a CLI
contract. Requested: `session-state --json --session ID` with a `schema` field (modes with since,
last turn edge start/stop/stop_failure with error, usage five_hour/seven_day with resets_at, usage pause),
cheap per hook edge, ideally a `--watch` streaming one JSON line per change. Open: whether a main-thread
usage-limit stop is recorded with its reset time.

**Status**: 🔄 Moved to Plan 00601 (session state contract and schemas), In Progress. Point 4 so far: a
`rate_limit` StopFailure is recorded without a reset time; `resets_at` sits in `usage-snapshot.json`.

**Owner's ask (relayed by the peer, 11 November 2026)**: a concrete versioned schema for the daemon's
machine-read output, validated by the daemon itself. The owner suggested OpenAPI; the peer recommended
JSON Schema 2020-12 (no HTTP surface; OpenAPI 3.1 models are JSON Schema anyway) and the owner may
overrule. Shape: one schema per `--json` output (session-state, mode-history, the `--watch` line), each
with a versioned `$id` and a `schema_version` field in every document; semver, a breaking change is a new
major; schema the CLI output, not the `untracked/` file layout; ship the schemas in the release; the
daemon's own tests validate every output against them; consumers pin a major and refuse an unknown one.
Confirmed by the owner in this session on 11 November 2026 (a one-word "confirmed" after the relayed ask;
the choice of JSON Schema over OpenAPI was part of what was relayed).

### N617 — a perf-sweep timing test failed once on CI at 1.59s against a 1.5s ceiling

**Source**: main CI QA run, 10 November 2026.

**Evidence**: `test_many_appends_each_run_are_judged_quickly`
(`tests/unit/handlers/pre_tool_use/test_subagent_full_qa_blocker.py`, marked `perf_sweep`) times 2000
append-then-run statements with `time.perf_counter()` and compares to `scaled_cpu_seconds(1.5)`. It
measures wall time. The ceiling is already scaled by host load average and a tracing factor
(`tests/load_scaling.py`), but a load spike inside the run can still exceed it. It passed on the next
run; no code changed.

**Status**: ⬜ Open, low priority. Measure with `time.process_time()` or take the best of three runs, so
load on the runner cannot fail an algorithmic-complexity check. Do not simply raise the ceiling: the test
exists to catch quadratic behaviour.

### N618 — `test_a_steady_state_revalidation_logs_nothing` fails in a loaded multi-worker run and passes alone

**Source**: Plan 00599 merge QA, 11 November 2026.

**Evidence**: `tests/unit/docs_qa/test_corpus.py::TestRevalidateCorpus::test_a_steady_state_revalidation_logs_nothing`
failed in the `changed` tier run (6023 passed, 1 failed) and again in the agent's run, then passed when
the file ran alone (126 passed). Something else running at the same time writes to the log it asserts is
empty.

**Status**: ✅ Fixed. Class: `host-state-dependent-test`. `caplog` hangs its handler on the ROOT logger, so it collects every record any logger in the process emits (a daemon thread, a worker, a neighbouring test), and an assertion that the whole capture is empty passes alone and fails under load. Defence: the semgrep rule `caplog-unscoped-emptiness` (`scripts/qa/semgrep-tests/`), run by `run_semgrep_check.sh` over the test files, which fails on `assert caplog.records == []`, `assert not caplog.records`, `len(caplog.records) == 0` and the `.text` and `.messages` spellings; red on the original instance before the fix. Fix: `tests/logger_records.py::records_from` filters the capture to the logger under test, and all 10 instances across 9 test files (the count the rule found) assert through it.

### N619 — `jsonschema>=4.0` is too loose for `core/state_schemas.py`, which imports `referencing`

**Source**: Plan 00601 merge review, 11 November 2026.

**Evidence**: `pyproject.toml` requires `jsonschema>=4.0`, but the new `core/state_schemas.py` imports the
`referencing` package (lazily, inside `schema_registry()` at line 68), which jsonschema depends on only from
4.18. Only registry-based schema validation, which today only tests call, would fail on an older
jsonschema; the `session-state` command itself does not import it.

**Status**: ✅ Fixed. Class: `transitive-import-with-loose-floor`. A package the code imports but does not declare is held at whatever version another dependency happens to allow, so the declared floor under-promises what the code needs. Defence: `deptry` no longer ignores DEP003 (transitive imports) in `pyproject.toml`, so the dependency gate fails on it; red on the originating import before the fix. It found 2 instances, `referencing` and `pydantic_core`. Fix: `jsonschema>=4.18` (the first release that depends on `referencing`), `referencing>=0.28.4` and `pydantic-core>=2.14` declared directly, with `uv.lock` regenerated in the same change.

### N620 — R-LONG-RUNNING-NO-TIMEOUT advises on ordinary `git` commands

**Source**: the first session with the Plan 00602 guard live, 11 November 2026.

**Evidence**: `git pull`, `git merge`, `git mv ... && git commit` and `git push` each drew "R-LONG-RUNNING-NO-TIMEOUT: no timeout on git" as an advisory. These are normally quick, and the owner asked for a timeout or a background run only for commands that may exceed about 30 seconds. A hint on every git call trains the reader to skip it, including the real deny.

**Status**: ✅ Fixed. `git` local verbs were already fast in the classifier; the noise that remained came from `mkplan.bash` and `pingbus`, now on `DEFAULT_FAST_PROGRAMS`. Network git verbs (`clone`, `fetch`, `pull`, `push`) and unknown programs still advise, and the deny rules are untouched. Corpus tests cover both sides; the option is documented in `docs/guides/HANDLER_REFERENCE.md`; release note 060.

### N621 — a park writes four `git config` keys with no retry, so one stale or contended `config.lock` fails it

**Source**: three parallel sub-agents finishing at once, 11 November 2026, host load 40 to 80.

**Evidence**: `/workspace/.git/config.lock` was an empty file dated 18:42:03 with no git process running; one sub-agent's `branch-park --no-commit --no-push` could not write its record and its branch drew the "abandoned at stop" line. I removed the lock by hand. What created it is NOT established: no log line names it. What the code shows (`core/branch_park.py`, `write_park_record`): four separate `git config` calls, each failing at once if the lock is held, with no retry and no stale-lock handling, and parks from parallel agents share one config file.

**Status**: ✅ Fixed. Class: a multi-step write to a shared single-writer file that fails on first contention instead of waiting. Git has no multi-key write in one invocation, so each key now goes through `utils/git_config_write.run_git_config_write`: it retries only on "could not lock config file" for a load-scaled wait (`Timeout.GIT_CONFIG_LOCK_*`), then raises `GitConfigLockError` naming the lock path, adding a stale note (with the `rm` command, never run) when the lock is over a minute old and no git process runs. Used by `write_park_record`, `clear_park_record` and `GitRepo.write_config` (the plan counter; `mkplan.bash` already retried). Defence: `tests/unit/utils/test_git_config_write.py`. Release note 064. The remaining writer is N624.

### N609 — a dangling legacy `untracked/venv` symlink survives install and upgrade

**Source**: Plan 00594 release housekeeping (10 November 2026).

**Evidence**: `untracked/venv` was a symlink to a venv directory that no longer existed. The install
script removes the pre-v3.7.0 `untracked/venv` only when `[ -d "$LEGACY_VENV" ]`, and `-d` is false for a
dangling link, so the link stayed for months and the session-start venv report did not name it
(`paths.py:3190-3192` skips any candidate that is not a directory, so the report has the same blind spot).

**Status**: ⬜ Open. Test `-L` as well as `-d` at all three sites (`install_version.sh:404`,
`upgrade_version.sh:1011` and `:1384`) and make the venv report name a dangling `venv*` link, with a test
that builds a dangling link and expects it removed.

### N610 — a version-only bump marks the venv "not built for this source" until `repair` runs

**Source**: Plan 00594 release Step 12.1 (10 November 2026).

**Evidence**: after the release bump, `restart` and `status` both warned that the venv was built for a
different `lock_hash`, because `pyproject.toml` and `uv.lock` carry the project's own version. No
dependency had changed. The release procedure has no step that runs `repair` before the acceptance gate,
so each release meets the warning and has to work out the fix.

**Status**: ⬜ Open. Either exclude the project's own version line from the lock hash, or add the
`repair` step to RELEASING.md Step 12.1.

### N621 — WorktreeRemove removes a worktree on a fixed 30 s budget inside a fixed event budget

**Source**: the `worktree add` timeout under load (host load average near 70), found by the class sweep
for a fixed wall-clock budget on a load-scaled subprocess.

**Evidence**: `worktree_remove_handler._remove` passes `clock.timeout(Timeout.GIT_WORKTREE, ...)` to
`worktree remove`. The clock caps it at the time left of `EVENT_HANDLER_BUDGET[WORKTREE_REMOVE]` (60 s),
which `init.sh` mirrors as a 70 s client wait, so scaling the call alone would change nothing. A removal
killed at 30 s leaves a half-deleted `prunable` worktree, the N464 shape. `check_fixed_worktree_budget.py`
lists the function in its allowlist against this entry.

**Status**: ✅ Fixed. Class: a hard failure gated on a fixed wall-clock budget for a git call whose duration follows host load, inside an event whose total budget is pinned (same class as N623). `worktree remove` now runs on `scaled_timeout(Timeout.GIT_WORKTREE, Timeout.GIT_WORKTREE_REMOVE_EVENT_MAX)` (30 s base, 120 s ceiling) and the handler's other git calls (worktree list, containment, creator record, merge probe, prune) on `load_scaling.branch_metadata_timeout()`. `EVENT_HANDLER_BUDGET[WORKTREE_REMOVE]` is re-derived as the removal ceiling plus `GIT_WORKTREE_REMOVE_METADATA_CALLS` metadata ceilings (60 s to 170 s, `init.sh` client wait 70 s to 180 s), and the `check_fixed_worktree_budget.py` allowlist row is deleted. Defence: `tests/unit/handlers/worktree_remove/test_worktree_remove_load_scaling.py` (the removal and metadata calls are scaled under a saturated host, and the budget arithmetic is pinned) and the detector itself, which now passes with an empty allowlist. Release note 087.

### N622 — git calls that gate a hard failure on a fixed budget that scales with host load

**Source**: the same sweep (10 November 2026 timeout under load).

**Evidence**: each of these treats a timeout as a failure with no retry, on a budget that does not follow
load. `core/claude_md_injector.py` commits on `Timeout.GIT_COMMIT` (30 s; killing git mid-commit is how
`index.lock` is orphaned); `core/branch_park.py` and `core/branch_keep.py` fetch and push on
`GIT_FETCH_SESSION` (30 s); `daemon/branch_safety.py` runs the recovery bundle on `GIT_BUNDLE_CREATE` (300 s)
and the proof walks on `GIT_BRANCH_SAFETY` (120 s), both of which scale with repository size; the protected
file index build uses `INDEX_BUILD_GIT` (120 s). The detector covers only `worktree add` and `remove`, so
none of these is flagged.

**Status**: ✅ Fixed. Class: a hard failure gated on a fixed wall-clock budget for a git call whose duration follows host load or repository size, with no retry (same class as N621 and N623). Each site now runs on `scaled_timeout(<base>, <ceiling>)` with a ceiling its caller can afford, none of them inside a pinned event budget: the auto-commit `add` and `commit` (`GIT_COMMIT` to `GIT_COMMIT_MAX` 120 s), the park and keep fetches and pushes and the `branch-sweep` lease push (`GIT_FETCH_SESSION` to `GIT_FETCH_SESSION_MAX` 120 s), the branch-safety object walks (`_git` and `cherry_unique_shas` default to `GIT_BRANCH_SAFETY` scaled to `GIT_BRANCH_SAFETY_MAX` 480 s; an explicit `timeout=` is still honoured), and the protected-file index build (`INDEX_BUILD_GIT` to `INDEX_BUILD_GIT_MAX` 480 s). The entry's `GIT_BUNDLE_CREATE` recovery-bundle call does not exist in the tree, so there was nothing to wrap. The detector now also checks every `commit`, `fetch` and `push` runner call (per call, not per function); two reviewed exceptions are allowlisted with their reason, the status-line background fetch (a failure only leaves counts stale) and `plan_numbering.remote_highest_plan_number` (a failed fetch reports the remote unchecked, and its budget is pinned to `mkplan.bash`). Defence: `tests/unit/core/test_hard_failure_calls_load_scaling.py` (each call is scaled to its ceiling under a saturated host, keeps its base on an idle one) and the widened `scripts/qa/check_fixed_worktree_budget.py`. Release note 087.

**Seen once, not reproduced (CI run 43838243803, tip a562a47a9)**: seven playbook probes expected allow and got an `R-PLAN-QA-COMMIT` deny: #38, #140, #326, #349, #350, #356, #357. The branch then carried a Plan README with 31 completed rows against a window of 30 (the plan-index test failed in the same run); main already held the fix, and the re-run on the merged tip `c9b1f0291` (run 43843588719) passed all seven. The link between the over-long index and the probes was never shown, because the probes skip locally without a live daemon. If any of these seven goes red again, match it against this entry before treating it as new.

### N623 — the branch-cap and creator-record calls around WorktreeCreate stay on the 5 s default

**Source**: the same sweep.

**Evidence**: `creation_verdict` (branch cap) and `write_creator` run on `GIT_CONTEXT` and
`GIT_WORKTREE_CLEANUP` (5 s). A timeout there is read as a failed judgement before the add is reached, and
the budgets are pinned in `EVENT_HANDLER_BUDGET`. They are read-mostly metadata calls, so the exposure is
smaller than the add's, but at a load average near 70 they time out too.

**Status**: ✅ Fixed. Class: a hard failure gated on a fixed wall-clock budget for a git call whose duration follows host load, inside an event whose total budget is pinned (same class as N622). The branch-cap verdict's `for-each-ref`, `--merged` listing and `worktree list` now run on `load_scaling.branch_metadata_timeout()` (the `GIT_CONTEXT` base scaled by load, ceiling `Timeout.GIT_BRANCH_METADATA_MAX`), and `EVENT_HANDLER_BUDGET[WORKTREE_CREATE]` is re-derived from the new ceilings (440 s to 500 s, `init.sh` client wait 450 s to 510 s). Defence: `tests/unit/core/test_worktree_create_metadata_load_scaling.py` (each call is scaled to the ceiling under a saturated host) and the arithmetic pin in `tests/unit/constants/test_event_budgets.py`. Release note 066.

### N624 — `branch_records.write_creator` writes three config keys with no wait for `config.lock`

**Source**: the N621 sweep of `git config` writers.

**Evidence**: `core/branch_records._set` runs `git config` once per key and reports a held `config.lock` as a logged False, so a creator record is silently lost under contention. It was left out of the N621 fix because it runs inside the WorktreeCreate event, whose budget is pinned in `EVENT_HANDLER_BUDGET` (`GIT_BRANCH_RECORD_CALLS` x `GIT_WORKTREE_CLEANUP`); a lock wait of up to `GIT_CONFIG_LOCK_WAIT_MAX` per key would need that budget, the event tables and `init.sh` re-derived.

**Status**: ✅ Fixed. Class: a multi-step write to a shared single-writer file that fails on first contention instead of waiting (same class as N621). `branch_records._set` now goes through `run_git_config_write`, which gained a `timeout` argument. A creator-record key waits for the lock from the `GIT_CONFIG_LOCK_WAIT` base up to `Timeout.GIT_CREATOR_LOCK_WAIT_MAX` (10 s), and a lock held past that is a logged False, never a raise. The event budget carries `GIT_BRANCH_RECORD_CALLS x (GIT_CREATOR_LOCK_WAIT_MAX + GIT_BRANCH_METADATA_MAX)`. The sibling touch-record writes (`record_touch`, guard path) wait a fixed `GIT_TOUCH_LOCK_WAIT` of 2 s so they stay inside the 20 s chain deadline. Defence: `tests/unit/core/test_worktree_create_metadata_load_scaling.py` (held lock waited out, lock held past the wait is False) and the budget pin in `tests/unit/constants/test_event_budgets.py`. Release note 066.

### N625 — `relay/build.sh` aborts the CI relay build when the redundant `strip` fails on the musl binary

**Source**: CI run 43835672595 attempt 1, the py3.11 integration-slow leg of the Plan 00609 follow-up branch (diagnosis in `Completed/00609-tracked-hook-wrappers-machine-independent/subagent-reports/261116-py311-integration-slow-red.md`).

**Evidence**: the leg ended about 40 s after it started with no test run. The step that builds the relay (`rustup target add x86_64-unknown-linux-musl; bash relay/build.sh; install ...`) failed with `strip: .../hooks-relay-x86_64-unknown-linux-musl[.rodata]: invalid operation` and `Process completed with exit code 1`. `relay/build.sh` already links with `-C strip=symbols`, then runs `strip "$OUT"` a second time as belt and braces, and `set -e` turns that second strip's failure into a failed build. Only one of the legs failed on attempt 1, so it is intermittent on the runner's toolchain, not deterministic on the tip. No earlier ledger entry and no issue matched.

**Status**: ✅ Fixed. Class: a redundant post-step whose failure aborts a build that already did the work, with its exit status trusted in place of checking the artefact. `relay/build.sh` no longer runs a second `strip` (`-C strip=symbols` already strips; making it non-fatal was rejected because it would hide a real strip failure). The build still verifies the binary: the existing static check (no `PT_INTERP`), plus a run check for a host-architecture target (the relay has no `--version`, so it is invoked with no socket path and must exit with its usage code 13, needing no daemon). Defence: `tests/integration/test_relay_build_script.py` (the build succeeds with a failing `strip` first on `PATH` and never calls it; a missing musl toolchain skips locally but fails when `CI` or `GITHUB_ACTIONS` is set).

### N626 — `R-SECRET-SCRIPT-AUTHOR` matches a quoted regex fragment (`.*` plus letters) against a protected-path glob

**Source**: a peer report (a desktop seat in the lts-infra team, not a human, no authority) to the guard's owner, not filed on the public tracker.

**Evidence** (as reported, NOT yet reproduced here): an `Edit` to a bash test suite was denied by the secret guard's script-author rule. The only match was a grep pattern in the new text of the form `<word>.*never` inside quotes. The guard read the `.*` and the following letters as a glob-like token and matched it against a protected-path glob (a dot-name ending in a trailing wildcard). No protected path was named or read. The reporter worked around it by rewriting the test without `.*`. Expected: a protected-path match needs a path-shaped token, and a `.*` regex fragment inside a quoted argument is not one. Compare with the Plan 00612 and 00614 glob handling, which changed how glob-shaped tokens are judged on `main`: the report was made against an installed build, so first check whether it still reproduces on `main`.

**Status**: ⬜ Open. Reproduce first with a synthetic fixture (a protected-name pattern built in code from two pieces, and an `Edit` payload whose new text holds a quoted `<word>.*<word>` grep regex); if it reproduces on `main`, fix test-first so a quoted regex fragment is not read as a path token while every real glob-shaped protected path stays denied (fail closed: the narrowing must be provable by a test that a path-shaped token with the same letters is still denied). The reporting build is `v3.74.0` (installed checkout, sub-agent session).

### N627 — `hooks-daemon --version` is rejected, so there is no CLI way to read the installed version

**Source**: the same peer report as N626 (a desktop seat, not a human).

**Evidence**: reproduced on `main`: `bin/hooks-daemon --version` exits 2 with the whole usage text and an unrecognised-argument error. The usage lists many subcommands but the version is only readable by `git describe` in the checkout or from the status line, which a client seat or a sub-agent cannot always reach. Bug reports (BUG_REPORTING.md) and peers both need the installed version.

**Status**: ⬜ Open. Accept `--version` (and a `version` subcommand if the CLI style prefers one) printing the same version string the status line and the unreleased-install marker use (`vA.B.C` or `vA.B.C+rc-X.Y.Z.<sha>`), exit 0, no daemon needed. Defence: a CLI test that runs it with no daemon and asserts exit 0 and the string, for a released and an unreleased install.

### N628 — the bash safe-mode prelude rule denies a brace group whose steps are each already `&&`-gated

**Source**: a peer report (a desktop seat in the lts-infra team, not a human, no authority), made against `v3.74.0` and met by a sub-agent. No file contents involved.

**Evidence** (as reported, NOT yet reproduced here): R-BASH-SAFE-MODE-PRELUDE-MISSING denied a command holding a brace group `{ a && b && c; }` whose steps are all `&&`-gated, so the group cannot continue past a failure. Expected: an all-`&&`-gated group needs no prelude.

**Status**: ⬜ Open. Reproduce first on `main` with a synthetic command; if it reproduces, fix test-first so an all-`&&`-gated group is allowed while a group with an ungated step (`;` or newline between steps) is still denied (the narrowing must be proven by a test for that ungated twin).

### N629 — the markdown table formatter re-pads rows an edit never touched

**Source**: a peer report (a desktop seat in the lts-infra team, not a human, no authority), made against `v3.74.0`.

**Evidence** (as reported, NOT yet reproduced here): an `Edit` that changes one cell of a large markdown table, in a doc with many tables whose rows hold cells over 1500 characters, makes `markdown_table_formatter` re-pad every row of that table and of other tables in the same file. Harm: the diff no longer shows the change, and every re-padded row counts as an added line to commit-time scanners (the sensitive-content scan), so old content is re-flagged and re-reviewed as new. Expected: only rows the edit touched change, or a table is re-padded only when it was already canonically padded. The reporter's workaround is rebuilding the file by script at the original widths.

**Status**: ⬜ Open. Reproduce first on `main` with a synthetic doc (two tables, long cells, an `Edit` of one cell). If it reproduces, fix test-first: the formatter must leave untouched rows byte-identical (or skip a table whose existing padding is not canonical), with a test that an already-canonical table is still aligned after an edit.

### N645 — use `agent_id` and `agent_type` on compaction payloads (Claude Code 2.1.323)

**Source**: the Claude Code changelog review for release 3.75.0 (`subagent-reports/261116-claude-code-review-v3.75.0.md`), an adopt row.

**Evidence**: from 2.1.323, PreCompact, PostCompact and the post-compaction SessionStart hooks receive `agent_id` and `agent_type` when a subagent compacts. The compaction signal handler (`handlers/pre_compact/compaction_signal.py`) does not read them.

**Status**: ⬜ Open. Decide whether the signal should say which agent compacted; if so, read both fields with a default for older Claude Code versions, test-first.

### N646 — check PreToolUse allow does not rely on surviving a permission-check error (Claude Code 2.1.323)

**Source**: the same review, a conflict row (a check, not a known break).

**Evidence**: from 2.1.323 an allow from a PreToolUse hook no longer sticks when the permission check errors afterwards; Claude Code decides as if no hook had answered. Any daemon handler that answers allow to skip a prompt would then prompt again.

**Status**: ⬜ Open. List the PreToolUse handlers that return allow, and confirm none depends on the allow surviving. The review found none on the PreToolUse side.

### N647 — check the PermissionRequest auto-approve handler never rewrites tool input (Claude Code 2.1.323)

**Source**: the same review, a conflict row (a check, not a known break).

**Evidence**: from 2.1.323 a rewritten PermissionRequest input is re-asked or refused when the check fails afterwards. The overlap is `handlers/permission_request/auto_approve_reads.py`.

**Status**: ⬜ Open. Confirm the handler returns decisions only and never an updated input; add a test that pins it.

### N648 — check WorktreeCreate prints a real path, not one through a project symlink (Claude Code 2.1.325)

**Source**: the same review, a conflict row (a check, not a known break).

**Evidence**: from 2.1.325 EnterWorktree refuses a worktree path that goes through a symlink. The overlap is `handlers/worktree_create/worktree_create_handler.py`.

**Status**: ⬜ Open. Confirm the printed path is the resolved real path, with a test whose project directory is reached through a link.

### N630 — playbook test #379 (guard config drift) drives `echo "test"`, which cannot show its notice

**Source**: Plan 00618 Phase 2 (the release 3.75.0 acceptance run), recorded by the Phase 2 sub-agent.

**Evidence**: the generated acceptance playbook's Test 379, "guard config drift - reports an uncommitted guard weakening", is typed as an observable context test whose command is `echo "test"` and whose expected pattern is `GUARD CONFIG DRIFT|uncommitted`. The drift report is a session-start notice computed from the working-tree config against the committed one; a Bash `echo` neither starts a session nor changes the config, so the pattern can never appear and the test can only fail or be waved through by hand.

**Status**: ⬜ Open. Fix the handler's acceptance-test definition: either declare it a session-start test with a setup step that writes a synthetic weakening into a scratch config, or mark it as not drivable by a tool call (prose a human runs), so the playbook stops carrying a test that cannot pass.

### N631 — the Plan 00609 proof script hard-codes `REPO = Path("/workspace")`

**Source**: Plan 00618 Phase 2, recorded by the Phase 2 sub-agent (the script was reformatted in Plan 00618 Task 2.3 after it failed the release gate's `format` check).

**Evidence**: `CLAUDE/Plan/Completed/00609-tracked-hook-wrappers-machine-independent/subagent-reports/prove-two-root-two-host.py` sets `REPO = Path("/workspace")`, so it proves the main checkout whatever checkout runs it: from a worktree it silently tests main's code, and on a host whose checkout lives elsewhere it fails. The same literal is in the archived Plan 00243 prototype, which is historical and not run.

**Status**: ⬜ Open. Derive the repository root from the script's own location (or `git rev-parse --show-toplevel`), so the proof runs against the checkout that holds it.

### N632 — a `lint_on_edit` timeout above about 15 s is cut by the 20 s PostToolUse chain deadline

**Source**: Plan 00618 Phase 2 (Task 2.5), by reading `constants/timeout.py` and `config/models.py` `deadline_for`.

**Evidence**: PostToolUse has no `EVENT_CHAIN_DEADLINE` entry, so it gets `CHAIN_DEADLINE_DEFAULT` (20 s). `lint_on_edit` defaults to 15 s and documents `options.timeouts` values such as `PHP: 30`, which the chain deadline cuts first, replying "skipped" rather than the handler's own lint-timeout notice. The same constraint is why the lint budget could not be load-scaled for the playbook harness's Kotlin probe.

**Status**: ⬜ Open (owner decision recorded in Plan 00618). Fix with the three-layer event budget the Worktree events use (PostToolUse handler budget, chain deadline, client wait, the `init.sh` mirror and the registered hook timeout), then load-scale the lint base under the new ceiling.

### N633 — `test_relay_binary_checker.py` fails 9 tests under `--cov` and passes without it

**Source**: Plan 00618 Phase 2 sub-agent, seen while running targeted tests. Not investigated.

**Status**: ⬜ Open. Reproduce with and without `--cov` on `main`; find which test depends on import or timing state that coverage changes.

### N634 — the search guards do not read a search inside a `{ ...; }` brace group

**Source**: Plan 00618 S-1 second independent review (finding F4), recorded by the S-1b fix sub-agent. Predates the S-1 fix and does not depend on `-C`.

**Evidence**: in a synthetic project with a protected file under `deep/`, `{ git -C deep grep --no-index -e .; }` and `{ grep -r . deep; }` are ALLOWED by `secret_file_guard`, while the bare `grep -r . deep` is DENIED. The brace group's words reach the reader with `{` as the command word, so no search is recognised.

**Status**: ⬜ Open. Peel a leading `{` (and the closing `}` segment) before the command word is read, in `recursive_search._command_words` and its callers.

### N635 — the search guards do not read a search inside an `if ... then ... fi` body

**Source**: Plan 00618 S-1 second independent review (F4), recorded by the S-1b fix sub-agent. Predates the S-1 fix.

**Evidence**: `if true; then git -C deep grep --no-index -e .; fi` (and the plain `grep -r . deep` form) is ALLOWED by `secret_file_guard`; the `then` keyword is read as the command word.

**Status**: ⬜ Open. Treat the compound-command keywords (`if`, `then`, `elif`, `else`, `do`, `while`, `until`) as words to peel before the command word.

### N636 — the search guards do not read a search run through `exec`

**Source**: Plan 00618 S-1 second independent review (F4), recorded by the S-1b fix sub-agent. Predates the S-1 fix.

**Evidence**: `exec git -C deep grep --no-index -e .` (and `exec grep -r . deep`) is ALLOWED by `secret_file_guard`; `exec` is not one of the peeled command wrappers.

**Status**: ⬜ Open. Add `exec` (with its `-a NAME`, `-c`, `-l` options) to the wrappers `peel_command_wrappers` removes.

### N637 — the search guards do not read a search run through the `time` keyword

**Source**: Plan 00618 S-1 second independent review (F4), recorded by the S-1b fix sub-agent. Predates the S-1 fix.

**Evidence**: `time git -C deep grep --no-index -e .` (and `time grep -r . deep`) is ALLOWED by `secret_file_guard`; `time` (and `time -p`) is not peeled.

**Status**: ⬜ Open. Peel the `time` keyword and `/usr/bin/time` with its options.

### N638 — the search guards do not read a search inside `bash -lc '...'`

**Source**: Plan 00618 S-1 second independent review (F4), recorded by the S-1b fix sub-agent. Predates the S-1 fix.

**Evidence**: `bash -lc 'git -C deep grep --no-index -e .'` (and `bash -lc 'grep -r . deep'`) is ALLOWED by `secret_file_guard`, while `bash -c '...'` is DENIED: the reader looks for a separate `-c` word, and a clustered flag (`-lc`, `-ec`, `-xc`) does not match.

**Status**: ⬜ Open. Recognise any short-option cluster that contains `c` as the shell's command flag.

### N639 — the search guards place a search under `sudo -D <dir>` from the payload cwd

**Source**: Plan 00618 S-1 second independent review (F4), recorded by the S-1b fix sub-agent. Predates the S-1 fix.

**Evidence**: from a sub-directory with no protected file, `sudo -D <project root> git -C deep grep --no-index -e .` (and `sudo -D <root> grep -r . deep`) is ALLOWED by `secret_file_guard`. `sudo -D`/`--chdir` changes the directory the command runs in, as `cd` does, but the wrapper is peeled without moving the cwd.

**Status**: ⬜ Open. Treat `sudo -D`/`--chdir` (and `env -C`/`--chdir`) as a directory change when peeling the wrapper; fail closed when the value cannot be placed.

### N640 — a `core.worktree` set through `GIT_CONFIG_PARAMETERS` or `GIT_CONFIG_COUNT/KEY/VALUE` is not recognised

**Source**: Plan 00618 S-1 second independent review (F3), recorded by the S-1b fix sub-agent.

**Evidence**: `GIT_CONFIG_PARAMETERS="'core.worktree'='..'" git -C <root>/sub grep -e r` and `GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.worktree GIT_CONFIG_VALUE_0=.. git -C <root>/sub grep -e r` are ALLOWED by both `secret_file_guard` and `flaggable_content_channel_guard`; the same `core.worktree` given as `-c core.worktree=..` is DENIED by both. They deny with `-C .` only because that searches the project root. The review's real-git runs read nothing in the combinations tested, but those were not exhaustive.

**Status**: ⬜ Open. Add `GIT_CONFIG_PARAMETERS`, `GIT_CONFIG_COUNT` and `GIT_CONFIG_KEY_*` to the relocating variables (`git_repo.RELOCATING_VARIABLES`), or read their keys and fail closed on `core.worktree`.

### N641 — the secret guard does not follow a `cd` inside a `( ... )` subshell

**Source**: Plan 00618 S-1 second independent review (F4), recorded by the S-1b fix sub-agent. The flaggable guard was fixed for this shape in the S-1b fix; the secret guard was not.

**Evidence**: `( cd sub; git -C ../deep grep --no-index -e . )` is ALLOWED by `secret_file_guard`, while `cd sub && git -C ../deep grep --no-index -e .` is DENIED. The first segment's command word is `(`, so the `cd` is not tracked, and the trailing `)` is read as a pathspec.

**Status**: ⬜ Open. In `recursive_search._reads`, peel a leading `(`/`{` before testing for `cd`/`pushd` (the flaggable guard's `shell_directory_after` does this) and drop a trailing unquoted `)` word.

### N642 — the flaggable guard skips a relocating environment variable when `-C` is also given

**Source**: Plan 00618 S-1 second independent review (F3), recorded by the S-1b fix sub-agent.

**Evidence**: `GIT_WORK_TREE=flagdir git -C sub grep -e r` (also `sudo GIT_WORK_TREE=...`, `env -i GIT_WORK_TREE=...`, `export GIT_WORK_TREE=...;`) is ALLOWED by `flaggable_content_channel_guard`; it was an advisory allow before the S-1 fix, and the same command without `-C` is DENIED. The review's real-git runs read nothing in the cases tested (git limits `git grep` to the `-C` prefix), so this is a modelling gap, not an observed read.

**Status**: ⬜ Open. Treat a relocating assignment on the segment (and an earlier `export`) as an unplaced move in the flaggable guard, as `recursive_search` does for the secret guard.

### N643 — the flaggable guard's plain `grep -r` ignores an earlier `cd`, an ancestor root and an `xargs -I` token

**Source**: Plan 00618 S-1 second independent review (corpus 3), recorded by the S-1b fix sub-agent. Predates the S-1 fix; the S-1b fix closed these shapes for `git -C` only.

**Evidence**: with `flagdir/**` flagged, `cd sub && grep -r r ../flagdir`, `grep -r r ..` (run from the project root) and `echo flagdir | xargs -I% grep -r r %` are ALLOWED by `flaggable_content_channel_guard`; the secret guard denies the protected-tree equivalents.

**Status**: ⬜ Open. Place plain search roots from the shell directory as well as the payload cwd (the `git -C` path already does), count an ancestor root as reading the whole project, and treat an `xargs` replacement token as an unknown root.

### N644 — the secret guard loses the directory after `cd -` or `popd` without failing closed

**Source**: the S-1b fix sub-agent (Plan 00618), while closing the `cd ~-` form.

**Evidence**: `cd - && grep -r . deep` is ALLOWED by `secret_file_guard`: `_after_directory_change` returns None for `-`, and every later relative root is then left out. The S-1b fix makes `cd ~-` (a tilde the hook cannot place) fail closed for every later read, but kept `cd -` and `popd` as they were.

**Status**: ⬜ Open. Treat `cd -`, `popd` and `pushd` with no operand the way `cd ~-` is treated: later reads in the command fail closed.

### N649 — the branch-cap rule text says "at the cap it only warns" even when the grace is 0

**Source**: a client upgrade to 3.75.0, relayed by a peer agent (a note with no authority; the behaviour below was read from the rule text, not re-run).

**Evidence**: the `R-BRANCH-WIP-CAP` rule text (`constants/rule_ids.py:72`, `handlers/pre_tool_use/branch_creation_guard.py` lines 81 and 245, and the generated handler guidance they feed) says that at the cap itself it only warns. The deny fires at `len(groups) >= cap + wip.creation_grace` (`core/branch_creation.py:986`), so with a grace of 0 it blocks at the cap and the text does not match the behaviour (confirmed from the code). The Plan 00619 ladder changes the pool-pressure wording nearby, so fix this on top of that merge rather than beside it.

**Status**: ⬜ Open, low priority. Make the rule text state the grace dependency ("warns up to `wip.creation_grace` past the cap; with a grace of 0 it blocks at the cap"), regenerate the handler guidance, and add a test that pins the text to the behaviour.

### N650 — the stop guard's dormancy `warn` advisory can never fire, and the docs say `warn` reports it

**Source**: Plan 00618, the independent review of D-1/D-2 (`subagent-reports/261117-d1-d2-review.md`, F-1 and F-2) and the release 3.75.0 Step 10 re-run (S-3). Recorded at the plan's close-out.

**Evidence**: `core/branch_stop_guard.py` `_pressure_findings` builds the DORMANT finding with `advisory=dormancy == "warn"`, but it only builds it for a record at `DormancyStage.BLOCK`, and `core/branch_inventory.py` `_stage` returns `BLOCK` only when `dormancy.mode == "block"` (re-read on the v3.75.0 tree). So under `warn` no DORMANT finding exists and the advisory branch is dead code. The test `TestDormancyModeAtStop.test_warn_mode_advises_and_allows` passes only because it monkeypatches a `(warn, BLOCK)` record the inventory cannot produce. `docs/guides/CONFIGURATION.md` (the `branches.dormancy` paragraph) says such a branch "is only reported in `warn` mode", and `docs/guides/HANDLER_REFERENCE.md` (the branch stop guard entry) says `warn` "reports it"; the only report is the existing rate-limited noisy-stage line, not a stop finding. Behaviour matches the previous release, so nothing is loosened.

**Status**: ⬜ Open, low priority. Either remove the dead branch and the impossible-state test, or replace that test with one driven by a real inventory asserting no DORMANT line under `warn`; reword both docs to point at the noisy-stage line.

### N651 — stop guard pool-mode test gaps, and its over-cap count ignores `creation_grace`

**Source**: Plan 00618, the D-1/D-2 review's test-gap section and the D-1/D-2 fix report's "Where this could loosen" section (`subagent-reports/261117-d1-d2-review.md`, `261117-d1-d2.md`). Recorded at the plan's close-out.

**Evidence**: `tests/unit/core/test_branch_stop_gate_pool_modes.py` pins only two same-tip cases (two names on one pushed tip count once; distinct tips over the cap still deny). Not pinned: a same-tip pair over the raw cap still denies when the shared tip is on no remote, or when one touched name's worktree is dirty (the obvious regression risk of D-2); mixed modes (`wip: warn` with `dormancy: block`, or `wip: block` with `stop_guard.mode: warn`). Two behaviour notes from the fix report: the `warn` advisory repeats on every stop with no throttle, and the stop guard denies at `open > cap` while the creation guard denies only at `cap + wip.creation_grace`, so with a grace above 0 a session can create a branch the stop guard then refuses the stop over.

**Status**: ⬜ Open. Add the missing tests first. Then decide whether the stop guard's over-cap test should follow `creation_grace` (a loosening, so an owner decision) and whether the `warn` advisory needs the noisy line's hourly throttle.

### N652 — stop guard: a mixed stop after the main counter is spent never refuses a newly judged branch, and four fail-open paths predate B-2

**Source**: Plan 00618 Task 1.2 (B-2) fix reports `261116-fix-b2-rework.md` (residual risk) and `261116-fix-b2-counter.md` (known gap). Not re-verified at the close-out.

**Evidence**: once an ordinary own branch has used up the session's stop blocks and stays unresolved, every later stop that also holds a newly judged branch (an own branch in an unlocked harness worktree with no queue record) counts on the spent main counter, so it is allowed and the newly judged branch is recorded as abandoned without drawing on its own capped counter. The previous release never refused that branch at all, so this is not a loosening. The rework report also lists fail-open paths the B-2 fix left unchanged: unreadable touch records, an inventory failure, `judgement.incomplete` being ignored, and an exception in `decide_stop`.

**Status**: ⬜ Open. Decide whether a mixed stop should fall through to the harness counter, and whether each listed fail-open path is intended (a stop guard that cannot judge may be meant to allow); pin whichever is chosen with a test.

### N653 — the secret guard anchors `git -C` for a mention only when `git` is the segment's first word

**Source**: Plan 00618 S-1 fix report (`subagent-reports/261118-s1-fix.md`, "Known limits"). Not re-verified at the close-out.

**Evidence**: `secret_file_matching.effective_cwds` follows `git -C <dir>` only when `git` is the first word, so `sudo git -C d show HEAD:x` is not anchored at `d` (the recursive-search path does peel wrappers). Same report: `git -C <nested-repo> grep x` is judged in the tracked view of this project's index, so a file tracked only in the nested repository is not seen; that matches the `cd <nested-repo> && git grep x` verdict.

**Status**: ⬜ Open. Peel command wrappers before reading `git -C` in `effective_cwds`, with a deny test for the wrapped form; decide whether the nested-repository view needs its own handling.

### N654 — secret guard over-deny residuals in the git search-option code

**Source**: Plan 00618 Tasks 1.3 and 1.4 fix report (`subagent-reports/261116-fix-b3-b5.md`, "Residual, not fixed").

**Evidence**: the list of valueless options allowed as the word before a separate `-S` is hand-written, so a real valueless log option missing from it causes an over-deny; and `secret_file_matching.py` still locates the git word with `names.index("git")` (two call sites on the v3.75.0 tree), which can pick a wrapper argument spelled `git` (`sudo -u git git ...`). Both err toward deny, never allow.

**Status**: ⬜ Open, low priority. Derive the valueless set from git's own option list (or pin it against `git log -h`), and locate the git word through the wrapper peeler instead of `index`.

### N655 — the long-running classifier still treats a compound backgrounded whole as exempt

**Source**: Plan 00618 Phase 2 long-running/config group (`subagent-reports/261117-phase2-lr-config-group.md`, owner notes on N-11 and N-14). The handler ships disabled.

**Evidence**: a compound closed by `done`/`fi`/`)`/`}` and then backgrounded (`until ...; do sleep 5; done &`, `( a; b ) &`) is read as backgrounded whole and stays exempt, as on the previous release; `sleep 300; (echo x) &` is a known miss of that rule. Separately, a bad regex in any long-running policy list still drops every `exempt_patterns` entry (kept deliberately: keeping them would allow what the previous release denied).

**Status**: ⬜ Open, low priority. Judge the statements inside a backgrounded compound that are not themselves the backgrounded job, test-first, before the handler is enabled by default.

### N656 — the remote-delete proof may print a credentialed remote URL from `ls-remote` stderr

**Source**: release 3.75.0 Step 10 code review (`subagent-reports/261116-step10-code-review.md`, "Speculative, not counted"). Not reproduced.

**Evidence**: `core/remote_branch_proof.py` joins `git ls-remote` failure text verbatim into the problem message ("git ls-remote said: ..."). If git does not redact a URL carrying a token, the token reaches the transcript.

**Status**: ⬜ Open. Reproduce with a scratch remote whose URL carries a dummy credential; if it appears, redact the userinfo part of any URL before the text is shown.

### N657 — N-19's test-gap check did not confirm coverage of the `workable_issues` and `cron_hosts` change

**Source**: Plan 00618 Phase 2 defects report (`subagent-reports/261117-phase2-defects.md`, N-19 row).

**Evidence**: `tests/unit/utils/test_workable_issues.py` and `test_cron_hosts.py` exist, but whether they cover the change made in `d696d45cc` was not checked line by line; the review's checklist item was "tests exist for every handler change".

**Status**: ⬜ Open, low priority. Read `d696d45cc`'s diff against the two test files and add a test for any changed branch that no test drives.

### N658 — the secret guard's fail-closed git relocation is broader than needed

**Source**: Plan 00618 S-1 first review (`subagent-reports/261118-s1-review.md`, "Over-block").

**Evidence**: any `git grep` relocated by `--work-tree`, `--git-dir`, `-c core.worktree`, `GIT_DIR` or `GIT_WORK_TREE` denies whenever the project holds any protected file, even when the named tree holds none: `git --work-tree=sub grep -e hello` denies (pinned as a deliberate denial in `test_secret_file_guard_git_relocation.py`), and `git --git-dir=.git grep -e x`, equivalent to the allowed `git grep -e x`, denies too. A quoted literal `git -C "~" grep` is judged like an unquoted `~`. All err toward deny.

**Status**: ⬜ Open, low priority. For a literal `--work-tree=<dir>`, judge only the placed work tree, keeping the fail-closed default for values that cannot be placed; update the deliberate-denial pin in the same change.

### N659 — the playbook harness errors under load were not identified, and its gate was not confirmed on the Task 2.5 fix

**Source**: Plan 00618 Phase 2 defects report (`subagent-reports/261117-phase2-defects.md`, Task 2.5).

**Evidence**: Task 2.5 load-scaled only the playbook generator's subprocess bound (`ce15433cc`, `6d309904b`). The report says the harness errors seen under load were not otherwise identified, and the playbook harness gate was not run on the merged tip because no daemon served that worktree. The lint budget half is N632.

**Status**: ⬜ Open. Run the playbook harness gate on a loaded host against main and record which probes, if any, still time out; fix each test-first.

### N660 — the local patch-equivalent tier passes a branch whose only difference from the default is whitespace

**Source**: Plan 00622 loosening review D1 (`subagent-reports/261118-loosening-review.md`) and the round 2 corpus (`corpus/p622-corpus-compare-r2.txt`).

**Evidence**: a patch-id ignores whitespace, and with no merge base `git cherry` compares against the whole history. `classify_branch` (`delete-branch` and the hook-path cleanup) therefore proves `patch-equivalent` for the corpus shapes `r2-ws-pick-bare` (a pick that the default took reformatted), `r2-orphan-ws-bare` (an orphan whitespace twin) and `r2-ws-pick-writer-park` (the park writer's marker over such a pick, through the park drop from Plan 00617). The branch's blob is not in the default's history in any of them. The decision was the same before and after Plan 00622. The remote proofs refuse all three because they require the net change. Plan 00622 round 2 stopped other empty commits from widening this; the tier itself is unchanged.

**Status**: ⬜ Open, medium priority. Make `patch-equivalent` stand only with the net-change proof (as the remote path does), or refuse it when there is no merge base. Write the tests first, using the three corpus shapes.

### N661 — secret-guard link residuals left by Plan 00614

**Source**: the Plan 00614 review 614c fix round (`../00614-secret-guard-resolves-links-against-hook-cwd/subagent-reports/261118-finish-opus.md`), measured with the review probe over synthetic fixtures. Each shape below is allowed on main, on the round-start tip and on the Plan 00614 tip alike: none is a regression. (Filed on the branch as N650; renumbered on merging main, whose close-out of Plan 00618 took N650 to N659; N660 is taken by Plan 00622.)

**Evidence**:

- A physical `..` through a directory link (`cat dlink/../*`, `head -n1 dlink/../i*`, `cd -P dlink/.. && cat *`, `grep -r x deep/idlink/..`). Paths are normalised lexically, and main's `_physical_root` resolves the search form to a target outside the project, where the index does not reach.
- A glob matching a file link (`cat lin[k]1.txt`): the "wildcard names the link" rule covers directory links only.
- An absolute glob outside the project (`cat /other/checkout/sub/*`).
- `CDPATH` inherited from the environment rather than named in the command.
- Plan 00613 F-BYPS re-review R3 (`/workspace/untracked/agent-reports/00613-F-BYPS-re-review.md`, probe `h4.out`): Plan 00613's F4 fix makes a `link/..` OPERAND root physical, but the cwd walker (`_directory_change` in `recursive_search.py`) still places a physical move lexically. Allowed under both daemon roots, and confirmed in a real bash to land in the main checkout: `cd -P conf/.. && grep -r fixture .`, `cd -P conf && cd .. && grep -r fixture .`, `cd conf && cd -P .. && grep -r fixture .`, `cd -P conf/.. && rg fixture`, `set -P; cd conf/..; grep -r fixture .`. The same shape needs no seeded link (any directory link out of the project), so the coordinator ruled it a generic gap kept here, not a Plan 00613 blocker. Detector: a pin row per daemon root for `cd -P <link>/.. && grep -r x .`; in code, treat `cd -P`/`pushd -P`/`set -P`/`set -o physical` with a link component as the F4 operand is treated.

**Status**: ⬜ Open. Apply the link-out rule to a physical root and honour `cd -P` in the text walker; judge a glob's matches that are file links; decide whether an absolute glob outside the project is in scope.

### N662 — "stopped early, so allowed" routes left in and beside the secret guard after Plan 00614 round 6

**Source**: the Plan 00614 round-6 fix of the independent review (`../00614-secret-guard-resolves-links-against-hook-cwd/subagent-reports/261118-fix-round-6.md`, class sweep). Every allow below is allowed on main and on the round-start tip too: none is a regression. (The quarantine guard's advisory route for a `ResolutionFailedError` was one, and was fixed in the same round.)

**Evidence**:

- A `..`-led relative word after a computed `cd` (`cd $(printf q/sub/a/x); cat ../late`, `cat ../../a/late`) is not resolved from the directories above the scanned link, unlike a deeper word without `..`.
- A chdir hidden more than `_MAX_DIRECTORY_CHANGE_DEPTH` (4) nested `bash -c` bodies deep (`env -C inner cat rel` wrapped 5 or 7 times) is not followed; the walk stops silently.
- A pathless Grep tool call whose hook `cwd` passes through no link is judged as on main (not at all), so from a directory holding a protected file it is allowed where `path=<that dir>` is denied.
- The secret guard's Plan 00483 A1 route still allows with an advisory when the full scan gives up on a command holding no search or glob (a cap, the deadline, an unreadable word or an internal error).
- A hook payload with no `cwd` or a relative one: relative words, globs, searches and a pathless Grep tool call are not placed and are allowed.
- In a project past the link-scan cap, `cd "$D" && make test` and any other computed `cd` before a relative word is denied (accepted over-deny, release note 002); only the `git rev-parse --show-toplevel` idiom is placed without a scan. The unquoted `$( )` form before a recursive search is still denied. The text walker's segment split is not quote-aware, so a quoted body holding an operator (`bash -c 'cd sub && cat f'`) is read loosely as a computed move, and is denied in such a project too.
- Suspected, not probed: `_DirectoryWalk.change` and `_expand` follow a relative or globbed `cd` from the first `LINK_DIRECTORY_CAP + 1` existing directories only (a `[:CAP]` slice with no incomplete signal).

**Status**: ⬜ Open. Resolve a `..`-led word from above the scanned links; make the nested-body depth limit an incomplete signal that denies. Decide (owner) whether the A1 no-search advisory and a missing `cwd` should deny. Consider an off-hot-path link index, built like the protected-file index and denying until built, so a large project's computed `cd` is judged instead of denied; make the text walker's segment split quote-aware.

### N663 — a relative word that fits PATH_MAX only relative to the hook cwd is never resolved, and is allowed

**Source**: Plan 00614 second independent review, defect D-A (`subagent-reports/261118-independent-review-2.md`).

**Evidence**: `_link_targets` places a relative word as `Path(cwd) / token`, and `_realpath_if_resolvable` calls `os.path.lexists` on it, which returns False on ENAMETOOLONG. Bash opens the word relative to its own cwd, so there is a window of `len(project_root) + 1` characters where the kernel resolves the path, the guard cannot place it, and the guard allows. `cat $(plain/../ x 449)flink` allows on the branch and on main; at 448 repeats it denies. No test uses a word near `PATH_MAX`.

**Status**: ✅ Fixed on the Plan 00623 branch (merges with Plan 00614). The placement stat is an `lstat`; ENOENT, ENOTDIR and ELOOP are "no such path", and any other `OSError` raises `ResolutionFailedError` (deny) when the raw word fits PATH_MAX and every component of the placed path fits NAME_MAX. Pinned by `TestPlacementStat` in `test_secret_file_guard_bounded_walks.py`.

### N664 — a recursive search nested 5 or more `bash -c` levels deep is not seen

**Source**: Plan 00614 second independent review, defect D-B (`subagent-reports/261118-independent-review-2.md`).

**Evidence**: the branch denies `grep -r x olink` at nesting depths 3 and 4 and allows it at depths 5 and 6; main allows it at every depth. `cat flink` and `cat olink/i*` deny at every depth from 3 to 6. N662 records the depth limit only for a hidden chdir (`_MAX_DIRECTORY_CHANGE_DEPTH`); the same silent stop on the search side is not recorded.

**Status**: ✅ Fixed on the Plan 00623 branch. Past either depth limit a body that could read (`recursive_search`) or move (`secret_file_matching`) raises `IncompleteScanError`; a harmless body still allows at any depth. Pinned by `TestNestingDepth`.

### N665 — a hand-forged loose commit object makes a branch with content look empty to the delete proofs

**Source**: Plan 00622 third independent loosening review, defect D1 (`CLAUDE/Plan/00622-remote-delete-proof-ignores-empty-and-park-marker-commits/subagent-reports/261118-loosening-review-3.md`).

**Evidence**: git does not re-hash an object on read, so a loose commit object whose body claims the parent's tree, stored under another commit's name, makes a branch with content read as empty to the delete proofs. Threat model: it needs write access to the repository's object store, where an attacker could equally repoint refs, so it adds little.

**Status**: ⬜ Open, low priority (hardening). Hash each commit body against its sha in `_stored_objects_agree`.

### N666 — if `git log` exits 0 but omits the tip line, the local proof paths prove a branch with content at its tip

**Source**: Plan 00622 third independent loosening review, defect D2 (same report as N665); pre-existing.

**Evidence**: the local proof paths read the commit list from `git log`; when it exits 0 but omits the tip line, they treat the tip as proven. No repository state is known that makes git do this.

**Status**: ⬜ Open, low priority (hardening). Require the tip line in the output and fail closed otherwise.

### N667 — past the scan cap, the `cd "$(git rev-parse --show-toplevel)"` idiom is placed by an assumption that persisted git config breaks

**Source**: Plan 00614 second independent review (round-6 tip), defect D-C (Low-Medium; the branch is not merged, so main is unaffected until it is).

**Evidence**: the round-6 branch excuses the top-level idiom from the incomplete-scan deny and places it at the ancestors of the command's directory. It demotes the idiom only when the same command sets `core.worktree`, names a `GIT_` variable, defines a function or alias, or changes `PATH`. Repository config persisted by an EARLIER call (`core.worktree`) makes `git rev-parse --show-toplevel` print a non-ancestor, and `cd "$(git rev-parse --show-toplevel)" && cat late` (also `grep -r` and a glob form) is then allowed past the cap; under the cap the same commands deny. Main allows them too.

**Status**: ✅ Fixed on the Plan 00623 branch. `toplevel_relocated` reads the repository, user and system git config (and their includes) at decision time and demotes the idiom to a plain computed move when any sets a `worktree` key, holds more than 16 included files, cannot be read, or a `GIT_` relocating variable is set for the daemon. With the link index complete the computed judgement finds every link anyway. Pinned by `TestPersistedWorktreeConfig` (cold index). Residual: the SHELL's environment is not visible (N669).

### N668 — a path through `/proc/self/cwd` or `/dev/fd/..` is judged from the daemon's working directory

**Source**: Plan 00614 second independent review, defect D-D (Low, no worse than main).

**Evidence**: `cat /proc/self/cwd/flink`, `cat /proc/self/cwd/olink/i*`, `grep -r x /proc/self/cwd/olink` and `cat /dev/fd/../cwd/flink` are allowed on main and on the branch: the daemon's `/proc/self/cwd` is `/`, while the shell's is the project. `cd /proc/self/cwd && cat flink` denies on the branch.

**Status**: ✅ Fixed on the Plan 00623 branch. `refuse_process_view` raises for adjacent `proc/self`, `proc/thread-self` or `dev/fd` components (`//` and `.` collapsed, `..` not) in Bash words, glob and search roots, and the Read/Grep tool path. Accepted cost: ordinary `cat /proc/self/status`, `ls /dev/fd` and `2>/dev/fd/N` words now deny. Residual: a project link whose TARGET is `/proc/self/cwd` (N669).

### N669 — Plan 00623 residuals: placement trusts the daemon's environment, and the index has its own bounds

**Source**: Plan 00623 build (`CLAUDE/Plan/00623-secret-guard-structural-fail-closed-walks-and-link-index/subagent-reports/261118-build-opus.md`).

**Evidence**:

- A move to `~`, `$HOME` or `$TMPDIR`, and the N667 check, use the DAEMON's values; a shell whose profile sets them differently lands elsewhere. Same class as D-C.
- The link index is verified per call but bounded (200,000 directories, 4,096 re-lists, 2 s): past a bound the computed move denies, so very large or very busy trees still over-deny. Before the first background build finishes, the 512-directory per-call scan is used.
- More than 512 link-holding directories in the index (a pnpm-style tree) still denies a computed move. **Addressed on the branch** (`subagent-reports/261119-many-link-directories.md`): past 512, words are judged by link name (`LinkNames`). Still denied: more than 512 directory links (pnpm's `node_modules/<pkg>` links are directory links, so a pnpm tree usually still denies) or more than 65,536 links.
- A project link whose target is `/proc/self/cwd` is classified by the daemon (its own cwd), not refused as N668 is.
- The quarantine guard's Read-tool route does not call `refuse_process_view`.
- The `~`/`$HOME`/`$TMPDIR` placement trusts the command text: it refuses a quoted or escaped spelling, a second mention of the variable, and any `source`, `.`, `eval`, `declare`, `typeset`, `export`, `local`, `readonly`, `read`, `mapfile`, `readarray`, `unset` or `printf -v` in command position, but an alias or function named `cd` defined in an earlier call is not seen.
- A wildcard word whose placed parent is longer than PATH_MAX (each component short) is now denied as unresolvable rather than read as matching nothing: over-deny for words over 4,096 bytes only.
- `_could_read` (the depth-limit check) follows the same nesting forms as the search walk (`-c` as its own word, `eval`, substitutions); `bash -ec '...'` is not looked into at any depth by either, a gap that predates this plan.

**Status**: ⬜ Open, low priority; recorded for the merge review. The >512 link-holding-directory bullet is addressed on the branch (pending independent review); the rest stay open.

### N670 — Plan 00623 adversarial review leftovers: this repository's link index always overflows, and the flaggable guard lets an expansion limit escape

**Source**: Plan 00623 adversarial review (`CLAUDE/Plan/00623-secret-guard-structural-fail-closed-walks-and-link-index/subagent-reports/261119-adversarial-review.md`).

**Evidence**:

- `build_link_index('/workspace')` overflows the 200,000-directory cap in about 5 s, because the tree holds `.claude/worktrees/*` (about 69,000 directories each) and `untracked/scratch` fixtures. In this repository every computed move followed by a reader is therefore denied. Since the review's F1 and F3 fixes (a placed `~`/`$TMPDIR` move and the top-level idiom now fail closed on a stopped scan), that includes `cd ~/x && cat f` and `cd "$(git rev-parse --show-toplevel)" && cat f`. A candidate fix is to exclude other checkouts and scratch from the index; that needs its own fail-closed argument.
- More than 512 link-holding directories (for example `node_modules/.bin`) still stop `_scan_from_index`. This one repeats N669. **Addressed on the branch**, see N669.
- `flaggable_content_channel_guard` lets `TooManyToEnumerateError` escape `handle` for commands nested 5 or more `bash -c` deep. It does so on main and on the branch alike.
- An unlistable directory anywhere in the project now stops the link scan (fix F2), so it denies every computed move followed by a reader.

**Status**: ⬜ Open; recorded for the Plan 00623 merge. The >512 bullet is addressed on the branch (pending independent review); the 200,000-directory overflow needs an owner decision (scratch size or the cap), and the flaggable escape and the F2 cost are open.

**Update 2026-12-02**: the 200,000-directory overflow bullet is moot unless Plan 00623's re-measurement shows it again: the scratch fixtures behind it were swept on 2026-11-27. The flaggable `TooManyToEnumerateError` escape (M, test-first) and the F2 cost remain open here and are no longer carried by Plan 00623.

### N671 — `issue-report`'s version-currency check reads only the locally installed release notes, so it calls an old install the newest release

**Source**: coordinator peer note, dogfood fault from another seat (not urgent).

**Evidence**: a seat running 3.74.0 was told by `issue-report` that 3.74.0 was the newest release, because the check consults only the locally installed release notes. 3.75.0 had been published, and issues #210 and #211 were then filed for defects already fixed there, as duplicates. The numbering skips N669 and N670, which sit on the unmerged Plan 00623 branch.

**Status**: ⬜ Open, low priority. Ask GitHub for the latest release, and fall back to the local notes with a stated "could not check" line when the network is unavailable, so the report never claims "newest" it did not verify.

### N672 — an Ansible-enforcement guard judged the words inside a quoted message argument as if they were a command

**Source**: coordinator peer note, dogfood report from another seat (not urgent).

**Evidence**: a plain `printf` piped to `pingbus say` was denied because the message TEXT, a quoted argument, held the words for stopping a systemd unit. This repository has no handler named for Ansible enforcement (a search of `src/` finds only mentions), so the guard is most likely a project-level handler in that seat's own repository, not a shipped one. Unverified from here.

**Status**: ⬜ Open, low priority; needs the reporting seat to name the handler. If it is a shipped handler, it must judge only command words, never the contents of a quoted argument to another program. If it is a project handler, the shared command-word parsing helpers already exist for the same purpose and it should use them.

### N673 — existing code and plans contradict the scratch TTL design (fourteen places)

**Source**: Plan 00627 design pass, by a sub-agent under the owner's delegation.

**Evidence**: the full table, with file and line for each, is `CLAUDE/Plan/00627-scratch-management-ttl-and-filing/DESIGN.md` section 15 (X1 to X14). The ones that can lose work or keep the sprawl going: `utils/stale_litter.py:193` prints `find ... -type f -mmin +N -delete`, removal on age alone that leaves every directory behind; that report rides `idle_housekeeping_advisory`, which is off by default; `project_containment` still calls scratch the place for durable work; `NEVER_REGENERABLE` makes a worktree with scratch content refuse removal with no sanctioned way to empty it; `DEFAULT_HANDOFF_GLOBS` accepts scratch as a handoff home; each agent worktree's own `untracked/scratch/` is read by nothing; the link index on the Plan 00623 branch fails whole at its cap with no warning below it. The Plan 00623 branch also uses the number N673 (for the playbook probe #125 niggle); that branch renumbers its own entries when it merges.

**Status**: ⬜ Open; each row is closed by the Plan 00627 task named beside it (Task 8.4 closes this entry).

### N674 — a stale `refs/remotes/<remote>/HEAD` after a remote default rename misleads the remote-delete proof's default detection

**Source**: Plan 00626 close-out (follow-up of its `auto` default detection, which reads only `refs/remotes/<remote>/HEAD`).

**Evidence**: after the remote renames its default branch, the local `refs/remotes/<remote>/HEAD` keeps pointing at the old name until someone runs `git remote set-head`. The proof then names the old branch as the default; the live-tip confirmation fails closed, so no unsafe delete results, but the refusal is the wrong reason and the owner cannot tell why.

**Status**: ⬜ Open, low priority. Confirm the default with a live `git ls-remote --symref <remote> HEAD` and report a stale tracking HEAD by name, still failing closed.

### N675 — playbook probe #125 (rsync from a worktree) fails whenever the acceptance harness runs inside a worktree

**Source**: Plan 00623 acceptance-harness diagnosis (`tests/acceptance/test_playbook_harness.py`).

**Evidence**: the probe's event `cwd` is `$MAIN_CHECKOUT_DIR` (the main checkout), but a worktree's daemon has the WORKTREE as its project root. The rsync target `src/` then resolves to the main checkout's `src`, outside that root, so `project_containment` (priority 14) denies with R-WRITE-OUTSIDE-PROJECT-ROOT before `worktree_file_copy` (priority 15) gives the expected reason. Main's own code makes the same call: run in-process with the worktree as project root, main's `project_containment` matches the #125 event exactly as the branch's does. It passes only from the main checkout, where the cwd and the root are the same directory. #124 (`cp` to a file under `src/`) is not matched by containment in either tree.

**Status**: ⬜ Open, low priority. The fix belongs to the harness or the probe, not to either handler: give the probe a cwd that is the daemon's project root, or have the harness skip or report this probe when it runs in a worktree.

### N676 — the skill wrappers self-update from unsigned release assets in every session

**Source**: Plan 00625's threat-model review (a Fable sub-agent, 2026-11-19), recorded in its DESIGN ruling 3. The numbering skips N675, which the Plan 00623 branch takes when it merges.

**Evidence**: the skill wrappers refresh themselves from release assets fetched at the start of a session, and nothing verifies a signature on what they fetch. That is a trust gap on every install, whether or not automatic upgrades are on, and it sits outside Plan 00625's scope.

**Status**: ⬜ Open, security-relevant, medium priority. Apply the Plan 00625 trust model (a human-added signers file, a verified tag, the script byte-identical to the verified copy) to the wrapper self-update path, or stop the self-update.

### N677 — secret_file_guard: a `/proc` path that reaches the shell's own view without spelling `/proc/self` is placed as the daemon's

**Source**: Plan 00623 review 3 (`CLAUDE/Plan/00623-secret-guard-structural-fail-closed-walks-and-link-index/subagent-reports/261119-review3-loosenings.md`).

**Evidence**: with a project link `flink` to a protected dummy, these print the dummy in real bash and are allowed on main, on Plan 00623's earlier tip and after it: `cat /proc/$$/cwd/flink`, `cat /proc/$BASHPID/cwd/flink`, `cat /proc/[0-9]*/cwd/flink` (an expansion or glob as the pid), and, when the daemon's cwd is not the project root, `cat /proc/sys/../self/cwd/flink` and `cat /proc/1/../self/cwd/flink` (a `..` between `proc` and `self`, so `refuse_process_view`'s adjacent-pair test never sees `proc`,`self`). Not introduced by the plain-file carve-out (6c16ce510): the same rows are allowed before it.

**Status**: ⬜ Open. Candidate fix in `refuse_process_view`: refuse any absolute `/proc/<x>/...` whose `<x>` is not a literal number, and any `/proc` path holding a `..`.

### N678 — secret_file_guard: a scan of a Python heredoc holding braces that runs past its deadline is denied on the Plan 00623 branch, and allowed on main

**Source**: Plan 00623 final full gate, py3.13 leg (`test_a_utf8_declaration_keeps_the_exemption` denied with R-SECRET-BASH-MENTION).

**Evidence**: with `SCAN_DEADLINE_SECONDS` forced to 0 or 0.3, `python3 - <<'EOF'` followed by a 600-line program of set displays (`{0,1}`) is denied on the branch and allowed on main. On the branch, a given-up scan is denied when the command holds a glob character (review 614c P2, `_holds_search_or_glob`). The body of a quoted heredoc fed to python is not stripped there, so its code braces count as glob characters. The scan is also slower: profiled in one process it takes 2.8s against 2.3s on main, and `_search_reach` takes 0.44s against 0.15s. On a loaded host the 5s wall-clock deadline is crossed, so a command that names no protected path is denied. The tests now judge on the CPU clock with a generous deadline. Production is unchanged.

**Correction to the evidence**: braces are not the trigger. `_MAY_GLOB` is `*`, `?` and `[`; with the deadline forced, a program of set displays alone stays an advisory. The failing test's program opens with `# -*- coding: utf-8 -*-`, whose `*` is the glob character. Any `x[0]`, `a * b` or `*args` in an inline or heredoc program does the same.

**Status**: ⬜ Open for the speed half only. The deny is ruled KEPT (Plan 00623 JOURNAL, decision "N678 ruling"): a program can read its own text back (`/proc/self/cmdline` for a `-c` program, `/proc/$PPID/cmdline` for the whole Bash command) and hand it to a shell, the completed scan does judge a glob spelled in code (`print(own/id_rs[a])` is denied), and no test on the word tells a subscript from a glob, so an exemption would let a padded program carry a glob past the guard. The deny message now names the remedy (write the program to a file and run it); `TestAGivenUpScanOfAPythonProgram` pins the ruling. Still to do: make the scan fast enough that an ordinary program does not reach the deadline, starting with whether `_search_reach` should walk a body that the shell never expands (0.44s against 0.15s on main).

### N679 — `test_every_checkout_of_the_repository_is_protected` fails when another agent removes a worktree during a long run

**Source**: Plan 00623 final full gate, py3.13 leg (`tests/unit/test_doc_write_jail.py::TestSessionWiring`).

**Evidence**: the protected-path set is put into the environment once, at session start. The test compares it with a fresh `checkout_roots()` read. The py3.13 leg ran for about 80 minutes. During that run, `untracked/worktrees/plan-00613-00594-rulings` was merged and removed (main reflog, 2026-11-19 21:54). The snapshot still held its two paths, so the comparison failed. It passes on a rerun in the same worktree. The branch does not touch the jail code.

**Status**: ⬜ Open, low priority. Compare the snapshot against the roots that existed when the session started, or assert only that every root still present is protected.

### N680 — two remote-branch delete routes carry no proof at all: `gh pr close N --delete-branch` and `gh api -X DELETE .../git/refs/heads/<name>`

**Source**: Plan 00594 F-BYPS review (`CLAUDE/Plan/Completed/00594-branch-lifecycle-and-branch-tip-channel/subagent-reports/f-byps-remote-delete-surviving-content-review.md`), on branch `agent-a20c91c23eca4e56e-43e33957`.

**Evidence**: both commands delete a remote branch. No handler reads them and the loosening corpus has no row for them, so the remote-delete proof of Plan 00626 (remote default only, cherry route) is never asked. The gap is on main, not introduced by Plan 00594.

**Status**: ⬜ Open, medium priority. Add the two shapes to the destructive-git remote-delete handler so they run the same proof as `git push --delete`, with corpus rows for each.

### N681 — Plan 00628 rough edges left after the merge (long socket path)

**Source**: Plan 00628 close-out.

**Evidence**: (1) `status`/`stop`/`restart` print a traceback, not a clean message, when the fallback directory is unsafe. (2) `init.sh` keeps polling after a failed daemon start. (3) A discovery-file delete can race a restart. (4) On a host whose `XDG_RUNTIME_DIR` is not private, an upgrade can leave the old daemon running beside the new one; stop it by hand once. (5) The `/tmp` fallback has no sticky-bit check. (6) Other length checks in `daemon/paths.py` still count characters, not bytes. (7) `init.sh` prints "started successfully" for a daemon that died while binding.

**Status**: ⬜ Open, low to medium priority. One item per fix, test first; (7) and (1) are the ones a user sees first.

### N682 — FACTS G5-01: note that auto-compaction rebuilds the system prompt like /compact (Claude Code 2.1.328)

**Source**: the Claude Code changelog review for release 3.76.0 (`subagent-reports/261120-claude-code-review-v3.76.0.md`), adopt row 2 (optional).

**Evidence**: 2.1.328 "Fixed automatic compaction reusing the session's earlier system prompt instead of rebuilding it the way `/compact` does". `contracts/claude-code-instructions/FACTS.json` G5-01 says project-root CLAUDE.md survives `/compact` (re-read from disk and re-injected) and says nothing about automatic compaction. The fact is extended, not contradicted. Adopt row 1 of the same review (Stop/SubagentStop `background_tasks` list a Monitor's script as `monitor`) was applied in the release commit to `contracts/claude-code-hooks/Stop.json` and `SubagentStop.json`, so it has no entry here.

**Status**: ⬜ Open, low priority. Reread the vendored memory page first; extend G5-01 (statement, and anchor only if the page now says it) to cover automatic compaction, with `min_claude_code_version` 2.1.328 if the page names it, then run `tests/unit/docs_qa/test_instructions_contract.py`.

### N683 — secret guard: an interpreter one-liner that walks or copies a tree with a literal root dereferences a seeded link unjudged

**Source**: Plan 00613, F-BYPS review finding F2 (`/workspace/untracked/agent-reports/00613-F-BYPS-seeded-link-review.md`); not fixed by the Plan 00613 security-review fixes (`subagent-reports/261120-security-review-fixes.md`).

**Evidence**: an interpreter one-liner is judged only on the literal file operands the one-liner scan extracts (`_bash_interpreter_one_liner_mention` in `secret_file_guard.py`), never as a recursive read. These are allowed with the daemon rooted at the main checkout or at a worktree whose `conf` is a seeded link to a protected directory, while every shell equivalent (`cp -r`, `find -L -exec cat`, `grep -R`) is denied: `python3 -c "import shutil; shutil.copytree('.', '../c3')"` (default `symlinks=False` copies the bytes behind every link), `node -e "require('fs').cpSync('.', '../c4', {recursive:true, dereference:true})"`, and `python3 -c "import os; [print(open(os.path.join(d, f)).read()) for d, _, fs in os.walk('.', followlinks=True) for f in fs]"`. A later `cat ../c3/conf/vault.txt` IS denied by spelling, so the copy's content is reached only by a route that is itself a gap. Not extended cheaply: the one-liner route extracts string literals and does not model a library call's root, so a rule over `copytree`/`cpSync`/`os.walk`/`rglob` names would be noisy (`copytree` is common in tests and build scripts) and would need to be a rule over the literal root reaching a seeded link or a protected path, which is a new interpreter model, not an extension.

**Status**: ⬜ Open, medium priority (the `os.walk` form is borderline under the guard's own "string-assembled is not covered" guidance; copytree and cpSync with a literal `'.'` are in scope). Candidate remedy: an interpreter-walker table (library call, root argument, follows-links default) feeding `recursive_search` the literal root as a `Read` with `follows=ALL`, plus dangerous-invocation corpus rows for each shape, each either denied or accepted by the owner.

**Re-review** (`/workspace/untracked/agent-reports/00613-F-BYPS-re-review.md`): F2 is still open, unchanged. Interpreter link-MAKERS are now covered by the made-link tracker without modelling them: a one-liner of a known interpreter whose text names a link call (`symlink`, `link_to`, `link(`, `linkSync`, `ln`) is judged as a link leading anywhere and landing anywhere, so a later reader in the same command is denied (an over-deny on the word, accepted). Interpreter RELOCATION of an existing link (`os.rename`, `shutil.move`, `fs.renameSync`) is not covered and belongs here.

### N684 — secret guard: `fd`/`fdfind` feeding `xargs` is not a feeder, so xargs judges its cwd instead of fd's roots

**Source**: Plan 00613 F-BYPS re-review R1 (`/workspace/untracked/agent-reports/00613-F-BYPS-re-review.md`, probes `h3.out`, `cmp.out` under `/workspace/untracked/scratch/fbyps-probe/r2/`). Same class as N661 (a path-handing walker modelled at one site and not its sibling). Allowed at the Plan 00613 base too: not a regression.

**Evidence**: `_segment_state` in `recursive_search.py` records a feeder only for `head in _FIND_COMMANDS`; `fd`/`fdfind` never are, so a downstream `xargs` falls back to `fed_by or (".",)`, the CWD. From cwd `wt/docs`, under both daemon roots: `fd . ../conf | xargs cat`, `fd -0 . ../conf | xargs -0 cat`, `fd -L . .. | xargs cat`, `fdfind . ../conf | xargs cat`, and with no link at all `fd . <main>/conf | xargs cat` (a direct-path bypass under a main-root daemon). `find ../conf -type f | xargs cat` is denied. The coordinator ruled it a generic long-tail shape (it exists identically on the direct path), not a Plan 00613 blocker.

**Status**: ⬜ Open. Make `_segment_state` record `_fd_exec_roots`-style roots for any fd stage (exec or not), and pin a declared pair: `_FIND_COMMANDS ∪ _FD_COMMANDS` equals the feeder set. Corpus rows for `fd . <dir> | xargs cat`.

### N685 — secret guard: `parallel` is not a reader runner, and two fd options are parsed as taking a separate value

**Source**: Plan 00613 F-BYPS re-review R2 (`/workspace/untracked/agent-reports/00613-F-BYPS-re-review.md`, probes `h1.out`, `fdgram.out`, `cmp.out`). Same class as N661 and N684. `parallel` is allowed at the Plan 00613 base too; the fd grammar arrived with the F1 fix but only ever under-denies.

**Evidence**:

- Only `xargs` runs a fed reader (`_segment_reads` in `recursive_search.py`); `parallel` appears only in `_SUBSTITUTING_RUNNERS` (git placement). Allowed under both daemon roots: `find conf/ -type f | parallel cat` (worktree cwd), `find ../conf -type f | parallel cat` (docs cwd), and the direct-path `find <main>/conf -type f | parallel cat`. `parallel cat ::: conf/*` is denied.
- `_FD_VALUE_OPTIONS` lists `--hyperlink` and `--strip-cwd-prefix` as taking the next word. In current fd both take an OPTIONAL value with a required `=` (unverified: fd is not installed here), so `fd --strip-cwd-prefix fixture ../conf -x cat` is parsed with `../conf` as the pattern and root `.`, and is allowed from `wt/docs` under both roots.

**Status**: ⬜ Open. Model `parallel` (and `parallel --pipe`/`:::` forms) as a runner of a fed command like `xargs`; check `_FD_VALUE_OPTIONS` against `fd --help` for the pinned fd versions and drop the optional-value options. Corpus rows for `find d | parallel cat` and `fd --strip-cwd-prefix x d -x cat`.

### N686 — owner decision: should a raw `git push --delete` of a surviving-content branch be denied in favour of the leased `delete-branch --remote-only`?

**Source**: Plan 00594 Task 3.8, F-BYPS review Finding 4 (`CLAUDE/Plan/Completed/00594-branch-lifecycle-and-branch-tip-channel/subagent-reports/f-byps-remote-delete-surviving-content-review.md`), recorded as an owner decision in `subagent-reports/261120-task-3-8-merge-ready.md`.

**Evidence**: the surviving-content tier (on main since `69e375788`) lets an agent's raw `git push --delete` of a branch whose tip content every holder already has go through. The hook can allow or deny that command but cannot add a lease to it, so a holder or the branch can move between the proof and the push. `delete-branch --remote-only` deletes with a per-ref `--force-with-lease` and closes that race for the deleted ref. Denying the raw form would change the contract of a command allowed today. Holder leases are not possible in git (a lease only constrains a ref the push updates), so that part stays residue whatever is chosen.

**Status**: ⬜ Open, owner decision. Options: keep the raw route allowed (today), or deny it for the surviving-content tier only and point at `delete-branch --remote-only`, with corpus rows for both.

### N687 — a branch cut from a work branch joins that branch's stack, so the open cap can stretch up to `stack_max_depth` times

**Source**: Plan 00594 Task 4.6, F-BYPS review F1 (`CLAUDE/Plan/Completed/00594-branch-lifecycle-and-branch-tip-channel/subagent-reports/261121-task-4-6-f-byps-review.md`). Low, design limit; the review said safe to merge.

**Evidence**: `branch_stacks.py:113-121` treats "tip is a strict ancestor of" as "depends on". An agent that runs `git checkout -b new` while on a work branch (the default) makes unrelated new work a link of that branch's stack, so up to `branches.wip.stack_max_depth` (default 5) links count as 1 against `branches.wip.cap`. The tests build stacks only from intended dependencies, so they do not show it.

**Status**: ⬜ Open. Candidate remedies: lower the default `stack_max_depth` to 2 or 3; or a detector for a link whose commits touch files the link below did not (expected to be noisy).

### N688 — the no-value delete route: a non-UTF-8 rebase/bisect state file leaves a removal ledger line with no refusal line; `is_dir` on EACCES under Python 3.14 is unverified

**Source**: Plan 00620, F-BYPS review of 8260463ff and 09e744603 (`CLAUDE/Plan/Completed/00620-agent-no-value-branch-removal-verdict/subagent-reports/261121-f-byps-review-8260463ff-09e744603.md`), items 1 and 2; the D-EXEC review noted item 1 too. Both fail closed: no branch is deleted.

**Evidence**: `_read_state_file` in `daemon/branch_safety.py` catches `OSError` only. A state file that is not valid UTF-8 raises `UnicodeDecodeError` (a `ValueError`), which escapes `_operation_holding_branch` after `record_removal` has written the ledger's removal line, so the ledger shows a removal with no matching git-refused line and the refusal surfaces as an exception rather than a reason. Separately, `_operation_holding_branch` relies on `Path.is_dir` raising on EACCES (true on 3.13.5); on 3.14, which `>=3.11` allows, it may return False and skip a linked worktree's admin dir. Only 3.13 is installed here.

**Status**: ⬜ Open. Treat `UnicodeDecodeError` as a refusal reason in `_read_state_file`, with a test that the ledger then records a git-refused line; pin the EACCES behaviour with a test that fails if `is_dir` stops raising.

### N689 — `docs-qa --lint` crashes with a traceback when `--project-root` is relative

**Source**: post-merge housekeeping of gate-261121, running targeted docs QA from a linked worktree.

**Evidence**: `hooks-daemon docs-qa --project-root . --lint CLAUDE/Plan/README.md` raises `ValueError: '<abs path>' is not in the subpath of '.'` from `path_relative_to` in `cmd_docs_qa` (`daemon/cli.py`, the `lint_rel_path` line): the lint target is resolved to an absolute path but the project root is not. `plan-qa` given the same arguments does not crash but refuses with "Lint target is not a plan document". Both work with an absolute `--project-root`.

**Status**: ⬜ Open. Resolve `--project-root` to an absolute path once at argument parsing for every QA verb, with a test that runs `--lint` under a relative root.

### N690 — the branch-tip moved-ref report omits the commit count DESIGN specified

**Source**: post-merge archival check of Plan 00594 Task 5.1 against DESIGN §3 and §7.1 (`CLAUDE/Plan/Completed/00594-branch-lifecycle-and-branch-tip-channel/`).

**Evidence**: DESIGN §3 specifies "tracked ref moved <old>..<new> (N commits)" and §7.1 asks the fixture proof to show "the moved-ref report with the commit count". `version_check._tracked_ref_lines` prints `tracked ref <ref> moved <old>..<new>; re-run the guarded install ...` with no count, and the fixture proof (`subagent-reports/261121-task-5-1-fixture-proof.md`, step 3) quotes exactly that. A client is told that the ref moved and where to, but not how far. The count needs the new commits locally (a fetch), which the one-listing design avoids, so it may have been dropped on purpose; nothing records that.

**Status**: ⬜ Open. Either add the count when the new tip is already local (and say "count unknown" otherwise), or amend DESIGN §3 to drop it and record why.

### N691 — a session child's scratch archive cannot be restored once its linked worktree is gone

**Source**: Plan 00627 Task 6.2 build (worktree scratch evacuation), handoffs 1 and 2 in `CLAUDE/Plan/00627-scratch-management-ttl-and-filing/subagent-reports/`.

**Evidence**: `core/scratch_archive_restore.py` sends a record whose parent is `untracked/scratch/s-<...>` through `_open_session`, which opens the session directory `O_RDONLY|O_DIRECTORY|O_NOFOLLOW` and never creates it. A record packed from a linked worktree restores into the main checkout's scratch root, where that session directory exists only by coincidence of name. `tests/unit/daemon/test_cli_scratch_restore_after_worktree_gone.py` pins it: a root entry archived by a linked-worktree `scratch-sweep --apply` restores from main byte for byte after the worktree is removed; a session child is refused ("the session directory 's-...' is not a directory here"). Contained for evacuation: `worktree-reap --reap` evacuates root-level entries only and keeps any worktree whose scratch holds an `s-*` directory, naming the by-hand step. **Existing exposure:** a linked-worktree `scratch-sweep --apply` (Task 6.1) already archives session children that become unrestorable once that worktree is removed, so the advice for such a worktree must stay "file or delete by hand", never "run `--apply` in the worktree".

**Status**: ✅ Fixed for evacuation (Plan 00646 Task 2.7): evacuation makes the session directory in the main checkout before archiving, so a session child restores after the worktree is gone, and the worktree is cleared without a human step. Restore itself is unchanged; a plain `scratch-sweep --apply` run in a linked worktree still archives session children that cannot be restored once that worktree is removed.

### N692 — the worktree-evacuation re-check treats an unreadable work queue as "no holds"

**Source**: Plan 00627 F-BYPS delta review of `4739172a4..82df55ae6` (`untracked/agent-reports/auto/261121-153421-security-reviewer-a699536dcae6abf23.md`), low finding 1.

**Evidence**: `running_holds` in `core/agent_ownership.py` returns empty holds on a `WorkQueueError`, so the post-answer re-check, the later-worktree re-read and the branch-prune check in `worktree-reap` all miss a hold when the queue is corrupt or on a schema mismatch. Inherited, not introduced by the delta; a concurrent write cannot tear the file (atomic write), and the lock, live-pid and age checks still apply. No test corrupts a queue through `worktree-reap` or the evacuation re-check; `test_unreadable_queue_holds_nothing` in `tests/unit/core/test_agent_ownership.py` pins the "no holds" behaviour, so the fix flips that test.

**Status**: ⬜ Open. Make the keep predicate fail closed (keep the worktree, name the unreadable queue) with a test that corrupts the queue.

### N693 — the evacuation re-check skips the evacuation's own preconditions

**Source**: same review, low finding 2.

**Evidence**: `worktree_evacuate.py` (around line 197) runs `keep_reason` after the answer but not `_precondition_refusal` or `resolve_sweep_root`, and `_pack` uses the `sweep_root` resolved before the question. A scratch root swapped for a symlink during the question is not re-checked here. Unconfirmed whether `run_sweep`/`apply_sweep` refuse a symlinked root at pack time.

**Status**: ⬜ Open. Read `scratch_sweep.run_sweep`'s root handling; if it does not refuse, re-run the preconditions inside the re-check, with a test that swaps the root during the question.

### N694 — `reap_worktree` prints an unquoted branch name on its timeout-recovery line

**Source**: same review, low finding 3.

**Evidence**: `reap_worktree` prints `git branch -d {state.branch}` without `shlex.quote`. Git allows `;`, `$`, backtick and `|` in branch names, so the pasted line can split. Reachable only after a removal timeout. The `prune_branch` restore commands from `delete_branches` were not checked.

**Status**: ⬜ Open. Quote every git or file name interpolated into a printed command line (both sites), with a test using a branch name containing a space and `;`.

### N695 — `R-PLAN-NUMBER-DISCOVERY` fires on a `find` over a `CLAUDE/Plan/` inside ANOTHER repository's clone

**Source**: fedora-desktop.1 dogfood report against v3.76.0. No earlier niggle covers it (N298 is the quoted-text and per-plan-listing false positive, a different fault).

**Evidence**: a read-only `find` over a `CLAUDE/Plan/` directory inside a clone of another repository (under `untracked/scratch`) was denied. The rule exists to stop a scan that derives THIS project's next plan number. `PlanNumberHelperHandler.matches` (`handlers/pre_tool_use/plan_number_helper.py:504`) matches the relative plan-dir text (`find\s+{plan_dir}/?(\s|$)`, line 628, and the `ls`/`echo` rules beside it) and never resolves the operand against the hook `cwd` or the project root, so any path spelled `CLAUDE/Plan` reads as this project's. Only the `mkdir` branch resolves against `_workspace_root` (around lines 268 to 306). No test in `tests/unit/handlers/pre_tool_use/test_plan_number_helper*.py` mentions `cwd`, so the behaviour is unpinned rather than pinned.

**Severity**: Low (false positive; the command is retried by another route, no data at risk).

**Status**: ⬜ Open. TDD fix: red test that a `find`/`ls` of `<other-clone>/CLAUDE/Plan` (or after `cd` into one) is allowed while the same text rooted at the project is denied, then resolve the operand against `cwd` and `_workspace_root` before matching.

### N696 — the secret-path guard denies `git ls-files | xargs wc` inside another repository's sparse clone, naming no protected path

**Source**: fedora-desktop.1 dogfood report against v3.76.0. No earlier niggle covers it (the `ls-files` hits in this ledger concern index building, not this deny).

**Evidence**: `git ls-files | xargs wc` run inside a sparse clone of another repository was denied under the `R-SECRET-BASH-MENTION` family although the command names no protected path. It looks as if the guard judges what the command EXPANDS to (the listed files, checked against the protected patterns or the index) rather than the command text. Likely site, unconfirmed: the bash route in `handlers/pre_tool_use/secret_file_guard.py` around lines 1665 to 1693 (`find_protected_mention_detail` with `index=`, then `_search_reach` at line 1731), where a command holding a search or glob is judged against an index built for THIS project; a foreign repo's `cwd` should leave that index out of the judgement. `xargs` fed by a listing is the reach case. Tests that exercise `xargs` here are `test_secret_file_guard_bare_dotted.py`, `_compound_grep.py` and `_directory_readers.py`; none uses a cwd in another repository, so no test pins the deny.

**Severity**: Medium (a plain read-only command in a foreign clone is blocked, and the deny names nothing the agent can fix).

**Status**: ⬜ Open. TDD fix: red test reproducing `git ls-files | xargs wc` with `cwd` inside a second git repository holding no protected file and asserting allow, then read `_search_reach` to confirm the cause and scope the index judgement to the project's own tree.

### N697 — `R-BASH-SAFE-MODE-PRELUDE-MISSING` reported firing on chains the reporter calls read-only

**Source**: lts-infra coordinator self-retrospective (lts-infra Plan 00158, situation 12), relayed on the bus for Plan 00630. No exact command was supplied.

**Evidence**: by design the handler speaks only when a statement is in the shared mutator table (`_DEFAULT_ONLY_WITH_MUTATOR`, owner ruling A3 of Plan 00483, `handlers/pre_tool_use/bash_safe_mode.py:65-68`, gate at `:342`), and this project sets `only_with_mutator: true`. So a hit on a genuinely read-only chain means `statements_contain_mutator` classified one of its statements as a mutator. Which statement is unconfirmed until a reproducing command is captured.

**Severity**: Low (false positive; retried by another route).

**Status**: ⬜ Open. TDD fix: obtain one failing command from the lts-infra coordinator's transcripts; red test asserting it is allowed; then correct the mutator-table entry (or the statement splitter) that misclassified it, keeping a test that a real mutator chain still fires.

### N698 — the secret-mention check denies a command holding a bare `*` token

**Source**: lts-infra coordinator self-retrospective (lts-infra Plan 00158, situation 12). Related to, but not the same as, N696 (an expanded `git ls-files`).

**Evidence**: a Bash command whose only "mention" is a bare `*` glob operand was denied under the `R-SECRET-BASH-MENTION` family. A bare `*` names no protected path; the guard appears to treat a glob as reaching every file in `cwd`, including protected ones (the `_search_reach` route in `handlers/pre_tool_use/secret_file_guard.py`, the same area N696 names). Whether the deny is correct depends on the verb: a reader such as `cat *` would genuinely read a protected file in that directory, while `ls *` or `wc -l *` in a directory holding none would not.

**Recurrence (2026-11-23)**: fedora-desktop.1 dogfood report (bus `$iulLVqZxIOvUgUj6My2-hCiMdrILqzIiTmdkJs4qw1k`): any Bash command holding a bare `*` or `**` glob is denied, "as if a glob could name a protected path"; the reporter asks for a match against the expanded or literal configured secret paths, not against any glob. The same coordinator retrospective also listed the expanded `git ls-files` shape, which stays N696.

**Recurrence 2 (2026-11-23)**: fedora-desktop.1 again: the same deny also fires on a word that follows an asterisk, e.g. `*assembled` (a markdown-emphasis or glob-like token), not only on a bare `*`/`**`. Unverified here which route (`has_name_agnostic_glob` or the per-token expansion) a `*word` token takes. Add `echo *assembled` and `*word` generally as red-test cases: such a glob can only match names ending in `word`, so it must be judged against the real index like any other pattern, not treated as name-agnostic.

**See also N709**: the plain word `bash` in the standard plan-script bootstrap is denied under `*.secret*` (blocks authoring plan scripts).

**What is already pinned (read before fixing)**: part of this deny is deliberate. The name-agnostic glob is judged against the protected-file index (`handlers/pre_tool_use/secret_file_guard.py:1668-1672`, `utils/secret_file_matching.py:3519` `has_name_agnostic_glob`; per-token expansion at `:3506-3515` falling to `_overflow_mention` at `:4992`). With NO index, the glob is allowed with an advisory (`_search_reach`, `secret_file_guard.py:1753-1758`). These are pinned: `ls **` is DENIED when no shell snapshot proves `globstar`/`dotglob` off, or a snapshot turns either on (`tests/unit/utils/test_secret_file_matching_default_globs.py:100-132`, the conservative reading), and allowed when a snapshot proves both off and the only protected file is hidden or two levels down (`:65-81`). `cat *` from a clean project cwd is allowed (`tests/unit/handlers/pre_tool_use/test_secret_file_guard_cwd_fail_closed.py:357`). `ls */*`, `ls **/*` are allowed while `cat dir/*`/`ls dir/*` over a directory holding a protected file are denied (`test_secret_file_guard_glob_operands.py:68-88`, N220). So "any glob" is overstated: the deny fires when a protected file is in the glob's real reach, or when the shell options that decide `**`/dot-entry reach cannot be proven. The likely real fault is the second case, a bare `*` or `**` in a cwd with no protected file the glob can match, denied because the options are unknown. That cannot be confirmed until the reporter's exact command and cwd are captured.

**Severity**: Medium (the deny names nothing the agent can fix).

**Status**: ⬜ Open (recurrence 2026-11-23, fedora-desktop.1). TDD fix: red tests that `ls *`, `wc -l *` and `ls **` in a cwd whose expansion holds no protected file are allowed, deciding this by expanding the glob against the project's own tree with the most permissive options (`dotglob` + `globstar` on), so no shell setting can widen it. Keep `cat *` in a directory holding a protected file denied. Fail closed (keep the deny) when the expansion cannot be completed within the project: the cwd or a component is outside the project root, a link leads out, the walk exceeds its deadline or the index is unreadable. Under the most permissive options an allow is only correct when no protected file is reached at all. Do not use `ls` vs `cat` to decide (N220 pins `ls dir/*` as a deny).

### N699 — `sed_blocker` denies a bus message whose body contains the word `sed`, piped to the bus CLI

**Source**: lts-infra coordinator self-retrospective (lts-infra Plan 00158, situation 12); the retrospective message itself was first refused this way, so it is a live example.

**Evidence**: the Bash branch's exemptions cover a git or `gh` message (exemptions 2 and 3), a command holding `grep` or a plain `echo` (4), and a heredoc whose only write target is a `.md` file (5). A quoted-delimiter heredoc piped to a messaging CLI (`cat <<'EOF' | <bus-cli> send ...`) matches none of them, so the word in prose is treated as an executed `sed` (`handlers/pre_tool_use/sed_blocker.py`). The body is data the shell never runs, unless the receiving stage is an interpreter.

**Severity**: Low (false positive; the agent rewords the message).

**Status**: ⬜ Open. TDD fix: red test that a quoted-delimiter heredoc mentioning sed, piped to a non-interpreter receiver, is allowed, while the same body piped to `bash`/`sh` stays denied; then add the exemption using the pipe blocker's existing data-consumer allowlist for heredoc receivers rather than a second list.

### N700 — `R-ERROR-HIDING` denies `_, x, _ := strings.Cut(s, sep)`, whose discarded last value is a bool

**Source**: fedora-desktop.1 dogfood report (bus `$zYs4vfhRHAEMK72DILdeDGu_eGoDGPn5ojtqs6_uhe8`). No earlier niggle covers it.

**Evidence**: the Go "blank identifier discards error" pattern (`_BLANK_LAST_FROM_CALL`, `strategies/error_hiding/go_strategy.py:24-28`) denies any trailing `_` assigned from a call head, by position alone; its leading `(?:_\s*,\s*)*` admits `_, x, _ :=`, so the `strings.Cut` line matches (confirmed by reading the regex). `strings.Cut` returns `(before, after string, found bool)`; `strings.CutPrefix`/`CutSuffix` and the `bytes` equivalents return `(T, bool)`, so `s, _ := strings.CutPrefix(...)` is denied the same way. A regex cannot know an unknown call's return types, so the position rule is right for unknown calls: `a, b, _ := f()` is pinned as a deny (`tests/unit/handlers/pre_tool_use/test_error_hiding_blocker_go.py:61`) and must stay one. Nothing pins the stdlib bool-returning calls either way.

**Severity**: Low (false positive; the agent names the bool, which is arguably clearer anyway).

**Status**: ⬜ Open. TDD fix: red tests that `_, x, _ := strings.Cut(s, sep)`, `s, _ := strings.CutPrefix(a, b)` and the `bytes.Cut*` forms are allowed while `a, b, _ := f()` and `n, _ := strconv.Atoi(s)` still deny; then exclude a named table of known non-error-last stdlib calls from `_CALL_HEAD` in that pattern.

### N701 — the secret guard denies authored Go source that names its own `/proc` self-exe link as a string literal

**Source**: fedora-desktop.1 dogfood report (bus `$zYs4vfhRHAEMK72DILdeDGu_eGoDGPn5ojtqs6_uhe8`). Related to N668 (the refusal this is a side effect of); not a duplicate.

**Evidence**: the reporter suggests the path is in the protected set; it is not. The deny is N668's fail-closed refusal. `refuse_process_view` (`utils/resolution_failure.py:110`) raises `ProcessViewRefusedError` for any path through the process's own view unless one `_PLAIN_PROCESS_FILES` entry follows (`:74`), and `exe` is not one (it is a link). `/proc/self/exe` is pinned as refused (`tests/unit/utils/test_resolution_failure.py:74`). The script-author scan (`_SCRIPT_EXTENSIONS` holds `.go`, `secret_file_guard.py:335`) runs `find_protected_mention_detail` with `context="content"` (`:1864`) in the default `REFUSE` mode, so the error reaches the `ResolutionFailedError` catch (`:1440`) and `_unresolved_finding` (`:1502`) denies under `R-SECRET-SCRIPT-AUTHOR`. In authored non-shell source the daemon is not placing a path the agent's shell will resolve; the program reading its OWN binary reads no protected file. Exempting the whole view would reopen N668 (`.../cwd/<protected>`). The guard denied this ledger's own `grep` for the literal while the entry was being researched, so the Bash route shows it too, in the shape N668 intends.

**Severity**: Medium (correct Go source cannot be written without disguising a literal; the deny names no protected path).

**Status**: ⬜ Open. TDD fix: red test that authoring a `.go`/`.py` file holding the self-exe link literal is allowed while one holding `/proc/self/cwd/<protected name>` still denies; then, for `context="content"` only, judge a process-view word whose tail is a single terminal link (`exe`, `fd/N`) as naming nothing, keeping the refusal for any word with a path after the view.

### N702 — `branch-park` parks a local branch that is behind or diverged from its remote, then the push fails non-fast-forward

**Source**: fedora-desktop.1 dogfood report (peer account; its sequence is unverified here, the code reading below is verified).

**Evidence**: reported: a LOCAL branch far behind its remote (agents had pushed newer commits from detached worktrees); the park commit landed on the stale local tip, the push failed non-fast-forward, and the park stood locally only. Verified by reading `park_branch` (`core/branch_park.py:656-729`): it resolves `refs/heads/<name>`, writes the park commit on that tip (`_write_park_commit`), moves the ref, records the park, then runs a plain `git push`. It never fetches and never compares the local tip with `<remote>/<name>` (the only `remote_ref` use is the no-local-branch path, `:686-697`). A failed push returns a `ParkResult` carrying `push_error` and a retry line (`:727-728`), leaving the local park, which is the reported state.

**Severity**: Low (not on the v2 path; recoverable by hand, and the failure is reported with a retry line).

**Status**: ⬜ Open. TDD fix, red tests first on `park_branch`: (1) local strictly behind `<remote>/<name>` => `BranchParkError` naming `git branch -f <b> <remote>/<b>` after checking nothing local is lost, no commit, no record; (2) diverged => refuse, naming the divergence; (3) up to date or local ahead => park as today; (4) no upstream/tracking ref => unchanged. Decide whether the compare uses the existing tracking ref or fetches first (a stale tracking ref hides the fault); `commit=False` record-only parks stay out of scope.

### N703 — `plan-qa --lint <PLAN.md>` needs `--project-root` for a PLAN.md inside a git worktree

**Source**: fedora-desktop.1 dogfood report (peer account; the refusal itself is unverified here, the code reading below is verified read-only).

**Evidence**: reported: linting a PLAN.md in a linked git worktree is refused unless `--project-root` is given; expected the worktree's own root (`git rev-parse --show-toplevel` from the file's directory). Reading `daemon/cli.py`: the plan-qa handler (`cmd_plan_qa`; its `--lint` branch) calls `resolve_tree_root(args)` (`:357`) BEFORE it looks at the lint path. With no `--project-root` that is `get_project_path(None)` (`:273`), which walks up from the process CWD (`:295-322`), never from the lint file's directory, and needs a `.claude` dir plus a passing `_validate_installation`. So the root is the caller's CWD tree: run from the main checkout, a worktree file classifies OUTSIDE (exit 2, `Lint target is not a plan document`); run outside any install, it exits. No `git rev-parse` is on this path. The exact message the reporter saw is unverified.

**Severity**: Low (workaround: pass `--project-root <worktree>`).

**Status**: ⬜ Open. TDD fix, red tests first on the plan-qa CLI: (1) a PLAN.md inside a linked worktree lints with no `--project-root`, whatever the CWD, using the worktree's own root (`git -C <file dir> rev-parse --show-toplevel`); (2) the main checkout behaves as today; (3) a path outside any repository still refuses with the existing error; (4) an explicit `--project-root` still wins. Derive the root from the lint file only when `--lint` is given and no override is set; fall back to the CWD walk when git reports none.

### N704 — `project_containment` denies a relative redirect after `cd` inside a linked worktree (`cd src-go && ... > ../untracked/scratch/x`)

**Source**: fedora-desktop.1 dogfood report (peer account; the denial itself is unverified here, the code reading below is verified read-only).

**Evidence**: reported: a subagent ran a command that did `cd src-go` in a linked worktree and redirected to `../untracked/scratch/x`; it was denied as outside the root though the target is inside the worktree. Workaround: an absolute path. Reading `handlers/pre_tool_use/project_containment.py` on main: the report's premise (cwd-blind resolution) does not match current code. `_named_targets` (`:511-526`) already tracks `cd`/`pushd`: `_steps_after_a_cd` (`:583`, Plan 00587 / N403) reads each step where it runs via `_targets_after_cds` (`:594`), and `_is_outside` (`:912`) never denies a relative path. So an outside verdict needs an ABSOLUTE target, and the root is `ProjectContext.project_root().resolve()` (`_resolved_root`, `:881`). Likeliest causes, unverified: (a) the reporter's daemon predates Plan 00587; (b) the hook `cwd` was relative or missing, so `_steps_after_a_cd` returned `[]` and the whole-command join used the wrong base; (c) `ProjectContext.project_root()` returns the MAIN checkout (or the daemon's install root) rather than the linked worktree, so a correct `<worktree>/untracked/...` joins to a path outside it. (c) fits "denied though inside the worktree" best and is the one to check first. Not reproduced.

**Severity**: Low (workaround: an absolute path).

**Status**: ⬜ Open. Reproduce first from a linked worktree with the current daemon. TDD red tests on the handler: (1) `cd sub && echo > ../x` with the hook cwd at the root is allowed; (2) `cd sub && echo > ../../outside` is denied; (3) a `cd` target that cannot be read or placed fails closed (unresolved, per Plan 00483 A1); (4) no `cd` behaves unchanged; (5) with the hook cwd inside a linked worktree, the worktree root counts as the project root and `cd src-go && echo > ../untracked/scratch/x` is allowed. If (5) is the red one, fix root resolution (`ProjectContext.project_root()` vs the worktree toplevel), not the `cd` tracking.

### N705 — `dangerous_permissions` octal mode pattern has no token-start anchor, so `chmod 644 v1.0.2026` and `chmod 640 report-2026.txt` are denied

**Source**: Plan 00634 delta review of PR #225 (`CLAUDE/Plan/00634-human-approval-check-cited-questions-id/subagent-reports/261123-opus-delta-review-pr225.md`, lines 42-45). Pre-existing on the base commit, not introduced by the PR. Reported by the reviewer, unverified here.

**Evidence**: reported: the octal-mode regex uses `\b`, which matches after `.` or `-`, so a filename ending in a number that reads as a world-writable octal (`2026`) is taken for a mode. One of the reviewer's own probe commands was denied by the live handler for containing that text.

**Severity**: Low (false positive on a rare filename shape; workaround is to rename or quote differently).

**Status**: ⬜ Open. TDD fix, red tests first: `chmod 644 v1.0.2026` and `chmod 640 report-2026.txt` allowed; `chmod 777 f` and `chmod 0777 f` still denied. Anchor the mode to a token start (whitespace before it) and require it to be an argument of `chmod`.

### N706 — `dangerous_permissions` accepts `install` as a path segment of another command's argument

**Source**: Plan 00634 delta review of PR #225 (same report, lines 33-40). Reported, unverified here.

**Evidence**: reported: `dangerous_permissions.py:62` uses `(?:^|[\s/])install\s`, so `ls /usr/share/install -m 2026` is read as an `install -m` call. Contrived (the reviewer rates it not realistic); `chmod 644 a=wx` is the same class (a filename shaped like a mode).

**Severity**: Low.

**Status**: ⬜ Open. Anchor `install` to command position (start of the segment, or a path whose basename is `install` in command position). Red tests: `ls /usr/share/install -m 2026` allowed; `install -m 777 f` and `/usr/bin/install -m 777 f` denied.

### N707 — open detector gaps in the PR #225 permission and merge-to-main detectors

**Source**: Plan 00634 delta review of PR #225 (same report, lines 65-77). Reported, unverified here; reviewer probed each against the PR head.

**Evidence**: still missed, in the reviewer's rank order:

1. `git -C /workspace merge x` issued from a worktree cwd gives no verdict: the merge is judged against the hook's cwd, not `-C` (first review finding 3, last bullet).
2. `install -m777` and `install -Dm777` (no space, or a combined short flag; pattern at `dangerous_permissions.py:62` needs `-m` as its own token start); `setfacl -m o::7` (numeric ACL perms, `:64`); `chmod 0o777`; `chmod o=u`; `chmod =rwx` (depends on umask).
3. `gh --hostname h pr merge 5`: only `-R`/`--repo` are allowed between `gh` and `pr` (`merge_to_main_approval.py:70`).

Item 4 in the report (`git cherry-pick` on a feature branch) is correct behaviour, not a gap.

**Severity**: Low (evasion needs an unusual spelling; the handler ships `mode: advise`).

**Status**: ⬜ Open. TDD: one red test per shape above, then widen the patterns; for `git -C`, resolve the target checkout from `-C` before judging the merge.

### N708 — `moves_main` runs 1-3 git subprocesses per Bash call because `default_branch` is not computed lazily

**Source**: Plan 00634 delta review of PR #225 (same report, lines 89-94). Reported, unverified here.

**Evidence**: reported: after seat-before-classify, every Bash call in a teamchat-runtime session resolves the seat (TTL-cached); for an armed seat each call also runs `default_branch(cwd)`, 1-3 git subprocesses even for `ls`, because `moves_main` calls it unconditionally (`human_approval_check.py:249-250`). Also noted (LOW, advise-only today): `git fetch origin main:main` and `gh api repos/o/r/commits?merges=1` classify as MERGE_MAIN (`_GH_API_MERGE` matches `merges` anywhere after `api`, `:162-164`); fails closed.

**Severity**: Low (latency per Bash call for armed seats only).

**Status**: ⬜ Open. Compute `defaults` lazily, only once a run is a switcher, mover or ref-writer. Red test: `ls` for an armed seat makes no `default_branch` call. Tighten `_GH_API_MERGE` to the `pulls/N/merge` and `/merges` path segments.

### N709 — `R-SECRET-SCRIPT-AUTHOR` denies any Write holding the standard plan-script bootstrap line (`*.secret*` "on token: bash")

**Source**: fedora-desktop.1 (peer), via a subagent bisect; reported, code claims unverified here unless marked. Severity for them: BLOCKING (priority, raise it). Same defect family as N696 and N698 (the secret guard judging non-path text as a protected path) but a different trigger: those are an expanded `git ls-files` and a bare `*` glob operand; this is a plain WORD.

**Evidence**: a `Write` of a script whose content holds this repo's standard bootstrap line, which sources `CLAUDE/Plan/_planlib.inc.bash` from the repo-root variable, is denied with matched glob `*.secret*`, "on token: bash". A 6-line file holding only that bootstrap is denied; the same file without it passes. So no new standard plan script can be authored with `Write`. Earlier denials from the same guard: commands holding a quoted `cd` of a variable, and commands holding the words `bash` and `mkdir`. Workaround in use: byte-copy the bootstrap from a committed plan script, then `Edit` the rest. Verified here (this session): an ordinary Bash heredoc carrying that bootstrap line was denied by `R-SECRET-BASH-MENTION` with `*.secret*`, so the Bash route has the same defect, not only Write.

**Code reading (read-only, no protected file opened)**: `_script_content_mention` (`secret_file_guard.py:1782`) scans the whole content of a `.sh`/`.bash`/shebang file with `context="bash"` through `sfm.find_protected_mention_detail` (`utils/secret_file_matching.py`), which applies the aggressive glob-overlap heuristics (`_glob_token_overlaps_stem`, `_glob_intersection_mention`) to every shell word, not only words in a path-operand position. Which heuristic fires on the word `bash` or the `.inc.bash` basename is unverified here (a direct `find_protected_mention_detail` repro was itself denied by the guard); the first red test must pin it.

**Severity**: BLOCKING for fedora-desktop.1 (cannot author plan scripts); High generally.

**Root cause (pinned by a red test, branch `fix-n709-secret-guard-bootstrap`)**: no glob-overlap heuristic fires, and `*.secret*` is only the FIRST configured pattern (`_overflow_mention` returns `patterns[0]`). The bootstrap's computed `cd` makes every link-holding project directory a base (`_DirectoryWalk.indeterminate`); past `LINK_DIRECTORY_CAP` (16) of them a relative word that `CwdSet.could_be_link` is a finding. `CwdSet._listing` classified entries with a link-following `entry.is_dir()`, so ONE pair of links pointing at each other (ELOOP) turned the whole directory into "unlistable", which counts for EVERY word. Reproduced in this repo: another agent's scratch held such a loop, and the deny carried the "moves into more than 16 existing directories" sentence, the token being simply the first relative word (`cat`, `cd`, `bash`). Whether fedora-desktop.1 has a loop, a truly unlistable directory or an unfinished link scan is unconfirmed: ask whether their deny carries that sentence and whether a link loop lies under the project.

**Residual (not fixed here, by design)**: a directory `scandir` really refuses, or an unfinished link scan, still denies every relative word after a computed `cd`, command names included. Exempting command-position words is a wider change (`./x`, `. x`, a PATH holding `.`) and is left for its own review.

**Status**: ✅ Fixed and merged (PR 228, a3486b47b, after an independent security review and a green full CI run). `_listed_kind` classifies per entry: a loop is a link that is no directory (as `_link_kind` already says), an entry whose link-ness cannot be told counts as a link to a directory, and a refused `scandir` still counts for every word. Tests: `tests/unit/handlers/pre_tool_use/test_secret_file_guard_link_loop.py` (bootstrap from the Plan 00213 template on both routes, `cd "$D"`/`bash`/`mkdir` allowed; loop-link names, a link beside the loop to a protected dummy, a protected path and an unlistable directory still denied). Original brief: red tests (1) a script holding the standard bootstrap line (and the `cd "$VAR"` and `mkdir` shapes) authors cleanly under `*.secret*`; (2) a script that really names a protected path (`cat ./prod.secret.env`, a quoted path string, a glob that truly expands to a protected file via the index) is still denied; (3) a glob token such as `*.secret*` or a basename-overlap match is judged only against PATH operands (an argument of a path-taking verb, a redirect target, a `source`/`.` operand after expansion), never against arbitrary words, variable names or command names. Then restrict the overlap heuristics to path-operand tokens. See N696, N698.

### N710 — secret-file guard treats a glob as a glob only in the FIRST path part: `cat kit/*/late` and `cat b?n/late` bypass the link check

**Source**: independent Opus review of PR 228 (`subagent-reports/261123-opus-independent-review-pr228.md`, finding 1). The reviewer's claim, UNVERIFIED here. Pre-existing; NOT caused by PR 228.

**Evidence (reviewer's)**: from the project root with no `cd`, `cat kit/*/late` and `cat b?n/late` are allowed, while the literal `cat kit/bin/late` (where `late` links to a protected dummy file) is denied. The guard only handles a glob in the first path part (`secret_file_matching.py`, the `could_be_link` function), so a glob in a later part skips the link/realpath check.

**Severity**: HIGH (security): a protected file's contents can be read through a link by a glob the guard does not expand.

**Status**: ⬜ Open. Needs an Opus fix plus independent review. Test-first fix proposal: red tests (1) a glob in ANY path part is expanded and each match judged by the link/realpath check, or the command fails closed; (2) literal paths behave unchanged; (3) a glob that matches nothing behaves unchanged. Then fix `secret_file_matching.py` to satisfy them.

### N711 — a stand-in that declines with nothing changed commits a journal entry each time (about 47 times, 80 unpushable commits on one seat)

**Source**: lts-infra.1 relay (peer note, authority none; the evidence is theirs and UNVERIFIED here). Seat: dc's hooks-daemon seat, 18-23 Nov, Plan 00616's stand-in.

**Evidence (reported)**: while the seat was awaiting-human on a push-permission block, the stand-in fired about 47 times; each firing committed a "the Nth stand-in declined" journal entry. With hourly pull merges that left about 80 commits that could not be pushed.

**Severity**: Medium (history noise, unbounded growth while blocked).

**Status**: ⬜ Open, non-blocking, queued behind v2. Test-first: red test that a stand-in whose ruling is "declined, nothing changed since the last decline" writes no journal entry (or one entry at most, then none until state changes) and backs off its own cadence; green by comparing against the last recorded decline.

### N712 — a seat blocked on a push it cannot make says so only on its own screen

**Source**: same relay as N711 (UNVERIFIED here).

**Evidence (reported)**: the push-permission block on that seat for five days was visible only in the seat's own session, not on the bus or in the questions room.

**Severity**: Medium (a blocked seat is invisible to the people who could unblock it).

**Status**: ⬜ Open, non-blocking, queued behind v2. Fix shape: when a push is denied by permission and the seat is awaiting-human, post one short bus report (through the coordinator, per the team's rules) naming the branch and the block, once per distinct block, not once per tick. Related to the Plan 00636 owner-wait Stop guard (owner notification on the bus).

### N713 — acceptance probe `test_every_executable_probe_matches_its_expected_decision_and_reason` is INCONCLUSIVE when the Kotlin linter hits its 15 s wall-clock budget on a loaded CI runner

**Source**: PR 228 CI, run 45216027109, py3.11 acceptance leg, failed twice on the same probe (`subagent-reports/261123-ci-fail-228-acceptance.md`); earlier PRs hit the same timeout. The PR changes nothing on the lint path.

**Severity**: Medium (blocks merges until a re-run lands; costs a diagnosis each time).

**Status**: ⬜ Open. Test-first: a probe whose only obstacle is a linter time-out should either use a budget scaled to the runner or be reported as skipped-with-reason rather than failing the leg; keep a probe that genuinely mis-decides failing.

### N714 — the branch-pool warning keeps naming a branch that `branch-keep` already marked kept

**Source**: fedora-desktop.1 relay via lts-infra.1 (peer note, authority none; UNVERIFIED here).

**Evidence (reported)**: the pool warning keeps naming `private-names-no-first-word` as the branch to finish after `branch-keep` marked it kept with a reason. The sweep honours the keep and `branch-preflight` allows creation, so the warning's pointer is stale.

**Severity**: Low (misleading advice, no block).

**Status**: ⬜ Open, non-blocking, queued behind v2. Test-first: red test that a kept merged branch is not named in the pool warning's "Finish or remove first" line; green by sharing the keep filter the sweep already applies.

**Addendum (fedora-desktop.1 relay, UNVERIFIED there; the same shape was seen in this seat on 2026-11-23)**: the warning names `branch-sweep --clean --remote --apply` as the fix even where the sweep refuses the branch (a container seat whose worktree is at a host path absent from the container, an origin copy that is unmerged, or a worktree under `.claude/worktrees/` holding unarchived scratch that only a terminal `worktree-reap --reap` can clear). Also, `branch-keep` marks a branch kept but the pool count still includes it, so keeping does not relieve the cap. Until the owner's Q66 housekeeping ruling is built, a terminal `worktree-reap --reap` is the only route that clears such a worktree; the owner's ruling is that housekeeping must never need a human, so this case is linked to Plan 00627 Task 6B.1 (an agent-run reap of a merged branch whose worktree holds only proof-cleared scratch, with a test that the pool count drops). The warning should name an action the seat can actually take, or say plainly that the host or the owner has to act.

### N715 — `branch-sweep` blames a removal for "1 path a removal would lose" when the worktree path is absent or unreadable

**Source**: same relay (UNVERIFIED here).

**Evidence (reported)**: a worktree registered at a path that is missing from the container is reported as holding "1 path a removal would lose"; the real cause is that `git status` cannot enter the folder.

**Severity**: Low (wrong diagnosis; the safe default of keeping it is right).

**Status**: ⬜ Open, non-blocking, queued behind v2. Test-first: red test that a registered worktree whose directory is absent or unreadable is reported as "path missing or unreadable", not as unsaved work; fail closed (keep it) unchanged.

### N716 — secret-file guard globbing is narrower than bash for `nocaseglob`, extglob words the regex cannot capture, and implicit `dotglob`

**Source**: independent Opus review of PR 230 (`subagent-reports/261123-opus-independent-review-pr230.md`, findings 1, 2 and 3). The reviewer's reproducers are bash-confirmed by the reviewer and UNVERIFIED here. All three are pre-existing: main allows every reproducer too. PR 230 (N710) deliberately does not fix them.

**Evidence (reviewer's)**, run from a project root where `kit/bin/late` (and `kit/.hid/late2`) link to a protected dummy file:

1. `nocaseglob` is never modelled (`_component_regex` and fnmatch match case-sensitively; `default_glob_semantics` in `shell_snapshot.py` only considers `globstar` and `dotglob`). Allowed on both routes, with and without the index: `shopt -s nocaseglob; cat kit/B?N/late`, `shopt -s nocaseglob; cat kit/bin/L*`, `shopt -s nocaseglob; cat kit/[B]in/late`, `shopt -s nocaseglob; cat K*/bin/late`.
2. Extglob words that `_EXTGLOB_WORD` (run over `mask_quoted` text) does not capture whole, so the expansion is never reached. With `shopt -s extglob` on its own line, allowed on both routes: `cat "k"it/@(bin|zz)/late` (captured `"it/@(bin|zz)/late`), `cat k\it/@(bin|zz)/late` (captured `t/@(bin|zz)/late`), `cat kit/@("bin"|zz)/late` (nothing captured), `cat kit/@(b@(i)n)/late` and `cat kit/*(@(b)in)/late` (only the inner group), and `env BASHOPTS=extglob bash -c 'cat kit/@(b@(i)n)/late'` (nothing captured).
3. Implicit `dotglob`: `_SWITCHES_OPTIONS` (`shell_snapshot.py`) recognises only `shopt` and `-O`/`+O`. Allowed on the Write-script route and on the Bash route without an index: `GLOBIGNORE=zz; cat kit/*/late2` and `env BASHOPTS=dotglob bash -c 'cat kit/*/late2'`. With a fresh index the Bash route denies only through the index fallback. Not bash-checked: `env BASHOPTS=globstar bash -c 'cat kit/**/late3'`.

**Severity**: HIGH (security): each reads a protected file through a link by a glob the guard reads more narrowly than bash.

**Status**: 🔄 Fixed on branch `fix-n710-secret-guard-glob-later-parts` (round N716, report `subagent-reports/261123-opus-builder-n716.md`), together with the PR 230 delta review's findings 1 and 2 (a POSIX class after the first bracket member; `[^` inside an open bracket). Awaiting review and merge. Original direction: fix by widening only, test-first: (1) case-insensitive component regexes whenever the command or script can enable `nocaseglob` (any `shopt`, `-O`, `BASHOPTS`) or bash defaults are uncertain; (2) fail closed on any unquoted `[?*+@!](`, take the whole word as the real tokenizer splits it, dequote it and widen every extglob component to any name, never carving the word with a regex; (3) count an assignment to `GLOBIGNORE`, or `BASHOPTS` in the environment, as switching options, the way `shopt` does now.

### N717 — perf sweep `test_a_big_alias_chain_is_judged_quickly` passes its 1.5 s bound by a thin margin on CI

**Source**: PR 230 CI, run 45246717371, job "Performance sweeps": failed at 1.518 s against `scaled_cpu_seconds(1.5)`, the first test of `test_subagent_full_qa_blocker.py` to run in a 65k-item collection. Main's perf sweep passed on the run before (job 137929069171).

**Evidence**: the test exercises `subagent_full_qa_blocker.find_full_qa_invocation` only; a profile of the call spends no measurable time in `secret_file_matching` (PR 230's module), and locally the call takes 0.08-0.12 s on both main and the branch. So the CI time is runner load or heap size, not the change under test.

**Severity**: Low (an intermittent red check that costs a diagnosis and a re-run).

**Status**: ⬜ Open. Do not loosen the bound blindly: first measure on CI whether the first-in-file position (cold caches, a large heap after collecting 65k items) explains the time, e.g. by warming up with one small call before timing.

### N718 — for a non-root user, a mid-word glob after a variable (`cat $V/*/name`) is always denied once the glob walk reaches `/root`

**Source**: PR 230 CI, run 45254007557, both unit legs (`subagent-reports/261123-pr230-unit-failure.md`). The test failure is fixed on the branch by making the test hermetic. The behaviour below is left as it is.

**Evidence**: the guard also judges `$V/*/name` with `$V` empty, so it judges `/*/name`, and `_GlobListings._probe` lstat-s `/<each top-level dir>/name`. As non-root, `lstat('/root/name')` is EACCES, and that fails closed (`a globbed word passes a directory or an entry that cannot be read`). This is consistent with the literal route's N663 rule (`cat /root/name` also fails closed), but every `$V/*/name` command becomes a false positive on a normal, non-root host. bash's own glob reads that EACCES as "no match". Sibling: `test_bash_command[double_star_glob]` in the hostile-input sweep walks the real `/`, so its verdict is host-tree dependent. It passes CI at `GLOB_LISTING_CAP` 4096, flips locally at 600, and `chdir` cannot isolate it.

**Severity**: Medium (usability; fail-closed, so not a leak).

**Status**: ⬜ Open. Decide whether an EACCES on a probe of a spelled path (not a listing) counts as no match, mirroring bash. If yes: test-first, uid-independent (monkeypatch `os.lstat` to raise EACCES), keep a reachable link denied, and get a security delta review because it loosens a fail-closed branch.

### N719 — the protected-file index's glob matcher is a second shell-pattern reader, still case-exact and not bracket-aware

**Source**: builder of N716 (`subagent-reports/261123-opus-builder-n716.md`). N716 put every shell-pattern match in `secret_file_matching.py` through one bracket-aware, case-aware reader. `protected_file_index.glob_matches` and `directories_matching` (`_glob_parts`, `_segments_match`) were out of that scope and were not changed.

**Evidence**: not reproduced as a leak. The index is a cache. The N716 tests show that every N716 reproducer is denied with the index switched off, so the walk and the spelling checks, not the index, carry the verdict. Two shapes are not modelled anywhere: a range read under a non-ASCII collation when `globasciiranges` is off (`[a-c]` can then match `B`), and `${x:-word}` defaults (the N710 review's finding 7).

**Severity**: HIGH. N720 item 1 is the reproducer this entry lacked: `shopt -s nocaseglob; cat kit/lib/[I]D_RSA` reads the file.

**Status**: 🔄 Fixed on branch `fix-n710-secret-guard-glob-later-parts`, together with N720 item 1 (builder report `subagent-reports/261124-n720-plain-defects-opus-builder.md`); awaiting independent review.

- **The index matcher.** It now also matches a pattern component case-blind unless bash's defaults are certain (`_segments_match(..., ignore_case=not default_expansion)`). A component with no pattern characters is still compared exactly, as bash compares it.
- **Not routed through `_component_regex`.** That reader widens a POSIX class to any name, and against on-disk files that denied every class-bearing glob in the file's directory. The index keeps its own class-aware reader, with a case-blind reading added.
- **`globasciiranges`.** It is now a required snapshot option and must be recorded ON.
- **Still not modelled:** the `${x:-word}` default.

### N720 — secret-file guard: residual bypasses found by the independent review of PR 232 (all also allowed on main; PR 232 is a strict improvement)

**Source**: `subagent-reports/261123-opus-independent-review-pr232.md` (each checked in real bash 5.2 against dummy files; reproducers in the report).

**Evidence**: (1) HIGH `shopt -s nocaseglob; cat kit/lib/[I]D_RSA`: a one-character bracket expands to the literal name and every later check, the protected-file index included, compares case-exactly (reaches the protected-file index's own case-exact matcher, ledgered as N719 in PR 232's branch; the entry lands with that PR). (2) HIGH a POSIX class not first in its bracket (`[x[:lower:]]d_rsa`) is allowed on the Write-script and no-index routes: the older reader `_BRACKET_EXPRESSION_RE` (`secret_file_matching.py` ~885) is still used, so "one translator for every match" is not yet true. (3) HIGH the option-switch keyword list is bypassable: built command name (`X=sho; ${X}pt -s dotglob`), quote or escape inside a keyword (`sh''opt`, `GLOB''IGNORE`), `printf -v`, `trap ... DEBUG`, `-O` in a flag cluster (`bash -xO dotglob`), `--rcfile`, `.` after `builtin`/`command`/`!`/`time`/`if`/`while`/`elif`. (4) HIGH an extglob word beside a size limit (nesting depth 20 or more, large brace expansion): the guard allows with an advisory because its "glob left unjudged" check does not count `@(...)`; the builder's "IncompleteScanError, which the guard denies" is never reached on the Bash route. (5) MEDIUM extglob or glob with no literal `(` in the text: `$'...@\x28bin\x29...'`, or a pattern held in a variable (`P='b?n'; cat kit/$P/late`). LOW: `awk '!(NR%2)'` is denied only when the cwd or project root directly holds a link to a protected file; a reversed bracket range logs a full traceback; `globasciiranges` is not one of the options the snapshot check requires.

**Severity**: HIGH (security): a protected file's contents can be read through a link.

**Status**: 🔄 Partly fixed and merged via PR #249 (two independent security reviews, `D-RULE` and `D-SEC`, found no loosened rule). The builder report is `subagent-reports/261124-n720-plain-defects-opus-builder.md`. Fixed items:

- **Item 1, with N719, for a bracket in the FINAL name only.** A finite bracket's expansions are compared case-blind whenever bash's defaults are not certain. A one-character bracket in a DIRECTORY component (`kit/[L]IB/*`) is still allowed under `nocaseglob`: it is filed as N728, in the ledger section that PR #250 adds.
- **Item 2.** A bash-aware bracket reading is added to the old one, in the stem residue and in the two-glob intersection.
- **Item 3, `-O` in a flag cluster only.**
- **Item 4.** An extglob opener counts as a glob after a scan gives up, and extglob words are judged before the brace stream.
- **LOW items.** A reversed range no longer raises. `globasciiranges` is now required.

Still open:

- **The rest of item 3.** It waits on the doctrine amendment (`ARCHITECTURE.md:866-867`) and on the decision report `261124-security-decisions-q66-n720-fable.md` (Decision B).
- **Item 5.**
- **The `awk` LOW item.**

Direction to consider for the open items (owner design call, since it trades usability): the guard enumerates option-setting syntax, and an enumeration cannot be complete (item 3 is unbounded). A fail-closed alternative is to deny any command whose glob-relevant shell state cannot be established statically (dynamic command names, `eval`, `trap`, `printf -v`, `-O`, `--rcfile`, `source`, `.` in any position) when a protected-file link exists under the project, and to keep the narrow allow for the plain commands of normal repo work. Test-first with the review's reproducers; then an independent security review.

### N721 — R-GIT-WORKTREE-REMOVE-FORCE calls a tracked file lost although a remote ref holds its exact content

**Source**: relayed by lts-infra.1 (peer, authority none) from fedora-desktop.1's dogfood run; not yet reproduced from this seat.

**Evidence**: the guard refuses to remove a detached throwaway worktree whose only change is a tracked file byte-identical to that file in a commit a remote ref already holds (pushed c46c73154). Example left in the fedora-desktop checkout: `untracked/worktrees/ledger-red`, detached at b04f60855, one deleted test file. The refusal's advice (`destructive_git.py:1090`) reads "Commit, push or deliberately delete each listed path"; committing clears a tracked path, but the delete option cannot, because a deleted tracked file is still a dirty path. Dirty tracked paths come only from `git status --porcelain` (`branch_cleanup.py:462-465`) with no remote-ref check; remote containment is applied to the worktree HEAD only (fact-check `subagent-reports/261124-fact-check-n721.md`).

**Severity**: LOW (usability): a safe removal is refused and one of the three stated remedies (delete) cannot work for a tracked file. Not a safety hole (the guard errs towards keeping work).

**Status**: ⬜ Open. Expected: content reachable from a remote ref counts as not lost, and the advice names a route that works for tracked files (restore or commit the path, or remove once the content is proven pushed). Reproduce first with a detached worktree and a deleted tracked file whose pre-deletion content a remote ref holds; test-first; the change loosens a deletion guard, so it needs an independent security review before merge.

### N722 — owner-wait Stop guard: a daemon deny followed by real work keeps the one-shot pass (found by the delta review of PR 234; the old code had it too)

**Source**: delta review of PR 234; the reproducing input is the strict xfail test added to `tests/unit/handlers/stop/test_owner_wait_followups_n4_n5_n6.py` by that PR.

**Evidence**: `owner_wait_stop_guard.py` (~line 520) passes a stop whenever every block after the guard's own refusal starts with `BLOCKED [R-`, and never checks whether the model did work after that block. Input: the guard refuses a wait; the model bumps and re-stops with a rhetorical question; R-STOP-TAUTOLOGICAL-QUESTION denies; the model works for 38 tool turns; it then stops on a new unposted Q62 wait: ALLOWED. Every Stop deny that sends the model back to work (QA failure, branch guard, cron) opens the same hole. Related, lower: a `queued_command` entry with no `commandMode` field is not counted as a prompt, so the old refusal stays in the chain (one extra pass, fail open for one stop). Releases: PR 234 closes the goal-continuation and queued-prompt cases; this one stays.

**Severity**: MEDIUM: an unposted owner wait can end a coordinator stop without the bump, once per chain.

**Status**: ⬜ Open. Direction: keep the pass across a daemon deny only when no work turn follows that deny, or when the current wait cites the same threads the guard refused; auto_continue_stop's own chain logic must not start refusing against it (the existing `test_no_third_refusal_in_the_chain` guards that). Test-first from the probe; flip the strict xfail.

### N723 — `mkplan.bash --journal` prints "wrote a action entry" (wrong article)

**Source**: relayed by lts-infra.1 (peer, authority none) from fedora-desktop.1; not yet reproduced from this seat.

**Evidence**: the confirmation line uses a fixed "a" before the category name, so the category `action` reads "wrote a action entry" (should be "an action"). The script is `CLAUDE/Plan/mkplan.bash` (daemon-owned; the bundled template must stay byte-identical). PR 235 (Phase 3) edited the same script and has merged, so the fix is unblocked.

**Severity**: LOW, cosmetic.

**Status**: ⬜ Open. Test-first: a test that every category's confirmation line reads correctly (a/an by first letter); fix in the deployed script and the template together.

### N724 — owner_directives_register: two low findings from the independent review of PR 237

**Source**: independent review of PR 237 (Plan 00636 Task 2.2); both are non-blocking and the review approved the PR.

**Evidence**: (L1) `handlers/user_prompt_submit/owner_directives_register.py` ~184-189: when a seat is not armed (a worker), its prompt counter is never stored, so the seat is re-probed on every human prompt instead of every N; the resolver's TTL cache keeps it cheap. (L2) ~175 and ~181: the register is parsed before the machine-prompt check, so a malformed entry logs a WARNING on every prompt, machine turns included; sessions with no session id all share one `unknown` counter.

**Severity**: LOW (log noise and a wasted probe per prompt; no behaviour change).

**Status**: ⬜ Open. Store the counter before the seat check (or cache the not-armed result); parse the register once and cache it, or check for a machine prompt first; key the counter by something safer than the shared `unknown` when the session id is missing. Test-first.

## Added by the Plan 00474 decoupling build (PR 250)

Kept in its own section at the end so it merges trivially beside PR 249's edits to N719 and N720.

### N725 — the CLAUDE.md injector does not honour every handler's relevance

**Source**: decoupling build slice 1 handoff (`subagent-reports/261124-decoupling-build-r1-r8.md`), deferred from audit R5.

**Evidence**: PR 250 gates only the team-only handlers' guidance on `team_seat.teams_in_use`. The ccy-only rows (`R-USAGE-PAUSE-*`, `ccy_supervisor_integrity`, `model_downgrade_recorder`) are still written into the generated guidance of a client with no ccy. Making the injector honour every handler's `get_relevance` would also drop the npm, LSP and supervisor guidance this repository relies on and break the guidance coverage test, so it was not done.

**Severity**: LOW (guidance noise in clients without ccy; no behaviour change).

**Status**: ⬜ Open. Decide per handler whether its guidance is ccy-only, then either extend the narrow `guidance_relevant` gate to those handlers or teach the injector a project-level relevance context. Owner call on which.

### N726 — a malformed non-null duty arms nothing for the lane guard but makes a coordinator unknown

**Source**: decoupling build slice 1 handoff, rulings D1 and D2.

**Evidence**: `utils/teamchat_seat.py` `_merge`: a garbled duty (`"Host!"`, `["host"]`) downgrades a `coordinator` row to role UNKNOWN (review F2's caution: a garbled value might be a host), while `duty_gate(host)` reads the same value as undeclared and leaves the host lane guard silent. Deliberate, but asymmetric.

**Severity**: LOW (only a malformed teamchat reply reaches it).

**Status**: ✅ Fixed on the PR 250 branch (review finding 2, audit ruling D2 applied as written). `_merge` stops a coordinator only beside a declared `host` duty; `duty_malformed` is gone, so a garbled duty is undeclared for both gates. A role null in a resolved seat still reads unknown (D5).

### N727 — `reset_shared_resolvers()` is not called on a daemon config reload

**Source**: decoupling build slice 1 handoff (R4).

**Evidence**: `utils/teamchat_seat.py` keeps one shared resolver per `(ttl, detection)`. A config reload builds new handlers but leaves the old resolvers (and their resolved-session memory) in the module map. A `team_seat` change keys a new resolver anyway, so no stale verdict is served; it is memory hygiene only.

**Severity**: LOW.

**Status**: ⬜ Open. Call `reset_shared_resolvers()` from the reload path, test-first.

### N728 — secret-file guard: under `nocaseglob` a one-character bracket in a DIRECTORY component still reads a protected file (D-SEC finding on PR 249; pre-existing, not a regression)

**Source**: D-SEC review of PR 249 (`fix-n710-secret-guard-glob-later-parts`).

**Evidence**: `shopt -s nocaseglob; cat kit/[L]IB/id_rsa` and `cat ki[T]/lib/id_rsa` (any one-character bracket in a directory component, the file name spelled exactly) read the protected file and are allowed on every route. On PR 249's branch, `utils/secret_file_matching.py` ~3769-3772 hands the protected-file index only the bracket-EXPANDED forms (`kit/LIB/...`), and the expanded form is compared case-exact in the directory component, so it misses `kit/lib`. Also allowed on main.

**Severity**: HIGH (security): a protected file's contents can be read.

**Status**: ⬜ Open. Fix idea: also give the index the UNEXPANDED spelling when bash's defaults are not certain, so its own case-blind bracket reader judges the component. Test-first with both reproducers, then an independent security review.

**Wording correction owed**: PR 249's N719 status and N720 item 1 entries say the case-blind bracket hole is "Fixed". That overstates it: the fix covers a bracket in the file-name component only. When PR 249 merges, reword both to "fixed for the file-name component; a directory-component bracket is still open (N728)".

### N729 — secret-file guard: older gaps on main (D-RULE finding)

**Source**: D-RULE review during PR 249.

**Evidence**: all allowed on main today:

- extglob forms enabled by `bash -O extglob`: `cat kit/lib/@(i)d_rsa`, `cat !(*.log)`;
- `[a-z]*` and `I?_RSA` on the Write-script route (`R-SECRET-SCRIPT-AUTHOR`) and on the route that runs with no protected-file index.

**Severity**: MEDIUM to HIGH (security): each reads, or authors a script that reads, a protected file.

**Status**: ⬜ Open. Route both paths through the same glob reader the Bash route uses after PR 249, test-first, then an independent security review.

### N730 — `human_approval_check`: the real runner decodes with replacement characters, so a record with a bad byte inside `text` or `headline` is accepted (PR 246 note)

**Source**: PR 246 review note (Plan 00634).

**Evidence**: the verify runner decodes `teamchat verify` output with `errors="replace"`, so an invalid UTF-8 byte inside the `text` or `headline` field becomes U+FFFD and the record still parses as valid. Neither field takes part in the decision (the line's text is never kept or logged), so no verdict changes.

**Severity**: LOW (contract strictness only).

**Status**: ⬜ Open. Either decode strictly and refuse the record, or document that the two fields are ignored. Owner call; no behaviour change is needed for safety.

### N731 — `HANDLER_REFERENCE.md` still names pingbus v1 for `owner_wait_stop_guard`

**Source**: PR 250 review-fix, finding 6.

**Evidence**: the handler's module docstring no longer names a bus program. `docs/guides/HANDLER_REFERENCE.md` (the `owner_wait_stop_guard` "Unreadable bus" paragraph) still describes the `auto` behaviour "on pingbus v1". The adapter (`utils/owner_wait_bus.py`) may name its bus, so it is not in scope.

**Severity**: LOW (human doc wording only).

**Status**: ⬜ Open. Reword the paragraph so it says "a bus whose notify flag cannot be read", as the docstring now does.

### N732 — scratch archive: POSIX ACLs and `security.capability` are lost on restore and are not refused

**Source**: Plan 00627, Task 3.9 finding 3 fix (PR 251).

**Evidence**: `walk_tree` (`core/scratch_archive_claim.py`) records only `user.*` xattr names, and `refuse_unrestorable` refuses an entry holding one. The archive format keeps no xattrs at all, so `system.posix_acl_access`, `system.posix_acl_default` and `security.capability` are dropped the same way by a pack and restore, and no check sees the loss.

**Severity**: MEDIUM (silent permission loss on restore; rare in scratch).

**Status**: ⬜ Open. Extend the probe to every xattr namespace the archive cannot carry and refuse the entry, test-first.

### N733 — scratch resume-after-restore test was never seen failing against the old code

**Source**: Plan 00627, Task 3.9 finding 2 fix (commit d91e326b3, PR 251).

**Evidence**: `TestResumeAfterARestore` (`tests/unit/core/test_scratch_archive_remove.py`) was written with the fix, but the conftest source-tree guard refuses to import another checkout's `src`, so the run against main's code that would have shown it RED never happened. The test may pass on the old code too.

**Severity**: LOW (test strength unproven; the fix itself is reviewed).

**Status**: ✅ Closed. The independent PR 251 security review (`CLAUDE/Plan/00627-scratch-management-ttl-and-filing/subagent-reports/261124-pr251-security-review-opus.md`, finding F4, probe `p3_n733_old_behaviour`) neutralised the `packed_at` check and reran the test's sequence: the outcome was `removed` where the test asserts `renamed-back`, so the test is RED on the old behaviour. The `packed_at` check was later replaced by binding the record to the latest claim's `archive_id` (review F1/F2); the test now guards that binding and stays green under it.

### N734 — other `worktree_blockers` callers keep the check-to-removal gap finding 4 narrowed in `reap_worktree`

**Source**: Plan 00627, Task 3.9 finding 4 fix (commit 24399b596, PR 251).

**Evidence**: `reap_worktree` now reads the blockers again as its last step before `git worktree remove`. The other callers, `branch_cleanup.py` (around lines 1007 and 1195) and the WorktreeRemove handler, still check once and remove later, so a scratch note written in between is deleted unarchived.

**Severity**: MEDIUM (data loss window, narrow).

**Status**: ⬜ Open. Move the re-read into the shared removal path so every caller gets it, test-first.

### N735 — a main-checkout `scratch-sweep --apply` judges worktree-packed archives by the main checkout's claims

**Source**: Plan 00627, DESIGN.md Task 6.2 row (commit 444c9a265, PR 251).

**Evidence**: a linked-worktree run now expires nothing. A main-checkout run still expires an archive packed from a worktree (same `untracked/scratch` prefix; its `checkout` field names the worktree) judged by the main checkout's claims and references, so a live worktree's referenced archive can expire.

**Severity**: MEDIUM (owner decision needed).

**Status**: ⬜ Open, owner question: what may expire the archives of a live worktree, and of a removed one?

### N736 — scratch liveness: a file held open from another mount namespace is not seen as in use

**Source**: Plan 00627, independent PR 251 security review finding F3 (PLAUSIBLE; not tested, `unshare` returned EPERM on the review host).

**Evidence**: `_descriptor_paths` and `_mapped_paths` (`core/scratch_liveness.py`) and `entry_in_use` (`core/scratch_archive_facts.py`) compare the TEXT of `/proc/<pid>/fd/<n>` links and `/proc/<pid>/maps` paths with the entry's path. That text is the path in the holder's mount namespace, so a container started with `docker run -v "$PWD":/app` holding `/app/untracked/scratch/x/f` never matches, and the entry can be claimed, packed and removed under it. The cwd check has the same limit, so this is not a regression of PR 251.

**Severity**: LOW (needs a process in another mount namespace holding a scratch file across a sweep).

**Status**: ⬜ Open. Candidate fix from the review: compare identities instead of text, `os.stat(f"/proc/{pid}/fd/{n}")` (follows the magic link to the real inode in any namespace) matched on `(st_dev, st_ino)` against the entry's walked inodes, test-first. The limit is stated in DESIGN.md's open-file row.

### N737 — adopt: a removal that relies on an adopted archive must record a claim carrying that archive's id

**Source**: Plan 00627, independent PR 251 review finding S1 (the adopt-STUCK branch of `resume_claimed` was removed). Also folds in review nit N2: `/proc/<pid>/maps` escapes a newline in a path as `\012`, so such a path never matches (see N736, which matches by identity instead).

**Evidence**: `ClaimEvent` (`core/scratch_archive.py`) says a claim of an adopted original must carry the adopted archive's id, and `resume_claimed` proves a claimed tree only by the archive the latest claim names. The only claim writer, `_apply_row`, always uses a fresh id, and nothing in `src/` calls `adopt()` or `finish_adoption()`; only tests do. Once adoption is wired, a removal that relies on the adopted archive without a claim naming it is never proven by that archive on resume: an interrupted claim is renamed back (safe, nothing lost), but the adopted archive never authorises the removal.

**Severity**: LOW (no producer yet).

**Status**: ⬜ Open. Enforce the binding where adoption is wired: record the claim with the adopted archive's id, test-first (an interrupted claim of an adopted entry is finished, not renamed back).

### N738 — llm_qa changed: a changed file classed too-broad fails the whole run with no rule able to clear it

**Source**: Plan 00641 targeted QA, 25 Nov. Not filed upstream: the issue-report generator refuses a citation outside `src/claude_code_hooks_daemon/`, and this is the repository's own QA script.

**Evidence**: `./scripts/qa/llm_qa.py changed` ran 3187 tests with 0 failures and reported 42 of 43 checks passed, because `core/branch_cleanup.py` was classed `too-broad` and unmapped. The verdict text (`scripts/qa/llm_qa.py:1147`, reason set in `scripts/qa/run_changed_tests.py:137`) says no `changed_tests_map.yaml` rule can narrow it and to pass `--allow-unmapped`. A change to that file can therefore never give a clean targeted run.

**Severity**: LOW (CI runs the full suite, so nothing ships untested).

**Status**: ⬜ Open. Decide whether a too-broad file should select the whole suite, or be advisory, instead of failing a run whose selected tests all pass.

### N739 — scratch liveness: the non-dumpable agent exemption (PR 258) left three review findings

**Source**: Plan 00627, independent review of PR 258 (APPROVE, three non-blocking findings).

**Evidence**: `src/claude_code_hooks_daemon/core/scratch_liveness.py` `read_process_cwds`: the docstring still says any other failure, permission included, is reported, which is no longer true; the skipped pid is logged with a made-up `OSError(pid)` instead of the real errno; `tests/unit/core/test_scratch_liveness.py` has no `gpg-agent` case and no case where `comm` is unreadable, which is the branch that keeps the fail-closed rule.

**Severity**: LOW.

**Status**: ✅ Fixed on branch `fix-scratch-liveness-review-findings`: the docstring names the exemption, the real exception is logged, and the `gpg-agent` and no-readable-`comm` cases are tested.

### N740 — `lsp_noise_checker` ignores `daemon.languages` and always detects the project's languages

**Source**: Plan 00586 Task 1.2 (B), independent review of the PR 271 diff (non-blocking, pre-existing).

**Evidence**: `src/claude_code_hooks_daemon/handlers/session_start/lsp_noise_checker.py` (about lines 273 and 280) calls `RelevanceContext.probe(root)` with no `declared_languages`, so at runtime it always detects languages from marker files and ignores even a non-empty `daemon.languages`. Only `cmd_optimise_checklist` (`daemon/cli.py` near line 9477) passes the declaration.

**Severity**: LOW. It changes what an advisory reports, never what is enforced.

**Status**: ⬜ Open. Decide whether the checker should read the declared languages the way the optimise checklist does.

### N741 — the plan-number guard lets some plan-root discovery through

**Source**: Plan 00586 Task 1.5 (E), independent review of PR 273 (observation, not a claimed defect).

**Evidence**: `PlanNumberHelperHandler.matches` allows `ls -1 CLAUDE/Plan | awk '/^[0-9]+-/'` and `ls -d CLAUDE/Plan/005* | awk ...`, which both read plan-folder names off the root, while it denies `ls CLAUDE/Plan | awk -F- '{print $1}' | sort | tail -1`. The guard keys on a sort-and-take-last idiom, so an `awk`-only listing of the root slips past it.

**Severity**: LOW. The guard exists to stop a number being guessed from a folder scan; a listing alone picks no number.

**Status**: ⬜ Open. Decide whether a plain listing of the plan root should be advised or stay allowed.

### N742 — a relocated or moved handler's manifest suggestion is dropped, not redirected

**Source**: Plan 00586 Task 1.1 (A), independent review of PR 274.

**Evidence**: `handler_key_is_gone` (`install/handler_key_audit.py`) drops a manifest `added` or `changed` entry whose handler is retired, relocated or registered under another event. For a relocated handler the new home is known (`RELOCATED_HANDLERS`, `target_path`), and no manifest has an entry under `pseudo_events.*`, so a client upgrading across the move is told nothing about the handler's current key; before the change they were pointed at a dead key.

**Severity**: LOW. The upgrade already moves an existing entry to its new home; only the "you could enable this" suggestion is lost.

**Status**: ⬜ Open. Decide whether the advisory should suggest the relocation target path instead of dropping the entry.

### N743 — the destructive-git guard denies the words of a restore command printed by `printf`

**Source**: Plan 00586, a teamchat report written with `printf '...' | teamchat report` that named the restore command in prose.

**Evidence**: `printf 'Left: D ... and F (git restore of an empty working copy)\n' | teamchat report --team lts-ops` was denied with R-GIT-RESTORE, and the same message reworded to avoid the three words went through. The cause is not yet established. `test_destructive_git_printed_text.py` pins other printed-text shapes (echo, captured or formatted output); whether it covers a `printf` format string with a literal `\n` ahead of the words is for the reproduction to settle.

**Severity**: LOW. It blocks a harmless report; the wording workaround is cheap.

**Status**: ⬜ Open. Reproduce with the exact shape in `test_destructive_git_printed_text.py`, then judge a `printf` format string as printed text.

### N744 — the secret-file guard refused a Write because the word "shellcheck" matched a protected-name pattern

**Source**: the fedora-desktop seat, relayed by the coordinator on 2026-11-26. Second-hand: not reproduced here.

**Evidence**: a Write was refused because the word "shellcheck" in its content matched one of the guard's protected-name patterns; the same guard also fired on a chat message that quoted the pattern. Which pattern, and whether the match is on a whole word or a substring, is not established.

Follow-up from the seat (checked by the seat, 2026-11-26): a `teamchat reply` whose message text named a protected glob in prose (the star-dot-secret-star shape) was denied by R-SECRET-BASH-MENTION, "a Bash command whose text mentions a protected path", though it named no file. The first case was a sub-agent's Write of `scripts/qa-temp-exclusive.bash` denied on the token "shellcheck"; the deny text and the matching line were not kept. Same family as N743: a guard reading the words of a message body as if they were a command's operands.

**Seat detail** (2026-11-26 07:44Z, checked by the seat from its sub-agent's transcript): hooks-daemon v3.76.0, default `secret_file_guard` options (`enabled: true`, no options block). A Write of a new `scripts/qa-temp-exclusive.bash` was denied by R-SECRET-SCRIPT-AUTHOR, matched glob star-dot-secret-star, matched token `shellcheck`; the only content naming the word was `# shellcheck source-path=SCRIPTDIR` and `# shellcheck source=lib/go-tool.bash`. Not reproduced on current main (2026-11-26): a Write of a bash file holding exactly those two directives, in this seat's scratch directory, was allowed. So it is either fixed between v3.76.0 and main, or it depends on content or path the seat has not sent (its sub-agent worked round it with `cp` plus `Edit`). The seat also saw a Write denied on a bare `*` token and three Bash denies "because where this command's paths lead could not be worked out"; it offered their tool inputs. The seat then sent every deny's tool input (07:46Z): the full content of the refused `qa-temp-exclusive.bash` Write written verbatim into this seat's scratch directory is ALSO allowed on main, so the `shellcheck` and bare `*` token denies do not reproduce here. Items 3 to 6 of the seat's list (R-SECRET-SCRIPT-AUTHOR and R-SECRET-BASH-MENTION, "where this command's paths lead could not be worked out" twice and "the scan of this command stopped before it finished") are cases `explain-handler secret_file_guard` on main documents as ALLOWED with a loud advisory ("What the guard could not judge is ALLOWED ... never denied"), so v3.76.0 denied what main allows. Conclusion: the unexplained half is a v3.76.0 behaviour that current main does not show; confirm on the next release before closing.

**Severity**: MEDIUM if confirmed: a guard that fires on an ordinary tool name blocks real work with no secret involved.

**Status**: 🟡 Half settled, 2026-11-26. The message-body half is the guard working as documented, not a defect: `explain-handler secret_file_guard` states that any Bash text naming a protected path is denied with no echo or message exemption, and that `*.secret*` is "intentionally broad (a deliberate project decision)". It reproduced here unasked: a `grep` whose pattern held the `*.secret*` glob text was denied (R-SECRET-BASH-MENTION). Loosening it for printed text would be a security-policy change for the owner, so it is not made here; the workaround is to describe the pattern in words that do not contain the glob. The "shellcheck" Write half is NOT explained: none of the default globs (`*.secret*`, `.vault-pass*`, `*.vault-password`, `*vault_pass*`, `id_rsa`, `id_ed25519`) matches that word, so the seat's project config must add a glob, or the Write named another file. Open until the seat's `secret_file_guard` options and the deny text arrive.

### N745 — the staged-lint gate reports false failures on Go analysistest GOPATH fixtures

**Source**: the same relay. Second-hand: not reproduced here.

**Evidence**: at commit, the staged-lint gate reports failures on Go `analysistest` fixtures laid out as a GOPATH tree (`testdata/src/...`), which are not meant to build as ordinary packages. The report says it is advisory only.

Follow-up from the seat: the fixtures were `src-go/qa/rules/testdata/tempexclusive/src/fix/internal/badtemp/bad.go` and `goodtemp/good.go` (commit 748d76986 on the seat's `v2-smoke` branch); their GOPATH-style imports (`fix/internal/...`) are not in the standard library, so a compile check cannot resolve them. The exact printed line was lost. Separately, the seat notes that ad hoc `semgrep` skips `tests/` through its default ignore list, so a repository sweep misses test files unless the list is overridden; the gates are unaffected (an external tool's behaviour, recorded for context).

**Severity**: LOW (advisory), but noisy on every such commit.

**Status**: ✅ Fixed, 2026-11-26. `GoLintStrategy.skip_paths` now includes `testdata/` (the Go tool ignores those directories), which both `lint_on_edit` and the staged-lint gate read. Tests in `test_go_strategy.py` (RED before the change); release note 116.

### N746 — the ccy supervisor script and the provision script rename pid-named temporaries without an exclusive create

**Source**: the same relay. Second-hand: not checked here.

**Evidence**: the seat counts 6 pid-named and 1 fixed-suffix temporaries in the ccy supervisor script and 2 in the provision script, both shipped under `.claude/`, each renamed into place without an exclusive create (it added a semgrep rule, `temp-not-exclusive`, for its own copies). The sources are daemon-owned files an upgrade overwrites.

**Severity**: LOW to MEDIUM: a predictable temporary name in a shared directory can be pre-created by another local user.

**Status**: ◐ Verified, not changed (2026-11-26). Counts hold: `provision.sh` has 2 pid-named temporaries (state record and the killed-sync rewrite); `.claude/ccy/claude-supervise.py` has 5 pid-named, 1 pid-plus-thread-id (`_STATUS_MESSAGE_FILENAME`) and 2 fixed-suffix ones. Every one sits under the project's own `untracked/` (`SYNC_STATE_DIR="$DAEMON_DIR/untracked/..."`; the supervisor writes beside `untracked_dir`), a directory the project owner owns (mode 755), not a shared one, so no other local user can pre-create the name; the stated exposure needs a project directory writable by others. The change is eight edits in an 11k-line supervisor whose atomic writes work today, so it is left until the owner decides the shared-directory case matters or wants the `temp-not-exclusive` rule satisfied. Not a public issue.

### N747 — `project_containment` resolved a relative redirect against the session directory, not the directory the command had changed into

**Source**: the fedora-desktop seat's sub-agent, relayed by that seat on 2026-11-26. Second-hand: not reproduced.

**Evidence**: a command that changed into a subdirectory and then redirected to `../../untracked/...` was denied as a write outside the repository: the guard resolved the target from `/workspace`, the session directory, instead of the subdirectory the `cd` reached. The exact command and deny text were not kept; the sub-agent worked round it with an absolute path. `test_project_containment.py` pins several `cd` shapes (Plan 00586 Task 1.8); whether a `cd` in an `&&` chain followed by a relative `..` redirect is among them is for the reproduction to settle.

**Severity**: LOW to MEDIUM: a false deny of an in-repo write; the absolute-path workaround is cheap.

**Status**: ⬜ Not reproduced (2026-11-26). `cd sub/deep && echo x > ../../untracked/f` and `cd sub && cd deep && echo x > ../../untracked/f` are both allowed by the handler (`TestARedirectIsJudgedWhereTheChainsCdLandsIt`, now pinned), so a relative redirect after an `&&` chain of `cd` moves is joined to where the chain lands. A `;`-joined `cd` is deliberately read both ways (the `cd` may fail), which denies `cd sub; echo x > ../x`; that is the likeliest source of the report. Reopen if the fedora-desktop seat supplies the exact command and the hook `cwd` it ran from.

**Second attempt** (2026-11-26, peer shape from daemon v3.76.0: `cd /workspace/src-go && mkdir -p ../untracked/scratch && timeout 300 go test ... > ../untracked/scratch/t1.txt 2>&1; echo rc=$?; cat ../untracked/scratch/t1.txt`, hook cwd the repository root). **Still not reproduced** on main: with the `cd` absolute or relative, the `mkdir -p ../x` target and the redirect are both joined to `<root>/src-go` and allowed (probe and `test_the_peer_shape_with_an_absolute_cd_is_allowed`, plus `test_the_peer_shape_and_variants_land_inside_and_are_allowed`). `git diff v3.76.0 -- src/claude_code_hooks_daemon/utils/simple_commands.py utils/git_invocation_directory.py` is empty and `project_containment.py` changed only by guidance text (98b034c3b), so no code path differs from v3.76.0. A `;` or `||` after the chain is read both ways by design (the `cd` may fail), so `cd d && mkdir -p ../u; echo x > ../u/f` IS denied; a peer command with a write after such a `;` would give the reported text. Denials pinned (`test_a_relative_write_that_escapes_after_a_cd_stays_denied`, `test_a_cd_that_cannot_be_placed_is_never_guessed_and_says_so`): `../` escape after a cd, `cd ..` above the root, a cd into an outward symlink, an unresolvable `$VAR` cd and `cd -` (advisory, not guessed). Needs the peer's actual `cwd` and whether `src-go` was a symlink or the command had a write after a `;`.

### N748 — Ansible lint reports a missing vault password file as a failure of the edited play

**Source**: the fedora-desktop seat, 2026-11-26 04:05Z, checked by that seat (reproduced on its play `playbooks/imports/optional/common/play-unifi-controller.yml`, commit `fed3f8411` on its `v2-smoke` branch).

**Evidence**: in a ccy container where the vault password file named by `ansible.cfg` (`DEFAULT_VAULT_PASSWORD_FILE`) is absent, `lint_on_edit` runs `ansible-playbook --syntax-check <play>` and denies with R-LINT-FAILURE; the whole output is "The vault password file ... was not found". `git commit` then prints "STAGED LINT GATE: a syntax check FAILED" for the same play. Ansible stops on the missing file before it parses the play, so the play is not at fault: an environment gap is reported as a lint failure of the edit. `src/claude_code_hooks_daemon/strategies/lint/ansible_strategy.py` has no handling for it, while `go_strategy.py` already declares `is_tool_unavailable_output` for the same class (`go vet` outside a module).

**Severity**: MEDIUM: every edit of every play is denied in such a container, and the gate blocks the commit's lint step.

**Status**: ✅ Fixed (2026-11-26). `AnsibleLintStrategy.is_tool_unavailable_output` recognises the output when every `ERROR!` line is the missing-key-file line, so `lint_on_edit` and the staged-lint gate (both read the `ClassifiesToolUnavailable` protocol) degrade to an advisory allow; a syntax error beside it still denies. Release note 117.

### N749 — `secret_file_guard` denied a Python identifier because it contains `vault_pass`

**Source**: observed by this seat, 2026-11-26, while writing the N748 tests.

**Evidence**: an `Edit` of `tests/unit/strategies/lint/test_ansible_strategy.py` was denied with R-SECRET-SCRIPT-AUTHOR, "Matched protected glob: `*vault_pass*`", on the token `test_a_missing_vault_password_file_is_tool_unavailable`, a test method name and not a path. An earlier Bash heredoc naming `/workspace/` plus the dot-prefixed key-file glob was denied by R-SECRET-BASH-MENTION, which is the documented behaviour. The identifier case is the dotted-bare-word class the guidance narrows for `*.secret*` (a bare word counts only when it names an existing file, is indexed, or is the operand of a file-opening command), but `*vault_pass*` has no such narrowing for an underscore identifier in authored source.

**Severity**: LOW: renaming the identifier works round it. It makes tests about vault handling awkward to name.

**Corroboration** (2026-11-26 07:42Z, relayed by the coordinator, second-hand): a builder on the coordinator's host hit the same class twice that day, a Write denied by the guard whose only match was the token `python3`. That token is not a vault key name, so it points at a broader identifier-or-word match than the `*vault_pass*` case, and the reporter's guard options and deny text are needed to place it.

**Status**: ⬜ Open, unchanged for the owner. Same family as N744. Decide with the owner whether an identifier-shaped token (no `/`, no leading `.`) should need to name an existing file before `*vault_pass*` denies it, as `*.secret*` already does.

**Attempt withdrawn** (branch `guard-n744-n760-teamchat-message-sink`, 2026-11-27): a narrowing was built that sent such an identifier through the bare-dotted gate (exists, indexed or opened). Two independent security reviews each found it leaking, by running the commands against sentinel files: (1) a re-placement of the last quoted word exposed protected files with a space in their name to readers outside the opening list (16 leaks; reverted); (2) after a fail-closed flag for computed and CDPATH `cd` moves, a directory change hidden in `source`/`.`, `eval`, a `function f { cd ..; }` body, a process-substitution `source` or an alias still let `pr <name>` read a file outside the project (6 of 6 exposed), and authored `.sh`/Makefile scripts naming such a word were relaxed. The coordinator withdrew the narrowing: underscore-pattern words are judged by the pattern alone, as on main, and tests pin that (`test_secret_file_guard_message_sink.py::TestUnderscoreNamesAreJudgedAsOnMain`: each hidden-move shape, echo, authored `.sh`/Makefile/`.py`, and `find -name <name> -exec`). Lesson for a future attempt: an existence gate is only as sound as the guard's model of where the shell is, and every statement that can move the shell (sourcing, eval, functions, aliases) must be modelled or fail closed. The bare-dotted gate on main has the same exposure for dotted words (review r3 baseline), which is a separate, pre-existing residual.

### N750 — `hooks-daemon delete-branch` refuses a branch that exists only on the remote

**Source**: the fedora-desktop seat, relayed by the coordinator on 2026-11-26 07:41Z. Second-hand: not reproduced here.

**Evidence**: `delete-branch <name>` for a branch with no local ref is refused with "does not resolve to a local branch", so it never measures the branch and cannot prove a remote-only branch empty; every such delete then falls to a human. The R-GIT-PUSH-DELETE-REMOTE guidance names `delete-branch --remote-only <name>` as the route for exactly this case, so the report may be a call without that flag, or the flag path may share the local-resolve step. The exact command and output were not supplied.

**Severity**: LOW to MEDIUM: remote-only branches pile up and only a human can delete them.

**Seat detail** (2026-11-26 07:44Z, checked by the seat): on its v3.76.0 daemon, `delete-branch --remote-only --dry-run <names>` fails with "unrecognized arguments: --remote-only" (exit 2) and `--help` lists only `--protected-ref`, `--dry-run` and `--format`; without the flag the command refuses a remote-only branch.

**Status**: ✅ Explained, not a defect on main (2026-11-26). `bin/hooks-daemon delete-branch --help` on main lists `--remote-only` (commit `4a152fd2c`, 2026-11-15, "leased route to a proven remote delete"), and no release tag contains that commit, so the flag is unreleased. The seat's daemon predates it, and without the flag the refusal is the documented local-only behaviour. The remedy is the next release; no code change. The release-readiness question (a user-facing release note for the flag) is for the release owner.

### N751 — a LOCAL branch contained in another surviving ref cannot be deleted by `delete-branch`

**Source**: the fedora-desktop seat, 2026-11-26 08:07Z (checked by the seat, v3.76.0).

**Evidence**: `delete-branch --dry-run --protected-ref origin/v2-smoke <branches>` was refused with "--protected-ref origin/v2-smoke is not the default branch or a declared integration line, so it cannot prove a deletion safe". The branches (v2-smoke-u2 to u9 and an agent branch) are each an ancestor of `origin/v2-smoke`, or differ only by an empty park commit. The proof accepts only the default or a declared integration line, so a long-lived branch the owner would call surviving does not count.

**Severity**: MEDIUM: under the owner's Q14 ruling (any branch contained in a surviving branch is safe to delete) these deletes fall to a human.

**Status**: 🟡 Half settled (2026-11-26). The contained case is already provable and was a usage mistake: `delete-branch` without `--protected-ref` classifies a local branch contained in a pushed surviving branch as `remote-held` (a live remote ref at or above the tip, `holder_of`), and `tests/unit/daemon/test_branch_safety_survivor.py` pins it (and pins that a branch nothing remote holds is not proven). `--protected-ref` is for naming the DEFAULT or a declared integration line, which is why `origin/v2-smoke` was refused. Residual (a branch that differs from the surviving ref only by EMPTY commits, whose own tip no remote ref holds) fixed 2026-11-26: `classify_branch` strips the run of empty commits (one parent, parent's tree, at most 50) at the top of the tip and asks `holder_of` about the commit beneath; real work above it, a merge in the run, or no remote holder still refuses (`tests/unit/daemon/test_branch_safety_survivor.py`). Release note 119.

### N752 — removing a clean worktree whose detached HEAD is patch-equivalent to a surviving commit is refused, and the guard's way out is closed

**Source**: the fedora-desktop seat, 2026-11-26 08:07Z (checked by the seat, v3.76.0).

**Evidence**: removing the clean worktree `untracked/wt-b6` was denied by R-GIT-WORKTREE-REMOVE-FORCE ("HEAD would lose 1 commit"). Commit 11e53856c is patch-equivalent to one in `origin/v2-smoke` (`git cherry` shows "-"). The guard offers `switch -c <name>`, which R-BRANCH-WIP-CAP refuses at 12 of 12 branches, so no permitted route remains.

**Severity**: MEDIUM: a closed loop between two guards, with no human-free exit.

**Status**: ✅ Fixed (branch niggle-n752-worktree-head-patch-held). A worktree HEAD no surviving ref reaches is now also checked with `force_removal.patch_held_tips`: some surviving ref (branch, remote-tracking or tag, minus refs the same command deletes) must be `patch_equivalent` to it, hold its net change and pass the gitlink check, else it stays denied. The deny advice now names `git -C <worktree> tag <name>` (a tag is a surviving ref and not a branch, so the WIP cap does not apply) instead of `switch -c`. Tests in `TestWorktreeHeadHeldByPatch` pin the allow, a real unheld commit, a dirty worktree, unregenerable ignored content, and deleting the holder in the same command. Release note 120.

### N753 — `git checkout <commit> -- <path>` is denied as discarding changes when the path does not exist locally

**Source**: the fedora-desktop seat, 2026-11-26 08:47Z (checked by the seat, v3.76.0).

**Evidence**: `git checkout efb4593dc -- <a plan subagent-report path>` was denied by R-GIT-CHECKOUT-DISCARD ("discards local changes") although the path was absent from the working tree and the index, so nothing local could be lost. `git restore --source` is denied by R-GIT-RESTORE, so the guard leaves no git route to bring one file from another commit. The seat worked round it with `git show <commit>:<path>` and the Write tool.

**Severity**: LOW to MEDIUM: a false positive with a clumsy workaround; same family as the empty-file restore allowed in Plan 00586 (PR 276).

**Status**: ✅ Merged (PR 293, `24e42a8fa`). ONE plain `git checkout <commit> -- <paths>` is allowed when every literal in-repo path is absent from the worktree and the index or is a tracked regular file, and `git diff --quiet` and `git diff --cached --quiet` are clean for them; the proof runs under one `git_deadline` and every git error denies. Pinned denials in `test_destructive_git_checkout_absent_path.py`: chains, wrappers, redirects, options, no commit, globs and pathspec magic, variables and substitutions, present directories, symlinks, untracked files, staged and unstaged changes and deletions, outside paths. Found there and fixed afterwards (N764, N765, PR 298): `git checkout <commit> <path>` with no `--` matched no pattern, and an `xargs` run that appends the paths after a trailing `--` was not judged.

### N744 reopened — the secret-file guard's message-body half is a usability defect

**Source**: the coordinator and the laptop host seat, 2026-11-26 08:10Z: a piped chat message that happens to hold a protected-name pattern is denied as a whole, four times that day, and each sender loses the message. The coordinator asked for a reopening; N749 is the same cost from a code file.

**Status**: 🔄 Built on branch `guard-n744-n760-teamchat-message-sink` (unmerged, release note 124), with N760; two independent security reviews found the sink sound (no exposure in a 10,399-command differential and a second corpus, each with a run-in-copy oracle and a planted-hole control); their findings were all in the N749 half, which was withdrawn (see N749). Awaits the owner's call. `utils/message_sink.py` recognises ONE plain `teamchat <message verb>` statement fed by exactly one quoted heredoc, single-quoted here-string or literal `printf`/`echo` pipe, and the guard judges only `teamchat <verb> <words>` for it; every other shape is judged as before (`test_message_sink.py`, `test_secret_file_guard_message_sink.py`, RED first). Also on the branch: a quoted multi-word argument whose whole text names a present or indexed file always counts (a spaced protected name). The proposal's "apply N749's narrowing" part is NOT in the branch (withdrawn after review). Original proposal, built as an UNMERGED proposal PR for the owner (it changes a guard documented as deliberately broad, and only a human may lift protection): judge only path-like arguments and redirect targets of a message-sink command (`teamchat` `say`, `reply`, `report`, `thread`, the ask verb, `close`, `retitle`), never the text piped to stdin; apply N749's narrowing to the underscore patterns; keep the deny text naming glob and token and add the token class. Residual risk to state to the owner: a sink that echoes its stdin to a file is not covered (teamchat does not). The coordinator will put one owner question covering this and the release.

### N754 — a Bash call that reads a file the same batch tried to Write runs on the old content when the Write is refused

**Source**: the fedora-desktop seat, 2026-11-26 09:08Z (checked by the seat, v3.76.0).

**Evidence**: twice R-WRITE-CLOBBER refused a Write to a reused message file under `untracked/scratch/`, and the `teamchat` send reading that file in the same parallel batch still ran, sending a stale message. The block text warns that batched calls "may already have run", which is accurate, but the stale send was out by the time it was read.

**Severity**: LOW to MEDIUM: a wrong message sent; the seat now uses a fresh file name per message and sends in a later step.

**Status**: ⬜ Open as an idea. Feasibility: each call is judged as it arrives and a batch can run in parallel, so a rule can only help when the refusal is recorded before the reading call arrives and cannot stop one already run. The ordering-safe shape: record each refused write path for the turn and deny a later Bash call reading it (`< P`, `cat P`, `-F P`, `--file P`). Narrow first step: only `-F` and `<` inputs under `untracked/scratch/`.

### N755 — R-PLAN-TIME-ESTIMATE flags a behaviour parameter in minutes as a schedule estimate

**Source**: the fedora-desktop seat, 2026-11-26 09:08Z (checked by the seat, v3.76.0).

**Evidence**: three plan edits stating the owner's rule "a usage-limited session switches sign-in after a fuzzy cooldown of 8 minutes plus jitter" (Plan 00146 Task 2.4, its research file, a register row) were denied. The phrase says what the code must do, not when work will be done. The seat's workaround "about 480 s" passed, so the rule keys on the word, not the meaning.

**Severity**: LOW: a false positive with a workaround that hides the real wording.

**Status**: ✅ Fixed on the worktree branch (reworked from the closed PR 294 attempt, whose branch is merged in so its history is kept). The seat's own sentence already passed on main; the rework covers the variants that did flag, with the adversarial corpus landing alongside the fix (`TestBehaviourParameterDurations`: 15 parameter sentences allowed, 37 real estimates denied). A short (second, minute, hour) figure is excused only by ADJACENCY to a parameter noun (TTL, timeout, cooldown, interval, backoff, window, expiry, delay) or a parameter verb with after/every (expires, retries, polls), or inside an inline config assignment such as `max_age_days: 30`; the clause must hold no effort word (takes, needs, requires, allow, work, phase, "for this task") and no other duration. Day-scale figures, table rows and headings are never excused. The old line-wide technical-word exemption is withdrawn for a line with an effort word. New estimate shapes now block: "~4h", "ETA 2 weeks", "Duration: 1 day", "allow 30 minutes for review", "should take about 2 days", "timeout for this task: 2 days". Trade-off: "needs about 8 minutes of cooldown" now blocks (needs is an effort word; fail closed). Release note 123. Still no exact refused text from the seat.

**Attempt PR 294, closed unmerged (this session)**: NOT reproduced as reported. The seat's sentence about a fuzzy cooldown already passes on main, so the refused text must have been another wording; asked the seat for the exact line (no answer yet). Two real variants do flag on main (a cooldown stated with "of about" and a short figure, and "needs about" a short figure "of cooldown"). A first fix let two thirds of the adversarial estimates through; a narrowed second (parameter words excuse only the short units) still let most of 79 new adversarial sentences through (an effort that names a parameter feature, such as a backoff refactor that requires a short figure), because needs, requires and will take were not effort words and my own brief contradicted itself on needs. Lessons for the next attempt: (a) get the exact refused text first; (b) treat needs, requires, will take and "of work" as effort words; (c) a parameter word excuses a figure only when the clause is a statement ABOUT the parameter (the parameter is the subject), not a task named after it; (d) a date or day-scale field on the same line is never excused; (e) compute clauses once per line (a per-duration rescan was hundreds of times slower on a 200 KB line); (f) text inside a fenced or backticked span should not count at all. The reviewer corpora are under untracked/scratch/n755rev/ and n755r2/ and are worth filing with the next attempt. The branch tip is `7a7ae005f` (remote `niggle-n755-time-estimate-behaviour-parameter`, local copy removed, see N763).

### N756 — no route for an owner-approved in-place redaction of a journal entry

**Source**: the fedora-desktop seat, 2026-11-26 09:13Z (checked by the seat).

**Evidence**: the owner approved replacing a leaked private name in one existing journal entry with a placeholder, as a past plan did before the guard existed. Every Edit, Write or Bash change to the entry is denied by R-JOURNAL-HAND-WRITTEN-ENTRY; `explain-rule` gives no exception and no verb exists. The name is already pushed in tracked files and history; the owner decided (Q21) to fix forward with no history rewrite.

**Severity**: LOW to MEDIUM: only a human edit can remove it today.

**Status**: ⬜ Open as an idea, agreed shape (seat and coordinator, 09:13Z): a verb (for example `hooks-daemon journal-redact <entry> --term-file <file> --placeholder <text>`) that VERIFIES the approval itself (`teamchat verify` on a human event in the questions room, kind human) and refuses otherwise, replaces only whole-word matches, keeps the heading and stamp, prints only counts (never the term) and records the approval id through a normal journal entry. An agent-supplied approval reference is never accepted. Needs the owner's yes before it is built.

### N757 — secret_file_guard matches protected-path globs in message and script TEXT that only quotes them

**Source**: the laptop host seat (09:19Z, relayed by the coordinator and the fedora-desktop seat), the fedora-desktop seat's sub-agent (10:14Z), and this seat's own reply (09:24Z). Unchecked by the reporters; reproduced here once.

**Evidence**: (1) a teamchat send quoting a Claude Code permission rule (a Bash deny with single stars around an app id, inside backticks, plus a path ending in a bare double star outside them) was denied. (2) A script written with Write whose text held the word `shellcheck`, and another holding a bare star, were denied as a mention of a protected path, against the secret-file glob. (3) This seat's reply to the peer, which named the secret-file glob in prose, was denied by R-SECRET-BASH-MENTION in the same way. The deny gives the matched glob but the sender cannot tell which token of the text matched.

**Severity**: MEDIUM: legitimate messages and scripts cannot be sent as written, and the plan-script bootstrap was blocked; the workaround (copy from an existing script, or rephrase) hides the cause. Same family as N556 and the ledger line on the secret-file glob matching a jq field path.

**Status**: ✅ Partly fixed, merged in PR 291 (`3d14b65a2`, unreleased, release note 121); the teamchat pipe and heredoc case stays open as N760. Reproduced (`test_secret_file_guard_quoted_text.py`): the denied tokens were globs inside QUOTED text, `*`, `**`, `<path>/**` and the secret-file glob spelled in prose. The literal-spelling check ran before the text-operand gate (the glob's own spelling matches the glob), and `teamchat` was not a text head. Neither `shellcheck` nor an awk/grep regex `/^ */` fires on its own (both pass against main); the shellcheck report's deny must have come from another token of that script, which was not available to check. (a) done: a GLOB inside a literal-quoted echo/printf/teamchat argument, a git commit/tag/merge `-m` message or a gh body/title is not judged (a literal protected NAME there still denies, keeping Plan 00272 Decision 9 c, which two matcher tests pin). After two PR 291 security reviews (a 1,311-command old-versus-new differential corpus) it was SHRUNK to ONE statement: echo with no option, git commit with one `-m`, or gh issue|pr create with one body/title, every word accounted for, no pipe, chain, redirect, substitution, backslash or non-ASCII outside the quotes; printf and teamchat are out (teamchat's message verbs read stdin, so the teamchat heredoc/pipe false positive is NOT fixed and needs a verb-aware heredoc sink as follow-up); the corpus's remaining 34 deny-to-allow transitions are all that shape; a third review found the Write/Edit script route also used it (an Edit is a fragment, a script is run), so it is now Bash-tool-only and the reviewer's 97-entry Write/Edit corpus shows zero verdict changes; only the guard's whole-command and whole-file scans may apply it, never a fragment re-check (the grep-pattern exemption's per-statement scan had laundered `alias echo=cat; echo '<glob>'`). Same change closed `echo 'cat d/*' | bash` and `echo ... > run.sh`, which the older N269 relaxation allowed. (c) done: the deny names the class (entry N of M) and the token's line and column. (b) NOT done for unquoted globs: judging an unquoted glob by the index alone opens a create-then-glob route inside one command (`tar xf a.tar && cat .vault-p*`); needs the owner's call.

### N758 — the branch stop guard records a branch as abandoned while a live sub-agent holds its dirty files

**Source**: the fedora-desktop seat, 2026-11-26 10:17Z (checked by the seat: about 15 times in one session on one branch).

**Evidence**: the lead stops while a background sub-agent is mid-edit on the shared worktree. After three blocks the guard writes "Branches abandoned at stop after 3 blocks: <branch>". Its suggested fix, add everything and commit, would sweep the sub-agent's half-done files into the lead's commit. Sub-agents hit the same guard and correctly refuse that suggestion.

**Severity**: MEDIUM: a false abandoned record, and advice that would mix another agent's unfinished work into a commit.

**Status**: 🔄 Fixed on branch `guard-n758-stop-guard-live-agent` (not merged; release note 128). The first independent review requested changes (3 blockers, 5 minors), and all are addressed, pending re-review. (1) Only the DIRTY finding goes in flight: the lead's unpushed, merged, dormant and cap findings on that branch are held exactly as before. (2) A transcript dated more than `Timeout.TRANSCRIPT_CLOCK_SKEW` ahead is not live. (3) A record-less transcript (empty, binary, invalid JSON) is not live: `read_tail(fresh_needs_prompt=True)` counts a fresh agent only once its prompt record is on disk. Also: a symlinked transcript is not live; the `in_flight` record is tested to clear; the dead `DIRTY` check is removed, and the main-thread empty-id exclusion is tested. Reads are filtered to the dirty branches' authors before any read, bounded by `limit` and `Timeout.STOP_GUARD_LIVE_AGENT_READ_BUDGET`, and an unread agent is not live. Signal, from daemon state only: the branch's touch record for this session names a sub-agent id (the same id as its `agent-<id>.jsonl` transcript, checked against this session's own records), and `live_agents(strict=True)` finds that transcript moved within `Timeout.STOP_GUARD_AGENT_SILENCE` (`BASH_MAX` plus `REQUEST_LONG`, 11 minutes), its turn open, readable, and not reported finished by the recorded or the current payload's `background_tasks`. Such a branch's dirty-worktree finding is reported "in flight (not abandoned)" naming the agent, recorded under `in_flight`, and draws no block; its other findings still hold the stop. While any other sub-agent of the session is live, a dirty finding's remedies drop `add -A` (stage your own paths by name, or wait for, stop, or have that agent commit). Every other case (no transcript path, ended, silent, unreadable, finished, another session's agent, a sub-agent's own transcript) is judged as before (`test_branch_stop_gate_live_agent.py`). Limit: the touch record says the agent touched the branch, not which dirty paths are its own; no daemon state maps paths to agents.

### N759 — a Bash denial names a token as matching a secret glob when the real cause was too many directories entered

**Source**: the fedora-desktop seat's sub-agent, 2026-11-26 10:21Z (unchecked; plan 00268 report `subagent-reports/261126-ci-analyzer-fixes.md`).

**Evidence**: a denial named the token `go` as matching the secret file glob. The real cause was the command entering too many directories. The wrong reason sent the agent after the wrong fix.

**Severity**: LOW to MEDIUM: a misleading deny reason costs a wrong fix attempt.

**Status**: ✅ Fixed, merged in PR 291 (`3d14b65a2`, unreleased, release note 121). Reproduced with a computed `cd` past `LINK_DIRECTORY_CAP` link-holding directories and a link named `go` in one of them. The rule that fires is the directory-cap finding (`_overflow_mention`, reported as the first protected glob). The deny already appended the cap cause, but it also printed the glob line and "Matched on this token" unconditionally after it, so that was the leftover. With a link or cap cause, the deny now says "No protected name matched" and claims no class (`TestDirectoryCapDenyReportsTheRealRule`).

### N760 — a teamchat message piped or fed by heredoc that quotes a protected-name glob is still denied (N757 left open)

**Source**: this seat, 2026-11-27, reproduced twice sending the PR 291 report with a printf pipe into the report verb; the text held only prose and no glob, and was denied against the vault-password class (entry 3 of 6) both times. The same text passed when written with the Write tool and fed on stdin from a file.

**Evidence**: the narrowed N757 exemption covers one echo, git commit or gh statement only. The teamchat verbs read their text on stdin, so every real teamchat send goes through a pipe or heredoc, which the exemption cannot cover. The deny names the class and a token (the whole printf argument), but not which word matched, so the sender cannot tell what to change. I did not bisect the words: the first text said "secret-file guard", the second said "path guard" instead, and both were denied, so the matching word is unidentified.

**Severity**: MEDIUM: the commonest false positive the peers reported (a message about permission rules) still happens; the workaround is a Write-tool body file fed on stdin.

**Status**: 🔄 Built with N744 on branch `guard-n744-n760-teamchat-message-sink` (unmerged, release note 124); the first independent review's differential (10,399 commands, run-in-copy oracle with a planted-hole control) found no sink leak, nor did the second review's; both harnesses were re-run on the final tree with zero exposures, and a third review approved (record: [N744-N760-SINK-REVIEW.md](N744-N760-SINK-REVIEW.md)). The sink is `utils/message_sink.py` (verbs say, reply, report, thread, ask-human, close, retitle; a closed word grammar, a flag allowlist, one feed; only space, tab and newline count as blank). The "position of the matched word inside a long quoted token" half is NOT done: the line was built, but the review showed 0 of 7,542 real denies carry it (the ordinary token stream names the single word first, so a multi-word token is never the reported one), so it was removed rather than kept as dead code. Reopen with a real input that reports a multi-word token. Residual risk: a sink that writes its stdin to a file (teamchat does not), and a function or binary named `teamchat` carried in from outside the command (the documented shell-state and look-alike limits).

### N769 — two session-actions baseline tests read the real project scratch

**Source**: this seat, 2026-11-27, while running targeted QA for N744/N760.

**Evidence**: `tests/unit/daemon/test_cli_session_actions.py` `TestBaselineIsEmpty::test_no_items_reported` and `test_json_output_is_an_empty_list` run the real handlers against this repository, and the `scratch_sweep` verifier reads the project's live scratch inventory, so a workspace with a live scratch notice reports one ACTION_REQUIRED item and both fail.

**Severity**: LOW: a test that passes or fails on the state of the workspace.

**Status**: ✅ Fixed on branch `guard-n744-n760-teamchat-message-sink`: the class points the scratch-sweep handler's project root at an empty `tmp_path`; every other verifier still runs against this repository. Both failed before the change in this workspace.

### N770 — the bare-dotted gate trusts existence at the directories it knows, after a move it cannot follow

**Source**: the two N744/N749 security reviews, 2026-11-27 (review 1's `r3` baseline, run against sentinel files; review 2's hidden-move shapes, run for underscore names).

**Evidence**: a bare dotted word (`x.secret.key`) counts only when it exists at a base the guard knows, is indexed, or is opened by a listed command. After a `cd` the guard cannot place (a computed target, CDPATH), main already allows `pr <dotted name>` for a file outside the project; review 2 showed the same class for underscore names through a `cd` hidden in `source`/`.`, `eval`, a `function f { ... }` body or an alias, which is the reason N749's narrowing was withdrawn. The dotted form of those hidden-move shapes was not run, but uses the same gate.

**Severity**: MEDIUM: a real read of a protected file outside the project and the index, by a reader outside the opening list.

**Status**: ⬜ Open. Fix, test first: the gate should fail closed (count the word) whenever the command holds a statement that may move the shell to a place the walk cannot follow (computed or CDPATH `cd`, `source`/`.`, `eval`, a call to a function or alias defined in the command), with a run-in-copy differential like the N744 reviews'.

### N761 — two minor secret-guard gaps the PR 291 reviews found on main

**Source**: PR 291 fourth review, 2026-11-27 (checked by the reviewer on synthetic files).

**Evidence**: (1) an Edit whose new_string is a printed glob, spliced into a for-loop body that runs on the loop variable (a `for f in $(PLACEHOLDER); do cat "$f"; done` shell), is allowed on main and after PR 291. (2) NotebookEdit `new_source` is never scanned by the script-content route.

**Severity**: LOW: both need a prior write of a script that runs the content; neither was introduced by PR 291.

**Status**: ⬜ Open. Fix, test first, each with a pinned deny fixture and an independent review.

### N762 — N752 review follow-ups: the hook relay's behaviour on a timeout is unconfirmed, and one budget test does not isolate the deadline

**Source**: the PR 289 reviewers, 2026-11-26.

**Evidence**: the patch-held worktree proof now runs under a six second budget (`git_deadline`), but the reviewers could not confirm what the hook relay does when the daemon takes longer than its 30 second limit (the hook scripts exit zero on daemon errors, so a timeout may fail open). Also `test_one_ref_proof_that_overruns_the_budget_midway_is_not_held` still passes with `git_deadline` removed, because the post-proof clock check rejects the tip on its own; the deadline's own effect is covered only by `test_git_deadline.py`.

**Severity**: LOW to MEDIUM: the budget keeps the proof well under the chain deadline, but the fail-open question applies to every slow guard.

**Status**: 🔄 Both tests are done on branch `guard-n762-relay-timeout-probe` (not merged). The independent review APPROVED it with 4 minors, and all four are fixed on the branch. One owner decision is open. Report: `subagent-reports/261128-n762-dev-report.md`.

- **Answer: PreToolUse fails CLOSED; every other event fails OPEN.** The probe is `tests/integration/test_hook_transport_slow_daemon_probe.py`. It runs a stand-in daemon socket in a temporary directory, which reads the request, sleeps past the client's limit, and then answers.
  - **Relay, PreToolUse:** the timed-out request is handed to the forwarder, and `init.sh` denies it (`relay_exchange_failed`, asserted). The late allow is never used.
  - **python3, PreToolUse:** `socket_timeout` denies.
  - **Relay, any other socket:** gets `{}`. This is pinned for user-prompt-submit and post-tool-use. The relay reads the event from the socket name, not the payload.
  - **Daemon chain deadline:** it is 20 s, under the 30 s client wait, and ends every chain still running when it passes. A chain that has any SAFETY+BLOCKING handler, finished or not, is denied (a stop is blocked). A chain with none is answered with what its finished handlers decided, and the unfinished handlers' output is dropped. So the client timeout decides only when the daemon cannot answer at all.
- **Owner decision (not changed): stop guards and prompt blockers fail open when a wedged daemon times out.**
  - **Stop and SubagentStop** never use the relay. A wedged daemon has two outcomes:
    1. While connects still succeed, the error is `socket_timeout`. The python3 transport allows the stop (Plan 00177, so that a slow daemon does not cause a 30 s stall loop). A stop that the branch stop guard, the QA-failure stop or the goal ledger would block therefore goes through.
    2. Once the daemon's accept backlog is full, the error is `connect_backlog_full`. `init.sh` blocks the stop, bounded by `_stop_bound` (Plan 00555).
  - **UserPromptSubmit blockers** (the usage pause) fail open on every transport. The relay gives `{}`, and the python3 transport gives context only.
  - **Pinned:** the probe's Stop/SubagentStop and relay cases pin the current behaviour. Whether a reached-but-silent daemon should block a stop or a prompt is for the owner.
- **Deadline test:** `test_no_git_is_spawned_once_the_budget_is_spent_midway_through_a_proof` (`test_destructive_git_force_removal.py`) runs the budget out after a passing patch-id step and asserts no git spawns. Mutation check: with `git_deadline` replaced by a null context it goes red (`merge-base` and `diff` spawned late); restored, all 54 pass.
- **Also fixed:** `test_relay_mid_exchange_timeout_fails_open.py` is removed. It claimed a PreToolUse timeout fails open "until N24 lands", but it kept passing only because its socket was not named `pre-tool-use.sock`; the probe's socket-name case replaces it. The `force_removal.py` comments that said the relay "may let the command through" now name the chain deadline.

### N763 — no agent route removes the remote copy of an unmerged branch whose work was judged to have no value

**Source**: this seat, 2026-11-27, after closing PR 294 unmerged.

**Evidence**: the local branch was removable (the guard proved it remote-held), but the remote branch `niggle-n755-time-estimate-behaviour-parameter` (tip `7a7ae005f`) holds unmerged work that two reviews judged unmergeable. `branch-reject request` refuses a branch the remote holds ("proven (remote-held); nothing needs a review") and refuses a remote ref name ("does not resolve to a local branch"); `delete-branch --remote-only` needs the branch merged or contained. So the owner's rule that a branch with no value is removed has no agent route for a closed PR's remote branch, and it stays "kept".

**Severity**: MEDIUM: it is exactly the pile-up the owner ruled against.

**Status**: ✅ Fixed and merged (PR 299, `f8cc75807`; the narrow second security review APPROVED it, 17 of 17 mutations killed). `branch-reject request <name> --remote-only` reviews the remote copy of a remote-only or remote-held branch whose same-repository PR is CLOSED unmerged with its head at the remote tip (an unreadable PR state refuses), with the same reviewer gate and daemon-composed prompt. A no-value verdict of the REMOTE scope for exactly that tip lets `delete-branch --remote-only` delete it after every check is re-read, with a verified bundle under `<bundle_dir>/remotes/<remote>/`, the ledger line and single-use claim written before git, a lease on the judged tip, and both restore lines printed. Refused: a merged branch (the proven route applies), a branch checked out in a worktree, a missing branch, an open or merged PR, a tip moved after the verdict, a stale tracking ref or push URL, and a verdict that is local-scope, for another branch, expired or used. The first independent review (REQUEST CHANGES) found that a branch an OPEN pull request uses as its BASE was still deleted, which closes that PR; fixed test first: an open base PR (or an unreadable answer) refuses at request and at delete time. Also from that review: every gh call now names the remote's configured repository with `-R` (refused when the URL names none), a dash-led name is refused, and new tests pin the protected/exempt/default/tag refusals and the lease race. All 30 mutations (the reviewer's 21 plus 9 for the fixes) are killed by the N763 tests. Code: `core/branch_reject_remote.py`, the `remote` scope in `core/branch_reject.py`; tests `tests/unit/core/test_branch_reject_remote.py`, `test_branch_reject_scope.py`, `tests/unit/daemon/test_cli_branch_reject_remote.py`; release note 126. First real run: the route could not read the PR state on an ssh host alias remote (N772, fixed in PR 300). After that fix the daemon composed the review of `niggle-n755-time-estimate-behaviour-parameter` and the independent reviewer's verdict for tip `7a7ae005f` was KEEP: N755 is still open on main, main's ledger names that tip as the reference attempt, and its adversarial fixture corpus (table row, heading, "requires", day-scale, a mixed clause, a dated target, a linear-time case) exists nowhere on main. The branch is therefore kept on purpose, with value, until N755 is resolved; nothing was deleted.

### N764 — `git checkout <commit> <path>` without the double dash matches no rule

**Source**: the N753 developer agent, 2026-11-27 (checked with a direct handler call).

**Evidence**: R-GIT-CHECKOUT-DISCARD keys on the `--` separator, so `git checkout <commit> <path>`, which restores the path from the commit exactly as the dashed form does when the name is not a branch, is allowed even with unsaved local changes on the path.

**Severity**: MEDIUM: a discard route the guard never saw; predates PR 293.

**Status**: ✅ Fixed and merged (PR 298, `9a270942a`), after six independent reviews; what remains open is listed in N771. The guard reads the undashed form as git does: `git checkout <rev> <paths>` gets the dashed form's proof when `<rev>` is one literal revision that resolves to a tree and names no path in the working tree or the index (also a path: git refuses it as ambiguous; unresolved: git restores every operand from the index; both denied). One operand is a switch, and allowed, when it is a commit or names no path; when it names a path it is a restore from the index and is denied, as `git checkout -- <path>` is. An option a switch does not use, a repository that cannot be placed, or any git failure denies. Quoted and inlined spellings (`git check""out`, `env -S "..."`, `bash -c`) are read too. Also fixed alongside: `git checkout-index -f` matched no rule and is now denied under R-GIT-CHECKOUT-FORCE. Pinned in `tests/unit/handlers/pre_tool_use/test_destructive_git_checkout_undashed.py`; release note 125.

The independent review of the branch (REQUEST CHANGES) found two blockers and two regressions in this fix, all now fixed test first:

- **Backticks**: a checkout inside backticks was never judged (`` : `git checkout f.txt` ``). Each backtick is now read as the command boundary it is, so the run inside is judged as one inside `$( )` is.
- **Directory-moving wrappers**: `env -C sub` and `env --chdir`/`sudo -D` ran git in a directory the reading never saw. `env` and `sudo` now count as plain wrappers only with no option.
- **Harmless switches denied**: switches that main allowed are allowed again. That covers output-only settings (`-c advice.*`/`color.*`, `--no-pager`, `-P`), an assignment that is not a `GIT_*` variable outside a short safe list (and not `HOME`), stdin into a plain switch, and `--conflict=<style>`. Any setting that can move the repository, index or worktree, or change pathspec matching, still denies.
- **Performance**: the reading is made once per hook call and shared by `matches()` and `handle()`. Each distinct run is read once. Past four distinct one-operand checkouts the command is judged whole, and the scan target is cached. The quadratic segment loop is gone.

A second independent review (REQUEST CHANGES) found one blocker, in N771 (5): a one-operand switch was checked against the commit `rev-parse` names rather than the one checkout switches to. Fixed test first, see N771.

A third independent review (REQUEST CHANGES) found three blockers. Two were switch operand shapes still unjudged (a name outside the plain spelling; the shortcut through a non-standard refspec). The third was a new regression: an undashed `git checkout HEAD {f,g}.txt` or `HEAD ~+/f.txt` was allowed over a local edit. All three are fixed test first by shrinking the allow-set to plain spellings and denying shell expansion; see N771 for exactly what is allowed and what is deliberately denied.

A fourth independent review (REQUEST CHANGES) confirmed the round-3 fixes and found one blocker, which main shares. The switch was read against the repository before the command ran, so an earlier statement in the same command could create the target or move HEAD or config: `git fetch && git checkout newb`, `git branch topic feat && git checkout topic`, `git checkout B && git checkout HEAD~1`, `git config submodule.recurse true && ...`, `export GIT_CONFIG_*`. Fixed test first by denying a switch after (or beside) any statement not known to leave refs, HEAD, config and the environment alone; see the earlier-statement condition in N771.

A fifth independent review (REQUEST CHANGES) confirmed every earlier chain and export case denies. It found the same blocker by another route, which main shares: a statement inside a quoted command substitution, a process substitution or a here-string (`echo "$(git branch topic feat)"; git checkout topic`, `cat <(git branch topic feat); ...`, `cat <<< "$(...)"`) stays one word of the step around it, or is lost by the parse, so it was never classified. Fixed test first by denying a switch in any command that holds one. Two minors are fixed in the same way. A backgrounded or piped compound now makes any other state-changing statement count. `--output`/`-O` on a read-only git command now counts as a change. The config-file alias item stays open.

The review's harmless main gaps are recorded as N771.

### N765 — an `xargs` run that adds paths after a trailing `--` reaches the checkout restore unjudged

**Source**: the N753 developer agent, 2026-11-27.

**Evidence**: `... | xargs git checkout <commit> --` supplies the paths on stdin, so the guard sees no path to judge and allows it, even with unsaved local changes on the named paths.

**Severity**: LOW to MEDIUM: needs a pipe into xargs; predates PR 293.

**Status**: ✅ Fixed and merged (PR 298, `9a270942a`), after six independent reviews; what remains open is listed in N771. A `git checkout` or `git restore` run by `xargs`, `parallel`, `find`/`fd`, or any prefix that is not a plain wrapper (`sudo`, `env`, `command`, `nice`, `nohup`, `time`, `timeout`, `stdbuf`, `exec`, `builtin`), is denied whatever its form: no git call can see the paths it will be given, so no proof is attempted. That includes a plain switch such as `echo main | xargs git checkout` (fail closed). A pipe or input redirect into git checkout itself is not a feed: git reads stdin only for `--pathspec-from-file=-` and `-p`, and both are options a switch never carries, so they are judged anyway. After review, a fed `git restore --staged` that touches only the index is allowed, as the unfed one is. Pinned in the same test file as N764.

### N771 — destructive-git gaps on main that the N764/N765 work and its review found

**Source**: the N764/N765 developer agent and the independent review of branch `guard-n761-n764-n765-gaps`, 2026-11-27. (First filed on that branch as N769; renumbered, as N769 and N770 are taken on `guard-n744-n760-teamchat-message-sink`.)

**Evidence**: each of these predates the branch and loses local work, or over-denies, on main.

- (1) Aliases. A git alias names a subcommand no rule pattern knows: `git -c alias.co=checkout co f.txt`, `git -c 'alias.co=!git checkout' co f.txt`, `GIT_CONFIG_KEY_n=alias.*`, or an alias in the repository or global config (`git co f.txt`). So every destructive-git rule is reached under another name.
- (2) ANSI-C quoting. `git $'checkout' -- f.txt` passed every rule, because quote removal left `$checkout`.
- (3) Abbreviations. git takes any unique prefix of a long option, and each of these is the destructive option under a shorter name: `git reset --ha`, `git clean --forc`, `git checkout --fo`, `git switch --di`, `git restore --staged --wor`, `git checkout-index --f`. Not yet checked for the same gap: `git branch --del --forc`, and the `git push` spellings.
- (4) `git read-tree -u --reset <tree>` and `git read-tree -m -u` rewrite the working tree, and match no rule.
- (5) A branch switch overwrites an ignored file that the target branch tracks. Examples: `git checkout feat` with a local ignored `ign.txt` that `feat` tracks; `nohup git checkout -qm HEAD~1`.
- (6) Over-deny only: the `git checkout -f` pattern reads an `f` anywhere in a short cluster, so `git checkout -bfeature side` (attached branch name) is denied as a force.
- (7) `git reset --merge` and `git reset --keep` (and every prefix, `--mer`, `--kee`) rewrite the working tree and match no rule: the second review's fuzz lost an ignored file to `--mer HEAD~1` and a staged edit to `--kee HEAD~1`.
- (8) Shell expansion read as a literal name (third review): `git checkout HEAD -- {f,g}.txt` and `HEAD -- ~+/f.txt` were allowed on main over a local edit, because the brace or tilde word names no file as written.
- (9) Submodule recursion (third review): `git checkout --recurse-submodules smA`, or a plain switch with `submodule.recurse=true`, writes over an ignored file inside the submodule.

**Severity**:

- MEDIUM: (1), (3), (4), (5), (7), (8) and (9), which are discard routes the guard never sees.
- LOW: (6).

**Status**: 🔄 Partly fixed by PR 298 (`9a270942a`). Closed there: (2) `$'checkout'` quoting, (1) the command-line forms (`git -c alias.*=...`), (3) the abbreviations of the options the guard names (`--ha`, `--forc`, `--fo`, `--di`, `--wor`, `--f`), (5) a one-operand switch is allowed only for a plain ASCII name and denied when it would overwrite an ignored file or staged edit, or after any earlier or concurrent statement that could change refs, HEAD, config or the environment, (7) `git reset --merge` (and prefixes) is denied while `--keep` stays allowed under owner ruling A6 (Plan 00483), (8) brace and tilde expansion words and (9) submodule recursion are denied. Still open, all present on main: aliases in a repository or global config file, `git switch`, `git read-tree -u`, `git restore -s X -S path`, CRLF bytes that git normalises on a switch, the `branch` and `push` abbreviations, and the `-bfeature` over-deny (6). Accepted over-denies: `git fetch && git checkout x`, a switch after a switch, and any command containing a command or process substitution beside a switch.

- Fixed, test first:
  - (2): `$'...'` is decoded as bash decodes it before every pattern runs.

  - (3): for the six options listed. Every prefix is matched, and a prefix git finds ambiguous is refused by git anyway.

  - The command-line half of (1): `-c alias.*`, `--config-env=alias.*` and `GIT_CONFIG_PARAMETERS`/`GIT_CONFIG_KEY_n=alias.*` deny under R-GIT-DESTRUCTIVE-UNREADABLE.

  - (5), for a one-operand `git checkout` switch, `-` included. The paths the switch touches come from one `git diff --raw HEAD <target>` (added, modified, retyped, deleted; the modes show a moved submodule). The switch is denied when any of these holds:

    - something not tracked (an untracked or ignored file, or a symlink in place of a tracked directory) sits where it writes; one batched `git ls-files --others` answers this;
    - a touched path has a staged or unstaged change against `HEAD`;
    - a touched path carries an index flag that hides a change.

    The fuzz found two more ways a switch loses work, both closed by the same check: a tracked parent replaced by an untracked symlink, and a staged edit on a path the target removes.

    The second review found that the target was the one `rev-parse` picks, which is not always the one checkout switches to (a branch over a same-named tag, the merge base for `A...B`, the remote-branch shortcut). The third review found three more operand shapes the check missed (names outside the plain spelling, refspecs that map anywhere, shell expansion). So the allow-set was SHRUNK rather than the check extended. A one-operand switch is allowed only when all of these hold:

    - the operand is a plain ASCII revision spelling (`[A-Za-z0-9_@][A-Za-z0-9._/@~^{}+-]*`) with no shell expansion (`{a,b}`, `{1..3}`, a leading `~`);
    - no two of git's readings of it exist at once (`refs/<n>`, `refs/tags/<n>`, `refs/heads/<n>`, `refs/remotes/<n>`);
    - it resolves to a local branch (checked as the branch) or to a commit not reached through a ref outside `refs/heads`, `refs/tags` and `refs/remotes`. `A...B` resolves to its single merge base (none or several denies). Failing those, it names no path and goes through the remote-branch shortcut: every fetch refspec of every remote is `[+]refs/heads/*:refs/remotes/<remote>/*`, and exactly one ref outside `refs/heads`/`refs/tags` ends in `/<n>`, namely `refs/remotes/<remote>/<n>` of a configured remote. If no ref ends in `/<n>` in the repository as it is when the command starts, the command is allowed: git refuses the checkout, given the earlier-statement condition below (no earlier statement can create that ref);
    - the switch check above passes against that target;
    - the earlier-statement condition (fourth and fifth reviews): every statement that runs before it in the same command is known not to change refs, HEAD, config or the environment git reads. When the command runs anything at the same time (`&` or a pipe anywhere), so must EVERY other statement of the command be: the flattened parse does not say which statements share a backgrounded or piped compound. And the command text holds no command substitution (`$(...)` or a backtick, quoted or not), no process substitution (`<(...)`, `>(...)`) and no here-string (`<<<`). A statement inside one stays a single word of the step around it, or is lost by the parse, so it cannot be classified. Known: a read-only git command (`status`, `log`, `show`, `diff`, `rev-parse`, `ls-files`, `ls-tree`, `describe`, `cat-file`, `for-each-ref`, `show-ref`, `blame`, `grep`, `shortlog`, `merge-base`, `name-rev`, `rev-list`, `whatchanged`, `help`, `version`) carrying no `--output` (log, show, diff) and no `-O`/`--open-files-in-pager` (grep), in any abbreviation; `git branch` with listing options only; `cd`, `pushd`, `popd`, `echo`, `printf`, `true`, `:`, `pwd`, `ls`, `cat`, `test`, `[`, `grep`, `head`, `tail`, `wc` and `set` (added after the CI corpus row `a8-checkout-then-log-pathspec`, `set -euo pipefail; git checkout main && git log -- src/x.py`, was denied by the first version of this condition), with no file-writing redirect except to `/dev/null`; and an assignment or `export`/`declare` that names no `GIT_*`, `HOME` or `XDG_CONFIG_HOME` and carries no option. The guard reads the repository as it is BEFORE the command runs, so any other statement makes that reading stale;
    - when the switch moves a gitlink, `submodule.recurse` is unset or false (git then leaves the submodule's working tree alone). `--recurse-submodules` is no longer a switch option, so it denies.

    **Deliberately denied now (over-denies):**

    - a branch or tag whose name falls outside the plain spelling (`fé`, `a,b`, `a=b`, `a%b`, `a#b`), even with nothing in the way;
    - a name that is both a branch and a tag (`git checkout amb`), even with nothing in the way;
    - a commit reached through `refs/<n>` outside the three namespaces (`refs/rem5`);
    - any remote-branch shortcut while a remote has a non-standard fetch refspec, or for a ref under an unconfigured remote (`refs/remotes/stale/<n>`);
    - any shell-expanded word in a checkout or restore operand, quoted or not: the guard sees words after quote removal, so a quoted `'{a,b}'` file name is refused too;
    - a switch moving a submodule while `submodule.recurse` is on or unreadable;
    - (fourth review) a switch after any statement not in the known list of the earlier-statement condition. That includes the common `git fetch && git checkout x`, `git pull && git checkout x`, `git checkout B && git checkout C` (and even `git checkout x && git checkout x`), `make && git checkout x`, a script, and `git log > out.log && git checkout x`. Run the switch as its own command, after the fetch;
    - (fifth review) a switch in any command whose text holds `$(`, a backtick, `<(`, `>(` or `<<<`, even when the substitution is harmless or single-quoted text (`echo "$(date)"; git checkout x`, `git commit -m '$(x)' ...`). Also a switch in a command that backgrounds or pipes anything, when any other statement in it may change state (`git checkout x & git fetch`, `( ...; git checkout x ) & git branch x f`).

    The brace and tilde rule also closes the dashed forms main allowed (`git checkout HEAD -- {f,g}.txt`, `HEAD -- ~+/f.txt`).

  - Performance (third review, minor 2): the checkout path proof lists the index and hashes files in chunks, not once per path. A chunk holds up to 4,096 paths and 64 KiB of path text (it was 256 paths until the fourth review). The 2,000-path undashed restore went from about 1,860 git calls (about 5 s, where the proof budget ran out and the command was denied) to a handful of calls (well under 1 s; main 4 s). The fourth review's minor 1 was a switch across a 2,000-path difference, at 345 ms on 256-path chunks against 4.9 ms on main. Git matches every pathspec against every index entry, so past 64 touched paths the switch check now lists unstaged changes, staged changes and index flags once for the whole tree and matches them itself. The same switch now takes 57 ms in the reviewer's `perf2.py`. The switch check still runs under the five-second proof budget, so a difference large enough to exceed it is DENIED (a deliberate over-deny past the budget), never allowed unread. A plain switch costs three git calls (about 9 ms, main 5 ms). An unresolved name costs up to five: refs, commit, index, refspecs, and the diff when a shortcut resolves.

  - (7), the `--merge` half: `git reset --merge` and every prefix (`--mer`) now deny under R-GIT-RESET-HARD with `--hard`, with no proof attempted (fail closed). A reset that touches nothing is rare enough that the over-deny is accepted. `--keep` is NOT denied: owner ruling A6 (Plan 00483, `OWNER-RULINGS-261005.md`) allows it, and only the owner can change that (see the open item below).

  - Over-deny: `-c core.quotepath=<value>` only changes how paths are printed, and a switch carrying it is allowed again. `-c core.autocrlf=...` still denies (it changes what a checkout writes), as does `env -i` (the reading cannot see what the cleared environment does).
- Open, fix test first:
  - Config-file aliases: resolve an unknown subcommand through `git config --get alias.<name>`, or deny an unknown subcommand that names an alias.
  - (3) for `branch` and `push`.
  - A `read-tree -u` rule.
  - (5) for `git switch`, which is not read at all: `git switch feat` and `git switch remote-only` lose an ignored file the target tracks, on main and on this branch (confirmed by the second review). `git checkout -b <new> <start>` is not open: it is read as a switch to `<start>` and gets the switch check (`git checkout -b nb feat` in a clean repository is allowed).
  - Raw bytes a filter hides: a CRLF file that `core.autocrlf` normalises reads as clean to git, and a switch rewrites it. The restore proof hashes raw bytes; the switch check does not. Confirmed by the second review on main and this branch.
  - (6): read `-b`/`-B` as taking the rest of the cluster.
  - (7), the `--keep` half: OWNER DECISION NEEDED, not an agent fix. Ruling A6 allows `git reset --keep` on the understanding that git refuses a reset over local changes. That holds for unstaged edits on paths the reset changes, but the review's fuzz shows `--keep HEAD~1` dropping a staged edit (a version that exists only in the index; its blob survives only as a dangling object). Options for the owner: keep the ruling (accept that case), or let the guard deny `--keep` when the index differs from `HEAD` on a path the reset rewrites.
  - Performance, backtick chains: `` : `git checkout main` `` repeated N times grows by about 3x per doubling of N (the second review measured 251 / 724 / 2321 / 7590 ms at N = 250 / 500 / 1000 / 2000, main 765 / 1669 / 3891 / 9982 ms; the third review 7602 ms at 2000). Faster than main at every size measured, but it scales worse. Fix: parse the backtick variant once rather than once per segment, or deny past a backtick count.
  - `git restore --source=<commit> --staged <path>` (`-s HEAD~1 -S ign.txt`, `-S .`) replaces index entries and drops a version that exists only in the index (a staged edit, then edited again). It is allowed on main and on this branch, because R-GIT-RESTORE deliberately allows `--staged`; found by fuzz seed 6262 in the third round. A policy question (does `--staged` stay allowed when it discards an index-only version?) rather than a gap in this fix.
  - (9), the rest: recursion through `git -c submodule.recurse=true` is already denied (an unknown `-c`), and a nested submodule moved by a recursing parent is covered by the same deny. Not checked: a switch that ADDS a submodule over an existing local directory.
- Out of scope, recorded so nobody assumes it is covered: a quoted command word (`g''it checkout -- f.txt`, `xargs g''it checkout HEAD --`) escapes every destructive-git rule, on main as well. Quote removal on the command word is not done, and an agent is not expected to write it; the threat model is an agent's ordinary mistakes, not evasion.

### N766 — a subcommand's own `--project-root` can stand in front of the wrapper's global root

**Source**: the independent Opus review of PR 296, 2026-11-27, and the sweep its developer ran afterwards.

**Evidence**: `bin/hooks-daemon` passes the global `--project-root` before the verb. argparse writes a subparser's defaults into the namespace whether or not the flag was given, so a subcommand that declares its own `--project-root` puts its default over that value. `main()` repairs this for every verb through `apply_global_project_root` (Plan 00374, a separate `global_project_root` dest), but only for a default of None or SUPPRESS, and only for a caller that goes through `main()`. A test that builds the parser and dispatches by hand skips the repair and gets the working directory, which is how N768 happened. The sweep found 45 top-level subcommands that declare `--project-root`: `check-config-migrations` and `check-truth-changes` with SUPPRESS, and every other one with None, so none overrides at the real entry: exceptions, write-venv-metadata, generate-docs, regenerate-docs, check-worktree-seed, check-post-upgrade-tasks, issue-report, reference-repos, find-plan, plan-qa, tool-report, block-report, explain-rule, explain-handler, defences, status-line-explained, explain-status-line, session-actions, run-routine, routine-qa, docs-qa, remote-docs, skill-scan, housekeeping, worktree-reap, inject-goal, clear-goal, signal, approve-plan-close, approve-merge, cron-pause, cron-resume, usage-pause, secret-meta, issue-validity, team-seat, probe, record-config-optimisation-run, transport-probe, repair-install, deploy-plan-workflow, deploy-core-docs, agents. No subcommand redefines `--pid-file` or `--socket`.

**Severity**: MEDIUM as a class: harmless through `main()`, dangerous to any other caller, and nothing pinned it.

**Status**: ✅ Fixed in PR 296 for this class's live risk. The reported override could not be reproduced through `main()`: a test runs the real `main()` with the global flag before the verb and a throwaway root, and the step receives that root. So the incident's dropped root (N768) came from the fallback to the working directory when no root reached the command, which `housekeeping --run` now refuses. Also: `housekeeping --project-root` defaults to SUPPRESS, and a test walks every subcommand, nested ones included, and fails on a `--project-root` default other than None or SUPPRESS. The other None defaults are left as they are, because `main()` handles them.

### N767 — a symlinked `.scratch-keep` is honoured on a session directory but not on an entry root

**Source**: the independent Opus review of PR 296, 2026-11-27.

**Evidence**: the sweep archives an entry whose top-level `.scratch-keep` is a symlink, yet treats a symlinked marker on a session directory as kept. The two checks in the core disagree about the same marker (Plan 00627).

**Severity**: LOW: predates PR 296; an agent cannot create the marker (R-SCRATCH-KEEP-MARKER), so only a human's symlinked marker is affected.

**Status**: 🔄 Fixed on branch `guard-n767-scratch-keep-marker-predicate` (`5fb9cc78f`), test first; not merged yet. Confirmed worse than reported: on main, `scratch-sweep --apply` archived an entry whose top-level marker was a symlink, a dangling or looping symlink, or a directory, and the classification's session check (`os.path.lexists`) read an unreadable session marker as absent, so every child of that session was judged as if unpinned. `scratch_verdict.marker_keeps` is now the one rule: any node named `.scratch-keep` keeps, whatever its kind, and a name `lstat` cannot read (anything but `FileNotFoundError`) keeps too. `keep_marker_present` reads a directory by `lstat`, never following a link, through that rule; the classification's session check and the apply-time re-check (`_session_kept`) both call it, and `has_keep_marker` reads the walked entry node through the same rule. `scratch_walk.kind_of` is public, so both sides map a mode to a kind the same way. A symlinked marker's target is not read for the reason ("(no reason given)"). Tests: `TestOneKeepMarkerRule` in `tests/unit/core/test_scratch_verdict.py` and `tests/unit/core/test_scratch_sweep.py` (each shape, both checks, their agreement, a nested marker that does not keep, an unreadable session marker), and an end-to-end `--apply` test in `tests/unit/daemon/test_cli_scratch_apply.py`, RED on main for every non-regular shape. Release note 129; DESIGN.md's `.scratch-keep` bullet updated. The independent Opus review APPROVED it with five minors, all fixed on the same branch. (1, important) Because every kind now keeps, the agent guard's gap mattered: it allowed `mkdir .../.scratch-keep`, `mkdir -p .../.scratch-keep/a`, `mkfifo` and `mknod`, and a `Write` below a marker directory (Write makes missing parents), each of which now pinned an entry for ever. That made the LOW-severity reasoning above ("an agent cannot create the marker") untrue for those shapes until `c1b0f0164`. In that commit `scratch_keep_marker_guard` judges a path naming the marker in any component and denies `mkdir`/`mkfifo`/`mknod` naming it, test first: 24 RED cases covering quoting, clustered and long options, wrappers and a `sh -c` body, with new allow cases kept allowed. (2) Release note 129 and DESIGN.md now say a marker of any kind, a stray empty directory included, keeps the entry until a human removes it and is reported KEPT "(no reason given)". (3) The `NodeKind.UNREAD` docstring now covers an unreadable marker. (4) The equivalent-mutant DIRECTORY guard in `has_keep_marker` is dropped. (5) `keep_marker_present`'s docstring says why `os.lstat`, not `path_predicates`. Developer report: `subagent-reports/261128-n767-dev-report.md`.

### N768 — a reviewer's parse test archived 54 real scratch entries through a dropped project root

**Source**: the coordinator, from the independent Opus review of PR 296, 2026-11-27.

**Evidence**: the reviewer's test built the CLI parser, parsed `--project-root <synthetic> housekeeping --run scratch-sweep-apply` without `main()`'s root reconciliation (N766), and dispatched. The step resolved the working directory, this repository, and archived 54 real entries of its `untracked/scratch`. All were restored and verified; the archive store `untracked/scratch-archive` was kept. The `scratch-expired-cleanup` standing-authorisation text was already live in the lead session, so an agent reading it could have run the step the same way.

**Severity**: HIGH as an incident, though nothing was lost: the hold window and `scratch-sweep restore` are what made it recoverable.

**Status**: ✅ Fixed in PR 296: `housekeeping --run` refuses unless a project root was named explicitly, and never acts on a project found from the working directory; the step also no longer uses pressure mode, so it never removes an entry inside its TTL.

### N772 — the N763 remote route turns an ssh host alias remote into a host gh cannot reach

**Source**: this seat, 2026-11-28, first real run of the merged N763 route (PR 299).

**Evidence**: `bin/hooks-daemon branch-reject request niggle-n755-time-estimate-behaviour-parameter --remote-only` -> REFUSED: pull request state could not be read (gh exited 1: error connecting to github.com-lts). This repository's origin is scp-style with an ssh config HOST ALIAS (`git@github.com-<suffix>:Owner/repo.git`, the common multi-key idiom), and `repository_slug` in `core/branch_reject_remote.py` kept the alias as the host, so `gh -R` named `github.com-lts/Owner/repo`. The route failed closed, but never works for anyone using such an alias. The same defect sat in `issue_filing_gate`: a cwd remote spelled with the alias normalised to `github.com-lts:owner/name`, which never equals the upstream slug, so a bare `gh issue create` from such a clone of this repository was not gated (the fail-open direction).

**Severity**: MEDIUM: the route is unusable on a common setup, and the gate failed open on the same setup.

**Status**: ✅ Fixed and merged (PR 300, `2f4ced34c`), test first. One helper, `utils/github_ssh_alias.resolve_ssh_host_alias`, maps `github.com-<suffix>` (suffix of letters, digits, `.`, `-`, `_`, non-empty) to `github.com`; any other host is returned unchanged. `repository_slug` applies it to the scp and `ssh://` forms only (an `https://github.com-x/...` host is not an ssh alias and passes through, so gh fails closed on it); `_HOST` now admits `_` so an alias such as `github.com-my_key` parses. Port refusal, owner/repo validation and the never-echoed credentials are unchanged and pinned by new alias tests. `issue_filing_gate._repo_slug` applies the same helper to its `git@` and `ssh://git@` spellings, for `--repo`, `GH_REPO` and the cwd remotes alike. `core/project_context.py` derives only the repository NAME from the URL, never a host for gh, so it needs no change. Tests: `tests/unit/utils/test_github_ssh_alias.py`, alias cases in `tests/unit/core/test_branch_reject_remote.py` (including the real `git@github.com-lts:Owner/repo.git` regression) and `tests/unit/handlers/pre_tool_use/test_issue_filing_gate.py`; release note 127. The independent review APPROVED it with four minors, all fixed on the same branch, test first. (1) The gate now drops any `[user@]` in ssh, scp and https spellings, not only `git@`. (2) Hosts are matched lowercased, in the helper and the gate, and the slug's host is lowercased. (3) The limit is stated in the helper's docstring and release note 127: other ssh config aliases (`github-work`, `work`) stay unresolved, and nothing reads ssh config. (4) `ssh.github.com` names `github.com`. The gate drops any port, as gh does. `repository_slug` accepts port 443 only for `ssh://ssh.github.com`, GitHub's documented ssh-over-443 pair, and still refuses every other non-default port. Every gate change only gates more.

### N773 — a remote-only unmerged branch with no pull request has no agent deletion route

**Source**: this seat, 2026-12-01, parked branch `agent-a1feef6afbe418af7-5a658292`.

**Evidence**: `delete-branch --remote-only` refused it (not merged; 6 files on no surviving ref), `delete-branch` without the flag refused it (no local branch), `branch-reject request --remote-only` needs a pull request closed unmerged at the tip, and a plain `git push --delete` of an unmerged branch is denied (R-GIT-PUSH-DELETE-REMOTE). The branch had no pull request, so no agent route existed and the work was held for a human, which the owner ruled is not acceptable: a branch either has value and is merged, or has none and is removed. The workaround, opening and closing a throwaway pull request so the N763 route applies, is a ceremony the daemon should not need.

**Severity**: MEDIUM: it is the pile-up the owner ruled against, and it costs an owner turn per branch.

**Status**: ⬜ Open. Fix, test first: `branch-reject request <name> --remote-only` should also accept a remote branch with NO pull request at all (no PR ever opened for that head), with the same reviewer gate, daemon-composed prompt, recovery bundle, leased delete and re-read at delete time; an open PR or a PR merged at the tip still refuses. Until then: open a draft PR for the branch and close it unmerged, then run the route.

### N774 — `worktree-reap` needs a typed confirmation at a terminal, so an agent can never reap a worktree that holds scratch

**Source**: this seat, 2026-12-01, `fix-ccy-dockerfile-arm64-dart` and `plan-00635-host-seat-lane-guard`.

**Evidence**: `worktree-reap --reap --only agent-a51a42205f81671e6-b4d05bf1` -> "evacuation refused: no typed confirmation at a terminal (stdin and stdout both a TTY)". The other worktree (`agent-ae03fdea2d995acb1-74f150fe`) refuses because two of its scratch files are reported REFERENCED, "named by 45 tracked line(s)" (the first at `.claude/project-handlers/pre_tool_use/test_enforce_llm_qa.py:478`). The check matches on the full scratch path, not the bare name (`core/scratch_references.py`), so those lines name the path as a string; whether a test fixture string should keep a throwaway log alive is the open question. Both branches are merged into main; only their worktree scratch holds them, for days.

**Severity**: MEDIUM: merged branches stay in the pool for ever and the stop guard names them on every stop.

**Status**: ✅ Fixed by [Plan 00646](../Completed/00646-worktree-hygiene-and-cross-project-introspection/PLAN.md) Task 2.3 (release note 142). `branch-sweep --clean --apply` now archives a proven-merged worktree's scratch into the main checkout's store (restorable with `scratch-sweep restore <id>`) and then removes the worktree, with no typed confirmation; anything else a removal would lose, or a live process in the worktree, still keeps it. Decision on (2): a tracked line naming a scratch path still marks it referenced, so that entry still keeps its worktree. Original proposal: (1) let the reap archive scratch through the same archive-and-restore route `scratch-sweep-apply` uses, which is already standing-authorised and restorable, instead of demanding a typed confirmation, if the owner allows it (the standing authorisation covers the `scratch-sweep-apply` housekeeping step only); (2) decide whether a tracked line that names a scratch path inside a test fixture should keep that file referenced.

### N775 — a perf-sweep timing assertion fails a ledger-only pull request by 4 percent

**Source**: this seat, 2026-12-01, PR 308 (a one-file ledger change).

**Evidence**: the `Performance sweeps` job failed on `tests/unit/handlers/pre_tool_use/test_subagent_full_qa_blocker.py:4253`: `assert (106.209558526 - 104.645953606) < 1.5` (1.56 s against a 1.5 s budget, `scaled_cpu_seconds(1.5)`), and the `QA gate` failed with it. A rerun of the failed jobs passed with no code change. A change that touches no source cannot move that number, so the margin is below the runner's noise.

**Severity**: LOW to MEDIUM: a red gate on a green change costs a rerun and trains people to rerun red.

**Status**: ⬜ Open. Fix, test first: measure the test's spread on the CI runner, then give it a budget with real headroom, or assert the work done (calls made, no quadratic growth) instead of a wall-clock bound.

### N776 — `worktree-reap` and `branch-sweep` keep a merged branch's worktree because it holds the daemon's own runtime files

**Source**: this seat, 2026-12-02.

**Evidence**: a merged branch's worktree is kept because it holds files the daemon itself wrote: `untracked/.protected-paths.snapshot`, `untracked/bin/`, `untracked/cleanup_status.json`, `untracked/daemon.launch.lock`, `untracked/relay-build/`, `untracked/relay-repair/`. Another worktree is kept for `untracked/config-changes/`, `untracked/scratch/` and `untracked/truth-changes/`. Every worktree where the daemon ran hits this.

**Severity**: MEDIUM: merged branches pile up in the pool and the stop guard names them on every stop. Related to N774.

**Status**: ✅ Fixed by [Plan 00646](../Completed/00646-worktree-hygiene-and-cross-project-introspection/PLAN.md) Task 2.3 (release note 142). `untracked/config-changes/` and `untracked/truth-changes/` are in the default `branches.cleanup_after_merge.regenerable` list; the runtime files named above count as regenerable only in a self-install checkout, because a client's daemon keeps them under `.claude/hooks-daemon/untracked/`; `untracked/scratch/` is archived by the sweep (N774). Agent notes written directly under `untracked/` (outside `scratch/`) still keep the worktree.

### N777 — `housekeeping --run scratch-sweep-apply` removes nothing while the scratch caps stay at BLOCK

**Source**: this seat, 2026-12-02.

**Evidence**: `hooks-daemon housekeeping --run scratch-sweep-apply` removed 0 entries while the scratch caps stayed at BLOCK (37k directories, 5.8 GB). Its output lists many archives as `absent: no archive file`.

**Severity**: MEDIUM: the caps cannot clear, so new scratch trees stay denied.

**Status**: ⬜ Open. Find why entries are not archived (the `absent: no archive file` lines are the lead), fix test first, then confirm the caps clear.

### N778 — delegated sub-agents manage scratch outside the housekeeping route

**Source**: this seat, 2026-12-02.

**Evidence**: a delegated security-reviewer sub-agent created and deleted a scratch folder by itself, outside the housekeeping route. Another sub-agent left its own scratch files behind.

**Severity**: LOW to MEDIUM: scratch is owned and swept by the daemon, and entries made or removed outside it add to N777.

**Status**: ⬜ Open. Decide whether sub-agent scratch creation and deletion should be guarded or routed through `hooks-daemon scratch new`.

### N779 — a failed required CI shard cannot be read until the whole run ends, and the matrix summary hides the failing test

**Source**: this seat, 2026-12-02.

**Evidence**: `gh run view --log-failed` and `gh api .../logs` return no log until the whole run ends, including the non-blocking arm64 job, so a failed required shard cannot be read for 10+ minutes. The matrix summary does not show the failing test name; it appears only in the downloaded artifact `qa/tests-py3.11-rest-integration.log`.

**Severity**: MEDIUM: every red shard waits on the slowest job, and the failure cause needs an artifact download.

**Status**: ⬜ Open. Print the failing test names in the job summary, and consider not holding the run open on the non-blocking arm64 job.

### N780 — release-note ordinals collide between two open pull requests and only CI on the second to merge reports it

**Source**: this seat, 2026-12-02, PRs 311 and 309.

**Evidence**: both PRs took ordinal 130. Only the second to merge learns of the collision, from CI.

**Severity**: LOW to MEDIUM: a late red gate and a renumber after review.

**Status**: ⬜ Open. Fix: detect an ordinal already taken by another open PR at creation time, or assign ordinals at merge.

### N781 — a glob whose first part is only a wildcard and then goes deeper skips the `..` and outside-cwd tests in the secret-file guard

**Source**: this seat, 2026-12-02, independent reviews of PRs 311, 312 and 314. Present before those PRs.

**Evidence**: `*/../../outside/*`, `./*/../../outside/*`, `cd .. && cat */s*/*` and `cat */*` with the cwd outside the project are allowed, because `_names_no_place` (`secret_file_matching.py:4104`, called at `:4147`) skips a glob that starts with a bare wildcard before the `..` or outside-cwd test at `:4158-4161` runs.

**Severity**: MEDIUM: a protected file can be read through a glob the guard never judges.

**Status**: ⬜ Open. Run the `..` and outside-cwd tests before the early skip.

### N782 — a folder held in a variable or substitution is not judged by the secret-file guard

**Source**: this seat, 2026-12-02, independent reviews of PRs 311, 312 and 314. Present before those PRs.

**Evidence**: `d=/out; cat $d/*` and `cat $(echo /out)/*` are allowed; the folder is unknown when the glob is read.

**Severity**: MEDIUM: any glob is hidden by putting its folder in a variable.

**Status**: ⬜ Open. Treat a glob under an unresolved expansion as unreadable and deny it, or resolve simple assignments.

### N783 — zsh spellings of dot-name matching: fixed for dot names by PR 314, the remaining route is `default_glob_semantics`

**Source**: this seat, 2026-12-02, independent reviews of PRs 311, 312 and 314. Present before those PRs.

**Evidence**: after PR 314, `_NAMES_GLOB_OPTION` (`shell_snapshot.py:74-77`) matches `setopt`, `unsetopt`, `globdots`/`glob_dots` and `(D)`, so `dot_names_hidden` returns False for `zsh -o globdots`, `setopt globdots` and `*(D)` (`:119`), and snapshot text with `setopt` or `globdots` reads as dots on (`:171`). What is left is `default_glob_semantics` (`shell_snapshot.py:104`): it tests only `_SWITCHES_OPTIONS`, so a lowercase `-o` option or `setopt` in the command is missed there; the `**` and case answers can be wrong for zsh. Folded into N786.

**Severity**: LOW: no dot-name gap remains.

**Status**: ✅ Fixed for dot names (PR 314). The `default_glob_semantics` route is tracked in N786.

### N784 — a `GLOBIGNORE=` line in a shell snapshot is ignored although in bash it turns dotglob on

**Source**: this seat, 2026-12-02, independent reviews of PRs 311, 312 and 314. Present before those PRs.

**Evidence**: the snapshot reader does not treat a `GLOBIGNORE=` assignment as enabling dot-name matching, so dot names are still judged hidden.

**Severity**: LOW to MEDIUM: a snapshot that sets it makes the guard under-deny.

**Status**: ⬜ Open. Read `GLOBIGNORE` in the snapshot as dotglob on.

### N785 — an empty shell-snapshots directory counts as dots hidden, and no test pins it

**Source**: this seat, 2026-12-02, independent reviews of PRs 311, 312 and 314. Present before those PRs.

**Evidence**: `all([])` is True (`shell_snapshot.py` ~145), so with no snapshot files the answer is that dot names are hidden. No test pins either answer.

**Severity**: LOW: the answer for a missing snapshot is accidental.

**Status**: ⬜ Open. Decide the intended answer for no snapshots, make it explicit and add a test.

### N786 — `globstar` set through a variable may still read `**` as `*`

**Source**: this seat, 2026-12-02, independent reviews of PRs 311, 312 and 314. Present before those PRs.

**Evidence**: `default_glob_semantics` does not use the glob-option-name detector, so a `globstar` named through a variable is not seen.

**Severity**: LOW to MEDIUM: `**` is read as one level, so a deeper match goes unjudged.

**Status**: ⬜ Open. Use the same glob-option-name detector in `default_glob_semantics`.

### N787 — PR 314 filter-value tests do not pin the fix

**Source**: this seat, 2026-12-02, review of PR 314.

**Evidence**: in `tests/unit/handlers/pre_tool_use/test_secret_file_guard_option_values.py` (the file holding the filter-value cases; `test_secret_file_guard_glob_operands.py` has none), the `rg -g P` and `find -name P` cases pass without the fix. `--exclude=` and a wildcard filter value have no test.

**Severity**: LOW: a regression in the filter-value path would not turn a test red.

**Status**: ⬜ Open. Make those cases fail without the fix, and add `--exclude=` and wildcard-value cases.

### N788 — `*/*`, `**/*` and `ROOT/*/*` are allowed by the documented exemption while `OUT/*/*` is denied

**Source**: this seat, 2026-12-02, review of PR 314.

**Evidence**: the exemption at `protected_file_index.py` ~308-314 allows the first three, while `OUT/*/*` is denied, so the two routes disagree.

**Severity**: LOW to MEDIUM: the same shape gets a different verdict by route.

**Status**: ⬜ Open. Decide one rule for both routes and pin it with a test.

### N789 — process: a security-reviewer sub-agent needs one check id per brief, so one PR needs several dispatches

**Source**: this seat, 2026-12-02, PRs 311, 312 and 314.

**Evidence**: the sub-agent refuses a brief that names no check id, and each dispatch takes one check only. Five review rounds were needed because each round found a narrower edge of the same bash-expansion problem.

**Severity**: LOW: process cost, no code defect.

**Status**: ⬜ Open. Process note only, no fix.

### N790 — this repository's promoted-handler prose puts its CLAUDE.md block over the token budget, so the size notice fires at every SessionStart here

**Source**: this seat, 2026-12-03, Plan 00644 (owner question Q4).

**Evidence**: this repository's promoted handlers carry about 8,500 estimated tokens of prose, against the `claude_md.max_block_tokens` default of 5,000 (PR 333). The block-size notice therefore fires on every SessionStart in this repository.

**Severity**: LOW: a standing notice and a larger block than the budget intends.

**Status**: ⬜ Open. Owner choice: prune the promoted handlers (the design data says 6 of the 11 cost about 4,000 tokens for no denies), or raise `max_block_tokens` in `.claude/hooks-daemon.yaml` and record why. Design: `CLAUDE/Plan/Completed/00644-claude-md-compact-rule-list/DESIGN-PROGRESSIVE-DISCLOSURE.md`.

### N791 — which client seats export block-report telemetry is unknown, so the shipped hot-rule list rests on this repository's numbers only

**Source**: this seat, 2026-12-03, Plan 00644 (owner question Q5).

**Evidence**: `block-report --export` writes library rule IDs with counts only, but nothing records which client seats run it or whether sharing the file is acceptable. `HOT_RULE_IDS` in `constants/claude_md_hot_rules.py` was derived from this repository's data.

**Severity**: LOW: the hot list may rank rules that clients rarely hit.

**Status**: ⬜ Open. Owner decision: which seats export, and whether sharing is acceptable. Until then two things wait: the `hooks-daemon` skill step that collects the exports, and regenerating `HOT_RULE_IDS` from merged data.

### N792 — a pull request in merge conflict with main gets no pull_request CI at all, silently

**Source**: this seat, 2026-12-03, PR 334.

**Evidence**: GitHub does not create the `pull_request` run for a PR whose merge with main conflicts. No check appears, and `gh pr checks --watch` exits at once with "no checks reported", which reads as a failure of CI rather than as a conflict.

**Severity**: LOW: a wasted diagnosis, no lost work.

**Status**: ⬜ Open. Process note: when a PR reports no checks, check `mergeable` first; a conflicted PR needs main merged into it. A check that says so in the `gh pr checks` guidance would remove the guess.

### N793 — `branch-sweep` removed a freshly created empty agent branch while its agent was live

**Source**: this seat, 2026-12-02.

**Evidence**: a branch created for an agent, with no commit yet, was swept as merged (its tip is an ancestor of main) and deleted while the agent was still working on it.

**Severity**: MEDIUM: the agent's next commit lands on a branch that no longer exists.

**Status**: ⬜ Open. Fix, test first: the sweep must not treat a branch with no commit of its own as merged work when a live agent or worktree holds it (compare the branch-touch record, N581 shape).

### N794 — the plan-only CodeQL-pending exception to the merge rule let an over-long README index row onto main

**Source**: this seat, 2026-12-02, PR 316, fixed by PR 327.

**Evidence**: PR 316 merged under the exception that lets a plan-only change merge while CodeQL is pending. The over-long plan README index row it carried is checked only by the plan-index test, which runs in the full suite and not in the checks the PR waited for. PR 327 fixed it on main.

**Severity**: LOW to MEDIUM: a red full suite on main from a change that merged green.

**Status**: ⬜ Open. Fix: run the plan-index test (or plan QA at commit time) in the required checks, or narrow the exception so it covers no README row change.

### N795 — two timing tests flake on loaded runners

**Source**: this seat, 2026-12-02 and 2026-12-03.

**Evidence**: `tests/unit/handlers/pre_tool_use/test_subagent_full_qa_blocker.py::test_a_big_alias_chain_is_judged_quickly` has a 1.5 s limit and failed at 1.93 s on main and 1.58 s on PR 309; both passed on rerun (same shape as N775). `test_provision_sh ... test_a_pulled_upgrade_is_synced_after_the_hook_has_answered` flaked on the 3.11 slow leg (see N596).

**Severity**: LOW to MEDIUM: a red gate on a green change.

**Status**: ⬜ Open. Fix, test first: measure the spread on CI and give each a budget with real headroom, or assert the work done instead of wall-clock time.

### N796 — merged branches kept with a reason still count against the merged pool cap, so every new branch is refused while the reap needs a human terminal

**Source**: this seat, 2026-12-03.

**Evidence**: the merged pool holds 11 of 10, so creating any branch is refused. Branches kept with `branch-keep <name> --reason ...` still count, and `worktree-reap` needs a typed confirmation at a terminal (N774) and keeps worktrees holding the daemon's own runtime files (N776), so an agent cannot clear the pool.

**Severity**: MEDIUM: all new branch work stops until a human acts.

**Status**: ⬜ Open. Decide one rule: either a kept branch leaves the cap count (it has a recorded reason), or the sweep gets an agent-usable route; pin it with a test.

### N797 — a catch-up sub-agent stalled for six hours with no commit

**Source**: this seat, 2026-12-02.

**Evidence**: a sub-agent given a catch-up task made no commit for six hours. It was stopped, and its worktree was committed by hand to keep the work.

**Severity**: LOW: process cost; the work survived only because the worktree was committed manually.

**Status**: ⬜ Open. Process: a stalled-agent check (no commit or tool progress past a limit) that notifies the coordinator; no fix designed.

### N798 — a committed config can carry a field only a newer release knows while `daemon.expected_version` pins an older one, so the pinned daemon refuses its own config and the seat goes silent

**Source**: dogfood/field report, 2026-12-03.

**Evidence**: a client project pinned to an older release committed `branches.home` and `branches.home_commit`, two keys added in a later release, with the pin unchanged. The installed pinned daemon then rejected both on restart (exit 1, "Unknown field ... at: <key>"). The daemon was down, Bash was denied (fail-closed) and the seat went silent. Likely cause: the config change was written while a newer daemon than the pin was running, and nothing validated the change against the pinned version. Related work covers other moments: PR 318 judges provision-path config validity against the TARGET version, and release note 134 makes stop/status tolerate a newer config. Neither covers commit time.

**Severity**: HIGH: a serious daemon bug; the owner's ruling is that config must never get ahead of the expected version.

**Status**: ⬜ Open, planned in [Plan 00645](../00645-config-never-ahead-of-expected-version/PLAN.md). Fix direction: validate every config change, whether written by the daemon, an upgrade, or hand-edited and committed, against `expected_version` rather than the running daemon; refuse or warn loudly at commit time (an existing commit gate fits) when the config uses a field the pinned version does not know. Test first.

### N799 — a seed entry cannot be scoped to one checkout kind, so one absent entry fails every worktree where it legitimately does not exist

**Source**: dogfood/field report, 2026-12-03.

**Evidence**: a client project's shared config lists seven seed entries (protected secret files, a local settings file, a vendored directory and its hash file) that exist on a desktop checkout and not in a container checkout. In the container every isolated-worktree creation failed with `WorktreeSeedError`: "Cannot seed worktree - 7 configured entries are unusable". The full message names each absent entry by path (`worktree_seeding.py:105`, raised at `:296-300`), but a log or relay that carries only the headline reads as an anonymous count, so the report called it "by position". There is no way to scope an entry to one checkout kind (for example a vault entry that must stay required on a desktop but may be absent in a container), short of a per-checkout config. Marking an entry `optional: true` exists today (an absent optional entry is skipped with a log line), but in a shared config it also hides the entry going missing where it must exist.

**Severity**: MEDIUM: a hard failure, and a choice between a weaker check and a per-checkout config.

**Status**: ⬜ Open. Fix direction: add a per-entry scope or a required-where condition so one shared config can say "required here, optional there"; consider putting the first few absent paths in the headline so a truncated log still names them. Test first. Correction recorded after independent review: the first draft of this entry wrongly said the error names entries by position only; only the two protected-link refusals do (`worktree_seeding.py` copy-mode check, `worktree_seed_apply.py:242-252, 289`), and neither concerns absence.

### N800 — a seat stuck behind a down daemon cannot ask for help, and a daemon that dies right after start leaves no startup output

**Source**: dogfood/field report, 2026-12-03.

**Evidence**: when the daemon cannot start, the PreToolUse recovery carve-out in `.claude/init.sh` (`_RECOVERY_SUBCOMMANDS`: restart, status, logs, stop, start, repair, diagnose via the install's own launcher, plus Read of regular files and a few read-only Bash shapes) does not include the team-messaging command. The daemon's stdout and stderr go to /dev/null at start (`cli.py`, about lines 1020-1028), so a daemon that dies right after start leaves no evidence.

**Severity**: MEDIUM: a stuck seat has no route to report it, and the cause of a start failure is lost.

**Status**: ⬜ Open, needs an owner decision (the carve-out is deliberately closed). Fix direction: add ONE fixed, exact team-messaging command shape, not a configurable hole; persist the daemon's startup stdout/stderr so an early death leaves evidence.

### N801 — a config precondition checked only at load time can change before the gate that relies on it acts

**Source**: independent review of a protected-config PR, 2026-12-03.

**Evidence**: the release-call block's enable check (preconditions present, write protection in force) runs when the config is loaded. A daemon that has been running for hours keeps the result it computed at start, so a precondition removed afterwards is not seen until the next load.

**Severity**: LOW today: nothing reads the block yet, and the route ships disabled.

**Status**: ⬜ Open, tracked as Plan 00643 Task 1.1a. Fix direction: each gate that consumes the block calls the loader again at the moment it acts, with a test that removes a precondition after load.

### N802 — the write-protected-paths guard allows an interpreter one-liner that opens a protected file for writing

**Source**: independent review of a protected-config PR, 2026-12-03.

**Evidence**: a Bash command running an interpreter with an inline program string that opens a listed path in write mode is allowed by the `write_protected_paths` guard; redirects, `tee`, `cp`, `touch` and the other shell routes to the same path are denied.

**Severity**: MEDIUM: the guard is a backstop against agent mistakes, but this is an ordinary way to write a file.

**Status**: ⬜ Open, tracked as Plan 00643 Task 1.1b. Fix direction: treat an interpreter `-c` program that names a listed path as a write unless it is known to only read, matching how the guard already fails closed on unknown verbs; test first.

### N803 — a config file that is a named pipe hangs the config read at daemon startup

**Source**: independent re-review of a protected-config PR, 2026-12-03.

**Evidence**: a config reader that opens its file with a plain whole-file read, after checking only that the path exists, blocks forever when the path is a FIFO (named pipe) with no writer. At daemon startup that read runs in the daemon child, so the daemon never comes up and no degraded-mode reason is reported.

**Severity**: LOW: the file is write-protected, so only a deliberate act creates a pipe there; but a hang is the one failure the fail-closed reader cannot report.

**Status**: ⬜ Open, tracked as Plan 00643 Task 1.1c. Fix direction: refuse anything but a regular file (no FIFO, socket or device) before reading, reported like every other unreadable block; test first.

### N804 — no audited route to delete an unpushed branch a human has cleared on the record

**Source**: field report from a client seat, 2026-12-03. The first report claimed the guard wrongly refused a delete because origin held the tip under a backup ref; the reporter withdrew it after checking: the backup ref existed only in the seat's own checkout, so the commits were on no remote and the refusal was correct.

**Evidence**: deleting a local branch whose commits are on no remote is refused (R-GIT-BRANCH-FORCE-DELETE), correctly. Today only a human typing the delete in each seat clears it. The team's direction is that branch hygiene must not need a human typing in every seat, an agent must not be able to clear its own branches, and a devops agent should be able to, fully audited. A local `refs/backup/*` ref an agent made must keep NOT counting as keeping work, and must not become a way round the guard (no change needed there).

**Severity**: MEDIUM: a design gap that leaves clearing unpushed branches as manual human work.

**Status**: ⬜ Open, a design need that needs an owner decision on the trust model. Idea to weigh: an approval token bound to repo, branch and tip sha, produced by a human's verified answer (`teamchat verify`) or a signed note, with the delete naming the token in its audit line; a changed tip invalidates it. Risks to design for: the token must not be producible or replayable by the agent being cleared, and the guard must verify it rather than trust text. Related: Plan 00643 (coordinator-relayed human approval) solves the same shape for releases and may be reusable.

### N805 — worktrees sprawl with no value judgement, and a checkout shared by a container and its host sees live worktrees as prunable

**Source**: owner directive relayed by the coordinator (verified human), 2026-12-03: "like branch hygiene we need worktree hygiene. We cannot tolerate uncontrolled sprawl"; "once we finally get branch hygiene working cleanly then worktree hygiene can follow and we should start introspecting projects across all teams now".

**Evidence**: a project checkout used both in a container and on its host records worktree links under the container path, so from the host git marks LIVE worktrees `prunable`; a `git worktree prune` run on the host would have dropped 15 on one machine. The daemon's own `WorktreeRemove` handler runs a bare `git worktree prune` after a removal, and no guard matches `worktree prune`. Merged worktrees also stay because of N774 and N776. Nothing reports branch and worktree state across projects.

**Severity**: HIGH: the owner rules sprawl intolerable, and a wrong-side prune breaks live work.

**Status**: ✅ Fixed by [Plan 00646](../Completed/00646-worktree-hygiene-and-cross-project-introspection/PLAN.md). The work shipped in these PRs and release notes:

- Each worktree record is classified `live`, `foreign-side`, `unverifiable` or `truly-gone` (release note 144).
- The daemon's own prune spares the other side's records (PR 362, release note 151).
- `R-GIT-WORKTREE-PRUNE-OTHER-SIDE` denies a bare prune or remove over them (PR 365, release note 152).
- Every reap, sweep and stale-checkout surface reads the side (PR 366, release note 154).
- One keep/remove/human verdict per worktree, with a proof re-read before removal and worktree counts at session start and stop (PR 371, release note 158).
- N774 and N776 are fixed (Task 2.3).
- A read-only `project-census` (PR 369, release note 157).
- The core worktree guidance no longer offers a bare prune or `rm -rf` (release note 162).

Related: Plan 00519 (relative worktree links, Blocked) would remove the cause.

### N806 — a scratch archive that fails part-way reports only the error, with no restore lines for the entries it already archived

**Source**: found while building the merged-worktree scratch evacuation (PR 353), 2026-12-03.

**Evidence**: the archive packer stops at the first failing entry and reports the error alone; entries archived before it are in the archive store but the output names no `scratch-sweep restore <id>` line for them, so an operator has to search the store to find them.

**Severity**: LOW: nothing is lost, but recovery needs digging.

**Status**: ⬜ Open. Fix direction: on a partial failure, report every archive id already written alongside the error. Test first.

### N807 — a pull request was merged with QA red because the merge command chained after a grep that only printed the failures

**Source**: self-observed in this repository, 2026-12-03 (PR 351).

**Evidence**: the agent's merge command ran a check listing that printed the failing checks and exited 0, then chained `gh pr merge` with `&&`; the merge went through with the QA gate red and was fixed forward in the next PR. A merge helper that refuses unless every non-optional check completed green has prevented a repeat since.

**Severity**: HIGH: red code reached the main branch.

**Status**: ⬜ Open. Fix direction: a daemon guard on `gh pr merge` that reads the PR's check rollup and denies while any required check is not green, naming the failing checks. Test first.

### N808 — a semgrep finding passed one PR's CI and only failed on the next PR

**Source**: self-observed in this repository, 2026-12-03.

**Evidence**: a new module using a banned path-containment call (`pathlib-quadratic-containment`) merged green, and the same finding then failed the QA job of an unrelated later PR. The changed-tier QA apparently did not run semgrep over the new file on the PR that added it.

**Severity**: MEDIUM: a QA rule silently does not gate the change that breaks it, and blames a later one.

**Status**: ⬜ Open. Fix direction: find why the changed-tier selection skipped semgrep for that change and make a new source file always reach it. Test first.

### N809 — a PreToolUse chain timed out on a plain `mkdir && mv` command, and the deny names no slow handler

**Source**: self-observed in this repository, 2026-12-03.

**Evidence**: a `mkdir <dir> && mv <26 files> <dir>` command in a worktree was denied as "not judged in time (exceeded its 20.00s dispatch budget)". The deny is fail-closed, which is right, but it names no handler, so the slow one cannot be found from the message.

**Severity**: MEDIUM: an ordinary command is refused, and the cause is invisible.

**Status**: ⬜ Open. Fix direction: name the handler (or handlers) still running when the budget ran out in the deny and the log; then profile the slow one on many-argument `mv`. Test first.

### N810 — agents write throwaway files loose under a worktree's untracked tree, so the worktree can never be removed losslessly

**Source**: self-observed in this repository, 2026-12-03.

**Evidence**: one worktree held 26 loose files (PR bodies, commit messages, QA captures, journal drafts) directly under `untracked/` rather than in a scratch entry. Scratch evacuation moves scratch, not loose files, so the worktree stays unremovable.

**Severity**: MEDIUM: a direct cause of worktree sprawl (N805).

**Status**: ⬜ Open. Fix direction: an advisory (later a guard) on a write to a loose path under a worktree's `untracked/` that points at `hooks-daemon scratch new`. Related: [Plan 00646](../Completed/00646-worktree-hygiene-and-cross-project-introspection/PLAN.md). Test first.

### N811 — a local branch appeared with no record of who created it

**Source**: self-observed in this repository, 2026-12-03.

**Evidence**: a local branch named after a PR number appeared, most likely from an agent's `gh pr checkout`. The branch guard only records branches made through the commands it judges, so this one has no creator, session or reason on record.

**Severity**: LOW: an unexplained branch costs a pool slot and an investigation.

**Status**: ⬜ Open. Fix direction: judge `gh pr checkout` (and any other branch-creating command the guard misses) like `git checkout -b`, recording who made the branch. Test first.

### N812 — a branch created at the default tip reads as merged, so the sweep deleted it, and its worktree, before its first commit

**Source**: self-observed in this repository, 2026-12-03.

**Evidence**: `branch-sweep --clean --remote --apply` deleted a branch and removed its worktree two minutes after `git worktree add -b <name> <path> origin/main` created them. A branch at the default tip is an ancestor of it, so the inventory classified it as merged. It counted in the merged pool, which pushed the pool over its cap and made the creation guard refuse the next branch, and the clean sweep took it as a deletion candidate. The stop guard already knew this shape from the reflog.

**Severity**: HIGH: the sweep removed a branch and worktree that were about to be used.

**Status**: ✅ Fixed by [Plan 00646](../Completed/00646-worktree-hygiene-and-cross-project-introspection/PLAN.md) Task 2.6 (release note 145). A local branch whose reflog shows no work of its own and was created inside `branches.unstarted_grace_hours` (default 24) is open work: outside the merged pool and the clean sweep, reported as just created. Older, it is merged as before. Only a commit, cherry-pick, revert or `Merge made by` reflog entry counts as work, so a rebase does not end it; with no reflog (or an unreadable one) the age is the worktree's creation, else the loose ref file's time, else the tip commit's date. Integration-line tips are covered too. Known limit: no reflog, no worktree and a packed ref. The reflog rule is shared with the stop guard in `core/branch_reflog.py`.

### N813 — a branch keep cannot be lifted once its reason no longer holds

**Source**: self-observed in this repository, 2026-12-03.

**Evidence**: ten keeps placed between 2026-11-23 and 2026-12-02 read "reap pending a human" or "kept until the unreadable-process fix". The fixes have since merged, so the sweep could now prove those branches lossless, but `branch-keep` has no lift: each keep holds its branch, and its slot in the merged pool, until the dormancy limit expires it.

**Severity**: MEDIUM: stale keeps hold pool slots the creation guard counts.

**Status**: ✅ Fixed by [Plan 00646](../Completed/00646-worktree-hygiene-and-cross-project-introspection/PLAN.md) Task 2.8, PR 358 (release note 147): `branch-keep <name> --lift --reason ...`. A lift is a newer event in the keep note, so a remote copy cannot bring the keep back; it only makes a branch eligible for the proof-based sweep, so an agent may lift.

### N814 — write_protected_paths denied a read-only `git notes show` loop

**Source**: self-observed in this repository, 2026-12-03.

**Evidence**: `for c in ...; do git notes --ref <ref> show $c; done` was denied as touching a protected path. The unresolved `$c` argument fails closed even though `git notes show` only reads.

**Severity**: LOW: a read is refused; `git log --notes` works around it.

**Status**: ⬜ Open. Fix direction: treat read-only git verbs (`notes show`, `notes list`, `log`, `show`) as reads, so an unresolved argument to one cannot imply a write. Test first.

### N815 — archive records whose archive file is missing

**Source**: self-observed in this repository, 2026-12-03.

**Evidence**: the scratch archive index lists records (14 at the last count, for example `20261128T114023Z-6ddee7d281e2`) reported as "absent: no archive file". Restoring one fails, and nothing says how the file went missing.

**Severity**: MEDIUM: an archive promised as restorable is not.

**Status**: ⬜ Open. Fix direction: find which path deletes or never writes the archive file for an indexed record; make the record and the file one atomic step, and have the sweep report an orphaned record once with its cause. Test first.

### N816 — flaggable_content_channel_guard ignores a `cd` before a relative `grep -r`

**Source**: self-observed in this repository, 2026-12-03.

**Evidence**: `cd <scratch dir> && grep -r <pattern> .` was denied as reading a flaggable fixture tree under `tests/fixtures/`. The guard resolved `.` against the project root, not the `cd` target.

**Severity**: LOW: a search of an unrelated directory is refused; an absolute path works around it.

**Status**: ⬜ Open. Fix direction: resolve relative search targets against a leading `cd` in the same command, as other guards already do. Test first.

### N817 — a text-matching fence test is missing from the targeted test map

**Source**: self-observed in this repository, 2026-12-03.

**Evidence**: a comment in `core/branch_cleanup.py` named the evacuation module and failed `tests/unit/core/test_scratch_archive_unreachable.py`, a text-match fence. The targeted run before the push did not include that fence, so only CI's full unit suite caught it.

**Severity**: LOW: a CI round trip lost, no wrong merge.

**Status**: ⬜ Open. Fix direction: map changes under `core/` that the fence scans to the fence tests in the change-to-tests map. Test first.

### N818 — a keep stamped by a fast clock never lapses while its stamp is in the future

**Source**: self-observed in this repository (review of Plan 00646 Task 2.8), 2026-12-03.

**Evidence**: a keep's age is `now - Kept-At`, clamped at zero. A clone whose clock runs far ahead writes a `Kept-At` in the future, and nothing records when this clone first saw the keep, so its age stays at zero until real time passes the stamp. Later events stamp after the newest one, so they carry the future time forward.

**Severity**: LOW: needs a badly skewed clock; it delays dormancy lapse, it does not lose work.

**Status**: ⬜ Open. Fix direction: cap how far ahead of `now` an event stamp may be when read, or record a first-seen time per keep. Test first.

### N819 — a perf_sweep timing test fails CI on runner noise

**Source**: self-observed in this repository (CI on a pull request that does not touch the handler), 2026-12-03.

**Evidence**: `tests/unit/handlers/pre_tool_use/test_subagent_full_qa_blocker.py::test_many_appends_each_run_are_judged_quickly` measured 1.59 s and then 1.71 s against a `scaled_cpu_seconds(1.5)` limit, while it takes 0.46 s locally on the same commit. It failed the Performance sweeps job, and the QA gate with it, on a change that never runs the code under test.

**Severity**: MEDIUM: a red gate on unrelated work costs a CI round trip and teaches agents to re-run failures.

**Status**: ✅ Fixed in PR 356. The file's 11 perf_sweep tests now assert a cold best-of-three growth ratio between n/10 and n (below 30; linear is about 10), keep a generous hang guard, and are sized so that both runs are fully judged. Converting them showed that three old inputs were only scanned (over the byte cap) and seven ran out the parse meter. Proof tests cover an injected quadratic cost and meter exhaustion. Other files' absolute perf bounds were not audited.

### N820 — the sweep evacuator has two process seams, and a test that sets one reads the real `/proc` through the other

**Source**: self-observed in this repository (CI failure on a Plan 00646 pull request), 2026-12-03.

**Evidence**: `sweep_evacuator(main, seams=EvacuateSeams(...), process_cwds=...)` takes one process seam for its live-worktree probe and another (`EvacuateSeams.process_cwds`) for the scratch classification. A new test set only the first. It passed locally, where `/proc` is readable, and failed on CI, where the classification read the runner's unreadable processes and refused as incomplete.

**Severity**: LOW: no production effect (both default to the real `/proc`), but a test passes locally and fails on CI.

**Status**: ⬜ Open. Fix direction: one seam carrying both readers, or a default that makes the probe read `seams.process_cwds` unless a test deliberately gives it a different map; a guard test that the classification never reads the real `/proc` when a seam is given. Test first.

### N821 — a release note's wrong heading is caught only by CI's integration suite

**Source**: self-observed in this repository (CI failure on a Plan 00646 pull request), 2026-12-03.

**Evidence**: a new pending release note began `# New:` instead of `# Callout:`. Nothing at write or commit time checked the shape. `tests/integration/test_pending_release_notes_holding_area.py` caught it on CI, a full round trip after the push. Same family as N817: a shape test that the targeted run before a push does not include.

**Severity**: LOW: a CI round trip lost, no wrong merge.

**Status**: ⬜ Open. Fix direction: check the holding-area shape when a file under `CLAUDE/UPGRADES/UNRELEASED/release-notes/` is written (the docs QA edit check), and map that folder to the holding-area test in the change-to-tests map. Test first.

### N822 — the acceptance harness fails CI when the Kotlin linter's cold start exceeds 15 s

**Source**: self-observed in this repository (CI on a Plan 00646 pull request that touches no linter code), 2026-12-03.

**Evidence**: `tests/acceptance/test_playbook_harness.py::TestTheDeclaredProbesBehaveAsDeclared::test_every_executable_probe_matches_its_expected_decision_and_reason` failed with "INCONCLUSIVE, not passed: #247 LintOnEditHandler: the Kotlin linter timed out after 15s, so the handler's verdict was never reached". The probe's verdict depends on a JVM tool's start-up time on a shared runner.

**Severity**: MEDIUM: a blocking release gate goes red on runner speed, unrelated to the change.

**Status**: ✅ Fixed: it recurred on 2026-12-04 (a Plan 00646 Task 1.2 pull request). Both jobs that run the harness against a live daemon (`qa.yml` targeted, `test-shards.yml` tests) now warm the Kotlin compiler with one throwaway compile before the tests, as they already warmed Swift and Go; the 15 s budget is not raised. `tests/integration/test_ci_warms_slow_linters.py` fails if either job stops warming `kotlinc`, `swiftc` or `go vet` before its test step. A linter timeout still reads INCONCLUSIVE, which the blocking gate rightly refuses.

### N823 — secret_file_guard denies a git pathspec that excludes secret-named files

**Source**: self-observed in this repository, 2026-12-03.

**Evidence**: `git grep ... -- 'src/.../core/*.py' ':!src/.../core/*secret*'` was denied under R-SECRET-BASH-MENTION on the exclusion token itself. The command reads no protected file; its `:!` pathspec exists to keep them out. A plain `scratch_*.py` glob in a `grep` was also denied because a source file under it has "secret" in its name.

**Severity**: LOW: a search is refused; naming individual files works around it.

**Status**: ⬜ Open. Fix direction: treat a git `:!`/`:(exclude)` pathspec (and `grep --exclude`) as an exclusion, not a mention; and judge a source-tree glob by whether it reaches a protected file under the configured globs, not by a name substring. Test first.

### N824 — a merged worktree is held for a day by its own fresh scratch, so every merge refills the merged pool

**Source**: self-observed in this repository, 2026-12-03.

**Evidence**: after three merges in one evening, `branch-sweep --clean --remote --apply` removed no local branch. Every merged worktree was refused because its scratch entries were LIVE (inside their 24-hour TTL) or REFERENCED and not yet due, with no process using them. The merged pool reached 10 of 10 and the creation guard refused new branches. Evacuation already archives into the main checkout restorably, so an entry's age alone protects nothing once its branch has merged; only real use (a process working in it, a file held open, a recorded background command) should hold a worktree.

**Severity**: HIGH: the pool fills with every merge and blocks new work for a day.

**Status**: ✅ Fixed by Plan 00646 Task 2.9 (release note 148): a merged worktree's evacuation archives an entry held by its age alone (TTL) once nothing in it has changed for `branches.evacuation_quiet_minutes` (default 60); a REFERENCED entry, old or young, is archived as REFERENCED in a never-expiring archive; an entry in use, and a KEPT, PROTECTED or STUCK one, still holds the worktree, and the check is repeated before packing. Plain `scratch-sweep --apply` keeps the TTL.

### N825 — a worktree whose session id the main checkout already holds under another timestamp is refused for ever

**Source**: self-observed in this repository, 2026-12-03.

**Evidence**: `worktree-reap` refused with "evacuation refused: s-20261203T193331Z-897a829a: the main checkout already holds s-20261125T122917Z-897a829a for this session, so a restore could not find the directory the records name". The same session started in two checkouts has two timestamp prefixes; a second same-id twin would be unrestorable, so evacuation refused and the worktree was held for ever.

**Severity**: MEDIUM: the refusal is safe but nothing a human does short of moving files by hand releases the worktree.

**Status**: ✅ Fixed by Plan 00646 Task 2.10 (release note 149): the worktree session's children are archived into the main checkout's existing directory for that session id (the records name it, restore finds it, its manifest is untouched); a child name already there refuses the worktree naming both paths.

### N826 — the creation guard counts a just-created branch as merged, though the inventory reads it as open

**Source**: self-observed in this repository, 2026-12-03.

**Evidence**: after `git worktree add -b plan-00646-session-dir-same-id <path> origin/main`, the inventory said "just created: no work of its own yet, inside the unstarted grace window", but `branch-preflight` listed the branch in the merged pool and the creation guard refused the next branch (R-BRANCH-MERGED-POOL) because that pool hit its cap. This is the N812 symptom Plan 00646 Task 2.6 (release note 145) claimed to fix; its tests exercised only the inventory, while the guard reads pools through `branch_creation.read_pools`, which had no unstarted exception.

**Severity**: HIGH: a branch made for new work fills the merged pool and blocks the next creation.

**Status**: ✅ Fixed by Plan 00646 Task 2.11 (release note 150): the guard's merged set applies the inventory's rule through one shared judgement (`branch_reflog.judge_branch`/`unstarted_names`) over one batched reflog read, and a cross-check test pins the inventory's and the guard's pool membership together.

### N827 — secret_file_guard denies a throwaway script whose `cd` target is a variable

**Source**: self-observed in this repository, 2026-12-04.

**Evidence**: a probe of `git worktree lock` was refused twice. A `bash -c` command starting `cd $d` (a scratch entry path from `scratch new`) was denied under R-SECRET-BASH-MENTION, and a `Write` of the same steps as a script taking the directory as `$1` was denied under R-SECRET-SCRIPT-AUTHOR. Both said "where this command's paths lead could not be worked out". Neither named a protected path; the script wrote only into a fresh temporary repository. A third instance followed: `f=<ledger path> && awk ... $f > $f.new && mv $f.new $f`, resolving a merge conflict in this ledger, was denied under R-SECRET-READ ("a secret-named file"), although the only file named was this ledger; the same change through the Edit tool was allowed.

**Severity**: LOW: the probe moved into a pytest test, which was the better home anyway; but any script that changes into a directory given as a variable is refused, which pushes work towards less checkable shapes.

**Status**: ⬜ Open. Fix direction: when a `cd` target cannot be resolved, judge the later relative paths against the configured protected globs by their basenames and relative shapes, and deny only when one of them could match; for an authored script, a positional-parameter `cd` should not on its own make every path unresolvable; a shell variable assigned a literal path earlier in the same command should be substituted before the paths are judged. Test first.

### N828 — write_protected_paths denies a redirect to a loop-variable path inside the session's scratch directory

**Source**: self-observed in this repository, 2026-12-04.

**Evidence**: a `for j in ...; do gh run view --job $j --log-failed > <session scratch dir>/r-$j.log; done` command was denied under R-WRITE-PROTECTED-PATH, naming a protected source file the command never mentions. The literal prefix of the target already placed it under `untracked/scratch/`, which holds no protected path; only the loop variable in the file name was unknown.

**Severity**: LOW: spelling each job id out worked; but the deny names an unrelated file, which reads as a wrong diagnosis.

**Status**: ⬜ Open. Fix direction: when a write target is partly unknown, match the protected list against the known directory prefix, and deny only when a protected path could lie under it; never name a protected path the target cannot reach. Test first.

### N829 — secret_file_guard reads an unexpanded file-list variable as a recursive search

**Source**: self-observed in this repository, 2026-12-04.

**Evidence**: `F=$(git diff --name-only origin/main...HEAD -- '*.py'); black --check $F; ruff check $F` was denied under R-SECRET-READ as "a recursive search would read a protected file under its roots". The variable held only changed Python files; neither tool was given a directory. The same command with the files written out was allowed.

**Severity**: LOW: writing the list out works, but a whole class of "lint what changed" commands is refused. Same family as N827 (an unresolved variable makes the guard assume the worst shape).

**Status**: ⬜ Open. Fix direction: an unexpanded word in argument position of a formatter or linter is an unknown file list, not a recursion root; judge it like N827's unresolved paths rather than as the working directory. Test first.

### N830 — legacy undated background-process records hold merged worktrees' scratch for a day

**Source**: self-observed in this repository, 2026-12-04.

**Evidence**: after merges, `branch-sweep --clean --remote --apply` kept two merged worktrees because older records in the background-process ledger, written before records carried a start time, still named their scratch. Those records are dated to the ledger's first dated record, so they count as recent for up to a day, though no process from them is alive.

**Severity**: LOW: self-limiting (the hold lapses within a day), but each merge during that window leaves a branch in the merged pool.

**Status**: ⬜ Open. Fix direction: an undated record whose process is not alive (no matching pid, or a pid reused by another command) is ignored by the use check; keep the conservative date only when liveness cannot be decided. Test first.

### N831 — a long-lived session's own scratch directory holds the scratch cap, because the sweep judges it as one entry

**Source**: self-observed in this repository, 2026-12-04.

**Evidence**: `scratch-sweep --json` gave the session directory of a nine-day session one verdict, LIVE ("process holds a file inside the entry open", "a tracked background command names the entry"). Beneath it, five review copies and measurement trees of about 25,000 directories, quiet for days, kept the directory cap at BLOCK. `housekeeping --run scratch-sweep-apply` removed nothing, and the session may not `rm` scratch.

**Severity**: MEDIUM: a long session fills the cap with its own finished work and cannot clear it; R-SCRATCH-CAP then blocks new scratch trees for every session.

**Status**: ⬜ Open. Fix direction: judge a live session directory's children one by one (TTL, in-use, referenced), so a quiet child is archived while the session runs; keep the session directory itself. Test first.

### N832 — `worktree-reap --reap` refuses a merged agent worktree whose only blocker is scratch

**Source**: self-observed in this repository, 2026-12-04.

**Evidence**: `worktree-reap --reap --only <name>` on a merged agent worktree under `.claude/worktrees/` whose only blocker was `untracked/scratch/` printed `KEEP <name>: evacuation refused: no typed confirmation at a terminal (stdin and stdout both a TTY); nothing was changed; a human runs ...` and exited 1. `branch-sweep --clean` skips every such worktree and names exactly that command as the route, so the two never met.

**Severity**: HIGH: merged agent worktrees fill the merged pool and need a human to clear them.

**Status**: ✅ Fixed by Plan 00646 Task 2.3 follow-up (release note 155): under `--reap` a worktree that passes every keep check gets the sweep's machine consent once the branch is also judged started and merged by the sweep's reflog judgement (a never-committed worktree inside `branches.unstarted_grace_hours`, or a detached one, is still kept); the archive, restore lines, re-checks and live-process refusal are unchanged.

### N833 — a restart's auto-commit on the main checkout leaves local main diverged for good

**Source**: self-observed in this repository, 2026-12-04.

**Evidence**: a daemon restart in the main checkout committed the regenerated CLAUDE.md block straight onto local `main` ("Auto: hooks daemon regenerated CLAUDE.md handler guidance"). Agents never push `main`, so the commit stayed local; the same regeneration later reached `origin/main` through another route. From then on every post-merge `git fetch && git merge --no-edit origin/main` made a merge commit instead of fast-forwarding: local `main` reported 13 commits ahead of `origin/main` while `git diff origin/main main` was empty. The only ways back to a fast-forward are destructive (a hard reset or a forced ref move), which agents must not run or request.

**Severity**: MEDIUM: nothing is lost, but the main checkout's history grows a merge commit per merge, `git status` reports unpushed work that is not work, and the tidy route needs a human.

**Status**: ⬜ Open. Fix direction: in the main checkout on the default branch, the restart should not commit the regenerated block; leave the file changed and let the next `merge origin/main` (which carries the same regeneration once a branch lands it) settle it, or regenerate on a branch. Separately, the post-merge step could detect "ahead only by merges, trees equal" and say so, naming the human-run fix rather than reporting unpushed commits. Test first.

### N834 — `run_semgrep_check.sh` completes its scan in a worktree, then fails formatting the result

**Source**: self-observed in this repository, 2026-12-04.

**Evidence**: in a worktree under `untracked/worktrees/` (no venv of its own), `bash scripts/qa/run_semgrep_check.sh` ran the pinned semgrep and wrote a complete `untracked/qa/semgrep-raw.json`, then failed at the normalisation step with `line 164: : command not found` and exit 127: `resolve_venv_python` returned an empty string, so the script ran an empty command instead of the interpreter. The result was a failed check with no verdict, so a semgrep rule broken by a branch was found only in CI (two `pathlib-quadratic-containment` hits).

**Severity**: MEDIUM: semgrep is the QA layer for project-specific defect shapes; when it cannot report locally, those shapes reach CI before anyone sees them.

**Status**: ⬜ Open. Fix direction: fail closed with a clear message when `resolve_venv_python` returns nothing (name the paths tried), and let a worktree resolve the main checkout's venv as the other QA scripts do. Test: run the script with a repo root that has no venv and assert a named error, not exit 127. Test first.

### N835 — a scratch entry's relative-path needle matches an absolute path into another checkout

**Source**: self-observed in this repository, 2026-12-04.

**Evidence**: `scratch-sweep --json` run inside a merged worktree judged that worktree's `untracked/scratch/s-<session>` LIVE: "process N names the entry in its command line or environment" and "a tracked background command names the entry". The commands named only the main checkout's same-named session directory (`/workspace/untracked/scratch/s-<session>/...`). `entry_liveness` (`core/scratch_liveness.py`) searches process texts and background commands for the entry's absolute path and for its project-relative path; `command_names_path` accepts the relative needle wherever it sits on a component boundary, so it also matches inside an absolute path that leads into a different checkout. One long-lived session therefore pins its same-named session directory in every worktree it ever wrote scratch in, and with it each merged worktree and its branch.

**Severity**: MEDIUM: merged worktrees and their branches stay held for as long as the session lives (the merged pool fills), and the stated rule ("an old, quiet session directory can go while its owner still runs elsewhere") does not hold across checkouts.

**Status**: ✅ Fixed by Plan 00646 follow-up (release note 159, PR 370): a relative needle is dropped only when the shell word before it is a literal absolute path (no `$`, backtick, `(`, `{`, `~`, quote, glob character or backslash) whose real path is not this checkout; relative tokens, run-time paths, globs, `~` and symlink aliases still pin. Original fix direction: match the relative needle only as a relative token, or resolve each token against the process's cwd; keep the absolute needle as is.

### N836 — a recorded background command that `cd`s into one checkout pins same-named scratch in every other checkout for a day

**Source**: self-observed in this repository, 2026-12-04.

**Evidence**: after the N835 fix merged, `branch-sweep --clean --apply` still kept a merged worktree with `evacuation refused: t.txt: LIVE`. The evacuation classification gave the reason `a tracked background command names the entry`. The only record naming it was a finished background command from the main session, `cd /workspace/untracked/worktrees/<other> && ... > untracked/scratch/t.txt 2>&1; tail -n 12 untracked/scratch/t.txt`: its relative tokens can only resolve inside `<other>`, a different checkout. Records are kept for `scratch.background_record_max_age_hours` (24), so one such command holds a same-named entry in every merged worktree for a day. The refusal line itself names no reason (`t.txt: LIVE`), so finding the record needed code.

**Severity**: MEDIUM: merged worktrees and their branches stay in the merged pool for a day per stray record, and the refusal does not say what holds them.

**Status**: ✅ Fixed by Plan 00646 follow-up (release note 160): `command_names_path` resolves a bare relative needle against a leading `cd <literal absolute path> &&` (not `;`, no `..` in the target) that nothing later undoes. Any of these holds: a later directory change or re-rooting flag, a lone `&`, a run-time built path (`$`, backtick, `~`), a `..` anywhere in the rest, or any absolute path in this checkout. The release also needs `realpath(cd_dir/needle)` to differ from `realpath(root/needle)`. The evacuation refusal line now appends the row's first reason. Three review rounds each found false releases (a `;` after a failed cd, a lone `&`, tools that re-root, `..` words and glued `-d..`, symlinked scratch), all fixed test-first.

### N837 — a jq alternative group in a quoted argument is denied as an unreadable glob

**Source**: self-observed in this repository, 2026-12-04.

**Evidence**: a `gh pr view --json ... --jq` filter ending in a parenthesised `//` alternative (a plus sign, an open paren, a field, two slashes, an empty string, a close paren) and an `echo` of the same text were denied R-SECRET-BASH-MENTION with "where this command's paths lead could not be worked out", while a group with no plus sign in front, or with no `//`, was allowed. The guard rescans a quoted body for extglob words because `bash -c` may run it, and `+(...)` reads as an extglob. The `/` splits the word into path components, so the first component holds a group that never closes. `_component_regex` returned None for it, the word expansion stopped with `IncompleteScanError`, and `fails_closed` turned that into a deny of a read-only command. A first fix read the unclosed half as any name; review showed it let `bash -O extglob -c 'cat kit/lib/@(/|*)'` through (bash keeps a group holding `/` as one component, so the `*` option still matches every name).

**Severity**: LOW: a harmless command was refused (the jq `//` operator is common in `gh --jq` filters), and the message named no word and no fix.

**Status**: ✅ Fixed. A word is split at `/` only outside an extglob group (`_glob_components`, used by every glob walk), as bash does. A name holds no `/`, so each option of a group that contains one is dropped and the rest compiled; a group left with no option matches nothing (`@`, `+`), the empty name (`?`, `*`) or any name (`!`). The jq shape matches nothing and is allowed; `@(/|*)`, `@(/|.*)` and `@(*|/)` still match and are denied. A group that never closes in a glob word stays unreadable and is denied (a bash syntax error). A group is read by ONE tokeniser pass over its raw text (`_canonical_group`), which models unquoted text, backslash escapes, `'...'`, `$'...'` and `"..."` (only `\$`, `` \` ``, `\"`, `\\` and backslash-newline are escapes inside), and writes every literal syntax character with a backslash; group depth, the close, the `|` option split and the `/` component split then skip `\c` and nothing else. An option holding a `/` is dropped; the others compile with a literal character escaped. An expansion, an unbalanced quote or a bracket expression widens the component to any name; a group that never closes is denied. A `bash -c` body built from adjacent quoted pieces (`'a'"'"'b'`) is rescanned as the one word it is. Review rounds 2 and 3 found the same class (the close found wrongly: an escaped paren, then a backslash in double quotes); `test_secret_file_guard_extglob_differential.py` now checks the guard against real bash over a generated corpus, so a further desync is a test failure, not a review finding. Round 2: `@(x\)/|*)` and `@(x\)/|.*)` were allowed by the first rule because the escaped paren was counted as the close. Whether main also allowed them was not run end to end; reading main shows the same split at `/` with the first `)` taken as the close, so it very likely did too (a pre-existing gap, not a regression). Quoted bodies are still rescanned and real resolution failures still fail closed. Tests: `tests/unit/handlers/pre_tool_use/test_secret_file_guard_quoted_extglob_slash.py`.

### N838 — a merged worktree is held for a day by a finished background command that wrote its scratch

**Source**: self-observed in this repository, 2026-12-04.

**Evidence**: after each of six merges in one day, `branch-sweep --clean --remote --apply` deleted the remote branch but kept the local worktree with `evacuation refused: <file>: LIVE (a tracked background command names the entry)`. Each record was a finished command that had run inside that worktree and written a scratch file by a relative path. `read_background_records` holds a record whose pid has exited until it is `scratch.background_record_max_age_hours` (24) old, on the grounds that an exited wrapper's child may still run. A running child is also seen by the `/proc` scans (its cwd, its command line and environment, its open files and maps). The merged pool rose to 6 of 10 with branches whose work was on `main`.

**Severity**: MEDIUM: every merge in a busy day leaves a branch in the merged pool for up to a day, and a session that merges often reaches the creation cap on held branches alone.

**Status**: ✅ Fixed. Measured first: a running child is missed by the `/proc` scans when its argv does not name the entry (a subshell forked from a long-lived shell fed on stdin, or a script file whose own text writes the entry) and it holds no descriptor on it at the instant of the scan; an inline `bash -c '... &'` carries the whole command in its argv and is seen. So the release is gated on quiet, not unconditional. For the evacuation of a merged worktree only, `read_background_records` now sets apart (`BackgroundRecords.finished`) a record whose pid is known and has exited or whose start time no longer matches, and such a record stops holding an entry once the entry has been unchanged for `branches.evacuation_quiet_minutes`. A record with no pid, a pid that is running or cannot be read, any `/proc` scan naming the entry, and an entry changed inside the window all still hold. The window is judged on the newest mtime and ctime across the whole entry and is never under 1 minute (`evacuation_quiet_minutes: 0` does not release at once); the dry run and `--apply` agree. Residual limit: a detached process that only reads the entry, or writes to it less often than the window, is not seen (its data is archived and restorable). The evacuation prints a `RELEASED` line naming the reason, the archive is the existing restorable one, and plain `scratch-sweep --apply` is unchanged.

### N839 — a sub-agent may write only to the checkout the main thread happened to be in when it was dispatched

**Source**: self-observed in this repository, 2026-12-04.

**Evidence**: a sub-agent dispatched to fix a defect in worktree A was denied R-SUBAGENT-CROSS-WORKTREE-WRITE on every edit inside A, because the main thread's shell had last changed directory into worktree B before the dispatch, so the guard bound the agent to B. An earlier agent given the same worktree A from a main thread sitting in the main checkout wrote to A without trouble. The agent's binding follows where the coordinator's shell last was, not the worktree the dispatch names, so the same brief succeeds or fails depending on an unrelated earlier `cd`.

**Severity**: MEDIUM: a dispatched agent spends its whole run blocked and returns nothing, and the coordinator cannot see the cause until the agent reports it.

**Status**: ⬜ Open. Fix direction: bind the agent to the worktree its dispatch prompt names (a single absolute worktree path, or `isolation: worktree`), falling back to the main thread's checkout only when the prompt names none; or warn at dispatch time when the prompt names a worktree other than the one the agent will be bound to. Test first.

### N840 — a stand-in re-rules and re-journals the same unchanged question on every awaiting-human stop

**Source**: observed in another checkout of this repository, reported by a teammate seat, 2026-12-04.

**Evidence**: a checkout whose seat was blocked on one owner question for several days accumulated 42 plan-journal commits, each a stand-in ruling of "declined" on the same question with the same options. Each `[awaiting-human]` stop must schedule a one-off `[tick:stand-in]` cron (R-STOP-STAND-IN-MISSING). A seat that stops awaiting the human on each tick therefore runs a stand-in every few hours, and each run journals a ruling identical to the last.

**Severity**: LOW: journal noise and a model turn per stand-in, with nothing new decided. In that checkout the noise also kept commits local that nobody wanted to publish.

**Status**: ⬜ Open. Fix direction: read the stand-in scheduler first. Then either skip scheduling a stand-in when the question and options are unchanged since the last stand-in ruling on them, or let it rule without writing a new journal entry. Test first.

### N841 — the cron stop gate reports a declared job "missing" when a re-flowed copy of it is listed

**Source**: self-observed in this repository, 2026-12-04.

**Evidence**: after a session restore, both declared persistent crons were created with their prompt text re-flowed into single paragraphs. `CronList` showed both, each led by its `[tick:failsafe]` / `[tick:watchdog]` sentinel. The Stop was still denied R-CRON-STOP-DECLARED with "DECLARED PERSISTENT CRONS MISSING (2 jobs)", and the session had to delete and re-create both with the exact text.

**Severity**: LOW: a misleading message; the fix it gives (re-create) works, but "missing" sent the session looking for a lost record instead of a text mismatch.

**Status**: ⬜ Open. Fix direction: when a listed cron carries the declared job's sentinel but its prompt differs, name the job as "present with a different prompt", not "missing", and keep the same fix.

### N842 — `restart` reports success before the socket is listening, so an immediate `status` says the socket is missing

**Source**: self-observed in this repository, 2026-12-04.

**Evidence**: a `restart && status` chain after a merge. The old daemon needed SIGKILL after 8 seconds. Then `restart` printed "Daemon started successfully" with the socket path. The `status` that ran next printed "Daemon running but socket not found", "Socket: … (MISSING)" and "27 event socket(s) failed to bind", and exited 1. A second `status` a few seconds later showed the socket present. The new daemon's log says it bound all 31 event sockets.

**Severity**: LOW: a false alarm right after every slow restart. It sent the session into a daemon-outage investigation, and a script that gates on `status` would fail.

**Status**: ⬜ Open. Fix direction: make `restart` (and `start`) wait until the socket accepts a connection before printing success, within a bounded time. Also check where the "27 event sockets failed to bind" figure comes from, since it does not match the new daemon's log. It may be the dead daemon's record. Test first.

### N843 — a sub-agent's Bash write crosses the worktree fence that denies its Write/Edit

**Source**: self-observed in this repository, 2026-12-04. A second occurrence of N839's mis-bound fence, which this entry does not repeat.

**Evidence**: a developer agent bound (as N839 describes) to worktree A, briefed to work only in worktree B, edited a test file in B through a Bash `python3` heredoc before its first Write/Edit into B was denied R-SUBAGENT-CROSS-WORKTREE-WRITE. That Bash edit went through unexamined and was left half-applied and uncommitted. The agent then stopped and reported it.

**Severity**: MEDIUM: the Bash route defeats the fence the guard exists to keep, and leaves a corrupted uncommitted file for the next agent.

**Status**: ⬜ Open. Fix direction: judge a sub-agent's Bash command that writes a file (the same `get_written_file_paths` accessor `lint_on_edit` uses) against the same fence. Test first.

### N844 — the acceptance playbook harness errors in CI QA with "no live socket", though the CI log says the daemon started

**Source**: self-observed in this repository, 2026-12-04.

**Evidence**: on one pull request's CI run, the "QA (docs or code tier)" job reported 5 setup ERRORs in `tests/acceptance/test_playbook_harness.py`: "a BLOCKING release gate and it skipped: Daemon not running — no live socket found under untracked/". The same job's log showed "Daemon started successfully". The same test passed on an earlier pull request touching the same files, skipped locally, and passed when the failed job was re-run unchanged.

**Severity**: LOW: a flaky blocking check. It costs a re-run and a diagnosis each time, and a flake that teaches people to re-run will hide a real daemon death.

**Status**: ⬜ Open. Fix direction: find out why the CI daemon's socket is gone by the time the harness runs (it exited, the socket path differs, or another test cleaned `untracked/`). Have the fixture print the daemon log tail and the sockets it looked for when none is found. Test first.

### N845 — a merged branch whose worktree holds only throwaway untracked notes cannot be swept, and the fix offered is a keep

**Source**: self-observed in this repository, 2026-12-04. The owner, asked to approve the cleanup: "OF COURSE branches shoudl bve abel to to be cleaned up. THE RULE IS SIMPLE: HAS VALUE: MERGE, NO VALUE: REMOVE".

**Evidence**: two branches merged to main by pull request, tips on `origin/main`, `git status` clean. `branch-sweep --clean --apply` skipped both: "the worktree … holds 4 path(s) a removal would lose: untracked/brief-…md, untracked/scratch-….txt, untracked/scratch/". `branch-preflight` offered only `branch-keep`. The scratch rule forbids removing those files by hand, so the merged pool reached 10 of 10 and refused every new branch, including the next task's. It took an owner approval and a hand `rm` of the listed paths. The sweep then removed both worktrees and branches at once ("0 changed, 0 untracked").

**Severity**: MEDIUM: merged, valueless branches pile up until branch creation is refused, and the only routes offered are a keep (the wrong verdict) or a hand delete the rules forbid.

**Status**: ⬜ Open. Fix direction: when a merged branch's tip is on the default branch, evacuate its worktree's untracked agent notes (briefs, scratch, QA caches under `untracked/`) into the session's scratch archive, where the TTL sweep owns them, then remove the worktree. Have `branch-preflight` name that route instead of `branch-keep`. Test first.

### N846 — a merged branch's worktree evacuation is refused for scratch notes that a long-finished background command once named

**Source**: self-observed in this repository, 2026-12-04, after the authorised `scratch-sweep-apply` (it removed 1 entry; 187 archives held, 66 absent).

**Evidence**: `branch-sweep --clean --remote --apply` skipped all 8 merged branches. For each one: "evacuation refused: <file>: LIVE (a tracked background command names the entry)", or "LIVE (not yet due)" / "STUCK (not yet due)". The files are short test and QA captures (`t7.txt`, `eh.txt`, `n838-mypy2.txt`). The commands that wrote them finished hours or days ago. A single stale background-command record keeps a merged, valueless branch in the pool, and the pool stays at 8 of 10.

**Root cause**: none of the 200 records in `untracked/background-processes.jsonl` carries a pid; the tracker writes only command, time, session, task id and `run_in_background`. `read_background_records` holds every pid-less record as "may still be running" for 24 hours. It does this even for FOREGROUND commands, which finished before their tool call returned. N838's release covers only records with a pid, so it never applies.

**Severity**: HIGH (raised on the owner's word: "its seriously problematic … costing a huge amount across the teams and seats"): every merged branch whose worktree scratch any recent command named stays in the pool, until creating a branch is refused, in every repository the daemon runs in. Related: \[[N845]\] and N838.

**Status**: 🔄 In progress. Two parallel fixes, both to be dogfooded on this repository's 8 held branches and then released:

- branch `fix-n846-pidless-record-release`: release foreground and pid-less records by the quiet window; the live-process scan already proves a running command.
- branch `fix-n846-merged-worktree-evacuation`: a merged worktree evacuates not-yet-due, STUCK and non-scratch `untracked/` notes into the archive, and `branch-preflight` names that route instead of a keep.

### N847 — the secret guard does not follow a working directory reached through `$PWD`, `~+`, `$(pwd)` or a captured `cd` subshell

**Source**: the independent security review of the GitHub #394 fix, 2026-12-04. These gaps are on main too; the #394 change neither added nor fixed them.

**Evidence**: after a computed `cd` into a directory holding a link to a protected file, all of these are allowed:

- `cat $PWD/<name>`;
- `cat ~+/<name>`;
- `cat "$(pwd)/<name>"`;
- `s="$(cd "$D" && pwd)"; cat "$s/<name>"`.

A `${X:-default}` word is never substituted with its default anywhere in the scan.

**Severity**: HIGH: a script can reach a protected file through a link by naming the working directory in a form the scan does not resolve.

**Status**: ⬜ Open. Fix direction:

- Treat `$PWD`, `~+` and `$(pwd)` as the computed working directory; when that can't be known, the word is unresolved and gets the honest unresolved deny.
- Substitute a `${X:-default}` word's default as one of its possible values.

Test first, with an adversarial probe for each form.

### N848 — a daemon start from inside a git worktree would make a second daemon rooted at the worktree

**Source**: a read-only investigation, 2026-12-04, prompted by an estate memory audit. The audit's "2 and 4 daemons in one session" figures were withdrawn: it had counted any process whose command line held the project name. Here, counted by the server entrypoint, a session runs exactly one daemon.

**Evidence** (from reading the source; not observed in practice):

- `.claude/init.sh:1893-1902` and `:1954-1957` root a daemon at the checkout holding `init.sh`; a worktree has no gitignored `hooks-daemon.env`.
- `bin/hooks-daemon:483-488` does the same for the checkout holding the wrapper.
- `paths.py:1926-1933` gives each root its own socket path, so the reuse check at `cli.py:918-930` never sees the first daemon.

An extra daemon would exit after the 600 s idle timeout (`server.py:2208`). It is not established whether hooks in a sub-agent's worktree see the worktree as `$CLAUDE_PROJECT_DIR`.

**Measured** (2026-12-04, self-install checkout): a session ran 4 sub-agents in hand-made worktrees plus 1 sub-agent under Claude Code's worktree isolation (`.claude/worktrees/agent-*`). The session still had exactly one daemon server, rooted at the main checkout. The isolated worktree held no daemon, socket or PID file, and `$CLAUDE_PROJECT_DIR` was empty in the sub-agent's shell. A client install's worktree would not have the gitignored `.claude/hooks-daemon/` either, so it has nothing to start a daemon from. That was not measured on a client install.

**Severity**: LOW: not reproduced. The source path exists, but nothing in the observed set-up takes it.

**Status**: ⬜ Open. Fix direction: confirm with a sub-agent in a worktree whether any hook starts a daemon there. If one does, resolve a worktree to its main checkout's root (git common dir) before choosing the socket. Related: GitHub #401 (memory ceiling).

### N849 — branch-sweep removes a merged, clean worktree outside `.claude/worktrees/` once its grace window passes, even while an agent is working in it

**Source**: the GitHub #404 investigation (a branch-sweep hardening fix).

**Evidence** (from the developer's report; not reproduced by the coordinator): past `branches.unstarted_grace_hours` (24 h), the sweep removes a merged, clean, unlocked worktree outside `.claude/worktrees/` with no running work-queue record, by design (Plan 00646 Task 2.3, N774). A sub-agent working in a hand-made worktree that was dispatched without a work-queue record, and has not yet committed, would have its working directory removed under it. Nothing committed is lost, because the worktree is clean and merged. The agent's current directory goes, and any file it writes next is lost.

**Severity**: LOW: no loss of committed work, and no field case seen.

**Status**: ⬜ Open. Fix direction: before removing a worktree, also treat it as live when a process has its directory as its working directory (the same `/proc` cwd check scratch liveness uses), not only when a work-queue record names it.

### N850 — a timing-based growth test in the full-QA blocker's suite fails under CI load on a branch that does not touch it

**Source**: PR #393's CI (Plan 00479 Task 7.1), the `unit-handlers-pre-tool-use` shard.

**Evidence**: `tests/unit/handlers/pre_tool_use/test_subagent_full_qa_blocker.py::TestGrowthCheckProof::test_a_quadratic_cost_in_the_handlers_parse_walk_is_caught` failed with "DID NOT RAISE AssertionError" (1 failed, 16,840 passed). The branch changes neither the handler nor the test. The same class passed locally on the same branch (4 passed). The test proves that a growth check catches a deliberately quadratic parse. Under load, the timing noise apparently hides the quadratic signal.

**Severity**: MEDIUM: a red CI shard on unrelated work costs a re-run and a diagnosis each time.

**Status**: ⬜ Open. Fix direction: make the growth proof count operations (or use input sizes far enough apart that load cannot hide the curve) instead of measuring wall-clock time.

### N851 — branch-sweep keeps a merged worktree forever when it holds ignored notes outside `untracked/scratch/`

**Source**: the branch-hygiene dogfood sweep (`branch-sweep --clean --remote --apply`) on this repository.

**Evidence**: two merged worktrees were skipped with "holds N path(s) a removal would lose". The paths were coordinator briefs and test captures written at the worktree's `untracked/` top level, such as `untracked/brief-x.md` and `untracked/qa.txt`. The evacuation archived only `untracked/scratch/`.

**Severity**: MEDIUM: every seat that writes a brief or capture into a worktree's `untracked/` left a merged branch the sweep could never clear.

**Status**: ✅ Fixed. A merged worktree's plain ignored files and ignored directories directly in `untracked/` are archived into the same store with a restore line each (`scratch-sweep --root untracked restore <id>`) and expire under the `UNCERTAIN` retention through `scratch-sweep --apply`; symlinks, directories over the inode cap, nested files and content outside `untracked/` still refuse. Release note 174.

### N852 — after a computed `cd`, an unbraced variable-led word that needs decoding is allowed past the secret guard's directory cap

**Source**: the fifth security review of GitHub #394 (PR #410). The same gap exists on main before #410.

**Evidence**: in a project over the link-directory cap, after `cd "$D" &&`, the words `$A/\zork`, `$A/zo{r..r}k`, `"$A"/zork`, `$A/z$(echo o)rk` and `$A/$B/\zork` are allowed on both main and the branch, where `zork` stands for a protected name. The braced `${A}/` forms of the same words are denied. #410's allow-list keeps these words on main's path by design, so it does not change them.

**Severity**: MEDIUM: these are obfuscated spellings, but the guard exists to deny any word that could reach a protected file.

**Status**: ⬜ Open. Fix direction: on main's path, treat an unbraced `$NAME` lead the same as the braced one, so that a rest needing decoding fails closed after a computed move.

### N853 — the secret guard denies common backslash and glob-plus-brace words past the directory cap after a computed `cd`

**Source**: the fifth security review of GitHub #394 (PR #410).

**Evidence**: in a project over the link-directory cap, after a computed `cd`, these commands are denied as unresolvable: `grep 'a\.b' f`, `cat play\.yml`, `printf '%s\n' x`, `find . -name '*.{py,md}'` and `ls dir/*.{yml,yaml}`. Main denies most of them too. The resolver gives up on a backslash, and on a glob combined with a brace.

**Severity**: LOW: these are false positives in large projects only; the workaround is to drop the backslash or split the glob.

**Status**: ⬜ Open. Fix direction: decode `\X` to `X` before resolving a word by name, and brace-expand before expanding each glob, so that the word is resolved instead of failing closed.

### N854 — a worktree scratch entry whose name is taken in the main checkout's session directory blocked evacuation and asked a human

**Source**: the dogfood sweep, worktree `fix-secret-guard-extglob-quoted-jq`.

**Evidence**: "evacuation refused: ...: the main checkout's session directory for this session already holds .../mv.txt; a worktree entry never replaces or is renamed over it: a human moves one of them aside ...".

**Severity**: MEDIUM: a human step on a merged branch, repeated for every collision.

**Status**: ✅ Fixed. The colliding entry is archived under its own archive id; the existing entry is never touched; the restore line says a restore never overwrites, so the existing one is moved aside first. Release note 174.

### N855 — a worktree scratch directory named like the running session was held by a command run in the main checkout

**Source**: the dogfood sweep, worktree `claude-md-progressive-disclosure-design`.

**Evidence**: "session directory not removed: held: something still names a path inside it". The holders were the coordinator's `gh pr checks 410 --watch > untracked/scratch/<session>/ci/410-watch.txt` and its shell wrapper, both running in the main checkout. Their relative path matched the worktree's same-named directory because the liveness check did not use the process's working directory.

**Severity**: MEDIUM: a false hold that kept a merged branch for as long as the command ran.

**Status**: ✅ Fixed. A process's bare relative path is resolved against its own working directory; ambiguous texts (`..`, a `cd` elsewhere, a path named before the `cd`, quoted words) and background records still hold. Release note 174.

### N856 — the reaper's hidden-holder test does not exercise the admin-dir check, and its git fake reads the real disk

**Source**: the independent review of PR #409 (GitHub #404), commit 419d46c02.

**Evidence**:

- In `tests/unit/daemon/test_cli_worktree_reap.py`, the test whose holder is named `/elsewhere/hidden` puts that holder in the git listing. The admin-dir `HEAD` path of `checked_out_refusal` is never reached, so the test also passes on the old code.
- The fake's common dir is `/repo/.git`, so the check reads the real disk.
- In `daemon/branch_safety.py`, `GitOutcome` duplicates the `GitResult` protocol in `core/worktree_reaping.py`.

**Severity**: LOW. The behaviour is covered by `test_branch_sweep_checked_out_survives.py` on real repositories, but this test's name claims coverage it does not give.

**Status**: ⬜ Open. Fix direction:

- Give the fake a `tmp_path` common dir.
- Add a test whose only holder is an admin-dir `HEAD`, and rename the listed-holder test.
- Move one shared git-result protocol into `utils/git_repo` and import it in both places.

### N857 — a keep marker added after classify but before the pack is missed for loose entries and non-session scratch-root entries

**Source**: the independent review of PR #411, commit e99f3e1ec.

**Evidence**: `classify` re-reads `.scratch-keep` under the archive store lock (`daemon/worktree_evacuate.py:318-327`), but `apply_sweep` packs each row later in `_apply_row` (`core/scratch_archive_apply.py`) without reading the marker again. Non-session scratch-root entries have the same window. Session children do not: `session_facts` re-reads the marker through `_session_kept` in its `entry_live` check, after the claim and before the pack (`scratch_archive_apply.py:478-493`).

**Severity**: LOW. The window is short and the store lock is held, but a marker dropped in it is still archived and expires after retention.

**Status**: ⬜ Open. Fix direction: re-check the keep marker per row inside `_apply_row`, just before packing, and hold the row as KEPT.

### N858 — destructive_git's worktree-removal judgement can still overrun the 20 s chain deadline, and two of its tests are loose

**Source**: the third independent review of PR #412 (GitHub #405), commit c41c3050a. It approved: none of these fail open.

**Evidence**:

- `destructive_git.py` runs `worktree_side_denial` under its own 10 s deadline (`worktree_side_guard.py:214`) before the judge's 15 s (`Timeout.GIT_FORCE_REMOVAL_JUDGE_BUDGET`). The worst case is 25 s, over `CHAIN_DEADLINE_DEFAULT` (20 s). The chain deadline then denies, which fails closed, but the timed-out message is lost. The `timeout.py` comment and release note 175 also leave out time that other handlers in the chain spend.
- The judgement's filesystem work (`_empty_tree`, `_links_only_tree`, `seed_copy_is_identical`, `branch_cleanup.py:386-430`) is not bounded by the deadline. This code is older than #412.
- `test_every_removal_of_a_command_shares_one_judge_wide_deadline` spies only `branch_cleanup.run_git`, so it would miss a containment proof or `_commit_of` that runs outside the deadline.
- An assertion on "timed out after 15 s" passes only because `round()` rounds up the remaining time.

**Severity**: LOW. Every path fails closed; the cost is a less helpful message on a very slow repository.

**Status**: ⬜ Open. Fix direction:

- One handler-wide deadline that spans both the side check and the judge.
- A depth or entry cap on the tree walks.
- Spy on `git_repo.subprocess.run` in the shared-deadline test.
- Match the time in the message with a pattern, not an exact number.

### N859 — a merged worktree whose scratch holds test fixtures with deliberately broken git pointers is kept forever

**Source**: the dogfood sweep after PR #411, worktree `fix-n846-merged-worktree-evacuation`.

**Evidence**: "evacuation refused: classification incomplete: 6 git pointer(s) unknown (first: n846fix2/bt-red/test_an_unreadable_pointer_mak0/project/untracked/scratch/b/.git), so which entries other entries depend on is unknown". The directory is a pytest base-temp copy whose fixtures are built to hold unreadable `.git` pointers. Nothing changes them, so every later sweep refused the same way.

**Severity**: MEDIUM: one test capture in a worktree's scratch kept a merged branch in the pool for good, with no route out but a human.

**Status**: ✅ Fixed. An unreadable pointer can name only the files beside it plus refs in a git directory that archiving never touches, and an evacuation deletes nothing without a restorable archive. So an evacuation no longer fails the whole classification on it: every actionable row stays STUCK (archived never-expiring) while PROTECTED, KEPT and LIVE rows still hold. A plain sweep keeps the incomplete report, and its message now names the way out. Release note 176.

### N860 — a merged worktree's loose `untracked/` file is held as live by a reference nothing running makes

**Source**: the dogfood sweep after PR #411, worktree `fix-n846-pidless-record-release`.

**Evidence**: "evacuation refused: untracked/green.txt: renamed-back (entry is live)", and the same for `untracked/qa.txt`. Established: no running process and no pid record names either file (`untracked/background-processes.jsonl` holds no pid at all, and the loose-entry check ignores finished records). Tracked files of that branch cite them: `tests/integration/test_background_tracker_harvester_roundtrip.py` names `untracked/qa.txt` and a Plan 00254 journal names `untracked/green.txt`. The claim's reference re-check refused a loose entry a tracked file names, and the claim reports every refusal as "entry is live".

**Severity**: MEDIUM: a merged branch stayed in the pool for as long as any tracked file cited a capture's name.

**Status**: ✅ Fixed. A loose entry a tracked file cites (or whose references are unknown) is judged REFERENCED and archived never-expiring, exactly as the scratch path does. A real live process or running record still holds. Release note 176.

### N861 — project_containment resolves a relative redirect target against the project root, ignoring a leading `cd`

**Source**: coordinator session, syncing a PR branch inside its worktree.

**Evidence**: `cd /workspace/untracked/worktrees/<branch> && git merge ... > ../../scratch/<session>/ci/x.txt` was denied R-WRITE-OUTSIDE-PROJECT-ROOT naming `/workspace/../../scratch/...`. After the `cd`, the target is `/workspace/untracked/scratch/...`, inside the repository. The guard resolved the relative path against the project root, not the directory the command had changed into. The same command with an absolute target was allowed.

**Severity**: LOW: a false deny with a clear workaround (an absolute path). The opposite direction matters more: a `cd` out of the repository followed by a relative write may be judged against the wrong base and wrongly allowed. Not yet checked.

**Status**: ✅ Not a defect (fact-check `subagent-reports/261204-plan-fact-checker-n861` reply, and a re-read of the command). The denied command was `cd X && git status --short | head -5; git merge ... > ../../...`: the `;` puts the merge in its own statement, which runs from the start directory if the `cd` fails. The guard reads a statement after `;` or `||` from the start directory on purpose (`tests/unit/handlers/pre_tool_use/test_project_containment.py:1630-1634`), and joins targets to the `cd` directory only along a `&&` chain (`project_containment.py:583-626`). The outward case is denied (`:1637`). The deny was correct.

### N862 — branch stop guard: three loose ends from the PR #415 review

**Source**: the independent re-review of PR #415 (issue #379).

**Evidence**:

- No test covers the path where the worktree listing fails or the budget runs out after the merged check, and the merged finding must stand (`core/branch_stop_guard.py:127-136`). `TestBudget` covers only a zero budget, which stops earlier.
- The keep-lapse arithmetic in `_is_kept` (`branch_stop_guard.py:173-187`) is copied from `core/branch_inventory.py:1627`. It belongs in one helper.
- `kept_at is None` returning lapsed (`branch_stop_guard.py:182`) cannot happen, because the inventory sets `kept_reason` and `kept_at` together.

**Severity**: LOW: test coverage and duplication. The behaviour is correct.

**Status**: ⬜ Open. Fix direction: add the failing-listing test, extract a `keep_lapsed(kept_at, max_age, now)` helper used by both modules, and remove or document the dead branch.

### N863 — branch ladder: stale wording and a silent cap of 1 after PR #414

**Source**: the independent re-review of PR #414 (issue #387).

**Evidence**:

- The docstring at `core/branch_ladder.py:9-10` still says the parked and merged block point "is their cap". It is now cap + 1.
- The ladder description at `config/models.py:2359` says "Warning percentages of this pool's cap". The base is now the block point, cap + 1.
- With a cap of 1, the base is 2 and the warn threshold rounds up to 2, so a pool sitting at its cap of 1 gets no ladder warning (`branch_ladder.py:99`). Only the guard's own "at the cap" line still shows.

**Severity**: LOW: wording, plus a missing early warning for the smallest cap.

**Status**: ⬜ Open. Fix direction: correct both texts. Make the ladder show at least WARN once the count reaches the cap, with a test.

### N864 — worktree-reap cannot clear a dangling, detached worktree a probe made inside a removed worktree's scratch

**Source**: `worktree-reap --reap` on main after the PR #414 merge.

**Evidence**:

- `git worktree list --porcelain` lists `untracked/worktrees/fix-n846-merged-worktree-evacuation/untracked/scratch/n846fix2/red-tree`. It is detached, and git marks it `prunable gitdir file points to non-existent location`. An agent's RED probe made it inside its own worktree's scratch. The parent worktree was later removed by the sweep, which left the registration dangling.
- `worktree-reap` keeps it: "could not verify which side made it". It prints a `git worktree remove` command, which is the manual step the tooling exists to avoid.
- Nothing can be lost here. There is no branch, the HEAD commit is reachable, and the directory is gone. Yet the registration stays and is reported at every stop.

**Severity**: LOW: noise at every stop, and a manual step for a case that has nothing to lose.

**Status**: ⬜ Open. Fix direction: when a removal or evacuation takes away a worktree's directory, prune any registration nested under that path made from this side. Or let reap clear a detached, prunable registration whose path lies under a path this side removed. Either way, add a test. Agents' probes should make test worktrees outside the real repository's worktree list, which means using a temporary clone.

### N865 — secret_file_guard: a dereferencing archiver fed file names on stdin reads link targets the guard never sees

**Source**: the adversarial re-review of PR #417 (issue #406). Probe: `untracked/scratch/s-20261125T122917Z-897a829a/ci/probe-417c/test_probe_417c_cpio.py`.

**Evidence**:

- `cd fx/repo-a && ls | cpio -o -L` is allowed on origin/main. The file names come from `ls` output at run time, and `-L` makes cpio copy what each link points to. That includes a link to a protected file outside the project.
- The same applies to `cpio -o --dereference`, `cpio -p -L` and `pax -w -L`.
- PR #417 also allows the computed form, `cd fx/$R && ls | cpio -o -L`. That form adds no new route, because the literal form was already allowed.

**Severity**: MEDIUM: a pre-existing class gap. The guard judges words it can see, but this reader takes its paths from another command's output.

**Status**: ⬜ Open. Fix direction: treat a dereferencing archiver that reads names on stdin (`cpio -L`/`--dereference`, `pax -L`, `tar -h -T -`) as reading every path under the current directory, so its links are checked. Otherwise record the shape as an accepted uncovered row in the corpus. Add tests for the literal and computed `cd` forms.

### N866 — secret_file_guard: running a written script is never judged on its content, so the Write check is the only stop

**Source**: the adversarial review of PR #422 (issue #421), which was rejected.

**Evidence** (origin/main 1015e1291, both verdicts reproduced):

- The Bash route judges only the command line. `bash x.sh`, `./x.sh`, `source x.sh`, `. x.sh`, `sh -c "$(cat x.sh)"`, `make` and `python3 x.py` are allowed whatever the script contains. No code in `secret_file_guard.py` or `secret_file_matching.py` reads a script named on a command line; their only file reads are git-config lookups. The script-content check's docstring (`secret_file_guard.py` around 1907) notes the script runs later and nothing checks it then.
- So the Write check (R-SECRET-SCRIPT-AUTHOR) is the only stop on a script that reads a protected file, and any gap in it is a gap in the guard.
- Gaps on main with a FINISHED link scan, so not caused by PR #422: a written script holding `tar -C "$R" -hcf - .` is allowed, and so is `cat ../dl`, where `dl` is a folder holding a link to a protected file. A `plan/ci.yml` that runs such commands is also allowed.

**Severity**: HIGH: a two-step route, write and then run, around a secrets guard. Each gap in the Write check becomes a read.

**Status**: ⬜ Open. Fix direction:

- Judge a script's content when it is run, at least for `bash`/`sh`/`source`/`.`/`./x` naming a file in the project, by running the same content scan the Write route uses.
- Close the finished-scan gaps above, with tests.
- Treat YAML CI files that run shell (`run:` blocks) as scripts.

### N867 — secret_file_guard: a very large script or command outruns the hook timeout and goes through unjudged

**Source**: the D-RULE review of PR #422. Probes are under the coordinator session's `ci/probe-422b/`, and the timings below are copied from them.

**Evidence** (the same on origin/main 1015e1291 and on the PR head):

- Judging a script of 50,000 `cd "$R" && cat x` lines, or a `tar` with 100,000 `-C x` operands, takes over 150s. All eight runs were killed at the probe's 150s cap: main and the PR head, scanned and unscanned.
- That passes the 60s hook timeout set in `.claude/settings.json`. For a timed-out PreToolUse command hook, Claude Code continues the call through the normal permission flow (vendored `hooks.md`, around line 933). So it fails open.
- In practice, the guard's own 5s deadline (`SCAN_DEADLINE_SECONDS`) does not bound it. Smaller runs show the cost growing faster than the input: 5,000 lines take 5-10s, and 10,000 take 15s. The probe did not isolate which stage it is.

**Severity**: MEDIUM. An agent cannot trip it by accident with an ordinary script, but a crafted or generated input passes the guard unjudged.

**Status**: ⬜ Open. Fix direction:

- Find the stage that grows without bound, and put it under the guard's deadline.
- On overrun, return a verdict well inside the hook timeout. For a Write or a Bash command too large to judge, that verdict is deny or an explicit advisory, following the owner's rulings on what cannot be judged. It is never a silent pass.
- Add a timing test with a generous ceiling.
- Also consider Claude Code's own `onFailure: "block"` on the PreToolUse hook entry (the same `hooks.md` line), so that any timeout blocks rather than passes. That is an owner decision, because it applies to every handler.

### N868 — shell_expansion: an unclosed parameter expansion writes raw command text to the DEBUG log, unredacted

**Source**: the D-SEC re-review of PR #422 at c3712dcee. The probe is under the coordinator session's `ci/probe-422d/` (`test_probe_422d.py`, output `out-head.txt`).

**Evidence**:

- `shell_expansion.py:392` raises `UnresolvableBraceQuotingError` with up to 80 characters of the text it was given when it meets an unclosed `${`. `shell_expansion.py:942` logs that error at DEBUG. Neither line passes the text through the secret-word redactor first.
- On origin/main, a malformed `${` in a command or script can reach that sink (it is logged when `_may_hold_a_group` is false, and re-raised otherwise). A secret-list term inside those 80 characters then lands in the daemon log. The rule for the secret word list is that a term never appears in any log.
- PR #422's second unplaced-word scan in `secret_file_guard.py` strips option words (`_OPTION_WORD_RE`) before re-reading. That turns a valid `"${OPTS:- -v}"` into an unclosed `${`, so the sink can now be reached from valid input too. The probe showed the fixture term in the log and not in the deny reason. In two of the three probe cases the deny message also loses its word ("No word after it could be singled out").

**Severity**: LOW. It is DEBUG level only, and the log is local and gitignored, but it breaks a stated never-logged rule.

**Status**: ⬜ Open. Fix direction:

- Pass every excerpt of caller text that the parsing utilities log through the shared redactor (`redact_structure_active`), or log only a length and an offset.
- Have the secret_file_guard second scan blank out option words rather than delete them, so a valid expansion stays closed.
- Add a test that a fixture term inside a malformed expansion never reaches a captured log record.

### N869 — branch-sweep: a relative path in another checkout's process holds this checkout's entry LIVE

**Source**: `branch-sweep --clean --remote --apply` (sweep 34) kept a merged worktree: `evacuation refused: qa2.txt: LIVE (process N names the entry in its command line or environment)`.

**Evidence**:

- The process had its working directory in a different worktree, and its command line named `untracked/scratch/qa2.txt` (relative). Resolved against that process's directory the text names the other worktree's file, not the entry being judged.
- `_cwd_elsewhere` in `scratch_liveness.py` already resolves a bare relative path against the process's cwd, but it refused to do so when the process text held a base-changing word (`cd`, `-C`, `--directory`) or `..` anywhere. The text it tested was the command line AND the environment joined together, so a `CDPATH`, a `LESS=..` or similar environment value held the entry.

**Severity**: MEDIUM. It keeps a merged branch's worktree, and the owner's top priority is that tooling cleans merged branches.

**Status**: ✅ Fixed on branch fix-sweep-false-keeps. The command line and the environment are now joined with `ENVIRON_SEPARATOR` (it holds a NUL, which the text never otherwise has), and only the command-line part is tested for base-changing words and `..`, and only when the relative path occurs in the command line. A path named only in the environment (a command line of `eval "$CMD"`) is judged on the whole text as before, so an environment that could move the base keeps the entry LIVE. The command line is released only when everything it runs is visible text; anything that could run hidden code keeps the entry LIVE (`_runs_unseen_code`, deny by default, replacing four rounds of statement-start lists that each missed a start). The Claude Code wrapper is recognised by structure, not text (it starts with `bash -c source <*/.claude/shell-snapshots/snapshot-*.sh>` and ends with `eval '<literal>'`, optionally followed by `< /dev/null`, then `&& pwd -P >| /tmp/claude-<hex>-cwd`; an embedded quote is `'\''` or `'"'"'`): the prelude between is Claude Code's own and is not judged by the word rule (a `cd`/`pushd`/`-C` in it still holds), and only the decoded literal is judged; a line that is not a recognised wrapper is judged whole. An exact-text match of the prelude broke on a live Claude Code release (a probe of a real parent shell held). The entry is kept LIVE if the judged text holds a backtick, the word `eval`, `source` or `.` in any quoting, or a `$` outside the value of a `NAME=value` word, or if the environment holds a `BASH_FUNC_` exported function or a non-empty `BASH_ENV`/`ENV` (the shell sources that file, which can `cd`); the `$` test ends a word at whitespace, `;`, `&` and `|`. A false hold only delays cleanup by the life of the process. The real wrapper with the N869 user command is released. When the path is named only in the environment, the wrapper's literal does not hold it, so the whole line is judged and the entry holds (safe). An unknown cwd, a missing or differing `PWD`, a `cd` or `..` in the command line, and a process in the same checkout all still hold. Tests in `test_scratch_liveness_process_cwd.py`, and a fake `/proc` read in `test_scratch_liveness.py`.

### N870 — branch-sweep: a sparse file in a scratch entry refuses evacuation for ever

**Source**: the same sweep: `evacuation refused: m2: '<path>' is sparse; a restore would write it dense`.

**Evidence**: `refuse_unrestorable` in `scratch_archive_pack.py` refused any entry holding a sparse file, on the belief that GNU tar restores a hole as written zeros. Experiment (GNU tar 1.35): a 50 MiB file with one 5-byte write packs to 12 KiB with `--create --sparse`, extracts as a 4 KiB-on-disk file with identical bytes; without `--sparse` the archive is 50 MiB and the restored file is dense. So the refusal was avoidable.

**Severity**: MEDIUM. A built binary or a sparse image in an entry kept it, and its worktree, for ever.

**Status**: ✅ Fixed on branch fix-sweep-false-keeps. `tar_create_args()` now passes `--sparse` (and the single-entry pack uses it instead of its own copy of the argv); the sparse refusal is gone; the header checks accept the GNU sparse member type. The xattr refusal stays (tar keeps no xattrs). Tests in the pack, batch and restore test files, including a round trip that restores the same bytes, still sparse.

### N871 — secret_file_guard: the `\0` argument of `tr` is read as a path that cannot be resolved

**Source**: a Bash command of the shape `readlink /proc/<pid>/cwd; tr '\0' ' ' < /proc/<pid>/cmdline | grep -o -E "..."`.

**Evidence**: it was denied R-SECRET-BASH-MENTION ("a path in this command could not be resolved through a link"), naming the word `\0` at line 1, column 33. The same `tr '\0' ' ' < /proc/<pid>/cmdline | grep ...` without the `readlink` statement was allowed one call earlier. The `\0` argument of `tr` is a character escape, not a path.

**Severity**: LOW. It fails closed and costs one retry.

**Status**: ⬜ Open. Fix direction: do not treat a quoted `tr` operand (or a word with no `/`, in command-argument position of a known text filter) as a path to resolve; add a test with the two command shapes above.

### N872 — branch-sweep: scratch evacuation refuses any hard-linked file, which keeps merged worktrees for ever

**Source**: `branch-sweep --clean --remote --apply` kept a merged worktree: `evacuation refused: m2: '.git/objects/00/...' has 2 hard links`.

**Evidence**: the scratch entry was a local `git clone` of the repository, whose object files are hard links to the source repository (git's default for a local clone). `members_of` in `scratch_archive_pack.py` and `_loose_node` in `scratch_archive_batch.py` refused any non-directory with more than one link, on the reasoning that its other name may be outside the entry. Removing one name deletes nothing (the other name keeps the bytes), so the refusal protected no data.

**Severity**: MEDIUM. Any scratch clone, or any entry holding a hard link, kept its worktree for ever.

**Status**: ✅ Fixed on branch fix-sweep-hardlinks. A hard-linked file is archived by content as a regular file: `tar_create_args()` passes `--hard-dereference`, so no link member is written and the member-type check stays strict (directory, regular file, symlink). `tar --compare` stays clean, and a restore gives a regular file with identical bytes (the shared inode becomes separate inodes, nothing else is lost). A change through the other name after the last check costs nothing (that name holds the newer bytes); one before it is caught by the unchanged compare and by removal's re-walk of link count, ctime, mtime and size. The scope includes loose directories directly under `untracked/`: the verdict rule that made a hard-linked entry STUCK ("another name outside the entry", `scratch_verdict.judge`, the `scratch_sweep` classify gate and the walk's `multi_linked` field) guarded only the pack refusal that no longer happens, so it is removed, and a loose directory holding a hard-linked file is archived. A loose directory holding a git repository was also held as "not classified" whatever its links, so the worktree-evacuate path now classifies its repositories with `classify_entry`: a clean related clone is archived, one with work no remote holds is held, and a repository unrelated to the project stays held (the scratch pass's standalone ruling is not extended to loose directories). There is no protected-inode claim: content is archived exactly as a plain copy would be, the secret guard judges by path and is unchanged, and creating such a link needs the protected path in a command, which R-SECRET-BASH-MENTION denies. Adopt's refusals (the ARCHIVE file having links) are unchanged. Tests in the pack, batch, walk, verdict and loose-untracked test files, including a real `git clone` in a loose directory that is evacuated, restores and passes `git fsck`.

### N873 — CI: the full-suite job log shows only shard totals, never the failing test ids

**Source**: diagnosing a red pull request.

**Evidence**: the full-suite job log prints only totals per shard (for example "2 failed"). The failing test ids exist only in the run's uploaded artifacts (`first-error-lines-*.jsonl`), so finding the failure needs an artifact download.

**Severity**: LOW. It costs a download per red run.

**Status**: ⬜ Open. Recorded only. Fix direction: print the failing test ids (or the first error lines) into the job log or its summary.

### N874 — safe_signal: `_kill_led_group` may skip its group kill on macOS for a zombie

**Source**: a security review (unverified hypothesis).

**Evidence**: `utils/safe_signal.py` `_kill_led_group` calls `os.getpgid(pid)` before `killpg`. On macOS `getpgid` on a zombie may raise ESRCH, so the group kill in `run_git_records` would be silently skipped and a helper holding stdout would block the timeout. To settle it, run `run_git_records(d, "-c", "alias.x=!sleep 20 & exit 0", "x", on_record=print, timeout=1)` on macOS.

**Severity**: LOW until verified.

**Status**: ⬜ Open. Recorded only; needs a macOS run.

### N875 — subagent_worktree_write_guard: a sub-agent's "own" worktree is the main thread's directory at dispatch

**Source**: a sub-agent dispatched with a brief naming its own worktree.

**Evidence**: for `subagent_worktree_write_guard`, the sub-agent's own worktree is the main thread's current directory at dispatch, not the worktree its brief names. A correctly briefed agent dispatched while the main thread's shell sat in another worktree was denied every write.

**Severity**: MEDIUM. It blocks a correctly briefed agent entirely until the dispatcher changes directory.

**Status**: ⬜ Open. Recorded only. Fix direction: take the agent's worktree from where it first works, or from the dispatch declaration, not from the dispatcher's directory.

### N876 — branch-sweep: a hard-linked file's change through its other name kept a scratch entry LIVE

**Source**: dogfooding a `branch-sweep --clean --remote --apply` run.

**Evidence**: a merged worktree held a local `git clone` of an active repository. Every object file of the clone was hard-linked to the source repository, and git freshening an existing loose object in the source moved the shared inode's times. The entry's newest change time kept moving, so a finished-background-command record never released and the entry was held LIVE ("changed inside the quiet window") although nothing in the entry had been written.

**Severity**: MEDIUM. A worktree holding a clone of a busy repository could never be evacuated.

**Status**: ✅ Fixed by PR #432. The walk no longer counts the times of a hard-linked regular file unless every name of its inode is inside the entry; other LIVE signals are unchanged.

### N877 — tests: the secret_file_guard scandir spy counted scans outside its fixture

**Source**: a full-suite CI run that failed one shard and passed on re-run.

**Evidence**: the fail-closed test's `os.scandir` spy counted every call in the process, so a scan by unrelated code in the same window pushed the count past the asserted bound.

**Severity**: LOW. A flaky test only; no runtime effect.

**Status**: ✅ Fixed by PR #436. The spy now counts only paths under the test's own root.

### N878 — branch-sweep: two init.sh runtime markers held merged worktrees for ever

**Source**: dogfooding a `branch-sweep --clean --remote --apply` run.

**Evidence**: `untracked/.exec-bit-checked` (the hourly exec-bit repair throttle) and the `untracked/.daemon-down-stops.*` counters and log were neither known regenerable stores nor scratch, so a merged worktree holding them was judged to carry loose work and kept.

**Severity**: MEDIUM. Every merged worktree whose hooks had run was kept.

**Status**: ✅ Fixed by PR #437. Both are listed in the self-install runtime stores.

### N879 — branch-sweep: a clean pushed clone in scratch was held PROTECTED on a tip miscount

**Source**: dogfooding a `branch-sweep --clean --remote --apply` run.

**Evidence**: a merged worktree's scratch held a related clone with a long history. The tip query capped git's history walk with `--max-count`, so ancestors came back as tips, and an annotated tag was counted both as its tag object and as its commit: 354 tips reported against 156 real ones, past the 200 cap, so the clone was PROTECTED and the worktree kept.

**Severity**: MEDIUM. Any merged worktree holding a long-history clone was kept for ever.

**Status**: ✅ Fixed by PR #439. The count is of distinct peeled tip commits; the cap and every protection for unpushed work are unchanged.

### N880 — scratch: a detached worktree a sub-agent leaves in scratch is held for ever

**Source**: a measurement sub-agent that ran `git worktree add --detach` under its session's scratch directory.

**Evidence**: the scratch sweep classifies a registered worktree of the project as PROTECTED and never archives it, and `branch-sweep` only removes worktrees that hold a merged branch. A plain `git worktree remove` is denied by `destructive_git`, because the worktree holds daemon runtime files its own hooks wrote (`untracked/cache-sidecar/`, `untracked/stop-events.jsonl`, `untracked/thread-registry/`), which are not in `branches.cleanup_after_merge.regenerable` nor in `utils/regenerable_paths.py`, plus the agent's own output. No tool removes it.

**Severity**: MEDIUM. Each such worktree, and everything under it, stays in scratch for good and counts against the scratch cap.

**Status**: ✅ Fixed. The three runtime stores are in the self-install regenerable list, and the scratch sweep now archives a detached worktree in scratch (HEAD held by a ref, no tracked change) whole once it is due and then prunes its record; a worktree on an unheld commit, with tracked changes or with a branch stays PROTECTED, its reason naming the fix.

### N881 — docs QA: a file removed mid-build crashes the post-merge report

**Source**: a backgrounded `git merge --ff-only` that moved a plan folder into `Completed/`. A backgrounded Bash call fires PostToolUse when it launches, so `merge_qa_report` ran while the merge was still rewriting the tree.

**Evidence**: `docs_qa/corpus.py` `build_and_save_corpus` lists candidates with `rglob`, then calls `stat()` and `read_text()` unguarded. A file removed in between raised `FileNotFoundError: .../CLAUDE/Plan/<plan>/PLAN.md`, and the handler crash was reported as "blocking for safety". `revalidate_corpus` in the same module already drops a vanished file.

**Severity**: LOW. A spurious block on one tool call; the next sweep rebuilds the corpus.

**Status**: ✅ Fixed. The build now handles an `OSError` as `revalidate_corpus` does: a file gone or unreachable at its `stat` is logged at INFO and left out; one unreadable at its `read_text` keeps a record with no links.

### N883 — branch stop guard: an unreadable main worktree offers to remove the main checkout

**Source**: a consuming project's coordinator reported that the stop guard blocked every sub-agent stop, read-only ones included, because the main checkout sat on a merged non-default branch. The deny proposed `git worktree remove` of the main checkout itself, and ignored the branch's recorded keep.

**Evidence**: two of the three reported symptoms were already fixed on the default branch but not yet released: the main-worktree exemption and the keep exemption, both from earlier Plan 00474 work. One hole remained. In `core/branch_stop_guard.py`, `_in_main_worktree` returned False when the main worktree could not be read (the git budget was spent or `worktree list` failed). The merged finding then stood and offered to remove the main checkout.

**Severity**: MEDIUM. Repeated stop blocks, and a proposed command that would delete the shared checkout if git allowed it.

**Status**: ✅ Fixed. `_in_main_worktree` now reports unknown separately. An unknown main worktree turns the merged finding into an advisory one: it carries a note saying the main worktree could not be read, and its commands offer no worktree removal, so a removal is never offered on a guess and the stop is not blocked.

### N882 — secret guard: a jq filter regex in `$(...)` or after a keyword is read as a path

**Source**: a coordinator's `jq` call whose filter held a regex (`test("...")`) inside a command substitution was denied by R-SECRET-BASH-MENTION.

**Evidence**: `utils/secret_file_matching.py` exempts the jq program position only for a `jq` at the head of a plain command. A `jq` inside `$(...)`, or after a shell keyword (`! if then else elif do while until time`), had its program judged as a path, and a regex token there matched a protected-path glob.

**Severity**: LOW. A false deny on a read-only command; rewording the command avoids it.

**Status**: ✅ Fixed (PR #453). The program-position exemption also covers a `jq` inside `$(...)` and after those keywords. Backticks, `(`, `<(`, arrays, `eval`, wrappers and double-quoted substitutions stay fail-closed.

### N884 — secret guard: the PlanScriptStandards R1 script header is read as a protected path

**Source**: a consuming project's coordinator, from a sub-agent writing a plan script; reproduced in this repository on 2026-12-07 while writing a scratch helper script.

**Evidence**: a `Write` of a bash script containing the standard header line that builds the script directory from `cd`, `dirname` and `BASH_SOURCE[0]` was denied by R-SECRET-SCRIPT-AUTHOR, naming "an SSH private key (entry 5 of 6)" and a `*` token on that line. The reporter also saw `git -C "${VAR}"` denied, and R-SECRET-BASH-MENTION denying a Bash command holding the same text. Neither names a protected path.

**Severity**: MEDIUM. An agent cannot write a standards-compliant plan script through `Write`/`Edit`; the reporter's agent assembled it with `awk` and `cp` instead, a route the content guards do not see.

**Status**: Open. Wanted: the header line and a variable `git -C` are not judged as protected paths. Fixture: the R1 header from the consuming project's `CLAUDE/PlanScriptStandards.md` must pass.

### N885 — events: register the Claude Code 2.1.335 `Interrupt` hook event

**Source**: the v3.77.0 Claude Code changelog review (`subagent-reports/261207-claude-code-review-v3.77.0.md`, adopt row).

**Evidence**: 2.1.335 added an `Interrupt` hook event that fires when a turn is interrupted and says who stopped it. `constants/events.py` does not list it.

**Severity**: LOW. A missed capability; it could feed the usage-pause, cron and stop-gate logic.

**Status**: Open.

### N886 — events: register the 2.1.332 `PreSkillShellCommand` event and guard skill-inline shell commands

**Source**: the v3.77.0 Claude Code changelog review (adopt row).

**Evidence**: 2.1.332 added `PreSkillShellCommand`, which can refuse a skill's or command's inline shell commands as it loads. The daemon's shell-command guards fire on Bash only, so those commands pass unguarded. Naming the event in settings makes Claude Code 2.1.331 and older open a dialog at start, so registration must be gated on version.

**Severity**: MEDIUM. Skill-inline shell commands bypass `destructive_git`, `sed_blocker` and the other Bash guards.

**Status**: Open.

### N887 — session state: `used_percentage` now counts against the auto-compact window

**Source**: the v3.77.0 Claude Code changelog review (conflict row).

**Evidence**: 2.1.336 changed the status line's `used_percentage` and `remaining_percentage` to count against the auto-compact window. `core/session_state.py` stores `used_percentage` as `context_used_percentage`, documented as full-window usage.

**Severity**: LOW. Any consumer that assumes full-window semantics now reads a higher figure; full-window usage is `total_input_tokens / context_window_size`.

**Status**: Status line fixed (GitHub issue #459 part a, owner's design): `model_context` no longer shows a percentage, and neither it nor the context sidecar judges one; the sidecar still records the derived full-window share as `pct`. The segment shows `total_input_tokens` in K, coloured at thresholds of the tier percentage times the model's full window (1M: 400K red, 600K critical), so auto-compact on or off renders the same and the pie glyph is gone; `core/context_tokens.read_context_tokens` derives tokens from the percentage only for payloads older than 2.1.336, and below 2.1.132 too, where `total_input_tokens` was a session total. Still open: `core/session_state.py`'s documented meaning of `context_used_percentage` and its other consumers.

### N888 — cron refresh: recurring tasks now live 30 days, not 7

**Source**: the v3.77.0 Claude Code changelog review (conflict row).

**Evidence**: 2.1.330 made recurring scheduled tasks and `/loop` run up to 30 days while their session keeps running; tasks made before it still end at 7. `utils/cron_refresh.py` assumes a 7-day expiry and rejects `refresh_after_days` at or above 7.

**Severity**: LOW. Refreshing early is harmless; the bound is only stale.

**Status**: Open. Make the expiry horizon version-aware.

### N891 — start-up budget: `is_discoverable_handler` ran `issubclass` before the cheap module check

**Source**: the v3.77.0 release, Step 8b start-up budget gate (median 2.18 to 2.26 s against a 2 s budget; v3.76.0 measured 1.82 to 1.88 s).

**Evidence**: commit `ea69dd5ad` added the `defined_in` clause LAST in `handlers/registry.py::is_discoverable_handler`. `HandlerRegistry.discover` calls it about 44,000 times per start-up, almost always on an attribute imported from another module, so every call paid for an ABC `__subclasscheck__` first. Profiled: `is_discoverable_handler` 0.42 s cumulative (0.21 s at v3.76.0), `discover` 2.05 s (1.23 s at v3.76.0).

**Severity**: MEDIUM. It blocked the release; the budget was not raised.

**Status**: Fixed. The `isinstance(attr, type)` and `attr.__module__ == defined_in` tests now run before `issubclass`, with the result unchanged. Profiled afterwards: `is_discoverable_handler` 0.105 s, `discover` 1.40 s. Back-to-back medians: release branch 1.88 s, v3.76.0 1.80 s.

### N889 — scratch sweep: a detached worktree's HEAD-reflog-only commits are lost on release

**Source**: the v3.77.0 Step 10 code review (finding B1).

**Evidence**: `worktree_hold` checked only the current detached HEAD. A commit held only by the worktree's own HEAD reflog (commit, then `git switch --detach main`) went with the record when the sweep pruned it.

**Severity**: HIGH. Silent loss of committed work.

**Status**: Fixed. `worktree_hold` also holds when any HEAD-reflog commit is not reachable from a shared ref, and when the reflog cannot be read. Review follow-up: reflog commits are checked in batches of 500 so no command line overflows the argument limit (the git runner takes arguments only, no `--stdin`); a reflog entry whose object is gone is skipped while an older reflog-only commit still holds; the release reason names the lock and reflog checks.

### N890 — scratch sweep: a `git worktree lock`ed detached worktree is archived and deleted

**Source**: the v3.77.0 Step 10 code review (finding S1).

**Evidence**: `worktree_hold` ignored git's `locked` marker; the sweep deleted the tree and the prune then skipped the locked record, leaving it pointing at a missing directory.

**Severity**: MEDIUM.

**Status**: Fixed. A locked worktree is held, with the `git worktree unlock` advice. Review follow-up: the lock is read through an injectable reader, and a lock state that cannot be read (for example a permission error) holds the worktree.

### N892 — human_approval_check: a merge into main from a linked worktree via `git -C <main>` or `cd <main>` is not classified

**Source**: the v3.77.0 Step 10 code review, handlers slice (finding 1).

**Evidence**: `moves_main` read the checked-out branch from the hook cwd and ignored the run's `-C` and `cd` directory, so `git -C <main> merge x` from a linked worktree classified as no act.

**Severity**: MEDIUM. A fail-open in a guard (advise by default).

**Status**: Fixed. The run's own directory (`invocation_directory`) is read, and a run whose directory cannot be placed (`cd -`, `$VAR`) counts as MERGE_MAIN. Real-repo tests cover the `-C`, `cd`, `cd -` and `$VAR` forms. Independent review of 8453d240b: a switch in one directory was applied to a merge in another (`git switch other && git -C <main> merge x`, the `cd` form, and `git -C <wt> switch other && git -C <main> merge x`). The switched branch is now recorded per resolved invocation directory and applied only to runs in that directory; a switch in an unplaceable directory fails every later mover closed. Second review (CRITICAL, 391ffd15c): keying on the exact directory let `git switch main && git -C src merge other` (and the `-C src switch`, `cd src` forms) from a checkout on another branch return no merge into main. The key is now the worktree top level (`GitRepo.resolve_for(dir).root`), so a switch anywhere in a checkout covers the whole checkout; a directory in no repository keys as itself and is judged by `merge_lands_on_main`, whose unreadable answer counts as main. Five real-repo tests failed on 391ffd15c. Real-repo tests for all three commands failed before the fix.

### N893 — branch_reject_dispatch_gate: the "no Agent-denier after priority 59" invariant was pinned by number only

**Source**: the v3.77.0 Step 10 code review, handlers slice (finding 2).

**Evidence**: the test asserted `== 59`; nothing failed if a later handler could deny an Agent call, which would burn a recorded nonce.

**Severity**: MEDIUM.

**Status**: Fixed. A registry-level test walks every built-in PreToolUse handler past the gate and fails if one tagged BLOCKING or SAFETY accepts an Agent/Task dispatch. Independent review of 8453d240b: the first version skipped handlers with priority at or below 59, missing an equal-priority handler named later and SLOW_SWEEP handlers (which run last whatever their priority). The test now orders by `core.chain.handler_sort_key`, the same key the chain sorts with, and has synthetic cases for both.

### N894 — scratch: the inventory path and scratch root were spelled in three places

**Source**: the v3.77.0 Step 10 code review, handlers slice (finding 3).

**Status**: Fixed. `core.scratch_inventory.inventory_path()` is the one spelling, used by the cap guard and the sweep; `scratch_unowned_entry` derives its root from `ProjectPath.SCRATCH_DIR`.

### N895 — stale "discovery would register it twice" docstrings

**Source**: the v3.77.0 Step 10 code review, handlers slice (finding 4).

**Status**: Fixed. The `human_approval_check` module docstring and the `sets_world_writable` docstring no longer claim double registration (`is_discoverable_handler` filters by module). The `names_a_deletion` docstring was already clean.

### N896 — ci_state_reading and auto_continue_stop arm coordinator text in a session with no team runtime

**Source**: the v3.77.0 Step 10 code review, handlers slice (finding 5).

**Status**: Fixed. Both return not-armed when the session carries no team runtime, before resolving the seat, so a probe fault in a seatless project adds nothing.

### N897 — scratch_cap_guard.handle re-ran matches()

**Source**: the v3.77.0 Step 10 code review, handlers slice (finding 6).

**Status**: Fixed. The redundant re-check is removed; the chain has already matched.

### N898 — no handler-level test of the widened dangerous_permissions deny

**Source**: the v3.77.0 Step 10 code review, handlers slice (finding 7).

**Status**: Fixed. `test_dangerous_permissions.py` pins deny and near-miss cases for install, setfacl, umask, symbolic and leading-zero modes. Found while writing them: `install -m0666` (no space before the mode) is not matched, because `\b` has no boundary between `m` and `0`. Left open, filed here for a follow-up.

### N899 — branch_cleanup.push_leased_deletes was an alias of \_push_deletes

**Source**: the v3.77.0 Step 10 code review, core slice (N1).

**Status**: Fixed. `_push_deletes` is renamed `push_leased_deletes`; the wrapper is gone and the callers and tests use the one name.

### N900 — server shutdown: socket and PID-file removal could raise and leave the daemon hung

**Source**: the v3.77.0 Step 10 code review, utils/daemon slice (S1).

**Evidence**: `HooksDaemon._release_runtime_paths` did exists-then-unlink with no error handling, and Plan 00648 made it the first step of `shutdown()` (also run by the RSS recycle). A concurrent removal raised `FileNotFoundError`, skipping the drain and `shutdown_event.set()`; the process then waited for ever.

**Severity**: MEDIUM.

**Status**: Fixed. Removal is `unlink(missing_ok=True)` inside a narrow `OSError` catch that logs and continues, so shutdown always completes.

### N901 — server shutdown removed paths a successor daemon owned

**Source**: the v3.77.0 Step 10 code review, utils/daemon slice (S2).

**Evidence**: the in-process shutdown deleted the socket, PID file and events dir whatever they then named; a successor bound on the same paths lost them.

**Severity**: MEDIUM.

**Status**: Fixed. The daemon records the socket's (device, inode) at bind and removes the socket only while it matches; the PID file and events dir go only while the PID file names this process. Unconfirmed ownership leaves the path. A start whose just-bound socket cannot be `lstat`-ed now FAILS (the `OSError` is logged and re-raised from `_record_bound_socket_identity`; it used to log and skip, leaving shutdown unable to tell the socket from a successor's). Pinned by `test_start_fails_when_bound_socket_cannot_be_inspected` (and `test_start_records_bound_socket_identity` for the normal path) in `tests/unit/daemon/test_server_liveness_reuse.py`; reverting to log-and-skip makes `start()` serve instead of raising, so the test fails.

### N902 — new config lookups ignored `hooks-daemon.yml`

**Source**: the v3.77.0 Step 10 code review, utils/daemon slice (S3).

**Evidence**: worktree evacuation, the scratch inventory, branch commands, the project census, scratch-dir creation and the usage environment loaded only `.claude/hooks-daemon.yaml`, running on defaults in a `.yml` project.

**Severity**: MEDIUM.

**Status**: Fixed. `Config.project_config_path(root)` (names in `PROJECT_CONFIG_FILE_NAMES`) is the one resolver and `Config.find_and_load` and `cli._project_config` use the same names. Every call site goes through it: `daemon/`, `core/project_census.py`, `utils/` and the handlers `scratch_cap_guard`, `scratch_sweep` and `owner_wait_stop_guard`.

### N903 — teamchat seat probe waited unbounded when the group kill was refused

**Source**: the v3.77.0 Step 10 code review, utils/daemon slice (N1).

**Status**: Fixed. A refused group kill now kills the leader directly, and the reap waits at most `REAP_TIMEOUT_SECONDS`.

### N904 — delete-branch built the remote reject route twice per branch

**Source**: the v3.77.0 Step 10 code review, utils/daemon slice (N2).

**Status**: Fixed. The route is built once in the command and passed to `_has_remote_verdict` and `_delete_rejected_remotes`.

### N905 — destructive_git denies `git checkout --ours/--theirs -- <path>` during a merge

**Source**: the v3.77.0 release, merging the token-meter branch into the release branch.

**Evidence**: with three files in conflict, `git checkout --theirs -- <path>` and `git checkout --ours -- <path>` were denied by R-GIT-CHECKOUT-DISCARD. Picking a side of an unmerged path discards nothing that is not already recorded in the two parents, so the deny is a false positive; the workarounds are hand edits, which the remote-docs provenance guard rightly refuses for a vendored file, and `remote-docs refresh`, which reports a conflicted file as unreadable.

**Severity**: LOW. A merge with a conflict in a vendored doc cannot be resolved by the obvious command.

**Status**: Open. Wanted: `--ours`/`--theirs` on paths that are unmerged in the index is allowed.

### N906 — subagent worktree binding follows the dispatcher's cwd, not the brief

**Source**: the v3.77.0 release, dispatching the #464 secret-guard fix.

**Evidence**: the coordinator's Bash cwd was a different worktree (459a) when it dispatched an agent briefed to work in `untracked/worktrees/v3771-secret-guard`. R-SUBAGENT-CROSS-WORKTREE-WRITE treated the 459a worktree as the agent's own and denied its first Write into the briefed worktree; re-dispatching after `cd` into the briefed worktree worked.

**Severity**: LOW. A wasted dispatch; the agent correctly refused to route around the guard.

**Status**: Open. Wanted: the binding is taken from the agent's first working directory or the brief, or the deny names the cwd-at-dispatch rule so the coordinator knows the fix.

### N907 — long_running_command_guard blocks `timeout N git push` and then advises "no timeout on git"

**Source**: the v3.77.0 release, pushing branches from the coordinator.

**Evidence**: `timeout 120 git push` and `timeout 60 git push` were denied by R-LONG-RUNNING-TIMEOUT (foreground timeout above the threshold); the bare `git push` then drew the R-LONG-RUNNING-NO-TIMEOUT advisory. The two rules give contradictory advice for a quick network command.

**Severity**: LOW. Noise and two wasted calls per push.

**Status**: Open. Wanted: one consistent answer for a bounded git network command.

### N908 — secret_file_guard: the standard `SCRIPT_DIR` header followed by `cd` denies a script

**Source**: a consuming project; a script with `SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"` followed by `cd "$SCRIPT_DIR"` was denied as R-SECRET-SCRIPT-AUTHOR. Also GitHub #460 (a `</dev/null` redirect with a `${output}` expansion) and client issues 563 and 571 (`cd "$dir"` and `git -C "$dir" ...` in `scripts/test-*.bash`; id-map files under the proc filesystem's self directory).

**Evidence**: when the link scan after a computed `cd` is unfinished, every word the walk records as a path read is denied as unplaceable. The walk recorded as reads words that open no path: the NAME of an assignment (`SCRIPT_DIR=`), a variable expansion's name inside quotes or a redirect (`"$f"`, `>"${out}"`, `${BASH_SOURCE[0]}`), the command right after `$(` in a segment that lost its quotes, a git subcommand (`status`), a flag cluster (`-euo`), the shebang line and a `set -o` option name. Separately, `refuse_process_view` refused the id-map files, though they are plain files.

**Severity**: MEDIUM. Ordinary scripts could not be written once the project was large enough for the link scan to stop early.

**Status**: ✅ Fixed. Those words are recorded as names, not reads (a plain read of the same text still wins, and a word naming a protected path is still judged by its pattern); the three id-map files join the plain process files. A relative argument read after a computed `cd` under an unfinished scan stays denied (`cat key` where `key` may be a link), as before.

### N909 — british_english QA reads an HTML attribute value as prose

**Source**: CI QA on PR #515 (logo and brand guide).

**Evidence**: `american-spelling README.md:1` and `docs/brand/README.md:5`, both on a paragraph wrapper whose `align` attribute takes HTML's US-spelled centring value, round the logo image. That value is the only one HTML accepts, so it is markup, not prose. `scripts/qa/check_british_english.py` should skip HTML tag names and attribute values the way it skips code spans.

**Severity**: LOW. The workaround dropped the centring, so the README logo is left-aligned; a markdown file cannot centre an image on GitHub without that attribute.

**Status**: ⬜ Open.

### N910 — scratch-sweep-apply refuses on "walk deadline reached" while session-actions keeps flagging scratch_sweep

**Source**: coordinator seat, 2026-12-08. Related: N777.

**Evidence**: `housekeeping --run scratch-sweep-apply` refused three session directories with "classification is incomplete: walk deadline reached", so nothing was removed, while session-actions kept flagging [ACTION_REQUIRED] scratch_sweep. An earlier run the same session completed (removed 7). The completeness verifier and the walk deadline disagree, so the session cannot clear the item.

**Severity**: MEDIUM. The action item can never clear and scratch grows.

**Status**: ⬜ Open. Wanted: resume or widen the walk on a deadline refusal, or stop flagging the item when the refusal is the deadline.

### N911 — PostToolUse after `git fetch && git merge --ff-only origin/main` exceeds its dispatch budget, dropping the post-merge advisories

**Source**: coordinator seat, 2026-12-08. Related: N276, N289 (SessionStart equivalents).

**Evidence**: after `git fetch && git merge --ff-only origin/main` in the main checkout, PostToolUse printed "Chain cut short: exceeded its dispatch budget", dropping merge-qa-report, daemon-sync-after-merge, cleanup-after-merge, branch-touch-recorder, evacuation-recorder, ci-state-reading and others. It happened on three successive post-merge pulls, so the post-merge advisories never arrive.

**Severity**: MEDIUM. The advisories that matter after a merge are the ones lost.

**Status**: ⬜ Open. Wanted: find the slow handler, run slow ones last (as N276 did for SessionStart) and keep the cheap handlers' output.

**Addendum (same seat, later 8 December 2026 Code Mode session)**: the merge-qa-report chain on `git merge` again exceeded its dispatch budget, so the later post-merge handlers dropped their output. Fourth occurrence (three above, one here).

### N912 — R-GIT-WORKTREE-REMOVE-FORCE refuses a non-force `git worktree remove` of a clean detached worktree

**Source**: coordinator seat, 2026-12-08. Related: N721.

**Evidence**: a non-force `git worktree remove` of a clean detached worktree (`untracked/scratch/<session>/basewt`) whose HEAD is an ancestor of a pushed branch tip was refused. The rule text says it blocks only "a HEAD no surviving ref holds", so this looks like a false positive, or the reason should name what blocked it.

**Severity**: LOW. Needs a workaround; the deny is not explained.

**Status**: ⬜ Open. Wanted: reproduce, then either allow it or name the blocking fact in the reason.

### N913 — branch-sweep and `worktree-reap --only` key on different names for a hand-made worktree

**Source**: coordinator seat, 2026-12-08. Related: N832.

**Evidence**: branch-sweep says the hand-made worktree `.claude/worktrees/plan650-t12` (not `agent-*`) must go through `worktree-reap --reap --only plan650-t12`; `worktree-reap --only <branch name>` answers "no such agent worktree". The two commands key on different names (directory against branch).

**Severity**: LOW. The printed route does not work as given.

**Status**: ⬜ Open. Wanted: `--only` accepts either the directory or the branch name, or the sweep prints the form reap accepts.

### N914 — R-SECRET-BASH-MENTION denies ordinary `git commit` and `gh pr view --jq` commands in Code Mode

**Source**: coordinator seat, 2026-12-08. Cross-reference: Plan 00650 (Code Mode dogfood); N908.

**Evidence**: denied with "this command moves to a directory the guard could not place" and "the scan ... stopped before it finished ... the command holds a recursive search or a glob". In Code Mode the harness prefixes `cd '<dir>' &&` when the shell cwd differs, and the `[]` of a jq filter count as globs.

**Severity**: MEDIUM. Routine commands are denied in Code Mode.

**Status**: ⬜ Open. Wanted: treat the harness's own `cd '<dir>'` prefix as placeable, and do not read jq brackets inside a quoted argument as a glob.

### N915 — A daemon restart auto-commits the regenerated CLAUDE.md guidance onto the local main checkout

**Source**: coordinator seat, 8 December 2026. Cross-reference: Plan 00650 Task 4.1 acceptance report.

**Evidence**: the commit "Auto: hooks daemon regenerated CLAUDE.md handler guidance" lands on the local `main`, so `main` is ahead of `origin/main` and later `--ff-only` pulls fail.

**Severity**: MEDIUM. Breaks the coordinator's sync of main.

**Status**: ⬜ Open. Wanted: the regeneration should not commit on a protected branch; commit on a branch and open a PR, or leave the change uncommitted. Tracked as GitHub #648; Plan 00660 removes the auto-commit entirely.

**Further evidence** (Plan 00650 Task 5.2, 11 December 2026): `bin/hooks-daemon restart` on a clean local `main`, fast-forwarded to `origin/main` while `batch/v3.79.1` held main frozen, created `a767edf3e` on local `main`, leaving it ahead 1 and unable to fast-forward.

### N916 — Playbook drift: tests 73 and 57 expect text the deny reasons no longer carry

**Source**: coordinator seat, 8 December 2026. Cross-reference: Plan 00650 Task 4.1 acceptance report.

**Evidence**: test 73 (SecretFileGuard) expects "NO escape hatch" but the deny ends with "To disable: ...". Test 57 (RootRecursionGuard) expects "head" in a reason that is short on repeat firings.

**Severity**: LOW. Playbook expectations are stale.

**Status**: ⬜ Open. Wanted: update the playbook expectations, or make them tolerate the short repeat reason.

### N917 — Playbook labels: tests 77, 250 and 251 cannot be produced from a session

**Source**: coordinator seat, 8 December 2026. Cross-reference: Plan 00650 Task 4.1 acceptance report.

**Evidence**: test 77 setup writes a protected path, which the guard denies; tests 250/251 get the fixture plugin via `transcript_path`, which a session cannot set.

**Severity**: LOW. They fail in every session run.

**Status**: ⬜ Open. Wanted: mark all three `harness_cannot_produce`.

**Further evidence** (Plan 00650 Task 5.2, outside Code Mode, 11 December 2026): test 77's setup is still denied (R-SECRET-BASH-MENTION). Test 256 (LspEnforcement, Bash `rg`) has the same fixture-plugin cause as 250/251, so it should be `harness_cannot_produce` too.

### N918 — Test 66 (ProjectContainment) is pre-empted by Claude Code's own /tmp permission rule

**Source**: coordinator seat, 8 December 2026. Cross-reference: Plan 00650 Task 4.1 acceptance report.

**Evidence**: the write to a path under /tmp is refused by Claude Code's permission rule before the hook runs, so the guard's deny is never observed.

**Severity**: LOW. The test cannot reach the handler.

**Status**: ⬜ Open. Wanted: pick an out-of-repo target the permission rule allows, or mark the test `harness_cannot_produce`.

### N919 — LintOnEdit tests 194-197 need kotlinc, swiftc, ansible-playbook and actionlint, which are absent

**Source**: coordinator seat, 8 December 2026. Cross-reference: Plan 00650 Task 4.1 acceptance report.

**Evidence**: the four linters are not installed in this environment, so the tests fail for want of the tool, not a handler fault.

**Severity**: LOW. Four false failures.

**Status**: ⬜ Open. Wanted: the playbook should skip or mark a test when its linter is missing.

### N920 — R-PLAN-FOLDER-MKDIR denies a `mkdir -p` of a plan-shaped folder name under untracked/scratch/

**Source**: coordinator seat, 8 December 2026 (Code Mode session). Cross-reference: Plan 00650.

**Evidence**: `mkdir -p <session scratch>/evac/main-untracked/CLAUDE/Plan/00650-code-mode-dogfood-research` was denied by plan_number_helper (R-PLAN-FOLDER-MKDIR). The path is under `untracked/scratch/`, not the configured plan root, but ends in a `NNNNN-name` folder under a `CLAUDE/Plan/` segment. A related misfire of the same rule is the entry that names `mkdir :CLAUDE/Plan/00483-...`.

**Severity**: LOW. A false positive with a workaround, but it blocks evacuation copies of plan trees.

**Status**: ⬜ Open. Wanted: judge only paths that resolve inside the configured plan directory of this checkout; a path under `untracked/scratch/` (or any non-root `CLAUDE/Plan/` mirror) is allowed.

### N921 — `gh run view --log-failed` and the job-logs API return nothing while a non-blocking arm64 job holds the run in_progress

**Source**: coordinator seat, 8 December 2026 (Code Mode session). Related: N873.

**Evidence**: with a failed integration job and a non-blocking arm64 job still running, the run stays in_progress and neither `gh run view --log-failed` nor the job-logs API returns the failed job's log. The coordinator had to cancel the run to read it. The failing test ids are in the uploaded qa artefact (`first-error-lines-*.jsonl`), which is available earlier (N873).

**Severity**: MEDIUM. A red run cannot be diagnosed without destroying the run.

**Status**: ⬜ Open. Wanted: ci_state_reading (or the merge tooling) names the `first-error-lines-*` artefact and the `gh run download` command as the fast route when the log is unavailable on an in_progress run.

### N922 — `worktree-reap` "git ls-files timed out" refuses a large worktree under load

**Source**: coordinator seat, 8 December 2026 (Code Mode session). Related: N464 (the same short metadata budget).

**Evidence**: `worktree-reap` reported "git ls-files timed out after 5 s" on a large worktree and refused; a later retry succeeded, so the cause was load, not state.

**Severity**: LOW. Transient refusal, but a retry is not suggested.

**Status**: ⬜ Open. Wanted: a larger or size-scaled budget for `git ls-files`, one automatic retry, and a reason that says the refusal is a timeout worth retrying.

### N923 — Agent worktrees seed from LOCAL main, so an unpushed daemon auto-commit rides into a pull request

**Source**: coordinator seat, 8 December 2026 (Code Mode session). Compounds N915.

**Evidence**: the daemon's local CLAUDE.md auto-commit on `main` (N915) was in the seed of an agent worktree, so PR #557 carried it and it landed on `origin/main`.

**Severity**: MEDIUM. A local-only commit reaches origin through an unrelated PR.

**Status**: ⬜ Open. Wanted: seed agent worktrees from `origin/main` (or refuse to seed when local main is ahead of it, naming the commits); fixing N915 removes the source.

### N924 — The emptied-UNRELEASED batch test blames UNRELEASED for any failure, so it misdirects the fixer

**Source**: coordinator seat, 9 December 2026, main CI run 48203519966.

**Evidence**: `tests/integration/test_suite_passes_on_a_released_unreleased_tree.py::test_the_holding_area_readers_pass_with_nothing_staged` runs a batch of tests against an emptied `CLAUDE/UPGRADES/UNRELEASED/`. ANY failure or timeout in that batch produces "A test needs content staged in CLAUDE/UPGRADES/UNRELEASED/ ... Give it its own fixture." In the run above the real cause was a race in `tests/integration/test_provision_sh.py`, which has no UNRELEASED dependency (fixed on PR #567, commit 543808bc2). The message sent the reader after the wrong test.

**Severity**: LOW. The failure itself is real; the message points the fixer at the wrong place.

**Status**: ⬜ Open. Wanted: the message names the test that failed and says the cause may be unrelated to UNRELEASED, with the staged-content advice only when the failing test reads UNRELEASED.

### N925 — Provision's sync state file lives inside the clone that is renamed aside during the switch

**Source**: coordinator seat, 9 December 2026, main CI run 48203519966. Related: N924.

**Evidence**: provision writes its sync state `v<version>.state` under the clone's `untracked/`, and the clone is renamed aside during the switch. Any tool or hook that reads the state while a sync is running sees it missing. The race in `tests/integration/test_provision_sh.py` (PR #567) was only made tolerable by having the test accept the absence.

**Severity**: LOW. A reader sees "no state" during a sync.

**Status**: ⬜ Open. Wanted: keep the state outside the swapped tree, or document that it can be absent while a sync runs.

### N926 — staged_lint_gate does not run black, so formatting drift reaches CI

**Source**: coordinator seat, 9 December 2026.

**Evidence**: Two agent commits tonight (PRs #577 and #582) failed the CI black check. `staged_lint_gate` checks staged files at commit time but not black formatting; each failure cost a CI round trip. Repro: stage a `.py` file black would reformat, commit, and the gate allows it.

**Severity**: MEDIUM. Every drifted commit costs a full CI cycle.

**Status**: ⬜ Open. Wanted: the commit gate runs `black --check` on staged `.py` files, and its deny names the command that fixes them.

### N927 — destructive_git denies a `gh issue close --comment` whose prose quotes "git worktree remove"

**Source**: coordinator seat, 9 December 2026.

**Evidence**: R-GIT-WORKTREE-REMOVE-FORCE denied `gh issue close N --comment "<prose>"` when the prose quoted "git worktree remove". Same class as #546: quoted message prose is read as a command. Workaround: `--body-file`.

**Severity**: LOW. A workaround exists but the denial is a false positive.

**Status**: ⬜ Open. Wanted: the guard ignores text inside quoted `gh` comment/body values, as it already does for git commit messages.

### N928 — CI "Full suite fallback / tests py3.11 unit" is the slowest CI job, so merges queue behind it

**Source**: coordinator seat, 9 December 2026.

**Evidence**: The leg runs the longest CI job; with five or six PR runs at once every merge queues behind it. Evidence: the run timings of the PRs open on 9 December 2026.

**Severity**: MEDIUM. Throttles every merge.

**Status**: ⬜ Open. Wanted: shard the unit leg further, or find the slow tests with `pytest --durations` and speed or split them.

### N929 — The teamchat role probe is not proved to work from inside the daemon process

**Source**: Plan 00631 close-out (WIP clear-down), 9 December 2026. Carried from 00631 Task 1.1.

**Evidence**: `utils/teamchat_seat.py` runs `$TEAMCHAT_KIT/bin/teamchat whoami --json` from the daemon. Nobody has shown that the daemon shares the session's mount namespace and user, so that the stamped `TEAMCHAT_RUNTIME` run directory resolves there. Also unrecorded: the F44 merge hash of the `whoami --json` contract, and a reproduction of exit 65 (exit 69 is recorded at v2 branch `fe67f23c3`).

**Severity**: LOW. The failure is safe: when `whoami` cannot run, role and duty read `unknown` and every guard stays armed. The cost is that coordinator or host behaviours may stay off in a seat that should have them.

**Status**: ⬜ Open. Wanted: run `hooks-daemon team-seat` in a live team seat and compare it with the daemon's own resolved context; if they differ, move the `whoami` call hook-side and stamp its JSON (00630 DESIGN.md section 5). Record the F44 hash in that DESIGN.md section 2.

### N930 — `dispatch_declaration` still accepts the gitignored fallback as a non-plan destination

**Source**: Plan 00560 close-out (superseded by 00627), 9 December 2026. Carried from 00560 Task 3.1; GitHub #155.

**Evidence**: `handlers/pre_tool_use/dispatch_declaration.py` (around lines 227-306) treats a destination under `untracked/` or `/tmp` as valid. Owner ruling Q1 on 00560: there is no fallback store.

**Severity**: MEDIUM. A dispatch can name an ignored path as its only destination, so its output is an unrecorded asset.

**Status**: ⬜ Open. Wanted: a "not plan work" dispatch whose only destination is under `untracked/` or `/tmp` is undeclared, in advisory and strict mode, tested in `tests/unit/handlers/pre_tool_use/test_dispatch_declaration.py`.

### N931 — `subagent_report_path_verifier` does not check a plan-folder file named in the dispatch prompt

**Source**: Plan 00560 close-out (superseded by 00627), 9 December 2026. Carried from 00560 Task 3.2.

**Evidence**: `handlers/subagent_stop/subagent_report_path_verifier.py` checks paths the final message claims to have written, not a plan-folder file the dispatch prompt asked for.

**Severity**: LOW. A sub-agent can stop without writing the plan-folder file it was sent to write.

**Status**: ⬜ Open. Wanted: a SubagentStop whose dispatch named a plan-folder file that does not exist is refused, tested in `tests/unit/handlers/subagent_stop/test_subagent_report_path_verifier.py`.

### N932 — `subagent_report_persistence` guidance does not say it is only a crash net

**Source**: Plan 00560 close-out (superseded by 00627), 9 December 2026. Carried from 00560 Task 3.3.

**Evidence**: the handler keeps every sub-agent reply in an ignored, pruned store, and its guidance reads as if that store were where reports live.

**Severity**: LOW. Wording only; it steers agents to treat a pruned store as a record.

**Status**: ⬜ Open. Wanted: the guidance says the store is a crash net and that anything worth keeping goes where git carries it.

### N933 — No consume-then-remove deny for scratch body files (`scratch_consume_chain`)

**Source**: Plan 00560 close-out (superseded by 00627), 9 December 2026. Carried from 00560 Task 4.3; it needs an owner ruling first.

**Evidence**: nothing denies `git commit -F <scratch file>`, `gh ... --body-file`, `gh release --notes-file` or `mkplan.bash --journal` when the command does not chain `&& rm` of the body file. 00627's scratch TTL sweep now removes such files, which may make the deny unnecessary.

**Severity**: LOW. Body files linger until the sweep.

**Status**: ⬜ Open. Wanted: an owner ruling on whether the deny is still wanted given the 00627 sweep; if yes, deny each listed consumer without the chained `rm` and never judge a tracked `-F` file, tested per consumer.

### N934 — `markdown_organization` still offers `./untracked/` as a home for ad-hoc docs

**Source**: Plan 00560 close-out (superseded by 00627), 9 December 2026. Carried from 00560 Task 2.2.

**Evidence**: `handlers/pre_tool_use/markdown_organization.py` (around lines 58 and 73) lists "./untracked/ - Ad-hoc temporary docs" among the allowed locations.

**Severity**: LOW. Guidance steers markdown into an ignored tree, against the scratch rule 00627 shipped.

**Status**: ⬜ Open. Wanted: the wording points at the session scratch directory for consumed files and at a plan folder or issue for anything kept; test in `tests/unit/handlers/pre_tool_use/test_markdown_organization.py`.

### N935 — `examples/basic_setup/hooks-daemon.yaml` puts handler options inline, outside `options:`, so the file fails the config models

**Source**: Coordinator sweep, 2026-12-09 (Plan 00474). Found in the PR 594 review.

**Evidence**: `examples/basic_setup/hooks-daemon.yaml` writes handler options directly under the handler key instead of under `options:`. The config models reject it, so the example is invalid as shipped.

**Severity**: LOW. A user who copies the example starts from a config the daemon refuses.

**Status**: ⬜ Open. Wanted: move the inline options under `options:` and add a test that loads the example through the config models.

### N936 — `secret_file_guard` scan deadline false-denies harmless commands under host load

**Source**: Coordinator sweep, 2026-12-09 (Plan 00474). Related: N352 (the same deadline on a Python heredoc).

**Evidence**: under host load, a plain `gh pr view --jq` whose filter contains `[]` was denied as R-SECRET-BASH-MENTION with "scan stopped before it finished". Nothing in the command touches a protected path, so the deny is the deadline firing, not a finding.

**Severity**: MEDIUM. Harmless read-only commands are blocked whenever the host is busy.

**Status**: ⬜ Open. Wanted: a deadline that cannot end in a deny for a command with no protected-path token, or a deadline scaled to load; a regression test with a stubbed slow clock.

### N937 — pytest hangs at exit after a passing run (seen on main and on branches)

**Source**: Coordinator sweep, 2026-12-09 (Plan 00474).

**Evidence**: a pytest run reports all tests passing, then the process does not exit. Seen on main and on feature branches. The cause is a non-daemon thread or an `atexit` callback that keeps the interpreter alive after the session closes.

**Severity**: MEDIUM. CI and local runs stall until killed, and a timeout reads as a failure.

**Status**: ⬜ Open. Wanted: reproduce with `faulthandler.dump_traceback_later` or `py-spy dump` at exit to name the thread or callback, then make it daemon or join it with a bound.

### N938 — teamchat has no `post` verb, so a coordinator status update had to be a reply in an existing thread

**Source**: Coordinator sweep, 2026-12-09 (Plan 00474).

**Evidence**: a coordinator status update could not be sent as a new message. The teamchat verbs offer ask-human and reply, and no `post`, so the update had to be a reply in an existing thread.

**Severity**: LOW. The update lands, but in the wrong thread, which makes it easy to miss.

**Status**: ⬜ Open. Wanted: a `post` verb for a one-way status message that opens no thread, or a documented rule for when a reply is the right form.

### N939 — `ContractStalenessHandler()` is constructed only to reach `installed_version_reader`

**Source**: Coordinator sweep, 2026-12-09 (Plan 00474).

**Evidence**: `cli.py` (twice) and `optimal_config_checker` build a `ContractStalenessHandler()` just to call `installed_version_reader`. The `claude --version` probe lives on the handler, so every caller pays for a handler it does not use. The `_DEFAULTS_ARE_INTENDED` entry exists to excuse this shape.

**Severity**: LOW. Code smell with a standing exemption attached.

**Status**: ⬜ Open. Wanted: extract the `claude --version` probe into a utility, point the three callers at it, and drop the `_DEFAULTS_ARE_INTENDED` entry.

### N940 — `tests/unit/core/test_chain.py::test_a_budget_that_runs_out_in_the_commit_after_a_terminal_deny_names_nobody` flakes in CI

**Source**: Coordinator sweep, 2026-12-09 (Plan 00474).

**Evidence**: CI run 48284403525 on PR #594 failed with 0 notes where 1 was expected. The same test passes 3 of 3 runs locally.

**Severity**: MEDIUM. A flake on a gate test erodes trust in CI results.

**Status**: ⬜ Open. Wanted: find the ordering or timing dependency (the budget and the terminal-deny commit both read shared state) and pin it, or make the assertion independent of the race.

### N941 — session-actions lists `[ACTION_REQUIRED] scratch_sweep` with no reason or fix, and still lists it after a successful apply

Related: [N910](#n910) records the same scratch_sweep symptom; fix them together.

**Source**: Coordinator sweep, 2026-12-09 (Plan 00474). Related: N910 (the refusal side of the same item).

**Evidence**: after `scratch-sweep-apply` removed 10 entries and held the rest as not due, session-actions still printed `[ACTION_REQUIRED] scratch_sweep`. The line carries neither the failing condition nor a fix, so the reader cannot tell what to do.

**Severity**: LOW. The item is noise after a successful run, and an opaque one before it.

**Status**: ⬜ Open. Wanted: print the verifier's failing condition and the command that clears it, and stop listing the item once the verifier passes.

### N942 — pingbus is not installed in this container

**Source**: Coordinator sweep, 2026-12-09 (Plan 00474).

**Evidence**: `pingbus` is absent in this container, so any step that calls it fails or is skipped. Nothing reports the absence up front.

**Severity**: LOW. A missing tool in one container, not a daemon defect.

**Status**: ⬜ Open. Wanted: decide whether the container provisioning installs pingbus or the callers degrade with a stated reason.

### N943 — release-slate-check counts stale In Progress plans

**Source**: Coordinator sweep, 2026-12-09 (Plan 00474).

**Evidence**: `release-slate-check` counts plans still marked In Progress even when their work has shipped, so the slate reports blockers that are already done.

**Severity**: MEDIUM. A release can look blocked when it is not.

**Status**: ⬜ Open. Wanted: count only plans whose status is live, or flag a stale In Progress with its own message rather than counting it as a blocker.

### N944 — the apply pass's per-entry liveness re-check rebuilds its path index for every entry

**Source**: Issue #617 fix, 2026-12-09 (Plan 00474).

**Evidence**: `scratch_archive_facts.entry_in_use` builds a fresh `LivenessInputs` for each entry it re-checks before packing, so the sorted cwd and open-file index (`PathIndex`, issue #617) is rebuilt once per entry rather than once per process-table reading. The classification indexes once per reading; the re-check is still linear in held paths per entry, as it was before #617.

**Severity**: LOW. The re-check runs only for entries about to be packed, and is no slower than before #617.

**Status**: ⬜ Open. Wanted: cache the index on the `ProcessCwdReading` that `SharedReading` holds, so one reading is indexed once.

### N945 — #639 merged green although it broke the creation-verdict git-call budget

**Source**: #642 review, 11 December 2026 (Plan 00474).

**Evidence**: after #639 landed, main's CI was red. `test_event_budgets` and the load-scaling test saw 4 git calls for the creation verdict against a budget of 3 (and [10, 10] where [10] was expected). The cause was #639's separate holder-copy ref read in `core/branch_creation.py`. It reproduced on a clean checkout of main; #642 fixed it by folding the holder refs into the single for-each-ref read. #639's own CI did not report the failure.

**Severity**: MEDIUM. A budget gate that a merge can pass while main goes red is not a gate.

**Status**: ⬜ Open. Wanted: find why #639's CI run did not fail. Candidates: the base moved between its CI and its merge; the budget tests sit in a leg #639's run skipped; or the run was green on a stale merge ref. Then close that gap, for example by requiring an up-to-date branch or re-running the budget leg on the merge commit.

### N946 — 28 unit tests fail locally on a clean main checkout and pass in CI

**Source**: #642 pre-push runs, 11 December 2026 (Plan 00474).

**Evidence**: on a clean worktree of main, 27 tests under `tests/unit/qa` fail (llm_qa venv resolution, the main-moved check, the run_test_matrix child pytest), plus the project_containment polluter pair. The same tests pass in CI. Each local full run has to be diffed against clean main by hand to separate these from real failures.

**Severity**: MEDIUM. Known-red local tests hide new failures and cost every pre-push run a manual comparison.

**Status**: ⬜ Open. Wanted: find which environmental assumption each one makes (venv path, a main ref, a child interpreter) and make it hold locally or skip with a stated reason.

### N947 — issue-report refuses a reproduction that mentions a slash-command as if it were an absolute path

**Source**: filing #646, 11 December 2026 (Plan 00474).

**Evidence**: a reproduction naming the release slash-command (a slash followed by "release") was refused with "an absolute path carries the project root ... (offending: '/release')". The token is a command word, not a path, and naming the command is the whole subject of that report. The workaround was to describe it in prose.

**Severity**: LOW. The refusal fails safe, but it pushes an accurate report towards a less exact one.

**Status**: ⬜ Open. Wanted: treat a single-segment token that matches a known slash-command, or has no further path separator and does not exist on disk, as not a path. Or name the exception in the refusal.

### N950 — a full branch pool can block cutting a release the owner has authorised

**Source**: v3.80.0 release, 11 December 2026 (Plan 00474).

**Evidence**: with 12 open work branches against a cap of 10 plus grace, R-BRANCH-WIP-CAP refused starting new work. `release/*` is not exempt: `branches.protected_names` defaults to main, master, develop and trunk, and `integration_lines` and `exempt` default empty. So `release/<version>`, which RELEASING.md Step 1b requires, would have been refused after the human had authorised the release. It was avoided only by parking an unrelated branch.

**Severity**: HIGH. A human-authorised release can be stopped by unrelated open work.

**Status**: ⬜ Open. Wanted: exempt the release branch pattern from the creation cap (a default `exempt` or `integration_lines` entry, or a release-state-aware allowance while `untracked/release-state.json` names that branch). Add a regression test that a release branch can be created with a full pool.

### N951 — branches already merged into main still count as open work under the "unstarted" rule

**Source**: v3.80.0 release, 11 December 2026 (Plan 00474).

**Evidence**: `core/branch_creation.py` `_unstarted_refnames` holds a local branch open when it has no commit of its own, sits at a default-branch commit and is younger than `unstarted_grace_hours` (24). Four local branches of finished agents' worktrees sat at main commits that were already merged. They counted as open and helped fill the pool to its refusal point. One was a finished sub-agent's branch whose worktree outlived it.

**Severity**: MEDIUM. The rule exists to protect just-created work, but a branch whose worktree's agent has finished is not new work, and it crowds out real work.

**Status**: ⬜ Open. Wanted: age the grace from the worktree's last activity or its agent's end rather than branch creation; or count an unstarted branch in a separate pool that does not block creation; or let the merged-worktree disposal reap a finished agent's worktree with only regenerable leftovers.

### N952 — a commit on a parked branch silently un-parks it

**Source**: v3.80.0 release, 11 December 2026 (Plan 00474).

**Evidence**: `post-3800-followups` was parked to free a branch-pool slot for the release branch. The next commit on it (adding ledger entries) ended the park without any message, and the open pool went straight back to its refusal point. Only a re-run of `branch-preflight` showed it. A park records the tip it was taken at, so any new commit voids it.

**Severity**: MEDIUM. A pause meant to free capacity disappears on ordinary bookkeeping, and the next branch creation is refused unexpectedly.

**Status**: ⬜ Open. Wanted: either keep the park across commits until its expiry or an explicit unpark, or say so at commit time ("this commit ends the park on X; the open pool is now N/M").

### N957 — main's CI skips the targeted QA tier that pull requests run

**Source**: #647, 11 December 2026 (Plan 00474).

**Evidence**: #642 merged green and introduced two static findings: `authored-path-stat` in `docs_qa/checks/scratch_reference.py` and semgrep `pathlib-quadratic-containment` in `core/merged_worktree_disposal.py`. Main's own CI on the merge didn't run the targeted code-tier QA, so nothing caught them until the next pull request (#647) ran that tier over the whole tree and failed on code it never touched.

**Severity**: MEDIUM. A finding on main surfaces as an unrelated PR's failure, and the release PR inherits it.

**Status**: ⬜ Open. Wanted: main's CI runs every check a pull request runs, so a landing that introduces a finding is red on main itself.

### N958 — acceptance setup for tests 149/151 is denied by R-GIT-CHECKOUT-DISCARD outside Code Mode

**Source**: Plan 00650 Task 5.2 (non-Code-Mode acceptance), 2026-12-11.

**Evidence**: The AncestryPreservingMerge setup chains `git -C untracked/acceptance-ancestry-ff checkout -q -b topic ... checkout -q main`. As an ordinary Bash call it is denied by R-GIT-CHECKOUT-DISCARD ("the command runs more than the one `git checkout`"). In Code Mode it ran through the hook-free REPL `$` shell, so the drift was never seen. The same setup with `git switch` runs.

**Severity**: LOW. Playbook drift: a non-Code-Mode run cannot set up two tests as written.

**Status**: ⬜ Open. Wanted: the setup uses `git switch` / `git switch -c`.

### N959 — the GitHub workflow lint prints nothing when actionlint is missing

**Source**: Plan 00650 Task 5.2, 2026-12-11.

**Evidence**: Acceptance test 202 wrote a faulty workflow with no actionlint on PATH. Kotlin, Swift and Ansible each print "lint tool not found"; the workflow lint printed nothing at all. Task 4.1 blamed Code Mode's message suppression, but this non-Code-Mode run shows the advisory is not emitted.

**Severity**: LOW. A missing linter goes unnoticed, so the workflow is not checked.

**Status**: ⬜ Open. Wanted: the same "tool not found" advisory as the other languages.

### N960 — `CLAUDE/Plan/mkplan.bash` is tracked non-executable, while docs and deny messages say to run it directly

**Source**: Plan 00650 Task 5.2, 2026-12-11.

**Evidence**: `git ls-files -s CLAUDE/Plan/mkplan.bash` shows mode 100644. `CLAUDE/Plan/mkplan.bash --journal ...` fails with "Permission denied" (exit 126), but the hooks-daemon CLAUDE.md guidance and the R-JOURNAL-HAND-WRITTEN-ENTRY fix both tell agents to run it that way. `bash CLAUDE/Plan/mkplan.bash ...` works.

**Severity**: LOW. Every agent following the instruction hits an error first.

**Status**: ⬜ Open. Wanted: track it as 100755, or have the guidance say `bash CLAUDE/Plan/mkplan.bash`.

### N961 — `issue-report` refuses a git ref name in the reproduction as a client-tree path

**Source**: filing issue #666, 2026-12-11.

**Evidence**: `bin/hooks-daemon issue-report --fields ...` refused a reproduction step naming the ref of the main branch in full (`refs/` + `heads/main`). It said "this path is the client's own code, not the daemon's, so it cannot be published", and gave the ref as the offending path. It is a git ref name, not a file in the user's tree, and it carries nothing private. Rewording the step to "the main branch's full ref name" let the report generate.

**Severity**: LOW. A reporter has to reword an accurate reproduction, and the refusal names a "path" that is not one.

**Status**: ⬜ Open. Wanted: the reproduction's path check skips git ref names (`refs/heads/`, `refs/remotes/`, `refs/tags/`).

### N962 — niggle numbers are taken from main alone, so unpushed and unmerged branches keep colliding

**Source**: hooks-daemon team, 11 December 2026 (Plan 00474).

**Evidence**: N944 was written on two branches at once, and N961 again: one seat pushed N961 on a pull request while another held a local N961 on an unpushed stack. Each author picked the next number after the highest one it could see, which was main's ledger plus its own branch.

**Severity**: LOW. A clash forces a renumbering commit before a push and leaves cross-references wrong until it is fixed.

**Status**: ⬜ Open. Wanted: a niggle number is reserved when it is written, against every remote branch's ledger (and a local reservation record for unpushed work), not only main's.

### N966 — hooks that edit tool input may be judged differently once auto mode's built-in safety check ends

**Source**: v3.80.0 Claude Code changelog review, 11 December 2026 (Plan 00474).

**Evidence**: Claude Code 2.1.339 warns about what will change for hooks that edit tool input after auto mode's built-in safety check ends. `bash_safe_mode` returns `updatedInput` (it prepends a safety prelude to a sequenced command). Separately, the memory page now states a 40,000-character per-file warning size for a 200K context window, which the instruction contract does not yet carry as a fact.

**Severity**: LOW. Nothing breaks today; the change lands when the server-side check replaces the built-in one.

**Status**: ⬜ Open. Wanted: confirm `bash_safe_mode`'s edited command is still accepted in auto mode once the check ends, and add the per-file size as a G4 fact on the next contract refresh.

### N963 — the daemon runs `gh` against a remote that is not on GitHub, and logs the expected failure as a traceback

**Source**: Plan 00654 live run, 12 December 2026 (client fixture with a local bare remote).

**Evidence**: with the project's only remote a local path, the fixture daemon ran `gh` itself twice: `forge_settings_advisor` at SessionStart, and branch hygiene's `gh pr list`. Both failed with "none of the git remotes configured for this repository point to a known GitHub host", and branch hygiene logged a full traceback at WARNING for that case (`CLAUDE/Plan/Completed/00654-single-branch-repo-mode/evidence/live-run-261212/`).

**Severity**: LOW. Wasted subprocess calls on every session start and hygiene pass in a project hosted anywhere but GitHub, and a WARNING traceback that reads like a fault for a normal setup.

**Status**: ⬜ Open. Wanted: the `gh` callers check the remote is a GitHub host before running `gh`, and a non-GitHub remote is a quiet skip (one DEBUG line), not a WARNING traceback.

### N964 — in single-branch mode the stop guard counts the regenerated CLAUDE.md block as a dirty tree: should it?

**Source**: Plan 00654 live run, 12 December 2026; worded as a question by the coordinator.

**Evidence**: in `branches.mode: single-branch` the stop guard judges the default branch, and `_is_dirty` (`core/branch_stop_guard.py`) counts any `git status --porcelain` output. Plan 00660 makes the daemon write the regenerated guidance block into CLAUDE.md and never commit it (owner rule, issue #648). So after a regeneration on main, the stop guard asks the agent to commit CLAUDE.md, which recreates the generated-churn commits Plan 00660 stopped, only made by the agent instead of the daemon. Against that, 00660's own decision table (row "A home branch, `branches.mode: single-branch`") reads "Written, uncommitted; SessionStart says to commit it", so the stop guard's ask matches 00660 as written; the question is whether that row is what #648 intends.

**Severity**: LOW to MEDIUM. Every regeneration in a single-branch project turns into an agent commit of generated content, against 00660's intent.

**Status**: ⬜ Open, a question for the owner. Should a change confined to the generated `<hooksdaemon>` block count as dirty for the stop guard? Options: (a) yes, as today, so the agent commits it; (b) the stop guard ignores a diff confined to the generated block, so it stays uncommitted as in feature-branch mode; (c) something else 00660's owner prefers. No behaviour change before the v3.80.0 release (coordinator, 12 December 2026).

### N965 — the plan index statistics drift from the tree: Completed is 3 over the folder count and Total lags the counter

**Source**: review of PR 669 (the 00654 and 00660 archive), 12 December 2026.

**Evidence**: `plan-qa --sweep`'s stats-recount gave Completed 552 on that branch, but the reviewer counted 549 `Completed/` folders on the branch and 547 on main, against main's stated 550: an offset of 3 that predates the PR. `Total Plans Created: 652` in the same section lags the `hooksdaemon.latestPlanNumber` counter, which is at 661 or above, and the folder-to-number reconciliation paragraph still sums the old figures.

**Severity**: LOW. A reader can't trust the statistics, and each archiving commit copies the recount's number without a way to see that it disagrees with the tree.

**Status**: ⬜ Open. Wanted: one counting rule shared by the stats-recount check and the README's stated method (decide whether the recount includes something the folder count does not), Total taken from the counter, and the reconciliation paragraph regenerated or dropped.

### N971 — two test_run_test_matrix coverage tests fail on this dev host only

**Source**: N957 work, 11 December 2026 (Plan 00474).

**Evidence**: `tests/unit/qa/test_run_test_matrix.py::TestThePluginLoadsAfterCoverageStarts`: both `*_plugin_arguments_leave_import_time_code_measured` tests fail locally with ChildPytestError (the child pytest under `--cov` exits 3). They fail identically on an unchanged checkout of main (ad433acb4), and CI passes them. A November report (`subagent-reports/261124-pr250-ci-fix.md`) saw the same two failures and called them local-environment failures without recording a niggle.

**Severity**: LOW. A known-red pair in a targeted local run teaches readers to discount real failures, and each new investigator re-derives that it is environmental.

**Status**: ⬜ Open. Wanted: find what the child coverage run lacks on this host (interpreter, plugin or coverage config) and either fix it or skip with a stated reason that names the missing piece.

### N972 — two niggles carry the number N944

**Source**: agent-branch review for the v3.80.0 slate, 11 December 2026 (Plan 00474).

**Evidence**: Main's ledger has N944 for the apply pass's per-entry liveness re-check. An unmerged agent branch from 9 December, which carries the release-command work now tracked in #658, adds a different N944 (the release command found anywhere in a message). Each branch took the next number from its own copy of the ledger, so neither saw the other's entry.

**Severity**: LOW. A link or STATUS-INDEX row naming N944 is ambiguous, and a merge of that branch would put two headings with one anchor in the file.

**Related**: N962 (the general cause: niggle numbers are reserved against main alone).

**Status**: ⬜ Open. Wanted: a ledger number taken from one shared counter (as plan numbers are), or a commit-time check that refuses a duplicate N heading. The branch's own N944 is not to be merged: its work moves to #658.

### N973 — the scratch sweep's apply pass stalls on a single entry

**Source**: an authorised `housekeeping --run scratch-sweep-apply` run, 12 December 2026 (Plan 00474).

**Evidence**: The run judged 12 entries of the main checkout's scratch root and deleted none. Its progress output showed 2 of 12 judged almost at once, then a long stall before the next line, which reported 5 of 12. The session-start inventory also reports walk deadlines reached on the same tree. The command outlived the shell tool's timeout and had to be followed as a background task.

**Severity**: LOW. A routine cleanup outlives the usual command timeout, and its output gives no sign of which entry is slow.

**Status**: ⬜ Open. Wanted: progress output that names any entry whose judgement runs long; then a fix for the slow judgement, likely a walk over a large tree with no deadline of its own.

### N974 — the release-route record is as agent-writable as the state file it checks

**Source**: review of #668 (Addresses #657), 12 December 2026 (Plan 00474).

**Evidence**: Step 13 now compares the state file's `authorised_by` with `untracked/release-route`, which `.claude/skills/release/invoke.sh` writes on a fresh start. Nothing stops an agent writing that record with `Write`, `Edit` or a shell redirect, so the check holds by convention, not by enforcement.

**Severity**: LOW. Forging the record is a deliberate deviation on top of the one the check already catches.

**Status**: ⬜ Open. Wanted: a `write_protected_paths` entry for `untracked/release-route`, so only invoke.sh's own write reaches it.

### N975 — a mistyped /release argument is refused without naming the closest valid one, and "auto" is refused

**Source**: triage of #658 (the retired a4f065f0 branch's ideas), 12 December 2026 (Plan 00474).

**Evidence**: Since #656, `parse_release_args` refuses `/release majro`, `/release 3.78`, `/release MINOR` and `/release accept-wip minor` with the same "unrecognised word" text, so #658's headline (a typo authorising an auto bump) no longer holds. Two asks remain. The refusal does not name the argument the human most likely meant (within two edits of a bump or mode, or a version missing its patch number). `/release auto` is refused, although "auto" is the release skill's own default and means the same as no bump.

**Severity**: LOW. Every case refuses safely; the cost is one extra message from the human.

**Status**: ✅ Done locally, to push after the v3.80.0 release. The refusal names the closest valid line (2edb0f8ad), and "auto" now parses as no bump, spelt exactly and standing alone as the bump; a near miss of it names "/release auto". Tests: TestAutoMeansNoBump.

### N976 — a release line ending in a thinking emoji is accepted, while one ending in "?" is refused

**Source**: triage of #658, 12 December 2026 (Plan 00474).

**Evidence**: `/release minor?` is refused as a question, but `/release minor 🤔` and `/release minor :)` authorise a minor release, because only "?" and alphanumeric words count after the arguments. A thinking or questioning emoji says the same thing as "?".

**Severity**: LOW. It takes a human to append the emoji to a line they otherwise typed as a command.

**Status**: ✅ Done locally, to push after the v3.80.0 release. Decision, fail-closed: after the arguments only separator punctuation (. , ; : ! - and the en and em dashes) is accepted; an emoji, an emoticon such as ":)" or any other symbol refuses, naming the line to send. Tests: TestASymbolAfterTheArgumentsRefuses.

### N977 — commits only a detached worktree holds go unflagged at stop, and worktree-reap removes them with the worktree once HEAD has moved off them

**Source**: seat .2's w651 stack, 12 December 2026 (Plan 00474).

**Evidence**: the w651 worktree was created detached, and seven commits (the #651 prune, N963 to N965 records, the surface-gate draft and the N964 hint) were made on that detached HEAD over several hours. Only the worktree's own HEAD reflog held them. The branch stop guard reported unpushed work on named branches only, so nothing flagged them, and they surfaced when the seat looked for the stack's branch. Branch hygiene did not cause it: the branch it removed that morning was a different, merged one. The commits are now held by a backup ref.

**Severity**: HIGH (raised by the coordinator's reap check). Silent loss: `worktree-reap` judges a detached worktree by `rev-list <base>..HEAD` and `git cherry` alone and never reads its HEAD reflog. A worktree whose HEAD carries an unheld commit is kept (UNMERGED), but once HEAD moves back onto the base (a `checkout --detach main`), the same commit is held only by the reflog, and the verdict is reapable: `--reap` removes the worktree, its reflog goes with the record, and the commit is gone. Reproduced on a throwaway repo through `collect_worktree_states` and `reap_refusal_reason`: same commit, no ref holding it; "HEAD carries it" refused, "only the HEAD reflog holds it" REAPABLE. The reap runs only on an explicit `--reap`, not automatically. Not affected: the scratch sweep, which holds a detached worktree whose HEAD or any HEAD-reflog commit no shared ref holds (`scratch_worktree_release.py`, UNHELD_HEAD_HOLD and REFLOG_HOLD), and merged-worktree disposal, which needs a proven-merged branch.

**Status**: 🔄 In progress. Half (1), the reaper, is merged as #678: `worktree-reap` keeps a detached worktree whose HEAD reflog alone holds a commit, or whose reflog is unreadable, through the scratch sweep's own `unheld_reflog_commit`. Half (2), the stop guard, is on `refs/backup/n977-stop-guard` for after the 3.80.0 release (Plan 00662 Task 3.4). It is advisory, because no touch record says whose a detached worktree is. Originally wanted, both: (1) `worktree-reap` refuses a detached worktree while any commit its HEAD reflog names is held by no shared ref, reusing the scratch sweep's reflog check rather than a second copy; (2) the stop guard (main thread and sub-agent) reports a worktree whose detached HEAD or HEAD reflog carries commits no branch or remote ref holds, and asks for a branch or backup ref before the stop.

### N978 — work held only in `refs/backup/*` is invisible to the branch pools

**Source**: coordinator review of seat .2's post-release split, 12 December 2026 (Plan 00474).

**Evidence**: during the 3.80.0 freeze, seat .2 held four finished units (Plan 00662 Phase 3) as `refs/backup/*` refs on origin instead of local branches, because unpushed local branches hold the stop and the parked pool was at its cap. Branch hygiene, the pools and the stop guard read `refs/heads` and `refs/remotes` only (`_held_by_remote` scans `refs/remotes/`), so that work counts toward no pool and is named by no stop. The namespace was picked for that reason: hygiene doesn't read it as a holder. It is also a way round the open-pool cap.

**Severity**: LOW (no loss: the refs hold the commits on origin; the gap is in accounting, not safety).

**Status**: ⬜ Open. Decide whether `refs/backup/*` counts toward a pool (the open pool, or a backup pool with its own cap and age), and whether the stop guard names an agent's own backup refs as work still to land. Until then, the convention is to delete each backup ref as soon as its unit becomes a pull request (Plan 00662 Task 3.5).

### N979 — the UserPromptSubmit input schema does not know the `attachments` field Claude Code 2.1.348 added

**Source**: v3.80.3 Claude Code changelog review, 2.1.347 to 2.1.351 (RELEASING.md Step 1c; report `subagent-reports/261217-claude-code-review-v3.80.3.md`), 17 December 2026 (Plan 00474).

**Evidence**: Claude Code 2.1.348 added `attachments` to the `UserPromptSubmit` hook input: the images and documents sent with the prompt, with a file path for each image. The daemon's input schema for that event (`src/claude_code_hooks_daemon/core/input_schemas.py`) lists only `prompt` and `hook_event_name`, so no handler can read the field.

**Severity**: LOW. Adopt (optional): nothing breaks today; the field is simply unread.

**Status**: ⬜ Open. Read `attachments` from the payload and add it to the input schema, then decide whether any prompt handler should consider attached file paths.

### N980 — R-LONG-RUNNING-SLEEP still denies a long `sleep` that Claude Code 2.1.349 now runs and backgrounds

**Source**: v3.80.3 Claude Code changelog review, 2.1.347 to 2.1.351 (RELEASING.md Step 1c; report `subagent-reports/261217-claude-code-review-v3.80.3.md`), 17 December 2026 (Plan 00474).

**Evidence**: Claude Code 2.1.349 changed commands with a long `sleep` to run instead of being blocked, on every provider; they move to the background at their timeout, or when a message arrives. `long_running_command_guard` (`R-LONG-RUNNING-SLEEP`) still denies a long foreground `sleep` in the main thread.

**Severity**: LOW. Conflict (partial): the guard's reason (a sleep blocks the session) is now partly handled upstream, but a sleeping main thread still delays messages until the sleep moves to the background.

**Status**: ⬜ Open. Re-evaluate the rule against 2.1.349's behaviour: keep, narrow to the window before the upstream backgrounding, or retire it.

### N979 — the hostile-input linearity test reads the live repository's branch pools

**Source**: fold QA for v3.80.0, 13 December 2026 (Plan 00665).

**Evidence**: `test_no_handler_grows_superlinearly[quote_run]` failed identically before and after the fold: "BranchPoolPressureAdvisorHandler takes another path at 32000 than at 4000 (matched, decision, logged a warning): (False, None, False) vs (True, 'allow', False)". The advisor reads the real repository's branch pools, which were near their cap, so its answer changed between the two calls. That had nothing to do with input size.

**Severity**: LOW. The test fails on a crowded working repository and passes on a clean CI checkout, so a local run reports a performance regression that does not exist.

**Status**: ⬜ Open. Wanted: the advisor takes an injected pool reader, and the linearity test passes one with a fixed answer (Plan 00665 Set 2).

### N980 — no agent worktree can be created while a seed entry is missing

**Source**: Plan 00665 Phase 2 dispatch, 13 December 2026.

**Evidence**: Every sub-agent dispatched with worktree isolation was refused: "Cannot seed worktree — 1 configured entry is unusable: '.claude/hooks-daemon.env': no such file or directory at the repository root". The file was absent from the main checkout as well, so dispatching from the main checkout did not help. The seed entry has been configured since Plan 00267; the file is written by install and by the self-install bootstrap.

**Severity**: MEDIUM. One missing gitignored file stops all isolated sub-agent work, which forces units to run one at a time.

**Related**: Plan 00665 gaps G5 and G6.

**Status**: ⬜ Open. Wanted: a missing seed entry is skipped with a note, or regenerated, instead of refusing the worktree; and the health check names the missing env file.

### N981 — a push from a linked worktree skips the merge-commit landing check

**Source**: Plan 00665 plan-branch pushes, 13 December 2026.

**Evidence**: Every push of `plan/branch-hygiene-full-solution` from its linked worktree printed "hooks-daemon pre-push: WARNING: <worktree>/bin/hooks-daemon exited 5; the merge-commit landing check was skipped; the push goes ahead unchecked". The daemon is installed only in the main checkout, so the worktree's wrapper finds no daemon.

**Severity**: LOW. The check is advisory there, but every push from a worktree loses it without anyone noticing.

**Related**: Plan 00665 (worktree-based work).

**Status**: ⬜ Open. Wanted: the pre-push hook runs the main checkout's daemon when the worktree has none, or the wrapper resolves to it.

### N982 — the review-round counter credits a plan that a prompt only cites

**Source**: Plan 00665 Set 2 review dispatches, 13 December 2026.

**Evidence**: Two Plan 00665 dispatches, a builder and a reviewer, quoted a binding ruling that names "Plan 00656 R1". Both were answered with "REVIEW ROUNDS: this is review round 9 (then 10) on plan-656 (advise at 4)", although neither reviews Plan 00656. Each dispatch declared Plan 00665 as its plan folder.

**Severity**: LOW. The advisory is wrong and inflated, which teaches agents to ignore it when a real round count matters.

**Related**: Plan 00665.

**Status**: ⬜ Open. Wanted: the counter keys on the dispatch's declared plan folder, not on any plan number the prompt mentions, and counts only reviewer agent types.

### N983 — three small cleanups left after Plan 00665 group C

**Source**: independent re-review of Plan 00665 Set 2 group C (`fix/s2-c-pool-counting`), 13 December 2026.

**Evidence**: `branch_stop_guard.py:538` has a 131-character docstring line. `branch_stop_guard.py:585` indexes `effective_days[2]` where `models.py:2522` unpacks the same value into names. `test_branch_creation_guard.py:333` splits guidance text on `"PARKED"`, which breaks if the text is reordered.

**Severity**: LOW. Readability and test brittleness; no behaviour is wrong.

**Related**: Plan 00665 gaps C7 and C2.

**Status**: ⬜ Open. Wanted: reflow the docstring, unpack the tuple into named values, and assert on a structured part of the guidance instead of a split.

### N984 — an agent branch's creator record dies with its local copy

**Source**: Plan 00665 acceptance re-walk of A3 on release a06ba1eab, 13 December 2026.

**Evidence**: an agent branch's creator and touched records live in its `branch.<name>.*` git config, so deleting the local branch also deletes the record. If the branch was pushed and is unmerged, its remote copy then ends in none of A3's three states, and the stop guard has nothing to judge. For v3.80.0 the coordinator chose the smaller fix: local deletes of such a branch are refused outside the removal vote, and branch-sweep names a remote agent branch that has no creator record.

**Severity**: MEDIUM. With the v3.80.0 refusal and sweep naming in place, an orphan is never silent, but the record itself can still be lost by any path outside the daemon.

**Related**: Plan 00665 criterion A3; gaps F1 and F2.

**Status**: ⬜ Open. Wanted: keep the agent-branch record in a session-scoped file outside the branch's config, and have the stop guard check each recorded branch against the remote.

### N985 — one broken reflog spares every gone worktree registration

**Source**: independent re-review of the Plan 00665 D2 fix (automatic prune spares unheld detached commits), 13 December 2026.

**Evidence**: the prune judges every gone registration's HEAD and reflog commits in a single `git rev-list` call (`core/worktree_side.py`, `_unheld_detached_heads`). If any reflog names a missing object, rev-list exits 128, and every gone registration is spared on every run.

**Severity**: LOW. This fails safe: nothing is lost, but stale registrations are never pruned and warn on every run.

**Related**: Plan 00665 D2; gap B4.

**Status**: ⬜ Open. Wanted: on a failed batch, retry each record alone, and name the record whose reflog is broken.

### N986 — the PR-comments guard reads a quoted-heredoc message body as a command

**Source**: Plan 00665 work, 13 December 2026. A `teamchat reply '<id>' <<'EOF' ... EOF` whose prose mentioned the PR view subcommand by name was denied with R-GH-PR-VIEW-NO-COMMENTS. The guard's suggested fix pasted the `--json` flags into the message prose.

**Evidence**: the body of a quoted-delimiter heredoc is literal text, and the receiver here is a messaging client, not a shell. Pipe blocker already exempts this shape for data-consuming receivers; `gh_pr_comments` (and probably `gh_issue_comments`) does not.

**Severity**: LOW. The workaround is to reword the message.

**Second instance, same session**: destructive_git denied a teamchat reply (quoted heredoc) whose prose named the lowercase and uppercase branch delete flags, with R-GIT-BRANCH-FORCE-DELETE. The guard said a substitution might hide a delete, but a quoted heredoc's backticks are literal. So the gap is shared across command-judging guards, not specific to gh_pr_comments.

**Status**: ⬜ Open. Wanted: share the pipe blocker's quoted-heredoc exemption for data-consuming receivers with the gh view guards, tested with the teamchat reply shape and a `bash <<'EOF'` negative case.

### N987 — the agent-branch plain-delete check reads the session's directory, not a `-C` target

**Source**: independent review of the Plan 00665 A3(b) unit, 13 December 2026.

**Evidence**: when destructive_git decides whether a plain `git branch -d` of an agent branch could strand a remote copy, it probes for a remote in the payload's working directory. A `git -C <other repo>` target is ignored. If the session's directory has no remote but the `-C` target does, the delete is allowed.

**Severity**: LOW. It needs an agent-named branch, a `-C` into a different repository, and a session directory with no remote.

**Related**: Plan 00665 A3(b); N984.

**Status**: ⬜ Open. Wanted: resolve the repository the command acts on (honouring `-C` the way the other destructive_git judges do), and test it.

### N988 — a read-only gh line with unsplittable quoting is refused

**Source**: independent review of the Plan 00665 gh deny-by-default unit (a272d9d8f), 14 December 2026.

**Evidence**: when the shell splitter cannot parse a command that names `gh`, the gh delete-route judge refuses it as not judgeable. That includes a read-only line, such as a `gh pr list` alongside an argument using bash ANSI-C quoting.

**Severity**: LOW, over-refusal only. Splitting the command differently is the workaround, and the refusal says why.

**Related**: Plan 00665 D1/D3.

**Status**: ⬜ Open. Wanted: refuse an unsplittable command only when a trigger word (pr with close or merge, api, repo sync, alias) appears in the gh step. Test it with a read-only line and with a delete line.

### N989 — a quoted heredoc sent to a messaging command is judged as a git command

**Source**: the coordinator seat's own use on 14 December 2026, while reporting a code finding to the team.

**Evidence**: `teamchat reply '<id>' <<'EOF'` with prose naming a push-delete command was denied by the remote-delete rule. The quoted delimiter makes the body literal, but `teamchat` is not on the allowlist of data receivers, so the body was scanned like a command.

**More occurrences, same day**: the same class hit two other guards, and the coordinator and the release seat as well. A worker's status report in a quoted heredoc to `teamchat reply` was refused by the secret-path guard: its scan treated a `?` in the prose as a glob and failed closed. After rewording, the squash-merge guard refused it for prose that named a squash merge command. So the class covers every command-text guard, not only destructive_git.

**Severity**: LOW, over-refusal only. Rewording the prose is the workaround.

**Related**: the pipe-blocker and sed-blocker heredoc receiver allowlist. Plan 00665.

**Status**: ⬜ Open. Wanted: decide whether messaging commands that take their body as data (`teamchat reply`, `gh ... --body-file -`) join the shared data-receiver allowlist, and whether destructive_git uses that same allowlist. Test it with a quoted heredoc to the messaging command, and with `bash <<'EOF'`, which must still be scanned.

### N990 — a remote delete proven by an integration line ignores that line's own deletion in the same batch

**Source**: the seventh fresh re-check of the Plan 00665 remote-delete proof, 14 December 2026.

**Evidence**: when `branches.integration_lines` matches a line, a branch whose tip is an ancestor of that line is accepted as merged. That holds even when the line is named in the same delete batch. The line itself is refused, so nothing is lost. The ancestry check against a line does not exclude the batch's other names, unlike the patch-id check.

**Severity**: LOW, class (3), config-dependent, not a regression (line targets predate this release).

**Related**: Plan 00665 M1; the coordinator's ruling that a holder which is itself a candidate never vouches.

**Status**: ⬜ Open. Wanted: exclude every name in the same delete batch from the integration-line targets of the ancestry proof. Test: a batch of the line plus a branch it contains refuses both.
