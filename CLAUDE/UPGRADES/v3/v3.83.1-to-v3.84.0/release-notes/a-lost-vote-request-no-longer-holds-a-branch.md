# Callout: a lost vote request no longer holds a branch for ever

**Plan**: 00672
**Audience**: everyone

**A branch whose deciding vote was asked for but can no longer be answered can be voted on again** (issue #1048). Before, every later `branch-reject request` on the same commit was refused as pending, with no time limit and no command to end it.

- **The prompt was never dispatched** (lost, or cut by an output filter): a new `branch-reject request` replaces the old one at once. The old prompt is refused when it is dispatched later, and the refusal says why. So is a prompt older than the time limit below.
- **The decider was dispatched and never stopped** (its session died): the request lapses once it is as old as a verdict may get (`branches.reject.verdict_lifetime_hours`, 24 by default). Until then the refusal names the time. A lapsed request counts as one review without a verdict, so after two of them the branch stays open work, as before.

One decider still decides a commit: an answer that comes after its request was replaced is not recorded.
