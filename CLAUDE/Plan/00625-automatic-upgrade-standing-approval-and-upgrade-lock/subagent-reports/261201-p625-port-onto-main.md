# Plan 00625: port onto current main

Branch `agent-a5947fd1e83f03452-ba288018`, worktree
`untracked/worktrees/plan-00625-port`. Merge commit `aadb177b0`, after which
come the plan-ruling commit and a formatter-only commit. All three are pushed.
No PR was opened.

## Round 2: fixes for the independent review of `3ebe0b318`

The review asked for changes; it is at
`untracked/agent-reports/auto/261201-191453-code-reviewer-ad8de0fef9ea926c6.md`.
Each change below was made test-first.

### Blocker 1: release-note number

My first round claimed 108 was "the next free number after 107". That was
wrong: main already had a 108 and runs to 129.

- Merged `origin/main` again (`a1c4c6fcc`, clean).
- Renamed the note to `130-...`.
- Fixed PLAN Tasks 7.2 and 9.20, the Success Criteria and DESIGN section 2.

### Blocker 2: inert until Phase 9

The switch is `UNATTENDED_SIGNATURE_GATE_WIRED: Final[bool] = False` in
`standing_authorisations.py`. While it is False:

- the handler injects no auto-upgrade text;
- `check_eligibility` refuses with `SIGNATURE_GATE_REFUSAL` whatever the
  config says.

Pins:

- `TestTheSignatureGateIsNotBuilt` covers eight config spellings and asserts
  the flag is False.
- `TestAutoUpgradeIsInertUntilPhase9` covers the handler.
- The version_check test asserts that a project which opted in is refused and
  that the refusal names signature verification.
- Tests that exercise the other refusals monkeypatch the flag to True.

Documented in PLAN (new section "Inert Until Phase 9", follow-ups 10.1 to
10.4), DESIGN (header), release note 130, the config-changes entry,
HANDLER_REFERENCE and LLM-UPDATE. Commits `e8e43c811` (code) and `606476c81` (docs).
Layer 1 refusals: `949400955`. Rollback: `bad4e03db`.

### Blocker 3: rollback

- The rollback re-resolves the restored code's venv before restarting, and
  restarts there instead of on the target's venv.
- Any failed restore, git fallback or restart in an unattended run writes
  `untracked/auto-upgrade/halted` with the reason.
- While that file exists, Layer 1 refuses every version unattended with
  exit 5, and so does `check_eligibility`.
- New test `TestARealFailedRollbackHalts` runs Layer 2's real
  `cleanup_on_failure` on a fake install tree. The tree has the real
  libraries, a real git clone, a real `create_state_snapshot` and a real
  `python -m venv` with no daemon package, so `restart_daemon_quick` really
  fails. Three cases:
  - a failed restart halts;
  - a failed snapshot restore halts;
  - an attended failure writes no halt file.

### Minors

01. **Strict boolean.** Done in the pre-check. `install/auto_upgrade.py` parses
    with a SafeLoader in which only a plain `true` or `false` is a boolean, so
    `yes`, `on`, `True` and `!!bool yes` do not authorise.
    - The advisory handler still reads the daemon's YAML 1.1 parse. That is
      harmless while the entry is inert, and is recorded as follow-up 10.2.
02. **`disable_tags`.** Done. The pre-check uses the registry's own
    `handler_is_enabled` with the handler's tags.
03. **Self-install.** Done. Layer 1 refuses an unattended run in self-install
    mode (exit 5) before any other step.
    - RED was seen only as "refused for another reason": the fixture first had
      to commit the self-install config.
04. **Same version and MAJOR baseline.** Done.
    - Only a strictly newer release is installed unattended (exit 1).
    - `_CLONE_VERSION` is the baseline for MAJOR, newer and downgrade. A
      tracked stamp above the clone no longer changes it.
05. **Step 16.5.** Done. An unattended project-handler load failure now rolls
    back, and the unattended stale-venv cleanup moved after Step 16.5.
06. **Unreadable git status.** Test added.
07. **Takeover wording.** Fixed in LLM-UPDATE and in both lockstep copies of
    the lock header. `TestLockstep` passes.
08. **Task 9.20.** Fixed.
09. **Duplicate-entry rule.** Now stated in release note 130 and the
    config-changes entry.
10. **Transition gap.** Stated in release note 130, the config-changes entry
    and LLM-UPDATE.

Nothing was skipped.

### Canary

Recorded in PLAN (Owner Ruling section and Task 8.3). The canary is a
client-mode seat pinned at release N-1 with a committed signers key, run only
after Phase 9, and never this self-install checkout.

### Verification (round 2)

All runs were on the shared venv (`HOOKS_DAEMON_VENV_PATH`), with
`PYTHONPATH` set to this worktree's `src` for pytest.

**Targeted QA (`llm_qa.py`), in 11 slices.**

- Every tool in the `changed` list passes on the final tree except
  `changed_tests` (see below).
- The first pass found five issues, all fixed:
  - magic timeouts in tests, now named constants;
  - one RUF012;
  - formatter output, committed;
  - an error-hiding finding in `version_check`, where an unreadable context
    returned `None`. It now returns a refusal with the reason, and the advisory
    reads `Eligibility.attempted` instead of reading the context again.
- I reran format, lint, type_check, magic_values and error_hiding on a still
  tree, and they passed.

**`changed_tests` gave no verdict.**

- Without `PYTHONPATH` the source-tree guard refused, because the shared venv
  imports `/workspace/src`.
- With it, `changed_tests` selected 204 files and hit its own time cap at
  1829 s, so it ran nothing to completion.
- `.claude/hooks-daemon.yaml` is unmapped ([too-broad]), so the coordinator's
  full gate must cover it.

**Named test files instead.** Unit tests:

- standing_authorisations, auto_upgrade, all of `handlers/session_start/`;
- 1360 passed, including the rollback file.

Integration tests (165 run: 164 passed, 1 skipped):

- rollback (with the real fake-tree class), pre-deploy on Layer 1,
  validates-project-handlers;
- eager-cleanup, recovery-hints, restores-handlers, regenerates-docs;
- venv-resolved-interpreter, dbf shell gate, tracked-marker FROM;
- self-install detection, Layer 2 env sanitisation.

One failure, fixed:

- `test_validation_does_not_fail_the_upgrade` pinned the old "Step 16.5 never
  exits" rule.
- It now pins that attended runs never exit and that the only exit is the
  unattended branch.

`test_upgrade_sh_unattended.py`: 34 passed after one ordering fix. The halt
file and the attempt record are now judged before the strictly-newer check, so
a retried version gets the needs-human answer that names its record.

Not rerun:

- `test_upgrade_lock.py` in full. Its lock block changed only in a comment;
  `TestLockstep` passed, and the full file passed in round 1.
- `test_provision_sh.py`, which changed only in the same comment.

Shellcheck is clean on `upgrade.sh`, `upgrade_version.sh` and `provision.sh`.
mypy `--strict` is clean on the touched modules.

**Still open for the coordinator:** the full QA gate and Task 8.2.

## Owner ruling applied

The ruling is recorded verbatim in PLAN.md ("Owner Ruling: Progressive
Rollout") and in journal entry `JOURNAL/2026-12-01/184037Z-decision-f7c347.md`.
It was relayed and is unverified by event id.

- `daemon-auto-upgrade` now ships OFF. The branch's default-on machinery is
  removed (`_DEFAULT_ON_IDS`, `_EntryState`, the shipped-default texts). The
  entry is now an ordinary built-in on main's handler structure.
- One rule now covers every id. An id is on only when every entry naming it
  says exactly `enabled: true`.
  - This keeps the F3 fail-closed property for an opt-in.
  - It also tightens main's existing ids in one edge case: duplicate entries
    that conflict now resolve to off, where before any `true` won.
- `auto_upgrade_authorised` returns False for any of these: a missing block,
  `{}`, an empty config, a non-list, or a handler `enabled` that is not exactly
  `true`.
- In `install/auto_upgrade.py`, an empty config is no longer treated as
  authorised.
- This repo lists the entry `enabled: false`, and so does the example config.
  A test pins both.
- DESIGN.md has a header note saying the ruling overrides its default-on
  passages. Task 9.15 (the default-on id and the Plan 00223 amendment) is
  marked superseded.

## Conflicts (7)

| File                                | Resolution                                                                                 |
| ----------------------------------- | ------------------------------------------------------------------------------------------ |
| `standing_authorisations.py`        | main's version plus the feature, ported test-first. RED: an import error. GREEN: 96 passed |
| its unit test                       | main's tests kept; the auto-upgrade classes rewritten for default-off                      |
| `.claude/hooks-daemon.yaml`         | main's scratch entry, which keeps its owner-event comment, then auto-upgrade `false`       |
| `.claude/hooks-daemon.yaml.example` | main's header comment; both entries listed disabled                                        |
| `CLAUDE/Plan/README.md`             | main's rows plus one 00625 row (In Progress, ships off)                                    |
| `config-changes/v3.76.0.yaml`       | byte-identical to `origin/main` (tagged)                                                   |
| `docs/guides/HANDLER_REFERENCE.md`  | main's "Nothing is authorised by default" text; opt-in example                             |

The release-bound material moved as follows:

- The entry moved to `UNRELEASED/config-changes/v3.77.0.yaml`.
- The release note was renamed from `003` to `108`, the next free number
  after 107, and rewritten for default-off.
- `CLAUDE/LLM-UPDATE.md` was updated in two places: the default-off wording,
  and the dirty-tree row, which now covers owned paths and the clone (item 5).

## Rules fixed in code I touched

`install/auto_upgrade.py` imported `subprocess` and used a literal 10 s
timeout. It now uses `utils.git_repo.run_git`, which never raises and uses the
default git timeout.

## Review fixes re-verified after the merge

`upgrade.sh` and `provision.sh` merged with main without a conflict. I ran
seven files on the merged tree with `-rs`:

- `test_upgrade_lock.py`
- `test_upgrade_sh_unattended.py`
- `test_upgrade_unattended_rollback.py`
- `test_upgrade_pre_deploy_phase_runs_on_layer1.py`
- `test_provision_sh.py`
- `test_release_tag_verify.py`
- the ask-stop acceptance test

**Result: 214 passed and 0 skipped, in 21 minutes.** The run started before
the formatter commit, which changes layout only.

Each fix and the test that proves it:

| Fix                          | Test                                                                                                                                                                                                                |
| ---------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| F1 takeover generations      | `TestAStaleTakeoverNeverLetsTwoHold`, `TestTakeoverNeverRemovesAFreshLock`, `test_a_dead_takers_generation_is_passed_over_and_never_removed`                                                                        |
| F2 the writer holds the lock | `TestTheWriterHoldsTheLock` (SIGTERM, SIGKILL, record names the writer)                                                                                                                                             |
| F3 fail-closed opt-out       | Now the opt-in rule. `TestAutoUpgradeAuthorised` and `TestDaemonAutoUpgrade` cover quoted, numeric, missing, conflicting and malformed values. `TestProjectAuthorises` covers an empty config and a quoted `'true'` |
| F4 decimal `--lock-wait`     | `TestWaitSecondsAreDecimal`                                                                                                                                                                                         |
| F5 foreign `/proc`           | `TestAProcThatIsNotThisNamespaces`. It ran here and was not skipped                                                                                                                                                 |
| Lockstep                     | `TestLockstep`: the lock blocks in the two scripts are still byte-identical after the merge                                                                                                                         |

Unit tests run: standing_authorisations, auto_upgrade, all of
`handlers/session_start/` and upgrade_gate. 1411 passed. New tests:

- default-off: absent entry, `{}`, empty config, other ids only;
- a conflicting duplicate entry;
- this repo not enabled;
- version_check with a project that never opted in.

## Open points for the lead

1. **Canary vs self-install.** `check_eligibility` refuses self-install, so
   switching the entry on in this repo is a no-op in a self-install checkout.
   The canary step has to name a seat of this repo that runs an installed
   daemon, or the owner has to adjust the rollout order.
2. **Phase 9 is untouched.** Tag-signature verification is not wired, so the
   release note still says that signatures are not verified. Task 8.2
   (re-review, full QA, owner shown rulings 1 and 5) is still open.
3. **Targeted QA.** `llm_qa.py changed` needs a venv in the worktree, and
   there is none (`bin/hooks-daemon repair` would build one). With
   `HOOKS_DAEMON_VENV_PATH` pointed at the main venv it ran its autofix (the
   formatter commit) but hit my 590 s cap before printing a verdict. The
   coordinator's full gate must cover it.
