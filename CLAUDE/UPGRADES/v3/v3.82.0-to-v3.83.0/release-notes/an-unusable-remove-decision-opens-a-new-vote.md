# Callout: a removal decision that cannot be used opens a new vote

**Plan**: 00665
**Audience**: everyone

**`branch-reject request` and `delete-branch` no longer send you to each other** (issue #1123). When vote 3 had answered `remove`, the vote on that tip stayed closed. If the decision then expired, had already been used, or no longer matched the branch's inventory, `delete-branch` refused it, and no route was left.

- Such a decision now belongs to a vote that is over. `branch-reject request` opens a new one, starting with a defender, and quotes the old decision and why it cannot be used.
- The refusal of `delete-branch` names that request only when it would be accepted. Otherwise it says why no vote opens.
- When the branch was removed at the same tip before and is there again, `delete-branch` says so, with the date.

The limits stay. A usable decision keeps the vote closed, a used one deletes nothing a second time, `complete` is final, and reviews that ended with no verdict are counted over every vote on the same work.
