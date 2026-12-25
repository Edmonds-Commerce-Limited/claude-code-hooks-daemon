# Callout: a branch with much work can be put to the removal vote

**Plan**: 00665
**Audience**: everyone who removes branches through the vote, and forks that merge an upstream project

**The prompt and the answers of a removal vote stay short, however large the branch is** (issue #1127). Until now both grew by a line for each commit and each file, so a branch with hundreds of them could not be voted on.

**What another remote holds is left out.** `branch-reject request` asks every other remote configured in the repository for its branches. Commits that one of those branches holds are not lost when your branch goes, so the vote does not list them. The prompt says how many were left out and which ref holds them.

- Only a branch whose tracking ref is at the tip the remote reports now counts. A copy of the judged branch itself never does.
- When a remote cannot be read, everything is listed as before.
- If that ref no longer holds the commits when the branch is to be removed, the verdict cannot be used, and the message says to request the vote again.
- This shortens the list of a vote. It never removes a branch without one.

**A long list goes into a file.** Past 8,000 characters the commits and files are written, numbered, to a file in the vote's own state folder. The prompt names the file and its sha256. A dispatch is refused when the file is missing or was changed, and a verdict is not recorded when it changed during the review.

**One line of the answer can cover many items**, for example `items 1-40,55 concede: <reason>`. Every item is still covered exactly once. A test, plan, documentation or configuration file can only be conceded on a line of its own, with its own citation.
