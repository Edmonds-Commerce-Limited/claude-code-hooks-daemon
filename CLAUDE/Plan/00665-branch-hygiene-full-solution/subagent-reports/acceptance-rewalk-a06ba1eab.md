# Acceptance re-walk: A1, A3, A6c and A7 against release tip a06ba1eab

The re-walk ran in a detached worktree at a06ba1eab. Each probe used a throwaway repository with a bare remote, and
drove the real handlers and the real hygiene runner. The only stand-in was gh's list of open pull requests, because a
local bare remote is not a GitHub host. The earlier walk is `acceptance-walk-7125a9eb2.md`.

| Criterion | Verdict | Evidence                                                                                                                                                                           |
| --------- | ------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| A1        | PASS    | The real merge hook, then the next prompt's runner, removed the local branch, remote branch and a seconds-old worktree, with no backup ref. 44 tests pass.                         |
| A3        | PARTIAL | All three states behave as written, and 40 tests pass. An unmerged agent branch left only on the remote, after its local copy is deleted, gets no finding at stop.                 |
| A6c       | PASS    | Nested foreign clones at three locations left the pool counts, the report and every foreign ref unchanged. 35 tests pass.                                                          |
| A7        | PARTIAL | Every listed refusal's fix line is local-only, and running the merge fix lost and published nothing. The fixture only reads fix lines, and its new-rule check covers `R-BRANCH-*`. |

## Conditions and gaps

- **A1, conditions:** removal needs `branches.cleanup_after_merge.mode: act`. This repository sets it, but the
  default is `advise`. It also needs a readable list of open pull requests, and runs on the next prompt after the
  merge, at most once per 600 s.
- **A3, remote-only branch:** an agent branch's creator records live in that branch's git config, so deleting the
  local copy of a pushed, unmerged branch also deletes the record. The stop guard then has nothing to judge, and the
  remote branch sits in none of the three states. No test covers this case. The handed-over finding names the pull
  request and its base, not a lane.
- **A7, the fixture:** the criterion says the fixture runs each fix line. The fixture checks the text against
  patterns, and the probe ran only the merge fix. A new hygiene refusal outside the `R-BRANCH-` prefix would not be
  caught.
- **A6c:** no gaps.

## Side observation

This session's installed daemon predates the release, and two of its refusal texts still advise a push. Neither text
is in the release source, so installing v3.80.0 clears them.
