A remote branch that is not merged can now be deleted on a declared human's approval that names it and its exact tip.

`delete-branch --remote-only <name> --approval <event-id> --approval-team <team>` deletes one remote branch that is not merged, when all of these hold:

- The approval is a questions-room line a declared human of the team sent, checked on the bus by the same verification `human_approval_check` uses. A line from an agent or a peer never counts.
- The usual shape is a reply. An agent opens a questions-room thread whose headline names exactly one remote and branch (`origin/<branch>`) and one full 40-hex tip; the human replies `delete <branch>` (case does not matter, nothing else is accepted). The thread must be a question (`Q<n>`), and the tip comes from the headline, so `--tip` is not needed.
- The second shape is a top-level post `approve-delete <remote> <branch> <40-hex tip>`; the tip is read from the line's text, whose hash must equal the bus's recorded hash. In both shapes `--tip <sha>` is optional and, when given, must match.
- One approval covers exactly one remote, one branch and one full tip. A short SHA, another remote, another branch or a headline naming zero or several candidates does not match.
- The approval is used once. Its event id is recorded under the main checkout's untracked state, shared by every worktree of the repository, before the delete runs; a second use is refused. The record is guarded by a file lock, so two processes cannot both use one approval.
- The delete is leased on that tip, so an approval lapses if the branch tip moves. The approval and the leased delete on that exact tip are the whole proof: no other branch has to hold the tip.
- No approval can delete a protected, exempt or declared branch, the default branch, a release or integration line that the live default does not yet hold by ancestry, or a branch held open in the active-wip ledger. Those stay a human's own act. An unreadable ledger refuses.
- Nothing is created: no backup branch, tag, archive or restore line.

The refusal for an unmerged remote delete names this route next to the no-value verdict route. Merged branches and no-value verdicts are handled exactly as before. On v3.79 an unmerged remote branch had no route at all, even with the owner's approval, which is a reason to upgrade before relying on one.
