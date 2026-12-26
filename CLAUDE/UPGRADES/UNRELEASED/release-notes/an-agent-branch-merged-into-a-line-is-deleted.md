# Callout: a sub-agent's branch merged into an integration line is deleted without a vote

**Plan**: 00672

**Audience**: everyone

`delete-branch` now deletes a sub-agent's branch that has a remote copy when a declared integration line on the remote contains it, as it does for any other branch. It used to ask for the no-value vote, although the work was merged. A branch held only by an ordinary branch still needs the vote.
