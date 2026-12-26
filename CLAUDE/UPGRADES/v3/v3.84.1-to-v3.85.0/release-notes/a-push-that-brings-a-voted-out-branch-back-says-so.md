# Callout: A push that brings a voted-out branch back says so

**Plan**: 00672

**Audience**: everyone

**The git pre-push hook warns when a push creates a remote branch at the very commit at which a vote removed it (issue #828).** A stale copy in another clone could bring such a branch back unnoticed. The warning gives the date and the reasons of the vote.

It is a warning and never stops the push, because restoring a branch on purpose is the same push. A clone knows of removals recorded in the tracked ledger (`branches.reject.ledger_path`) once it has pulled it.
