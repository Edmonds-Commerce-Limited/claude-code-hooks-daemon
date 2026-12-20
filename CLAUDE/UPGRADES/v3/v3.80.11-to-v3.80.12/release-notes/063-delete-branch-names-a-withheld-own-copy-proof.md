# Callout: delete-branch says why a branch's own remote copy did not prove the delete

**Plan**: none (GitHub #1004)
**Audience**: everyone

For anyone who deletes branches with `delete-branch`: a branch whose own remote copy is at exactly its local tip is normally proven held by that copy, and `delete-branch` deletes the local branch. That proof is withheld from an agent branch, which goes to the no-value vote instead. A branch counts as an agent branch when it carries the harness's `agent-` name or has a creator record, and also when its creator record could not be read. A refusal used to leave that unsaid. A later stop, such as the superseded proof running out of time, could then be the only reason shown (reported as issue #1004). The refusal now names the copy and the reason it was not used: the `agent-` name, the creator record, or a creator record that could not be read (with git's error and advice to retry). An unreadable creator record still refuses: a local-only delete of an agent branch would leave its remote copy with no record.
