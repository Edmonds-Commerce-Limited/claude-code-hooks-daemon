# Callout: a branch the batch's shared proof budget left unjudged says so, and no longer says "retry" (GitHub #1039)

**Plan**: 00669
**Audience**: operators

When `delete-branch` or the branch sweep decides several branches at once, the superseded proof's time budget is shared by the whole batch, so the branches judged last get only what the earlier ones left. Such a branch was refused with "ran out of its time budget … retry", but re-running the same batch meets the same limit. The refusal now says the budget was shared by the N branches of the batch, that the branch was not fully judged, and that deciding it one branch per command gives it the whole budget. A branch decided on its own keeps the old wording, where a retry is the right advice.
