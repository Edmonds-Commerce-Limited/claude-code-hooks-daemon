# Callout: a vote that ended with no answer can be asked for again

**Plan**: 00672

**Audience**: everyone who uses the vote on a branch (`branch-reject`)

When the last vote on a branch ended twice with no answer, the vote was closed for that work for good.
These failed attempts now lapse, as many days after the later one as a `complete` decision stands
(`branches.merged.max_age_days`, else the dormancy limit). Two new attempts are then allowed, never more in one period, and the
refusal names the day. A decision that was given lapses no earlier than before. Nothing to do.
