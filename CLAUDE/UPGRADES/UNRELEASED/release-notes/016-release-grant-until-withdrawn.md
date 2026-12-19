# Callout: a teamchat release grant can run until the owner withdraws it

**Plan**: 00643
**Audience**: operators

A teamchat release grant may now say `until withdrawn` and `uses unlimited`, so a standing grant covers several releases without a new message each time. The owner ends it with a `/release withdraw` line of its own; punctuation after the word is allowed. Each withdraw is recorded once, and any authorisation sent before the latest withdraw is refused. If the withdrawals record cannot be read, authorisation is refused rather than assumed (GitHub #768).
