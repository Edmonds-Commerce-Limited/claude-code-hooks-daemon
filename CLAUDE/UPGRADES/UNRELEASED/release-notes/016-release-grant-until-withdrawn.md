# Callout: a teamchat release grant can run until the owner withdraws it

**Plan**: 00643
**Audience**: operators

A teamchat release grant may now say `until withdrawn` and `uses unlimited`, so a standing grant covers several releases without a new message each time. The owner ends it with a `/release withdraw` line of its own; punctuation after the word is allowed. An agent records it with the same `release-authorise --teamchat <event-id> --team <team>` it runs for any `/release` message; the command reports the withdraw instead of an invocation line. Each withdraw is recorded once, and any authorisation sent before the latest withdraw, or in the same millisecond, is refused. If the withdrawals record cannot be read, authorisation is refused rather than assumed (GitHub #768).

A dated grant (`until <time>`) is no longer capped at 7 days from sending: it lasts until the time it names. Each use is still valid for at most 24 hours, and counted uses still run out.
