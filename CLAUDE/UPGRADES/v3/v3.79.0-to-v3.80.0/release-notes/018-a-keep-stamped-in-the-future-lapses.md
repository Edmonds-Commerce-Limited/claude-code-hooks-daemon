# Callout: a branch keep or completion record stamped far in the future lapses

**Plan**: 00665
**Audience**: everyone

A `branch-keep` note holds a merged branch for `branches.merged.max_age_days`. The age was measured from the stamp in the note, and a stamp ahead of the local clock was clamped to age zero. A note written by a clone whose clock ran years fast therefore stayed live until real time reached that date.

A stamp ahead of the local clock by up to one day is still taken as ordinary clock difference between clones and counts as made now. A stamp further ahead lapses at once, in the branch inventory and in the stop guard alike. The same rule applies to the due date of a completion record, so a record stamped far ahead no longer holds the work open.
