A branch published by accident whose content is held by another remote branch can now be deleted on a declared human's approval.

`delete-branch --remote-only <name> --approval <event-id> --approval-team <team> --tip <sha>` deletes one remote branch that is not merged, when all of these hold:

- The approval is a questions-room line a declared human of the team sent, checked on the bus by the same verification `human_approval_check` uses. A line from an agent or a peer never counts. The line says `approve-delete <remote> <branch> <40-hex tip>`; the bus reports the hash of the line's text, which must match, so one approval covers exactly one remote, one branch and one full tip. A short SHA, another remote or another branch does not match.
- The approval is used once. Its event id is recorded under the daemon's untracked state before the delete runs, and a second use is refused.
- The delete is leased on that tip, so an approval lapses if the branch tip moves.
- Another remote branch, confirmed on the live remote, already holds the tip. A tag never counts.
- Nothing is created: no backup branch, tag, archive or restore line.

The refusal for an unmerged remote delete names this route next to the no-value verdict route. Merged branches and no-value verdicts are handled exactly as before.
