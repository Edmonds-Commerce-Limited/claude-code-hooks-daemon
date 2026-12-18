# Callout: a branch behind the default no longer reads as unstarted work

**Plan**: 00474
**Audience**: operators

For every project that sets `branches.wip.cap`: a branch whose tip is an older commit the default branch already holds was judged live (an agent just started it) by the liveness check every removal path uses, though the inventory and the creation guard already exempted it from the unstarted rule. Nothing could remove it, so it held a slot in the open pool. The liveness check now asks the same question over the same targets as the inventory (the default's local and remote tips, plus every declared integration line's tip), so such a branch is no longer held as live and can be removed. A branch sitting exactly at any of those tips is still judged unstarted, as before; when the targets cannot be read, the old judgement stands (GitHub #752, #730).
