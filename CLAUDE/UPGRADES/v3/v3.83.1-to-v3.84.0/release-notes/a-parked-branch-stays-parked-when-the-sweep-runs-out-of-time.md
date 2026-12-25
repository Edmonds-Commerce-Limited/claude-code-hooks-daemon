# Callout: a parked branch stays parked when the sweep runs out of time

**Plan**: 00672

**Audience**: everyone

**A sweep that runs out of `branches.sweep.budget_ms` keeps parked branches in the parked pool (issue #824).** They were listed as not yet classified and counted as open work, so the count against the cap differed from one run to the next. The number of commits ahead is left out until a later run has measured it. A branch nobody parked that was not measured still counts as open work, and so does one whose park has expired.
