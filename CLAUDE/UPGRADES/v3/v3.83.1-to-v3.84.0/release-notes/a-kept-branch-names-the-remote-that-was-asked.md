# Callout: a refused branch delete names the remote it was judged against

**Plan**: 00672

**Audience**: client projects

**In a repository with more than one remote, `delete-branch` and `branch-sweep` now say which remote they asked (issue #955).** They judge one remote, the one `branches.remote` names (`origin` unless it is set). A branch whose work was on a second remote was refused with a text that read as if the work were nowhere else. The refusal now names the remote, and a branch of another remote that was at the same commit when it was last fetched.

Only the text changes. Judging more than one remote is still open in the issue.
