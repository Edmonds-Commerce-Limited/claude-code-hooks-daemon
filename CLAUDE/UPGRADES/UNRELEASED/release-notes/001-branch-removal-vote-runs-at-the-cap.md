# Callout: the branch removal vote now runs at the branch cap

**Audience**: every project that sets `branches.wip.cap`

With the open branch pool over its cap, the cap guard (R-BRANCH-WIP-CAP) refused every sub-agent dispatch, including the reviewer and decider of the branch removal vote, which is the route for clearing the pool. A checkout over its cap could therefore never free a slot. The vote (`hooks-daemon branch-reject request <branch>`) now runs at the cap: a dispatch that the reject dispatch gate would admit (the printed prompt, unchanged, with a live nonce and the matching agent type) is no longer counted as new work. Any other dispatch, including the same prompt with a stale nonce or another agent type, is still refused over the cap, and the cap guard records nothing for the vote (GitHub #747, #712).
