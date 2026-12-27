# Callout: a `gh api` read with its address in a variable

**Plan**: 00672

**Audience**: everyone whose agents read GitHub data with `gh api`.

A `gh api` read whose address or output folder stands in a variable that was set to one plain word
earlier in the same command is read as written. A value from anywhere else is judged as before.
What stands in a filter behind such a read belongs to the filter and is no option of the read.
