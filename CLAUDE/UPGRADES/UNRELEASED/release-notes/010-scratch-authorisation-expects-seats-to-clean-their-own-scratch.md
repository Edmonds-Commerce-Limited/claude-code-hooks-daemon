# Callout: the scratch-cleanup authorisation no longer reads as a ban on removing your own scratch

**Plan**: none (owner ruling, 2026-12-19: seats clean their own scratch as they go; the daemon is the safety net)
**Audience**: operators

With `scratch-expired-cleanup` enabled in `standing_authorisations`, the short reminder sent on every prompt after the first said the sweep step was to be used "only, never `rm`". Seats read that as a ban on removing their own scratch, and kept hundreds of megabytes of their own finished probe clones waiting for the sweep. Both the first delivery and the short reminder now say the sweep is the safety net, not the main route. A seat is expected to remove its own finished scratch directly with `rm`, at most 150 paths per `rm`, and never another seat's. What the sweep itself may remove is unchanged: it never acts on an entry holding a `.scratch-keep` marker, an entry inside its TTL, or an entry in use.
