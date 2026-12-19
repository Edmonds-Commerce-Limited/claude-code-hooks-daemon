# Callout: a declared human's verified "yes" to a delete thread approves that branch at that tip

**Plan**: 00663 Phase 6, Tasks 6.1 and 6.2 (GitHub #937)
**Audience**: operators

`delete-branch --remote-only <branch> --approval <id>` accepted only the exact reply `delete <branch>` in a questions-room thread. A declared human who answered the same thread with "yes" was refused, although the thread headline already names the act: one remote, one branch and one full 40-hex tip.

- **A closed list of agreement replies is accepted.** `yes`, `approve`, `approved` and `go ahead` now count as well as `delete <branch>`. Each is compared whole, after trimming and case-folding. Any other wording is refused, including a qualified one ("yes but not yet", "yes?"), and the refusal lists the accepted replies.
- **The headline binding is unchanged.** The remote, the branch and the full tip still come only from the headline `teamchat verify` returns. A reply in another branch's thread, a stale tip, a non-human sender and an unverified answer are refused, and each refusal names what did not bind. A top-level "yes" is not an approval: outside a thread only `approve-delete <remote> <branch> <tip>` counts.
- **A retitled thread is explained.** `teamchat verify` returns the headline the question was first asked with, so a thread renamed after it was asked does not bind. The refusal now quotes the headline it read and gives the form to re-ask in: `Delete <remote>/<branch> at <40-hex tip>`.
