# Callout: kept work that was finished elsewhere can go back to the vote

**Plan**: 00672

**Audience**: everyone

When vote 3 answers `complete`, a branch is kept until its work is merged or its completion date passes. If the work was finished without merging that branch, in this repository or another, name the commit:

`hooks-daemon branch-reject completed <branch> --commit <owner>/<repo>@<full commit id> --reason '<what it covers>'`

The daemon asks `gh` whether the commit is on the default branch of that repository. If it is, the next vote opens at once and the voters are shown the commit. The command removes nothing itself, and a commit that cannot be checked leaves the branch as it is. The refusals after a `complete` now name the completion date and this command. Addresses #1137.
