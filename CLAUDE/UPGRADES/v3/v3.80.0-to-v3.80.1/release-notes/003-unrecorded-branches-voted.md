# Callout: a worker seat may send an unrecorded branch to the removal vote

**Plan**: 00665
**Audience**: teamchat teams

In a teamchat team, `branch-reject request` refused a worker seat for any branch whose creator record did not name it, including a branch with no record at all: a remote-only branch (the record goes with the local branch) or one made before records were written. Such a branch could reach the vote only through a coordinator, and a coordinator in another repository cannot start a vote here, so these branches stayed stuck. A worker seat may now request a branch with no creator record. A branch recorded to another seat is still refused, and the vote itself (reviewer, defender, decider, a verdict bound to the tip) is unchanged. A vote is bound to one repository: run the request and dispatch the reviewer from a session in the repository that holds the branch (GitHub #764).
