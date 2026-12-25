# Callout: a voted removal names who decided it

**Plan**: 00672
**Audience**: operators

**When vote 3 decides that a branch goes, `delete-branch` prints "decided at vote 3 by the decider" and that reviewer's id (issue #847).** It used to print "conceded by the defender" with the decider's id, also when the defender had voted to keep the branch. A removal the defender conceded is named as before.
