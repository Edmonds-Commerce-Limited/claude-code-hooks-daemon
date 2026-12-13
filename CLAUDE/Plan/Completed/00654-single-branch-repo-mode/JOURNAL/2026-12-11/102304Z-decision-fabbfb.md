## 10:23 · decision · a35902926 — Phases 2-4: single-branch mode also implies allow_direct_commits

Tasks 2.2, 2.3, 3.1, 3.2, 4.1 landed (c9e39e26f, a35902926), plus an unplanned Task 3.3.

Task 3.3 came from reading what else refuses a direct push: Plan 00655's
`ancestry_preserving_merge` (merged into main while this plan was open) denies every
push that adds non-merge commits to the default branch unless
`allow_direct_commits: true`. Without a change, single-branch mode would have allowed
the push in `human_approval_check` and then been refused by the next guard. Decision:
the mode implies `allow_direct_commits` (both are the owner's choice to let direct
commits reach the default branch), and nothing more. Fast-forward landings stay
refused, so every landing fix this plan writes says `git merge --no-ff`, never
`--ff-only`. The guard-drift report now names a switch to single-branch as an
owner-only change, like the option it implies.

Pool silence is done at one point, `ladder_notice`, which every pool advisor, the
sweep and the stop gate call; the stop guard additionally skips pool pressure. The
upstream checker's `_mode` is now None until configured, so "unset" is
distinguishable from an explicit `warn`.

Acceptance: single-branch behaviour cannot be produced by this repository's own
harness (it runs feature-branch), so the two acceptance tests carry
`harness_cannot_produce` and the proof is a client-mode probe in the dummy fixture.
