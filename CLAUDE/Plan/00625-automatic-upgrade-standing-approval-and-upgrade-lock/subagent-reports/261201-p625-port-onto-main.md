# Plan 00625: port onto current main

Branch `agent-a5947fd1e83f03452-ba288018`, worktree
`untracked/worktrees/plan-00625-port`. Merge commit `aadb177b0`, after which
come the plan-ruling commit and a formatter-only commit. All three are pushed.
No PR was opened.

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
