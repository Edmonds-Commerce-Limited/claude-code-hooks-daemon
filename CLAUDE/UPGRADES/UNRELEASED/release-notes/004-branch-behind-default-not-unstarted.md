# Callout: a branch behind the default no longer reads as unstarted work

**Plan**: 00474
**Audience**: operators

For every project that sets `branches.wip.cap`: a branch whose tip is an older commit the default branch already holds was counted as open, unstarted work by the branch sweep, though the inventory and the creation guard already treated it as merged. It held a slot in the open pool that nothing could free. The sweep now asks the same question as the other two, so such a branch leaves the open pool (GitHub #752, #730).
