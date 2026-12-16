# Callout: the branch removal vote now runs over the cap

**Plan**: 00656
**Audience**: operators

For every project that sets `branches.wip.cap`: a checkout over its branch cap can always free a slot without creating a new branch, because the removal vote (`hooks-daemon branch-reject request <branch>`) now runs over the cap.

Before, with the open branch pool over its cap, the cap guard (R-BRANCH-WIP-CAP) refused every sub-agent dispatch, including the reviewer and decider of that vote, which is the route for clearing the pool. The pool could never be cleared from over the cap. A dispatch that the reject dispatch gate would admit (the printed prompt, unchanged, with a live nonce and the matching agent type) is no longer counted as new work. Any other dispatch is still refused over the cap, including the same prompt with a stale nonce or another agent type. The exemption applies only while the `branch_reject_dispatch_gate` handler is enabled, because with it off nothing records the dispatch and the verdict would never count (GitHub #747, #712).
