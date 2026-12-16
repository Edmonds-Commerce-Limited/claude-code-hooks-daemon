# Callout: a branch with an open pull request counts as handed over at stop

**Plan**: 00665
**Audience**: operators

The stop guard no longer holds a stop for a branch that is the head of an open pull request. It names the pull request instead. The background hygiene run records the open pull requests, and a record that is missing or older than 30 minutes changes nothing.
