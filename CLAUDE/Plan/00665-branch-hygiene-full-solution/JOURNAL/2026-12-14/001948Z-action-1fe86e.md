## 00:19 · action · — — D2 every-reflog-id merged; gh deny-by-default reviewed and handed over

The second fresh re-check of D1-D3 found residuals, and both units that close them are now built and reviewed.

- **D2 (every reflog id).** The prune of a gone worktree registration now protects every commit any of its reflogs names, both old and new ids. Reflogs are listed with `reflog list`. The oldest old id comes from `<ref>@{1970-01-02}`. On the files backend, every entry's two ids are also read raw.
  - On a non-files backend no git command prints an interior old id, so a record with a multi-entry reflog is spared there.
  - The reviewer showed that ordinary `reflog delete` and gc expiry can break that chain, so it is not a hand-edit-only case.
  - On git 2.44 or later, a failed or timed-out `reflog list` spares.
  - Two review rounds, APPROVED. Merged as 708d0691b, callout 049.
- **D1/D3 (gh delete routes).** Per the coordinator's direction after three rounds on one parser, deny-by-default: a gh command that could delete or move a branch is exempt only in its canonical shape, and the refusal prints that shape filled in.
  - The first build over-reached because the brief made any `gh api` DELETE, or any mention of git/refs, a trigger. A follow-up narrowed the trigger to ref writes and anything unreadable.
  - Review rounds then added `repo sync --force`, alias handling (every shell alias refuses; a gh alias is judged on its expansion), the right guarded route for a ref move, and fixes for two over-refusals.
  - Three review rounds, APPROVED. Handed over as fix/s2-gh-deny-by-default at f3858eed5.

Lesson: a deny-by-default trigger needs its over-refusal cases written down as tests at the same time as the refusals. Otherwise the brief's own wording widens it.

Next: after the gh unit merges, run the third fresh re-check of D1-D3, one security-reviewer check per dispatch, on the new tip.
