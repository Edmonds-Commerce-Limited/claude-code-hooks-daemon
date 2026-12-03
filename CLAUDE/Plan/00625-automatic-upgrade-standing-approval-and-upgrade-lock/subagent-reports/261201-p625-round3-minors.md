# Plan 00625: round-3 minors (from the re-review that approved the branch)

Branch `agent-a5947fd1e83f03452-ba288018`. The work starts at 87e2fc8b2. The review is
`untracked/agent-reports/auto/261201-204128-code-reviewer-a17be2c3909478acf.md`, an
untracked file, so its findings are restated below. The fixes were made in the order
the review gave, each test first.

| Item                             | Commit      |
| -------------------------------- | ----------- |
| Minor 4: suppression removed     | `c9955c23b` |
| Minor 3: halt checks fail closed | `8c1ac2fca` |
| Minor 1: Layer 1 inert           | `1b2dd3b1f` |
| Minor 2: rollback routes visible | `732242637` |
| Suggestion: unreadable opt-in    | `a489fa4ac` |

## Minor 4: the new suppression annotation

I removed `# shellcheck disable=SC2317` from above `_write_unattended_halt` in
`scripts/upgrade_version.sh`. With it gone, shellcheck 0.10.0 `-x` passes on
`scripts/upgrade.sh`, `scripts/upgrade_version.sh` and `provision.sh`. The branch diff
against origin/main now adds no `shellcheck disable`, `noqa` or `type: ignore` lines
under `src`, `scripts` or `tests`.

## Minor 3: halt checks that failed open

Layer 1 used `[ -e ]` and the pre-check used `Path.exists()`. Both follow symlinks, so a
dangling or looping symlink at `halted` counted as absent. A dangling symlink at an
attempt record (`[ -f ]` in Layer 1) failed open the same way. Fixes:

- **Layer 1** (`scripts/upgrade.sh`): both checks are now `-e || -L`. A new check
  refuses with exit 5 when `untracked/auto-upgrade` exists, or is a symlink, but is
  not a directory. It runs before the halt check.
- **Pre-check** (`install/auto_upgrade.py`): a new `_present()` returns
  `is_symlink() or exists()`. I used it rather than `exists(follow_symlinks=False)`
  because the project supports Python 3.11. `read_attempt_record` and
  `check_eligibility` both use it, and `check_eligibility` gains the same
  "is not a directory" refusal.

The new tests were red first: 5 in `tests/unit/install/test_auto_upgrade.py` and 5 in
`tests/integration/test_upgrade_sh_unattended.py`. They cover a dangling halt symlink, a
looping halt symlink, an attempt dir that is a file, an attempt dir that is a dangling
symlink, and an attempt record that is a dangling symlink.

## Minor 1: `upgrade.sh --unattended` refuses by every route

**Change.** Layer 1 now has its own constant, `readonly _UNATTENDED_SIGNATURE_GATE_WIRED=0`.
While it is 0, `--unattended` exits 5 (`NEEDS-HUMAN`, nothing changed) with a message
naming Plan 00625 Phase 9. This happens before every other unattended check and before
the lock. It needs no config, so it also applies when someone runs the script by hand
or from cron. Attended runs are unchanged.

**Tests.** No environment variable or option can flip the constant. The refusals behind
it are therefore tested on a copy of `upgrade.sh` in tmp, with only that one line
flipped and a symlink to the real `lib/`. The tests do that by default; the attended
tests and the new gate tests run the shipped script (`shipped=True`). The new
`TestUnattendedIsInertUntilPhase9` checks:

- the shipped flag is 0;
- with no config, the run exits 5 naming Phase 9, the clone HEAD is unchanged, Layer 2
  never runs, and no record or lock is left behind;
- the gate comes before the `--release` refusal (exit 5, not 1);
- an attended run of the shipped script upgrades normally.

These tests were red against a script that had the constant but no refusal.

**Not gated: Layer 2 run directly with `--unattended`.** I left this alone. It only adds
stops and the rollback with its halt file, and the Python trigger never calls it.

**Wording updated to match:**

- PLAN ("Inert Until Phase 9", and the "before the flag may flip" line, which now names
  both constants);
- DESIGN header note;
- LLM-UPDATE "Inert until Plan 00625 Phase 9". It no longer says the Layer 1 refusals
  "already apply to every upgrade": only the lock does.
- release note 130 and the `v3.77.0` config-changes entry;
- the skill's `upgrade.md`, both the src copy and the deployed copy, which are
  identical.

## Minor 2: the rollback reason branches were invisible

**Fixture.** In every real-tree fixture the restart failed, so whichever reason branch
ran, the halt file was written anyway. Now `_RollbackTree` can install a stub
`claude_code_hooks_daemon.daemon.cli` into the fake venv. The stub records its argv and
exits 0, so `restart_daemon_quick` really succeeds through the real libraries. The
fixture's options are: the snapshot (`ok` / `bad` / `none`), the rollback ref,
whether the restart succeeds, and whether a venv exists. For the no-usable-venv case
the venv is deleted outright: if `VENV_PYTHON` were merely wrong, the rollback
re-resolves the clone's venv and repairs it, which I saw happen on the first attempt.

**New tests**, in `TestEachRollbackRouteHaltsOnItsOwn`. Each asserts the exact
`reason=` line in the halt file and that the stub restart ran:

- snapshot restore fails;
- git fallback fails;
- neither a snapshot nor a ref;
- no usable venv (here the restart must not have run);
- a clean snapshot rollback writes no halt file;
- a clean git fallback writes no halt file;
- attended runs write no halt file on any of the three failing routes.

**Fixed assertion.** `test_a_failed_snapshot_restore_halts` now checks the `reason=`
line instead of the `snapshot=` line, which every halt file carries.

**Mutation check.** I ran this on a throwaway `git archive` export, replacing each
`rollback_problem=` assignment with `:`. All 4 were killed: snapshot (2 tests red), git
(1), neither (1), no-venv (1). The copy was restored, `cmp`-identical to the worktree,
and then deleted.

## Suggestion: `version_check` with no readable context

`_auto_upgrade_eligibility` used one `try` for everything. Now an error reading
`ProjectContext.config_path()` returns `None`: no opt-in, so the advisory keeps today's
wording with no "Not automatic" line. A project that did opt in, but whose
`project_root`, `self_install_mode` or `daemon_untracked_dir` cannot be read, is still
refused and told "cannot be read". The old test, which pinned the old behaviour, became
`test_an_unreadable_opt_in_keeps_todays_wording`, parametrised over RuntimeError and
OSError; it was red first. A parametrised opted-in test covers the three context reads.

## Targeted QA (no full gate run)

- Unit and acceptance, 299 passed: `test_auto_upgrade.py`, the four `test_version_check*`
  files, `test_standing_authorisations.py`, `supervise/test_standing_auth_signal.py` and
  `test_upgrade_md_unattended_ask_stop.py`.
- Integration: `test_upgrade_lock.py`, `test_upgrade_sh_unattended.py` and
  `test_upgrade_unattended_rollback.py`. 105 passed (exit 0).
- ruff and black are clean on every Python file changed here. mypy is clean on
  `auto_upgrade.py` and `version_check.py`.
- shellcheck is clean as listed under Minor 4.
- No `subprocess` import was added under src, and no literal timeouts.

## Left for the coordinator

- Minor 5 (Task 8.2 / 10.4): the full QA gate, and showing the owner rulings 1 and 5.
- Phase 9 must now flip both constants together, the Python
  `UNATTENDED_SIGNATURE_GATE_WIRED` and Layer 1's `_UNATTENDED_SIGNATURE_GATE_WIRED`.
  The PLAN says so.
