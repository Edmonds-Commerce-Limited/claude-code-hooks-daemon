# Callout: the daemon builds its handlers without a garbage collection

**Plan**: 00672

**Audience**: everyone.

The daemon runs no garbage collection while it builds its handlers. Before, a start could hold a full collection that it did not need. The collector is on again as soon as the handlers are built, also when building them fails. This moves a collection out of the start; it does not remove it.
