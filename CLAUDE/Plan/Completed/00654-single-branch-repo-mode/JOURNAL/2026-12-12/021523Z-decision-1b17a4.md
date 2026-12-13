## 02:15 · decision · — — criterion 190 met on the live hook path; archived

The live run for success criterion 190 took place after the pre-release batch landed. Main was at `bb211cc38`, which holds this plan and Plan 00661's worktree seeding. The evidence is in `evidence/live-run-261212/`, with a README.

**Blocked half.** A nested headless `claude -p` in a real client fixture (`branches.mode: single-branch`, local bare remote, nothing on GitHub) was prompted to dispatch an `isolation: worktree` sub-agent. It exited `authentication_failed` / "Not logged in" after SessionStart, with no model turn. This is the same harness limit that Plans 00501 and 00467 hit.

**Live half.** Real hook payloads were fed to the installed client hooks, and the git steps were run by hand:

- The worktree-create hook made the branch, seeded from origin.
- A fast-forward landing was denied (`R-GIT-MERGE-FF-DEFAULT`).
- `git merge --no-ff` and the push to main were allowed with no cite. Merge `10cd06f` is on main and on the bare remote.
- The worktree-remove hook removed the worktree and deleted the branch.

**Ruling.** The coordinator ruled on 12 December 2026 (choice (a)): tick criterion 190 with this wording. The hook path and every landing guard ran live in a real client install. The model-driven dispatch could not run because a nested claude cannot log in here. Criterion 191 is met by CI on #659 at `56f094b33`. The plan is marked Complete and archived.

**Side findings,** ledgered in Plan 00474 at the coordinator's direction, with no behaviour change before the v3.80.0 release:

- N963: `gh` is run against a non-GitHub remote, and the failure is logged as a WARNING traceback.
- N964: should a regenerated CLAUDE.md block count as dirty for the stop guard in single-branch mode? Plan 00660's table says to commit it there, while #648 stopped generated-churn commits.
