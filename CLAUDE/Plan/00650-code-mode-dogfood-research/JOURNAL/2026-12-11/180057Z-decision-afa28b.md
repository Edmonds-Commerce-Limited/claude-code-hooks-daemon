## 18:00 · decision · — — Niggles renumbered to N958-N960; N944 folded into N915 (#648)

The niggles this plan filed are renumbered to clear numbers already taken on main and in #647. The earlier entry's "N945 to N947" now reads N958 to N960:

- N958: setup for acceptance tests 149/151 is denied by R-GIT-CHECKOUT-DISCARD outside Code Mode.
- N959: the GitHub workflow lint prints nothing when actionlint is missing.
- N960: mkplan.bash is tracked non-executable.

The N944 this plan filed (a daemon restart auto-commits CLAUDE.md onto local main) duplicated N915 and N923 and GitHub #648. It is dropped. Its evidence (`a767edf3e`) is now recorded under N915, which points at #648. Plan 00660 removes the auto-commit.

STATUS-INDEX.md was rebuilt from main, with only the three rows added, so the ledger no longer re-pads the whole table.
