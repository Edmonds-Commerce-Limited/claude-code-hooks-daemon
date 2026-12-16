# Callout: backlog removals clear without the removal-rate brake

**Audience**: operators

For every project that clears branches through the removal vote: a voted removal of a branch whose removal shrinks an over-cap open branch pool (`branches.wip.cap`) is recorded as a backlog removal and never counts toward the removal-rate brake (`branches.reject.refuse_after` over `window_days`). A reviewed clean-up of a large backlog now finishes in one run instead of stalling after `refuse_after` removals.

A removal that leaves the pool as it is (a parked branch, a ref of another remote, a branch whose twin on the other side stays) still counts, as does a burst on a pool at or under its cap. The shared marker in the state directory decides the flag, so editing the checkout ledger never un-counts a removal. The pool is judged at the moment of each removal, so a run that crosses under the cap is braked only from the crossing on, counting from zero. The brake also counts per remote scope: local removals and each remote's removals no longer add up toward one limit. Ledger lines written by older versions carry no backlog flag and keep counting, and a pool that cannot be read leaves the removal counted. No new configuration key (GitHub #790).
