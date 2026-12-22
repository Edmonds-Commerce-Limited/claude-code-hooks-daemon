## 20:04 · decision · — — Rebuilt-merge proof, no search

Decided the #806 shape without a search. When every commit the default lacks is a two-parent merge, both parents are ancestors of the live default, and the merge's tree equals `git merge-tree --write-tree` of those parents, the default holds every line. The proof is `superseded`, held by the default (so `holder_anchors` carries the default's tip, and the remote delete's live re-check reads it), and worded as a rebuilt merge.

Any other shape goes to the existing search unchanged: an octopus, a parent the default lacks, a conflict resolved by hand, a change folded into the merge, a plain commit beside the merge, or any git failure. A git merge algorithm that rebuilds a different tree than the one recorded fails toward the search, never toward a proof.

`branch_park` (#1012) already ran the same `merge-tree` comparison inline. Both now share `utils/clean_merge.is_clean_merge`.

Not done here: #806's second ask, letting a delete go by a conceded vote after a timed-out proof. That changes which evidence deletes, so it needs its own ruling.
