# Callout: the four branch tools give one verdict, and empty-tree commits at a branch top hold nothing

**Plan**: 00666
**Audience**: operators

GitHub issues: #802, #812, #224.

`branch-preflight`, `worktree-reap`, `delete-branch` (and every route through the one delete decision) and the commit list `branch-reject request` shows the reviewer now read a branch the same way, with three outcomes: merged, held elsewhere, remaining.

Empty-tree commits at a branch top (a `branch-park` marker, a `git commit --allow-empty`) hold nothing and are dropped before every proof. A branch with such commits over work the remote default or a declared integration line already holds is therefore merged and deletable in every tool, where a park marker used to strand it. A branch whose only commit is `--allow-empty` reads as merged as well. Patch-equivalence is still "held elsewhere", never merged: a branch whose every commit is cherry-picked onto a live remote branch is deletable through the superseded tier and is named as held on that ref, but it is not counted as merged. An empty commit below real work is not dropped, and a merge or root commit is never empty.

A branch checked out in a worktree is still proven only by the default or a declared integration line (owner ruling Q33, unchanged). `worktree-reap` now says so in one reason: a cherry-picked branch kept in a clean worktree is named as held elsewhere on the holding ref but checked out here, with the route (merge it into the default, or remove the worktree and then run `delete-branch`). A branch with real unique commits is kept with one reason that lists the remaining commits, instead of two separate raw counts. The dirty-worktree refusal, the reflog rule and the scratch verdict are unchanged. `branch-reject request` also reads the live remote now, so a branch held by a declared line or by patch-equivalents is not filed for a vote.

The state `park-carried` is gone from the branch inventory and the sweep report: such a branch is merged. The pair-facts cache moves to version 7, so the first run after upgrading re-reads every branch once.

An agent branch whose first commit is `--allow-empty` is still protected while a ledger entry (active-wip) names it or an agent is working in it. The unstarted grace (`branches.unstarted_grace_hours`) covers it too, with or without a ledger entry: a brand-new branch whose only commits are empty is open work, not offered for deletion by preflight, `branch-sweep --clean` or the merged pool, and reads as merged once the grace window has passed.
