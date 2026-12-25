# Callout: One vote is enough when the local copy goes first

**Plan**: 00672

**Audience**: operators

**A removal vote on a remote branch now says to delete the local branch first, when both are at the same commit (issue #980).** While the remote holds the commits, `delete-branch <name>` needs no vote. Once the remote copy is gone, the local branch would need a second vote for the same commits.

A vote still covers one copy only. The reviewer of one copy may count on the other to keep the commits, so its answer cannot stand for removing both.
